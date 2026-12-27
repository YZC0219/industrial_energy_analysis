"""Real browser acceptance against a private loopback app and a new, isolated task store."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import threading
import time
from unittest.mock import patch

import uvicorn

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def server():
    from apps.platform import app
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        runner = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=runner.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if runner.started:
                    break
                time.sleep(.05)
            assert runner.started, "Private app did not start"
            yield f"http://127.0.0.1:{port}"
        finally:
            runner.should_exit = True
            thread.join(10)
            assert not thread.is_alive(), "Private app did not stop"


def exercise(page, url, folder):
    errors = []
    page.set_default_timeout(25000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)

    def inspect(name):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not page.evaluate("""() => Array.from(document.querySelectorAll('button,input,select,h1,h2'))
            .some(el => el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 3 && el.tagName !== 'INPUT')""")
        page.screenshot(path=folder / f"{name}.png", full_page=True, animations="disabled")

    page.goto(url)
    page.locator("#create").wait_for()
    assert page.locator("#source").inner_text() == "模拟快照"
    assert page.locator("#queue button").count() == 55
    assert "+29.44%" in page.locator("#body").inner_text()
    chart = page.locator("svg.chart")
    chart.focus()
    chart.press("Home")
    assert "2025-10-01" in chart.get_attribute("aria-valuetext")
    chart.press("End")
    inspect("desktop")
    page.set_viewport_size({"width": 768, "height": 970})
    inspect("tablet")
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    inspect("mobile")
    page.click("#theme")
    assert page.locator("html").get_attribute("data-theme") == "dark"
    inspect("dark")
    page.select_option("#workshop", "W05")
    page.select_option("#type", "month")
    assert page.locator("#queue button").count() == 2
    page.locator("#queue button").first.click()
    page.click("[data-tab=forecast]")
    assert "44.19" in page.locator("#body").inner_text()
    inspect("forecast")
    page.click("[data-tab=sources]")
    assert page.locator("#body tbody tr").count() == 61
    page.click("#theme")
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.click("[data-tab=plan]")
    page.click("#example")
    page.get_by_text("已载入 24 小时模拟数据").wait_for()
    page.click("#simulate button[type=submit]")
    page.locator("#planResult .big").wait_for()
    assert "860.00" in page.locator("#planResult").inner_text()
    inspect("schedule")
    page.click("#create")
    form = page.locator("#newTask")
    values = {"actor": "验收人", "owner": "演示班组", "reason": "核对预警",
              "action": "复查停产日、计量与班次", "due_date": "2025-12-07"}
    for name, value in values.items():
        form.locator(f"[name={name}]").fill(value)
    form.locator("[name=attach]").check()
    form.locator("button[type=submit]").click()
    page.get_by_text("版本 1", exact=True).wait_for()
    assert "#tasks/" in page.url
    page.reload()
    page.get_by_text("版本 1", exact=True).wait_for()
    for i in (1, 2, 3):
        if i == 2:
            page.fill("#when input", "2025-12-01")
        if i == 3:
            page.locator("#preview .big").wait_for()
            assert "-21.714601" in page.locator("#preview").inner_text()
        page.fill("#transition [name=actor]", "复核班组")
        page.fill("#transition [name=note]", f"模拟数据演练 {i}")
        page.click("#transition button[type=submit]")
        page.get_by_text(f"版本 {i+1}", exact=True).wait_for()
    page.locator("#preview .big").wait_for()
    inspect("review")
    with page.expect_download() as saved:
        page.click("#download")
    record = json.loads(saved.value.path().read_text(encoding="utf-8"))
    assert record["status"] == "reviewed"
    assert [e["operation"] for e in record["events"]] == ["assign", "start", "implement", "review"]
    assert record["events"][-1]["review"]["adjusted_difference_tce"] == -21.714601
    assert record["plan"]["outcome"]["scenario_difference_yuan"] == 860
    page.set_viewport_size({"width": 390, "height": 844})
    inspect("mobile-review")
    page.click("#origin")
    page.locator("#openTask").wait_for()
    assert page.locator("#create").count() == 0
    assert not errors, errors
    return {"widths": [390, 768, 1440], "themes": ["light", "dark"], "keyboard": True,
            "reduced_motion": True, "saved_events": len(record["events"]), "errors": errors}


def run_browser(check, name, description, *, with_report=False):
    """Start a private app with isolated report, tasks, feedback and audit files."""
    from playwright.sync_api import sync_playwright
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--browser", type=Path, help="Installed Chromium/Chrome executable")
    parser.add_argument("--output-dir", type=Path, help="A new directory for this isolated run")
    args = parser.parse_args()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder = (args.output_dir or ROOT / "tmp" / name / stamp).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    print(folder, flush=True)
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    binary = args.browser or (chrome if chrome.is_file() else None)
    env = dict(ENERGY_OUTPUT_DIR=str(ROOT / "tests/baseline"), ENERGY_DATA_BACKEND="csv",
               ENERGY_DECISIONS_DB=str(folder / "acceptance.sqlite3"),
               ENERGY_DIAGNOSTICS_DB=str(folder / "feedback.sqlite3"),
               TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder), LLM_API_URL="", LLM_MODEL="")
    env.update(ENERGY_AUTH_MODE="disabled", ENERGY_DEFAULT_PLANT_ID="P01", LLM_API_KEY="",
               ENERGY_DIAGNOSTICS_AUDIT_DIR=str(folder / "audit"))
    if with_report:
        with patch.dict(os.environ, env):
            from apps.platform import _ensure_demo_report
            env["ENERGY_REPORT_HTML"] = str(_ensure_demo_report(folder / "demo-report.html"))
    with patch.dict(os.environ, env), server() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=binary, downloads_path=folder)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="zh-CN",
                                    color_scheme="light")
            results = check(page, url, folder)
        finally:
            browser.close()
    (folder / "verification.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("EnergyTrace browser acceptance passed")


def main():
    run_browser(exercise, "decision-browser", __doc__)


if __name__ == "__main__":
    main()
