"""Exercise plant isolation, linked OPSD curves, date filters and bilingual downloads."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
from unittest.mock import patch

from tools.verify_decision_browser import ROOT, server


def exercise(page, url, folder):
    errors = []
    page.set_default_timeout(15000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)

    def inspect(name):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not page.evaluate("""() => Array.from(document.querySelectorAll(
            'article,select,button,section,aside,h1,h2,.meter-numbers>div'))
            .some(e=>e.clientWidth>0 && e.scrollWidth>e.clientWidth+2)""")
        page.screenshot(path=folder / f"{name}.png", full_page=True, animations="disabled")

    def ready(site):
        page.wait_for_function("s=>document.getElementById('code')?.textContent.includes(s)"
                               " && document.querySelector('#trend svg')", arg=site)
        assert f"site={site}" in page.url

    page.goto(url + "/decisions")
    page.wait_for_selector("#create")
    assert "29.44" in page.inner_text("#body")
    page.click("#publicLink")
    ready("industrial1")
    assert page.locator("#create,#assign,#tasks").count() == 0
    # Compare both policies without changing sites, thresholds or dates behind the user's back.
    assert page.get_attribute("#modeAuto", "aria-pressed") == "true"
    assert page.inner_text("#caseCount") == "40"
    assert "上周同期" in page.inner_text("#policyTitle")
    assert "88.328" in page.inner_text("#scores")
    assert "低 7.63%" in page.inner_text("#scoreFinding")
    assert page.locator("#evidenceTable tbody tr").count() == 1
    page.fill("#date", "2016-07-21")
    assert "先核对插补" in page.inner_text("#attribution")
    assert page.locator("#evidenceTable").count() == 0
    assert "暂用" in page.inner_text("#policyTitle")
    page.fill("#date", "2017-03-27")
    assert "预测参照" in page.inner_text("#attribution")
    page.select_option("#site", "industrial2")
    ready("industrial2")
    assert "高 0.62%" in page.inner_text("#scoreFinding")
    assert "9.560" in page.inner_text("#scores") and "9.502" in page.inner_text("#scores")
    page.select_option("#kind", "lead")
    assert page.inner_text("#caseCount") == "19"
    page.fill("#date", "2017-02-07")
    assert "光伏" in page.inner_text("#attribution") and "+7.384" in page.inner_text("#evidenceTable")
    assert "-19.645" in page.inner_text("#evidenceTable")
    page.select_option("#site", "industrial3")
    ready("industrial3")
    assert page.input_value("#date") == "2016-12-28" and page.inner_text("#caseCount") == "31"
    assert "岭回归" in page.inner_text("#policyTitle") and "64" in page.inner_text("#policyTitle")
    assert "2,318.060" in page.inner_text("#numbers") and "1,030.204244" in page.inner_text("#why")
    assert "通风" in page.inner_text("#attribution") and "-105.750" in page.inner_text("#evidenceTable")
    assert "-410.000" in page.inner_text("#evidenceTable") and page.locator("#hourly .review-hours").count() == 1
    page.press("#showIssue", "Enter")
    assert "2016-12-25" in page.inner_text("#issuePanel")
    assert "285.207" in page.inner_text("#issueTable .active-score")
    assert page.locator("#issueTable tbody tr").count() == 4
    page.locator("#attribution summary").click()
    assert "DE_KN_industrial3_ventilation" in page.inner_text("#attribution")
    assert "-38.062" in page.inner_text("#hourlyEvidence")
    inspect("model-and-evidence")
    page.select_option("#compare", "weighted4")
    assert "2,365.850" in page.inner_text("#trend + p") and "2,318.060" in page.inner_text("#numbers")
    page.click("#modeBaseline")
    assert "mode=baseline" in page.url and page.input_value("#date") == "2016-12-28"
    assert "2,323.500" in page.inner_text("#numbers") and page.inner_text("#caseCount") == "32"
    assert "1,179.250" in page.inner_text("#why")
    page.click("#modeAuto")
    assert page.inner_text("#caseCount") == "31"
    with page.expect_download() as downloaded:
        page.click("#csv")
    auto_path = folder / downloaded.value.suggested_filename
    downloaded.value.save_as(auto_path)
    with auto_path.open(encoding="utf-8-sig", newline="") as stream:
        auto_records = list(csv.DictReader(stream))
    case = next(row for row in auto_records if row["date_utc"] == "2016-12-28")
    assert case["meter_lead"] == "DE_KN_industrial3_ventilation" and case["model"] == "ridge"
    assert float(case["channel_window_delta_kwh"]) == -105.75
    assert all(row["mode"] == "auto" for row in auto_records)
    page.select_option("#site", "industrial1")
    ready("industrial1")
    page.fill("#date", "2016-07-21")
    page.click("#modeBaseline")
    assert page.input_value("#date") == "2016-07-21"
    assert page.inner_text("#caseCount") == "48"
    assert "2,125.844" in page.inner_text("#numbers")
    assert "56.555" in page.inner_text("#why")
    assert "18:00" in page.inner_text("#hourNote")
    inspect("industrial1")
    assert "四个参考日中有 2 天涉及插补" in page.inner_text("#why")
    page.fill("#date", "2016-07-04")
    assert "历史阈值为零" in page.inner_text("#why")
    page.fill("#date", "2016-07-21")
    page.click("#basis summary")
    assert page.locator("#basis .source-row").count() == 4
    assert "2016-07-17" in page.inner_text("#basis")
    page.select_option("#compare", "last_week_kwh")
    assert "1,768.437" in page.inner_text("#trend + p")
    page.select_option("#span", "14")
    assert page.get_attribute("#trend", "aria-valuemax") == "13"
    page.press("#trend", "ArrowRight")
    page.press("#trend", "Enter")
    assert page.input_value("#date") == "2016-07-22"
    page.press("#hourly", "Home")
    assert "00:00" in page.inner_text("#hourly + p")
    page.click("#older")
    assert page.input_value("#date") == "2016-07-08"
    page.click("#newer")
    page.select_option("#span", "all")
    assert page.is_disabled("#older") and page.is_disabled("#newer")
    page.select_option("#kind", "estimated")
    assert page.inner_text("#caseCount") == "81"
    page.locator("#cases button").first.click()
    assert "插补" in page.inner_text("#why")
    page.select_option("#span", "30")
    page.select_option("#compare", "forecast_kwh")
    page.set_viewport_size({"width": 768, "height": 1024})
    page.emulate_media(reduced_motion="reduce")
    page.click("#theme")
    page.select_option("#site", "industrial2")
    ready("industrial2")
    assert page.inner_text("#caseCount") == "27"
    page.locator("#legacyCheck summary").click()
    assert "9.600" in page.inner_text("#comparison")
    inspect("industrial2-dark")
    page.select_option("#kind", "estimated")
    assert "没有符合" in page.inner_text("#cases")
    page.select_option("#site", "industrial3")
    ready("industrial3")
    assert page.inner_text("#caseCount") == "32"
    page.set_viewport_size({"width": 390, "height": 844})
    page.select_option("#kind", "unavailable")
    page.get_by_text("2017-05-29", exact=True).click()
    assert "50 kWh" in page.inner_text("#noHours")
    assert not page.is_visible("#hourly")
    assert "—" in page.inner_text("#numbers")
    inspect("unavailable")
    page.select_option("#kind", "low")
    page.locator("#cases button").first.click()
    assert page.input_value("#date") == "2016-12-27"
    assert "-148.500" in page.inner_text("#why")
    page.click("#language")
    ready("industrial3")
    assert page.locator("html").get_attribute("lang") == "en"
    assert page.input_value("#date") == "2016-12-27"
    assert "Below forecast" in page.inner_text("#why")
    assert "lower MAE" in page.inner_text("#scoreFinding")
    assert page.get_attribute("#modeBaseline", "aria-pressed") == "true"
    inspect("industrial3-en")
    with page.expect_download() as result:
        page.click("#csv")
    download = result.value
    download.save_as(folder/download.suggested_filename)
    with (folder/download.suggested_filename).open(encoding="utf-8-sig", newline="") as f:
        records = list(csv.DictReader(f))
    assert len(records) == 480 and {r["meter"] for r in records} == {"DE_KN_industrial3_grid_import"}
    assert sum(not r["actual_kwh"] for r in records) == 3
    assert all(row["mode"] == "baseline" for row in records)
    page.click("#plantLink")
    page.wait_for_selector("#create")
    assert page.locator("#electricity").count() == 0
    assert page.inner_text("#nTasks") == "0" and page.inner_text("#nAlerts") == "55"
    assert not errors, errors
    return {"sites": 3, "models": 4, "policies": ["auto", "baseline"], "export_rows": len(records), "simulated_alerts": 55,
            "widths": [390, 768, 1440], "locales": ["zh-CN", "en"], "errors": errors}


def main():
    from playwright.sync_api import sync_playwright
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder = (args.output_dir or ROOT / "tmp" / "opsd-browser" / stamp).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    binary = args.browser or (chrome if chrome.is_file() else None)
    env = dict(ENERGY_OUTPUT_DIR=str(ROOT / "tests/baseline"), ENERGY_DATA_BACKEND="csv",
               ENERGY_DECISIONS_DB=str(folder / "tasks.sqlite3"),
               ENERGY_DIAGNOSTICS_DB=str(folder / "feedback.sqlite3"),
               TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder), LLM_API_URL="", LLM_MODEL="")
    with patch.dict(os.environ, env), server() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=binary, downloads_path=folder)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="zh-CN",
                                    color_scheme="light")
            results = exercise(page, url, folder)
        finally:
            browser.close()
    (folder / "verification.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("OPSD browser acceptance passed", folder)


if __name__ == "__main__":
    main()
