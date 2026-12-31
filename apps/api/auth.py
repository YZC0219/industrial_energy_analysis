"""Multi-plant authentication and tenant-isolation authorization layer.

Controlled by environment variable ``ENERGY_AUTH_MODE``:
  - ``"disabled"`` (default): local single-machine mode with full backward
    compatibility for existing unauthenticated callers and Phase 1 tests.
  - ``"token"``: multi-plant isolation mode backed by JSON token policies in
    ``ENERGY_AUTH_TOKENS_JSON``.
  - ``"jwt"``: standard HS256 JWT access token + HttpOnly refresh cookie mode
    backed by PBKDF2-SHA256 user records in ``ENERGY_JWT_USERS_JSON`` and
    atomic refresh-token rotation.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from typing import Any, Literal

from fastapi import HTTPException, Request

from domain.assets.models import validate_identifier

Role = Literal["group_admin", "plant_admin", "plant_viewer"]
VALID_ROLES = frozenset({"group_admin", "plant_admin", "plant_viewer"})
VALID_AUTH_MODES = frozenset({"disabled", "token", "jwt"})
JWT_ISSUER = "energytrace"
JWT_CLOCK_SKEW_SECONDS = 30
JWT_MAX_TOKEN_BYTES = 4096
JWT_ACCESS_TTL_SECONDS = 900
JWT_REFRESH_TTL_SECONDS = 7 * 24 * 3600
JWT_PBKDF2_MIN_ITERATIONS = 100_000
JWT_PBKDF2_MAX_ITERATIONS = 2_000_000
_WEAK_SECRETS = frozenset({
    "changeme", "secret", "password", "default", "energytrace", "jwt-secret",
    "change-me", "replace-me", "your-secret-key", "0123456789abcdef0123456789abcdef",
})

GENERIC_FORBIDDEN_PLANT_DETAIL = "无权访问目标工厂数据"
GENERIC_INVALID_SCOPE_DETAIL = "请求的子资产不属于目标工厂或不可用"
GENERIC_LOGIN_FAILED_DETAIL = "用户名或密码无效"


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
            detail=f"无效的鉴权模式配置 ENERGY_AUTH_MODE={raw!r}，仅支持 disabled、token 或 jwt",
        )
    return mode


@dataclass(frozen=True)
class JwtUserRecord:
    username: str
    subject: str
    role: Role
    allowed_plant_ids: frozenset[str] | None
    password_hash: str | None
    password_plain: str | None
    disabled: bool = False

    def to_principal(self) -> Principal:
        return Principal(subject=self.subject, role=self.role, allowed_plant_ids=self.allowed_plant_ids)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment or len(segment) > JWT_MAX_TOKEN_BYTES:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    pad = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode((segment + pad).encode("ascii"))
    except Exception as exc:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"}) from exc


def hash_password(password: str, *, iterations: int = 200_000) -> str:
    """Create a PBKDF2-HMAC-SHA256 password hash suitable for ENERGY_JWT_USERS_JSON."""
    if not isinstance(password, str) or not password:
        raise ValueError("密码不能为空")
    if not (JWT_PBKDF2_MIN_ITERATIONS <= iterations <= JWT_PBKDF2_MAX_ITERATIONS):
        raise ValueError("PBKDF2 迭代次数超出允许范围")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64url_encode(salt)}${_b64url_encode(digest)}"


def verify_password(password: str, record: JwtUserRecord) -> bool:
    if not isinstance(password, str) or not password:
        return False
    if record.password_hash is not None:
        parts = record.password_hash.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256" or not parts[1].isdigit():
            raise HTTPException(503, "鉴权用户密码哈希配置无效")
        iterations = int(parts[1])
        if not (JWT_PBKDF2_MIN_ITERATIONS <= iterations <= JWT_PBKDF2_MAX_ITERATIONS):
            raise HTTPException(503, "鉴权用户密码哈希配置无效")
        try:
            salt = base64.urlsafe_b64decode((parts[2] + "=" * (-len(parts[2]) % 4)).encode("ascii"))
            expected = base64.urlsafe_b64decode((parts[3] + "=" * (-len(parts[3]) % 4)).encode("ascii"))
        except Exception as exc:
            raise HTTPException(503, "鉴权用户密码哈希配置无效") from exc
        if len(salt) < 8 or len(expected) != 32:
            raise HTTPException(503, "鉴权用户密码哈希配置无效")
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    if record.password_plain is not None:
        return hmac.compare_digest(password.encode("utf-8"), record.password_plain.encode("utf-8"))
    return False


def _jwt_secret() -> bytes:
    raw = os.getenv("ENERGY_JWT_SECRET")
    if not isinstance(raw, str):
        raise HTTPException(503, "JWT 密钥未配置")
    secret = raw.strip()
    if len(secret) < 32 or secret.lower() in _WEAK_SECRETS or len(set(secret)) < 6:
        raise HTTPException(503, "JWT 密钥长度不足或为弱口令，至少需要 32 位高熵随机密钥")
    return secret.encode("utf-8")


def _jwt_ttl(env_name: str, default_seconds: int, *, min_s: int, max_s: int) -> int:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default_seconds
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise HTTPException(503, f"无效的 JWT 有效期配置 {env_name}") from exc
    if not (min_s <= val <= max_s):
        raise HTTPException(503, f"无效的 JWT 有效期配置 {env_name}")
    return val


def load_jwt_users() -> tuple[dict[str, JwtUserRecord], dict[str, JwtUserRecord]]:
    """Load and strictly validate ENERGY_JWT_USERS_JSON; returns (by_username, by_subject)."""
    raw = os.getenv("ENERGY_JWT_USERS_JSON")
    if raw is None or not raw.strip():
        raise HTTPException(503, "JWT 用户目录未配置")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(503, "JWT 用户目录不是有效的 JSON") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(503, "JWT 用户目录必须是 JSON 对象")

    is_prod = os.getenv("ENERGY_ENV", "").strip().lower() == "production"
    allow_plain_dev = os.getenv("ENERGY_JWT_ALLOW_PLAINTEXT_DEV", "").strip() == "1" and not is_prod

    by_user: dict[str, JwtUserRecord] = {}
    by_subject: dict[str, JwtUserRecord] = {}
    for username, spec in parsed.items():
        if not isinstance(username, str) or not username.strip() or not isinstance(spec, dict):
            raise HTTPException(503, "JWT 用户条目配置无效")
        uname = username.strip()
        subject = spec.get("subject", uname)
        role = spec.get("role")
        disabled = spec.get("disabled", False)
        if not isinstance(subject, str) or not subject.strip():
            raise HTTPException(503, "JWT 用户缺少有效 subject")
        subj = subject.strip()
        if subj in by_subject:
            raise HTTPException(503, "JWT 用户目录包含重复 subject")
        if not isinstance(role, str) or role not in VALID_ROLES:
            raise HTTPException(503, "JWT 用户角色配置无效")
        if not isinstance(disabled, bool):
            raise HTTPException(503, "JWT 用户 disabled 必须是布尔值")

        has_hash = "password_hash" in spec and spec["password_hash"] is not None
        has_plain = "password" in spec and spec["password"] is not None
        if has_hash == has_plain:
            raise HTTPException(503, "JWT 用户必须且仅能配置 password_hash 或开发环境 password 之一")
        password_hash: str | None = None
        password_plain: str | None = None
        if has_hash:
            if not isinstance(spec["password_hash"], str) or not spec["password_hash"].startswith("pbkdf2_sha256$"):
                raise HTTPException(503, "JWT 用户 password_hash 格式无效")
            password_hash = spec["password_hash"]
        else:
            if not allow_plain_dev:
                raise HTTPException(503, "禁止在非开发模式下使用明文密码配置")
            if not isinstance(spec["password"], str) or not spec["password"]:
                raise HTTPException(503, "JWT 用户明文密码配置无效")
            password_plain = spec["password"]

        raw_plants = spec.get("allowed_plant_ids")
        if raw_plants is None:
            allowed: frozenset[str] | None = None if role == "group_admin" else frozenset()
        elif isinstance(raw_plants, list):
            validated: set[str] = set()
            for pid in raw_plants:
                try:
                    validated.add(validate_identifier(pid, "allowed_plant_ids"))
                except ValueError as exc:
                    raise HTTPException(503, "JWT 用户工厂范围配置无效") from exc
            allowed = frozenset(validated)
        else:
            raise HTTPException(503, "JWT 用户工厂范围配置无效")

        rec = JwtUserRecord(
            username=uname,
            subject=subj,
            role=role,  # type: ignore[arg-type]
            allowed_plant_ids=allowed,
            password_hash=password_hash,
            password_plain=password_plain,
            disabled=disabled,
        )
        by_user[uname] = rec
        by_subject[subj] = rec
    return by_user, by_subject


def encode_jwt(payload: dict[str, Any]) -> str:
    secret = _jwt_secret()
    header = {"alg": "HS256", "typ": "JWT"}
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_jwt(token: str, *, expected_type: Literal["access", "refresh"]) -> dict[str, Any]:
    secret = _jwt_secret()
    if not isinstance(token, str) or len(token) > JWT_MAX_TOKEN_BYTES:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    parts = token.split(".")
    if len(parts) != 3 or any(not p for p in parts):
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    h_b64, p_b64, s_b64 = parts
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    actual_sig = _b64url_decode(s_b64)
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})

    def _reject_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
            out[k] = v
        return out

    try:
        header = json.loads(_b64url_decode(h_b64).decode("utf-8"), object_pairs_hook=_reject_dups)
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"), object_pairs_hook=_reject_dups)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"}) from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256" or header.get("typ") not in (None, "JWT"):
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    if not isinstance(payload, dict) or payload.get("iss") != JWT_ISSUER:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    if payload.get("token_type") != expected_type:
        raise HTTPException(401, "身份认证令牌类型不匹配", headers={"WWW-Authenticate": "Bearer"})

    iat = payload.get("iat")
    exp = payload.get("exp")
    if (not isinstance(iat, int) or isinstance(iat, bool)
            or not isinstance(exp, int) or isinstance(exp, bool) or exp <= iat):
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    now = int(time.time())
    if now > exp + JWT_CLOCK_SKEW_SECONDS or iat > now + JWT_CLOCK_SKEW_SECONDS:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    if not isinstance(payload.get("sub"), str) or not payload["sub"].strip():
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    if not isinstance(payload.get("jti"), str) or not payload["jti"].strip():
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    return payload


def issue_token_pair(user: JwtUserRecord) -> dict[str, Any]:
    now = int(time.time())
    access_ttl = _jwt_ttl("ENERGY_JWT_ACCESS_TTL", JWT_ACCESS_TTL_SECONDS, min_s=60, max_s=86400)
    refresh_ttl = _jwt_ttl("ENERGY_JWT_REFRESH_TTL", JWT_REFRESH_TTL_SECONDS, min_s=300, max_s=30 * 86400)
    plants = None if user.allowed_plant_ids is None else sorted(user.allowed_plant_ids)
    access_payload = {
        "iss": JWT_ISSUER,
        "sub": user.subject,
        "role": user.role,
        "allowed_plant_ids": plants,
        "token_type": "access",
        "iat": now,
        "exp": now + access_ttl,
        "jti": secrets.token_hex(16),
    }
    refresh_payload = {
        "iss": JWT_ISSUER,
        "sub": user.subject,
        "token_type": "refresh",
        "iat": now,
        "exp": now + refresh_ttl,
        "jti": secrets.token_hex(16),
    }
    return {
        "access_token": encode_jwt(access_payload),
        "refresh_token": encode_jwt(refresh_payload),
        "token_type": "bearer",
        "expires_in": access_ttl,
        "refresh_max_age": refresh_ttl,
        "principal": user.to_principal(),
    }


class _MemoryRevocationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._used: dict[str, int] = {}

    def consume_refresh(self, jti: str, exp: int) -> bool:
        """Atomically mark refresh jti as consumed; returns True only on first use."""
        now = int(time.time())
        retain_until = exp + JWT_CLOCK_SKEW_SECONDS + 5
        with self._lock:
            expired = [k for k, v in self._used.items() if v < now]
            for k in expired:
                del self._used[k]
            if jti in self._used:
                return False
            self._used[jti] = retain_until
            return True

    def clear(self) -> None:
        with self._lock:
            self._used.clear()


_MEMORY_REVOCATIONS = _MemoryRevocationStore()


def consume_refresh_jti(jti: str, exp: int) -> bool:
    """Atomically consume a refresh jti using configured backend (memory or redis). Fail closed on errors."""
    backend = os.getenv("ENERGY_JWT_REVOCATION_BACKEND", "memory").strip().lower()
    if backend == "memory":
        return _MEMORY_REVOCATIONS.consume_refresh(jti, exp)
    if backend == "redis":
        redis_url = os.getenv("ENERGY_REDIS_URL", "").strip()
        if not redis_url:
            raise HTTPException(503, "Redis 吊销存储未配置 ENERGY_REDIS_URL")
        ttl = max(60, (exp - int(time.time())) + JWT_CLOCK_SKEW_SECONDS + 5)
        try:
            import redis  # type: ignore[import-not-found]
            client = redis.Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            created = client.set(f"energytrace:jwt:used:{jti}", "1", nx=True, ex=ttl)
            return bool(created)
        except Exception as exc:
            raise HTTPException(503, "刷新令牌吊销服务暂时不可用") from exc
    raise HTTPException(503, "无效的令牌吊销后端配置")


def _principal_from_jwt(request: Request) -> Principal:
    token = _extract_token(request)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="缺少身份认证令牌",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_jwt(token, expected_type="access")
    role = payload.get("role")
    if not isinstance(role, str) or role not in VALID_ROLES:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    raw_plants = payload.get("allowed_plant_ids")
    if raw_plants is None:
        allowed: frozenset[str] | None = None if role == "group_admin" else frozenset()
    elif isinstance(raw_plants, list):
        try:
            allowed = frozenset(validate_identifier(p, "allowed_plant_ids") for p in raw_plants)
        except ValueError as exc:
            raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"}) from exc
    else:
        raise HTTPException(401, "身份认证令牌无效或已过期", headers={"WWW-Authenticate": "Bearer"})
    return Principal(subject=payload["sub"].strip(), role=role, allowed_plant_ids=allowed)  # type: ignore[arg-type]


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
    if mode == "jwt":
        return _principal_from_jwt(request)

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
