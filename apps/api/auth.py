"""Multi-plant authentication and tenant-isolation authorization layer.

Controlled by environment variable ``ENERGY_AUTH_MODE``:
  - ``"disabled"`` (default): local single-machine mode with full backward
    compatibility for existing unauthenticated callers and Phase 1 tests.
  - ``"token"``: production multi-plant isolation mode backed by JSON token
    policies in ``ENERGY_AUTH_TOKENS_JSON``.
"""
from __future__ import annotations

from dataclasses import dataclass
import hmac
import json
import os
from typing import Any, Literal

from fastapi import HTTPException, Request

from domain.assets.models import validate_identifier

Role = Literal["group_admin", "plant_admin", "plant_viewer"]
VALID_ROLES = frozenset({"group_admin", "plant_admin", "plant_viewer"})
VALID_AUTH_MODES = frozenset({"disabled", "token"})

GENERIC_FORBIDDEN_PLANT_DETAIL = "无权访问目标工厂数据"
GENERIC_INVALID_SCOPE_DETAIL = "请求的子资产不属于目标工厂或不可用"


@dataclass(frozen=True)
class Principal:
    """Authenticated API caller with role and allowed plant scope."""

    subject: str
    role: Role
    allowed_plant_ids: frozenset[str] | None = None

    @property
    def can_write(self) -> bool:
        return self.role in ("group_admin", "plant_admin")

    @property
    def is_group_admin(self) -> bool:
        return self.role == "group_admin"

    def allows_plant(self, plant_id: str) -> bool:
        return self.allowed_plant_ids is None or plant_id in self.allowed_plant_ids


def default_principal() -> Principal:
    """Return the unrestricted local-dev principal used when auth is disabled."""
    return Principal(subject="local-dev", role="group_admin", allowed_plant_ids=None)


def auth_mode() -> str:
    """Resolve and validate ``ENERGY_AUTH_MODE`` per request."""
    raw = os.getenv("ENERGY_AUTH_MODE")
    if raw is None:
        return "disabled"
    mode = raw.strip().lower()
    if mode not in VALID_AUTH_MODES:
        raise HTTPException(
            status_code=503,
            detail=f"无效的鉴权模式配置 ENERGY_AUTH_MODE={raw!r}，仅支持 disabled 或 token",
        )
    return mode


def _load_token_policies() -> dict[str, Principal]:
    raw = os.getenv("ENERGY_AUTH_TOKENS_JSON")
    if raw is None or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=503,
            detail="鉴权配置 ENERGY_AUTH_TOKENS_JSON 不是有效的 JSON",
        ) from exc
    if not isinstance(parsed, dict):
        raise HTTPException(
            status_code=503,
            detail="鉴权配置 ENERGY_AUTH_TOKENS_JSON 必须是 JSON 对象",
        )

    policies: dict[str, Principal] = {}
    for token, spec in parsed.items():
        if not isinstance(token, str) or not token.strip():
            raise HTTPException(
                status_code=503,
                detail="鉴权配置包含空的令牌键",
            )
        if not isinstance(spec, dict):
            raise HTTPException(
                status_code=503,
                detail="鉴权策略条目必须是 JSON 对象",
            )
        subject = spec.get("subject")
        role = spec.get("role")
        raw_plants = spec.get("allowed_plant_ids")
        if not isinstance(subject, str) or not subject.strip():
            raise HTTPException(
                status_code=503,
                detail="鉴权策略缺少有效的 subject 字段",
            )
        if not isinstance(role, str) or role not in VALID_ROLES:
            raise HTTPException(
                status_code=503,
                detail=f"鉴权策略包含无效角色 role={role!r}",
            )
        if raw_plants is None:
            # Fail-safe: only group_admin may have unrestricted (None) plant scope.
            allowed: frozenset[str] | None = None if role == "group_admin" else frozenset()
        elif isinstance(raw_plants, list):
            validated_plants: set[str] = set()
            for pid in raw_plants:
                try:
                    validated_plants.add(validate_identifier(pid, "allowed_plant_ids"))
                except ValueError as exc:
                    raise HTTPException(
                        status_code=503,
                        detail=f"鉴权策略包含非法工厂标识: {pid!r}",
                    ) from exc
            allowed = frozenset(validated_plants)
        else:
            raise HTTPException(
                status_code=503,
                detail="鉴权策略 allowed_plant_ids 必须是工厂编码列表或 null",
            )
        policies[token] = Principal(
            subject=subject.strip(),
            role=role,  # type: ignore[arg-type]
            allowed_plant_ids=allowed,
        )
    return policies


