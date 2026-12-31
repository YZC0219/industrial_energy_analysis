"""Security and compatibility regression tests for HS256 JWT auth & v1 OpenAPI freeze."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import time

from fastapi.testclient import TestClient
import pytest

from apps.api import auth
from apps.api.app import app as legacy
from apps.platform import app

STRONG_SECRET = "EnergyTrace-Test-JWT-Secret-Key-2026-HighEntropy-998877!"


@pytest.fixture(autouse=True)
def reset_revocations():
    auth._MEMORY_REVOCATIONS.clear()
    yield
    auth._MEMORY_REVOCATIONS.clear()


def _configure_jwt(monkeypatch, tmp_path, *, users: dict | None = None):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "jwt")
    monkeypatch.setenv("ENERGY_JWT_SECRET", STRONG_SECRET)
    monkeypatch.setenv("ENERGY_JWT_REVOCATION_BACKEND", "memory")
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "decisions.sqlite3"))
    if users is None:
        users = {
            "admin": {
                "subject": "opsd_admin",
                "role": "plant_admin",
                "allowed_plant_ids": ["REAL_OPSD_DE"],
                "password_hash": auth.hash_password("AdminPass!2026", iterations=100_000),
            },
            "viewer": {
                "subject": "opsd_viewer",
                "role": "plant_viewer",
                "allowed_plant_ids": ["REAL_OPSD_DE"],
                "password_hash": auth.hash_password("ViewerPass!2026", iterations=100_000),
            },
            "other": {
                "subject": "p01_admin",
                "role": "plant_admin",
                "allowed_plant_ids": ["P01"],
                "password_hash": auth.hash_password("OtherPass!2026", iterations=100_000),
            },
        }
    monkeypatch.setenv("ENERGY_JWT_USERS_JSON", json.dumps(users))


def test_jwt_login_refresh_rotation_logout_and_cross_plant_isolation(monkeypatch, tmp_path):
    _configure_jwt(monkeypatch, tmp_path)
    with TestClient(app) as client:
        # Unauthenticated rejected with 401 + WWW-Authenticate
        unauth = client.get("/api/v2/decisions/auth/me")
        assert unauth.status_code == 401
        assert unauth.headers.get("www-authenticate") == "Bearer"

        # Wrong password -> uniform 401
        bad = client.post("/api/v2/decisions/auth/login", json={"username": "admin", "password": "wrong"})
        assert bad.status_code == 401 and bad.json()["detail"] == auth.GENERIC_LOGIN_FAILED_DETAIL

        # Valid login -> access token + HttpOnly SameSite=Lax refresh cookie
        ok = client.post("/api/v2/decisions/auth/login", json={"username": "admin", "password": "AdminPass!2026"})
        assert ok.status_code == 200
        body = ok.json()
        access = body["access_token"]
        assert body["user"]["subject"] == "opsd_admin" and body["user"]["can_write"] is True
        set_cookie = ok.headers.get("set-cookie", "").lower()
        assert "energytrace_refresh=" in set_cookie and "httponly" in set_cookie and "samesite=lax" in set_cookie

        # Refresh cookie CANNOT be accepted as Bearer access token!
        refresh_cookie = client.cookies.get("energytrace_refresh")
        assert refresh_cookie
        assert client.get("/api/v2/decisions/auth/me", headers={"Authorization": f"Bearer {refresh_cookie}"}).status_code == 401

        # Access token works on /me and OPSD portfolio endpoints
        me = client.get("/api/v2/decisions/auth/me", headers={"Authorization": f"Bearer {access}"})
        assert me.status_code == 200 and me.json()["auth_mode"] == "jwt"
        assert client.get(
            "/api/v2/decisions/opsd/portfolio/proposals",
            headers={"Authorization": f"Bearer {access}"},
        ).status_code == 200

        # Atomic concurrent refresh: only ONE succeeds, replay returns 401
        def do_refresh():
            with TestClient(app) as c2:
                c2.cookies.set("energytrace_refresh", refresh_cookie, path="/api/v2/decisions/auth")
                return c2.post("/api/v2/decisions/auth/refresh").status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = sorted(pool.map(lambda _: do_refresh(), range(2)))
        assert codes == [200, 401]

        # Fresh login -> logout revokes refresh token -> subsequent refresh returns 401
        ok2 = client.post("/api/v2/decisions/auth/login", json={"username": "admin", "password": "AdminPass!2026"})
        assert ok2.status_code == 200
        rc2 = client.cookies.get("energytrace_refresh")
        out = client.post("/api/v2/decisions/auth/logout")
        assert out.status_code == 200 and out.json()["ok"] is True
        client.cookies.set("energytrace_refresh", rc2, path="/api/v2/decisions/auth")
        assert client.post("/api/v2/decisions/auth/refresh").status_code == 401

        # Cross-plant isolation: P01 user cannot access OPSD endpoints (403); viewer cannot mutate (403)
        other_tok = client.post("/api/v2/decisions/auth/login", json={"username": "other", "password": "OtherPass!2026"}).json()["access_token"]
        assert client.get("/api/v2/decisions/opsd/portfolio/proposals", headers={"Authorization": f"Bearer {other_tok}"}).status_code == 403
        viewer_tok = client.post("/api/v2/decisions/auth/login", json={"username": "viewer", "password": "ViewerPass!2026"}).json()["access_token"]
        assert client.get("/api/v2/decisions/opsd/portfolio/proposals", headers={"Authorization": f"Bearer {viewer_tok}"}).json()["can_write"] is False


def test_jwt_refresh_reloads_live_permissions_and_disabled_state(monkeypatch, tmp_path):
    users = {
        "alice": {
            "subject": "alice_sub",
            "role": "plant_admin",
            "allowed_plant_ids": ["REAL_OPSD_DE"],
            "password_hash": auth.hash_password("AlicePass!2026", iterations=100_000),
            "disabled": False,
        }
    }
    _configure_jwt(monkeypatch, tmp_path, users=users)
    with TestClient(app) as client:
        res = client.post("/api/v2/decisions/auth/login", json={"username": "alice", "password": "AlicePass!2026"})
        assert res.status_code == 200 and res.json()["user"]["role"] == "plant_admin"

        # Downgrade alice -> plant_viewer before refresh -> refresh MUST emit downgraded role!
        users["alice"]["role"] = "plant_viewer"
        monkeypatch.setenv("ENERGY_JWT_USERS_JSON", json.dumps(users))
        ref = client.post("/api/v2/decisions/auth/refresh")
        assert ref.status_code == 200 and ref.json()["user"]["role"] == "plant_viewer"
        assert ref.json()["user"]["can_write"] is False

        # Disable alice -> next refresh MUST return 401!
        users["alice"]["disabled"] = True
        monkeypatch.setenv("ENERGY_JWT_USERS_JSON", json.dumps(users))
        assert client.post("/api/v2/decisions/auth/refresh").status_code == 401


def test_jwt_security_guards_fail_closed_and_v1_openapi_frozen(monkeypatch, tmp_path):
    _configure_jwt(monkeypatch, tmp_path)
    with TestClient(app) as client:
        # alg=none forged token rejected with 401
        h = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
        p = base64.urlsafe_b64encode(json.dumps({
            "iss": "energytrace", "sub": "admin", "role": "group_admin",
            "allowed_plant_ids": None, "token_type": "access",
            "iat": int(time.time()), "exp": int(time.time()) + 600, "jti": "forged",
        }).encode()).rstrip(b"=").decode()
        assert client.get("/api/v2/decisions/auth/me", headers={"Authorization": f"Bearer {h}.{p}.sig"}).status_code == 401

        # Invalid ENERGY_AUTH_MODE fails closed with 503 (never silently downgrades to disabled!)
        with monkeypatch.context() as mp:
            mp.setenv("ENERGY_AUTH_MODE", "jwttypo")
            assert client.get("/api/v2/decisions/auth/me").status_code == 503

        # Weak secret fails closed with 503
        with monkeypatch.context() as mp:
            mp.setenv("ENERGY_JWT_SECRET", "changeme")
            assert client.post("/api/v2/decisions/auth/login", json={"username": "admin", "password": "AdminPass!2026"}).status_code == 503

        # Plaintext password rejected when ENERGY_JWT_ALLOW_PLAINTEXT_DEV != 1
        with monkeypatch.context() as mp:
            mp.setenv("ENERGY_JWT_USERS_JSON", json.dumps({
                "bad": {"subject": "bad", "role": "plant_viewer", "allowed_plant_ids": ["P01"], "password": "plain"}
            }))
            assert client.post("/api/v2/decisions/auth/login", json={"username": "bad", "password": "plain"}).status_code == 503

        # Unknown revocation backend fails closed with 503
        ok = client.post("/api/v2/decisions/auth/login", json={"username": "admin", "password": "AdminPass!2026"})
        assert ok.status_code == 200
        with monkeypatch.context() as mp:
            mp.setenv("ENERGY_JWT_REVOCATION_BACKEND", "unknown_store")
            assert client.post("/api/v2/decisions/auth/refresh").status_code == 503
            assert client.post("/api/v2/decisions/auth/logout").status_code == 503

        # v1 OpenAPI strictly frozen at 33 paths in ALL 3 auth modes (jwt, token, disabled)!
        for mode in ("jwt", "token", "disabled"):
            with monkeypatch.context() as mp:
                mp.setenv("ENERGY_AUTH_MODE", mode)
                paths = client.get("/openapi.json").json()["paths"]
                assert len(paths) == 33 and paths == legacy.openapi()["paths"]
                assert not any(path.startswith(("/api/v2/", "/studio")) for path in paths)
