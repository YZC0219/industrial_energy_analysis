"""Standard HS256 JWT login, atomic HttpOnly refresh rotation, logout & identity inspection routes (v2)."""
from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from apps.api.auth import (
    GENERIC_LOGIN_FAILED_DETAIL,
    Principal,
    auth_mode,
    consume_refresh_jti,
    decode_jwt,
    get_current_principal,
    issue_token_pair,
    load_jwt_users,
    verify_password,
)

REFRESH_COOKIE_NAME = "energytrace_refresh"
REFRESH_COOKIE_PATH = "/api/v2/decisions/auth"

router = APIRouter(prefix="/api/v2/decisions/auth", tags=["Auth"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


def _cookie_secure(request: Request) -> bool:
    flag = os.getenv("ENERGY_JWT_COOKIE_SECURE", "").strip().lower()
    if flag in ("1", "true", "yes"):
        return True
    if flag in ("0", "false", "no"):
        return False
    return request.url.scheme == "https"


def _set_refresh_cookie(response: Response, request: Request, token: str, max_age: int) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
        path=REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
    )


def _principal_dict(principal: Principal, mode: str) -> dict[str, Any]:
    return {
        "auth_mode": mode,
        "subject": principal.subject,
        "role": principal.role,
        "can_write": principal.can_write,
        "is_group_admin": principal.is_group_admin,
        "allowed_plant_ids": None if principal.allowed_plant_ids is None else sorted(principal.allowed_plant_ids),
    }


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response):
    """Authenticate username/password (PBKDF2-SHA256) and issue access JWT + HttpOnly refresh cookie."""
    mode = auth_mode()
    if mode != "jwt":
        raise HTTPException(400, "当前未启用 JWT 登录模式（需设置 ENERGY_AUTH_MODE=jwt）")
    by_user, _ = load_jwt_users()
    record = by_user.get(body.username.strip())
    if record is None or record.disabled or not verify_password(body.password, record):
        raise HTTPException(401, GENERIC_LOGIN_FAILED_DETAIL, headers={"WWW-Authenticate": "Bearer"})
    pair = issue_token_pair(record)
    response.headers["Cache-Control"] = "no-store"
    _set_refresh_cookie(response, request, pair["refresh_token"], pair["refresh_max_age"])
    return {
        "access_token": pair["access_token"],
        "token_type": pair["token_type"],
        "expires_in": pair["expires_in"],
        "user": _principal_dict(pair["principal"], mode),
    }


@router.post("/refresh")
def refresh(request: Request, response: Response):
    """Atomically rotate refresh cookie and issue fresh access token using live user permissions."""
    mode = auth_mode()
    if mode != "jwt":
        raise HTTPException(400, "当前未启用 JWT 登录模式")
    response.headers["Cache-Control"] = "no-store"
    cookie = request.cookies.get(REFRESH_COOKIE_NAME)
    if not cookie:
        raise HTTPException(401, "缺少刷新令牌", headers={"WWW-Authenticate": "Bearer"})
    payload = decode_jwt(cookie, expected_type="refresh")
    if not consume_refresh_jti(payload["jti"], payload["exp"]):
        _clear_refresh_cookie(response, request)
        raise HTTPException(401, "刷新令牌已被使用或吊销", headers={"WWW-Authenticate": "Bearer"})
    _, by_subject = load_jwt_users()
    record = by_subject.get(payload["sub"].strip())
    if record is None or record.disabled:
        _clear_refresh_cookie(response, request)
        raise HTTPException(401, "账户已停用或不存在", headers={"WWW-Authenticate": "Bearer"})
    pair = issue_token_pair(record)
    _set_refresh_cookie(response, request, pair["refresh_token"], pair["refresh_max_age"])
    return {
        "access_token": pair["access_token"],
        "token_type": pair["token_type"],
        "expires_in": pair["expires_in"],
        "user": _principal_dict(pair["principal"], mode),
    }


@router.post("/logout")
def logout(request: Request, response: Response):
    """Revoke current refresh token (if valid) and clear the HttpOnly refresh cookie."""
    mode = auth_mode()
    response.headers["Cache-Control"] = "no-store"
    cookie = request.cookies.get(REFRESH_COOKIE_NAME)
    if mode == "jwt" and cookie:
        try:
            payload = decode_jwt(cookie, expected_type="refresh")
        except HTTPException as exc:
            if exc.status_code == 503:
                raise
            payload = None
        if payload is not None:
            # Propagate 503 if revocation store fails; duplicate logout remains idempotent.
            consume_refresh_jti(payload["jti"], payload["exp"])
    _clear_refresh_cookie(response, request)
    return {"ok": True}


@router.get("/me")
def me(principal: Principal = Depends(get_current_principal)):
    """Return active authenticated principal metadata."""
    return _principal_dict(principal, auth_mode())