def _extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization")
    if auth_header is not None:
        parts = auth_header.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1]:
            return parts[1]
        return None
    api_token = request.headers.get("x-api-token")
    if api_token is not None and api_token.strip():
        return api_token.strip()
    return None


def get_current_principal(request: Request) -> Principal:
    """FastAPI dependency returning the authenticated Principal for the request."""
    mode = auth_mode()
    if mode == "disabled":
        return default_principal()

    policies = _load_token_policies()
    token = _extract_token(request)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="缺少身份认证令牌",
            headers={"WWW-Authenticate": "Bearer"},
        )

    matched: Principal | None = None
    for configured_token, principal in policies.items():
        if hmac.compare_digest(token, configured_token):
            matched = principal
            break

    if matched is None:
        raise HTTPException(
            status_code=401,
            detail="身份认证令牌无效或已过期",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return matched


def resolve_principal(principal: Any) -> Principal:
    """Safely normalize a Principal for both FastAPI DI and direct Python calls."""
    if isinstance(principal, Principal):
        return principal
    if auth_mode() == "disabled":
        return default_principal()
    raise HTTPException(
        status_code=401,
        detail="缺少身份认证令牌",
        headers={"WWW-Authenticate": "Bearer"},
    )


def authorize_plant(principal: Principal, plant_id: str) -> None:
    """Enforce tenant isolation without leaking whether ``plant_id`` exists."""
    if principal.allowed_plant_ids is not None and plant_id not in principal.allowed_plant_ids:
        raise HTTPException(
            status_code=403,
            detail=GENERIC_FORBIDDEN_PLANT_DETAIL,
        )


def workspace_plant(principal: Principal, plant_id: str) -> str:
    """The public DE replay predates the asset registry's REAL_OPSD_DE key."""
    if plant_id == "OPSD_DE" and not principal.allows_plant(plant_id):
        return "REAL_OPSD_DE"
    return plant_id


def authorize_plant_entity(
    principal: Principal,
    existing: dict[str, Any] | None,
    *,
    not_found_detail: str,
) -> dict[str, Any]:
    """Authorize access to a plant-owned entity without leaking existence across tenants.

    When ``principal.allowed_plant_ids`` is restricted, both nonexistent IDs and IDs
    belonging to unauthorized plants return identical HTTP 403 responses. Unrestricted
    principals (``group_admin`` or ``disabled`` mode) retain HTTP 404 for missing IDs.
    """
    if existing is None:
        if principal.allowed_plant_ids is not None:
            raise HTTPException(
                status_code=403,
                detail=GENERIC_FORBIDDEN_PLANT_DETAIL,
            )
        raise HTTPException(status_code=404, detail=not_found_detail)
    authorize_plant(principal, existing["plant_id"])
    return existing


def require_writer(principal: Principal) -> None:
    """Reject read-only roles (``plant_viewer``) on mutating operations."""
    if not principal.can_write:
        raise HTTPException(
            status_code=403,
            detail="当前角色仅有只读权限，禁止执行写入操作",
        )


def require_group_admin(principal: Principal) -> None:
    """Restrict group-level operations to ``group_admin``."""
    if not principal.is_group_admin:
        raise HTTPException(
            status_code=403,
            detail="当前操作需要集团管理员权限",
        )
