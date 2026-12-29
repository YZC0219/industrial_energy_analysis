"""Verify load shifting in the decision UI, multi-plant workspace and exported site."""
from __future__ import annotations

import csv
from decimal import Decimal
from urllib.parse import urlsplit

from tools.export_opsd_page import export
from tools.verify_decision_browser import run_browser

SITE = "industrial3"
DAY = "2016-11-29"


def exercise(page, url, folder):
    from playwright.sync_api import expect

    errors, requests = [], []
    page.set_default_timeout(15000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda request: requests.append((request.method, request.url)))
    page.on("response", lambda response: errors.append((response.status, response.url))
            if response.status >= 400 and response.status != 409 else None)
    preview = folder / "public"
    export(preview)
    selector = page.locator("#shiftSaving")

    def inspect(name, width=1440):
        page.set_viewport_size({"width": width, "height": 1000})
        page.wait_for_selector("#shiftPlot svg")
        assert page.locator("#shiftPlot svg").bounding_box()["width"] > 150
        overflow = page.evaluate("""() => Array.from(document.querySelectorAll(
          'html,article,select,button,section,aside,h1,h2,#shiftForm,#shiftOutput,.shift-totals>div'))
          .filter(e=>e.clientWidth>0 && e.scrollWidth>e.clientWidth+2)
          .map(e=>[e.id || e.tagName,e.clientWidth,e.scrollWidth])""")
        assert not overflow, overflow
        page.screenshot(path=folder / f"{name}.png", full_page=True, animations="disabled")

    def select(key, expected):
        page.click(f'[data-scenario="{key}"]')
        expect(selector).to_have_text(expected)
        expect(page.locator(f'[data-scenario="{key}"]')).to_have_attribute("aria-pressed", "true")

    page.goto(f"{url}/decisions?source=opsd&site={SITE}&date={DAY}")
    page.wait_for_selector("#trend svg")
    assert not any("plans.json" in path or path.endswith("/plan") for _, path in requests)
    page.click("#viewShift")
    expect(selector).to_have_text("¥5.83")
    assert "view=shift" in page.url and not page.is_visible("#trend")
    assert "21" in page.inner_text("#shiftCheck summary")
    assert "3.28" in page.inner_text(".shift-alternative")
    inspect("reference")
    page.focus("#shiftPlot")
    for key, value in (("Home", "0"), ("ArrowRight", "1"), ("End", "23")):
        page.keyboard.press(key)
        assert page.get_attribute("#shiftPlot", "aria-valuenow") == value
    page.click("#shiftCheck summary")
    assert "超过上限" in page.inner_text("#shiftCheck")
    page.locator("details", has=page.locator("#shiftMoves")).locator("summary").click()
    assert page.locator("#shiftMoves tbody tr").count() == 19
    select("reserve", "¥3.28")
    assert "11" in page.inner_text("#shiftCheck summary")
    inspect("buffered", 768)
    select("5", "¥3.26")
    select("20", "¥9.88")
    select("idle", "¥9.13")
    assert page.inner_text("#shiftSaved").startswith("3.000")
    inspect("idle-mobile", 390)
    page.click('[data-scenario="custom"]')
    page.fill('[name="idle_kw"]', "5")
    page.click("#shiftForm .primary")
    expect(selector).to_have_text("¥22.36")
    with page.expect_download() as download:
        page.click("#shiftExport")
    target = folder / download.value.suggested_filename
    download.value.save_as(target)
    with target.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 24 and all(row["site"] == SITE and row["date_utc"] == DAY for row in rows)
    assert sum(Decimal(r["change_kwh"]) for r in rows) == -15
    assert sum(Decimal(r["day_saving_cny"] or 0) for r in rows) == Decimal("22.36")
    assert all(r["price_source"] == "AT_price_day_ahead" for r in rows)
    page.click("#theme")
    inspect("custom-dark", 1280)
    page.fill('[name="idle_kw"]', "0")
    page.fill('[name="rates"]', "0.1 " * 23)
    assert not selector.count()
    page.click("#shiftForm .primary")
    assert "24" in page.inner_text("#shiftStatus") and not selector.count()
    page.fill('[name="rates"]', "0.1，" * 23 + "0.1")
    page.click("#shiftForm .primary")
    expect(selector).to_have_text("¥0.00")
    assert "自定义" in page.inner_text(".shift-assumptions") and "0.1" not in urlsplit(page.url).query
    page.fill('[name="limit_kw"]', "1")
    page.click("#shiftForm .primary")
    expect(page.locator("#shiftStatus")).to_contain_text("上限")
    assert not selector.count()
    page.click("#nextDay")
    expect(selector).to_have_text("¥4.97")
    assert not page.input_value('[name="rates"]') and not page.input_value('[name="limit_kw"]')
    page.fill("#date", "2017-03-26")
    expect(page.locator("#shiftStatus")).to_contain_text("参考价")
    assert not selector.count()
    page.click('[data-scenario="custom"]')
    page.fill('[name="rates"]', "0.65\n" * 24)
    page.click("#shiftForm .primary")
    expect(selector).to_have_text("¥0.00")
    page.fill("#date", "2016-02-11")
    expect(page.locator("#shiftStatus")).to_contain_text("四周")
    page.click("#shiftStatus button")
    expect(selector).to_have_text("¥5.83")
    page.click("#modeBaseline")
    expect(selector).to_have_text("¥5.55")
    page.click("#modeAuto")
    expect(selector).to_have_text("¥5.83")

    # Deliver an old scenario after a new selection. It must never win.
    pending = []
    endpoint = "**/industrial3/plan"
    page.route(endpoint, lambda route: pending.append(route), times=1)
    with page.expect_request(endpoint):
        page.click('[data-scenario="5"]')
    select("20", "¥9.88")
    assert len(pending) == 1
    pending[0].fulfill(status=503, json={"detail": "late"})
    expect(selector).to_have_text("¥9.88")
    page.select_option("#site", "industrial2")
    expect(page.locator("#code")).to_contain_text("industrial2")
    expect(selector).to_be_visible()
    assert page.get_attribute('[data-scenario="10"]', "aria-pressed") == "true"
    page.fill("#date", DAY)
    expect(selector).to_have_text("¥0.22")
    page.click("#viewAnalysis")
    page.wait_for_selector("#trend svg")
    assert "view=shift" not in page.url and not selector.count()
    page.click("#viewShift")
    expect(selector).to_have_text("¥0.22")
    select("reserve", "¥0.10")
    page.click("#multiPlant")
    expect(selector).to_have_text("¥0.10")
    assert "scenario=reserve" in page.url
    assert page.is_visible('[data-scenario="custom"]')
    assert "pillar=replay" in page.url and "view=shift" in page.url
    page.click("#viewAnalysis")
    assert "view=shift" not in page.url
    page.click("#viewShift")
    expect(selector).to_have_text("¥0.22")

    # Serve the actual exported files under a nested static base with no application API.
    assets = {p.name: p for p in preview.iterdir()}
    def static(route):
        name = urlsplit(route.request.url).path.split("/")[-1] or "index.html"
        route.fulfill(path=assets[name])
    page.route("**/published/opsd/**", static)
    requests.clear()
    page.goto(f"{url}/published/opsd/?view=shift&site={SITE}&date={DAY}&lang=en")
    expect(selector).to_have_text("¥5.83")
    assert not page.locator("#shiftForm,#opTasks,#opAssign,#opDesk").count() and "shifting" in page.inner_text("#viewShift")
    assert "486.16" in page.inner_text("#shiftReplay summary")
    assert not any("opsd_tasks" in path for _, path in requests)
    assert [path.split("/")[-1] for _, path in requests if path.endswith(".plans.json")] == ["industrial3.2016-11.plans.json"]
    assert not any(path.endswith(".reviews.json") for _, path in requests)
    page.click("#shiftPeriods summary")
    expect(page.locator("#periodDelta")).to_have_text("—")
    assert not page.locator("#periodAssign,#opPortfolio").count()
    page.click("#periodSample")
    expect(page.locator("#date")).to_have_value("2016-03-12")
    page.click("#shiftPeriods summary")
    expect(page.locator("#periodDelta")).to_have_text("562.192 kWh")
    page.click("#shiftPeriods [data-days='14']")
    expect(page.locator("#periodDelta")).to_have_text("1,554.891 kWh")
    inspect("english-periods", 320)
    page.click("#shiftPeriods [data-days='28']")
    expect(page.locator("#periodDelta")).to_have_text("—")
    assert sum(path.endswith(".reviews.json") for _, path in requests) == 1
    page.fill("#date", "2016-12-01")
    expect(selector).to_be_visible()
    assert any(path.endswith("industrial3.2016-12.plans.json") for _, path in requests)
    page.fill("#date", DAY)
    expect(selector).to_have_text("¥5.83")
    select("reserve", "¥3.28")
    assert "scenario=reserve" in page.url
    page.reload()
    expect(selector).to_have_text("¥3.28")
    inspect("english-dark", 320)
    page.click("#theme")
    inspect("english-light", 980)
    page.click("#modeBaseline")
    select("10", "¥5.55")
    page.click("#language")
    expect(selector).to_have_text("¥5.55")
    assert page.inner_text("#viewShift") == "移峰节电"
    assert all(method == "GET" and "/api/" not in path for method, path in requests), requests
    assert not errors, errors
    return {"date": DAY, "site": SITE, "screenshots": sorted(p.name for p in folder.glob("*.png")),
            "csv_hours": len(rows), "errors": errors}


if __name__ == "__main__":
    run_browser(exercise, "shift-browser", __doc__)
