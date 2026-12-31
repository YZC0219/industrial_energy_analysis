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
                "allowed_plant_ids": ["REAL_OPSD_DE", "P01", "cn_plant_demo"],
                "password_hash": auth.hash_password("StudioPass!2026", iterations=100_000),
            }
        }
        env = {
            "ENERGY_OUTPUT_DIR": str(REPO / "tests/baseline"),
            "ENERGY_DATA_BACKEND": "csv",
            "ENERGY_DECISIONS_DB": str(tmp / "decisions.sqlite3"),
            "ENERGY_DIAGNOSTICS_DB": str(tmp / "feedback.sqlite3"),
            "ENERGY_ENTERPRISE_DB": str(tmp / "enterprise_data.db"),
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

                # 5. Switch to Tab 2 (Equipment MILP Schedule) -> verify demo solve, adjust constraints, re-solve live
                page.get_by_role("tab", name="设备级 MILP 排程").click()
                expect(page.get_by_text("单日设备级 MILP 排程仿真")).to_be_visible(timeout=10000)
                expect(page.get_by_text("约束核验通过 (constraints_reconciled)")).to_be_visible(timeout=10000)
                expect(page.get_by_text("¥2,878.00")).to_be_visible(timeout=10000)
                expect(page.get_by_text("¥1,994.62")).to_be_visible(timeout=10000)
                expect(page.get_by_text("¥883.38")).to_be_visible(timeout=10000)
                expect(page.get_by_role("img", name="24 小时设备排程功率产量与分时电价图")).to_be_visible(timeout=10000)

                page.get_by_label("heat min_rate").fill("5")
                page.get_by_label("heat min_down").fill("4")
                page.get_by_label("heat maintenance_hours").fill("0,1,5")
                page.get_by_label("machine min_rate").fill("5")
                page.get_by_label("machine min_down").fill("4")
                page.get_by_label("machine maintenance_hours").fill("0,1,5")
                page.get_by_role("button", name="重新求解 MILP 排程").click()
                expect(page.get_by_text("¥2,356.25")).to_be_visible(timeout=10000)
                expect(page.get_by_text("¥521.75")).to_be_visible(timeout=10000)
                expect(page.get_by_text("检修窗口")).to_be_visible(timeout=10000)
                expect(page.get_by_text("检修", exact=True).first).to_be_visible(timeout=10000)
                expect(page.get_by_text("约束核验通过 (constraints_reconciled)")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="产量 vs 电价").click()
                expect(page.get_by_role("img", name="24 小时设备排程功率产量与分时电价图")).to_be_visible(timeout=10000)

                # 6. Switch to Tab 3 (Cross-Plant M&V Summary) -> verify totals, per-site cards, strict null display, UTC filter
                page.get_by_role("tab", name="跨厂 M&V 实测汇总").click()
                expect(page.get_by_text("全集团跨厂 M&V 总览 (all)")).to_be_visible(timeout=10000)
                expect(page.get_by_text("industrial1")).to_be_visible(timeout=10000)
                expect(page.get_by_text("industrial2")).to_be_visible(timeout=10000)
                expect(page.get_by_text("industrial3")).to_be_visible(timeout=10000)
                expect(page.get_by_text("暂无核验数据").first).to_be_visible(timeout=10000)
                expect(page.get_by_text("2 项演练")).to_be_visible(timeout=10000)

                page.get_by_label("实测开始日期 (UTC)").fill("2016-11-01")
                page.get_by_label("实测结束日期 (UTC)").fill("2016-11-30")
                page.get_by_role("button", name="应用 UTC 筛选").click()
                expect(page.get_by_text("2016-11-01 → 2016-11-30 UTC")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="全部实测日").click()
                expect(page.get_by_text("全部实测日 (UTC)")).to_be_visible(timeout=10000)

                # 7. Switch to Tab 2 (Execution Replan) -> verify dispatched proposal loads & preview works
                page.get_by_role("tab", name="执行偏差与重排").click()
                expect(page.get_by_role("button", name="预览重排方案")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="预览重排方案").click()
                expect(page.get_by_role("heading", name="重排前后对比预览")).to_be_visible(timeout=10000)
                expect(page.get_by_text("当前安排仍然可行，无需重复保存")).to_be_visible(timeout=10000)

                # 8. Switch to Tab 5 (Portfolio Uncertainty) -> verify Monte Carlo & 7x3 stress test matrix
                page.get_by_role("tab", name="收益不确定性").click()
                expect(page.get_by_text("7 × 3 联合压力测试矩阵")).to_be_visible(timeout=10000)

                # 9. Switch to Tab 6 (Enterprise Data & Carbon/Shift Closed Loop)
                page.get_by_role("tab", name="企业数据与质量").click()
                page.get_by_role("button", name="载入 24h 示例 CSV").click()
                page.get_by_role("button", name="提交增量入库").click()
                expect(page.get_by_text("5 维数据质量评分卡 · 华东示范工厂")).to_be_visible(timeout=10000)
                expect(page.get_by_text("用能画像 · 碳排核算 · 移峰优化闭环")).to_be_visible(timeout=10000)
                expect(page.get_by_role("img", name="企业 24 小时用能与移峰对比图")).to_be_visible(timeout=10000)
                page.get_by_label("电网区域").select_option("CN_EAST")
                expect(page.get_by_text("排放因子 0.5580 kg/kWh")).to_be_visible(timeout=10000)

                # 10. Closed-Loop Bridge A: Send enterprise plant candidates -> Tab 5 Uncertainty Stress-Test
                page.get_by_role("button", name="一键送入收益不确定性压测").click()
                expect(page.get_by_text("当前分析来源：华东示范工厂 (cn_plant_demo)（企业遥测闭环导入）")).to_be_visible(timeout=10000)
                expect(page.get_by_text("7 × 3 联合压力测试矩阵")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="切回 OPSD / 已立项方案").click()

                # 11. Closed-Loop Bridge B: Import enterprise plant candidates -> Tab 1 Portfolio 0-1 MILP
                page.get_by_role("tab", name="企业数据与质量").click()
                expect(page.get_by_role("button", name="一键导入跨厂投资组合优化 (MILP)")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="一键导入跨厂投资组合优化 (MILP)").click()
                expect(page.get_by_text("华东示范工厂").first).to_be_visible(timeout=10000)

                ls_len_end = page.evaluate("() => window.localStorage.length + window.sessionStorage.length")
                assert ls_len_end == 0, f"Tokens must NEVER be stored in Web Storage, found {ls_len_end} keys"

                # 12. Logout clears memory token & re-shows login dialog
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
