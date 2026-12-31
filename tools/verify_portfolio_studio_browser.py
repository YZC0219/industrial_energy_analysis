"""Playwright production-build acceptance for React + TypeScript Portfolio Studio (/studio) & JWT login."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from apps.api import auth
from tools.verify_decision_browser import server

REPO = Path(__file__).resolve().parents[1]


def main() -> None:
    from playwright.sync_api import expect, sync_playwright

    dist = REPO / "apps" / "web" / "portfolio-studio" / "dist" / "index.html"
    assert dist.is_file(), f"Missing built React Studio bundle: {dist}"
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")

    with tempfile.TemporaryDirectory(prefix="studio-jwt-browser-") as tmp_dir:
        tmp = Path(tmp_dir)
        users = {
            "admin": {
                "subject": "studio_admin",
                "role": "plant_admin",
                "allowed_plant_ids": ["REAL_OPSD_DE"],
                "password_hash": auth.hash_password("StudioPass!2026", iterations=100_000),
            }
        }
        env = {
            "ENERGY_OUTPUT_DIR": str(REPO / "tests/baseline"),
            "ENERGY_DATA_BACKEND": "csv",
            "ENERGY_DECISIONS_DB": str(tmp / "decisions.sqlite3"),
            "ENERGY_DIAGNOSTICS_DB": str(tmp / "feedback.sqlite3"),
            "ENERGY_AUTH_MODE": "jwt",
            "ENERGY_JWT_SECRET": "EnergyTrace-Studio-Browser-JWT-Secret-Key-2026-Strong!",
            "ENERGY_JWT_USERS_JSON": json.dumps(users),
            "ENERGY_JWT_REVOCATION_BACKEND": "memory",
        }
        with patch.dict(os.environ, env), server() as url, sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=chrome if chrome.is_file() else None)
            errors: list[str] = []
            bad_http: list[tuple[str, int]] = []
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                page.on("response", lambda res: bad_http.append((res.url, res.status)) if res.status >= 400 and not res.url.endswith("/api/v2/decisions/auth/me") and not res.url.endswith("/api/v2/decisions/auth/refresh") else None)

                # 1. Unauthenticated /studio/ opens LoginDialog cleanly
                page.goto(f"{url}/studio/", wait_until="domcontentloaded")
                expect(page.get_by_role("dialog", name="能迹 JWT 身份登录")).to_be_visible(timeout=10000)

                # 2. Authenticate via PBKDF2 JWT login -> loads German 3-site 37.80 with zero localStorage tokens!
                page.get_by_label("用户名").fill("admin")
                page.get_by_label("密码").fill("StudioPass!2026")
                page.get_by_role("button", name="安全登录").click()
                expect(page.get_by_text("studio_admin · plant_admin (jwt)")).to_be_visible(timeout=10000)
                expect(page.get_by_text("¥37.80").first).to_be_visible(timeout=10000)
                ls_len = page.evaluate("() => window.localStorage.length + window.sessionStorage.length")
                assert ls_len == 0, f"Tokens must NEVER be stored in Web Storage, found {ls_len} keys"

                # 3. Submit proposal -> approve -> one-click atomic dispatch -> verify 3-bucket tracker!
                page.get_by_placeholder("立项标题").fill("React Studio 德国三厂审批下发")
                page.get_by_role("button", name="提交立项并锁存 SHA-256 指纹").click()
                expect(page.get_by_text("React Studio 德国三厂审批下发")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="批准").first.click()
                expect(page.get_by_text("已批准 · v2")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="原子一键下发各厂演练任务").click()
                expect(page.get_by_text("已下发 · v3")).to_be_visible(timeout=10000)
                expect(page.get_by_text("暂无核验数据")).to_be_visible(timeout=10000)

                # 4. Switch to CNY 100k multi-plant demo -> verifies ¥154,500.00
                page.get_by_role("button", name="10 万元多厂预算演练").click()
                expect(page.get_by_text("¥154,500.00").first).to_be_visible(timeout=10000)

                # 5. Logout clears memory token & re-shows login dialog
                page.get_by_role("button", name="退出登录").click()
                expect(page.get_by_role("dialog", name="能迹 JWT 身份登录")).to_be_visible(timeout=10000)
            finally:
                browser.close()
            # Filter expected 401 console log from initial unauthenticated /me check
            real_errors = [e for e in errors if "status of 401" not in e]
            assert not real_errors, f"Console/CSP/page errors: {real_errors}"
            assert not bad_http, f"Unexpected HTTP >= 400: {bad_http}"
            print("PORTFOLIO_STUDIO_JWT_BROWSER_PASSED")


if __name__ == "__main__":
    main()
