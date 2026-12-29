"""Check live ranking, task evidence, stale requests and the read-only Pages export."""
from __future__ import annotations

from urllib.parse import urlsplit

from tools.export_opsd_page import export
from tools.verify_decision_browser import run_browser

QUERY = "view=shift&site=industrial3&date=2016-11-29&mode=auto"


def exercise(page, url, folder):
    from playwright.sync_api import expect

    errors, network = [], []
    page.set_default_timeout(12000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: network.append((req.method, req.url)))
    panel = page.locator("#shiftPriority")
    title = page.locator("#priorityTitle")
    head = page.locator("#shiftPriority > summary")
    hint = page.locator("#priorityHint")

    def inspect(name, width=1440):
        page.set_viewport_size({"width": width, "height": 1050})
        expect(panel).to_be_visible()
        overflow = page.evaluate("""() => [...document.querySelectorAll(
          'html, #meterBody, #shiftPanel, #shiftPriority, #shiftPriority :is(button, label, table, td, th, p, b, div, form, summary)')]
          .filter(e=>e.clientWidth>0 && e.scrollWidth>e.clientWidth+2)
          .map(e=>[e.id||e.tagName,e.clientWidth,e.scrollWidth])""")
        assert not overflow, overflow
        panel.screenshot(path=folder / f"{name}.png", animations="disabled")

    def fill(k, value):
        page.fill(f'#priorityForm [name="{k}"]', str(value))

    def enter(key, upfront, recurring):
        fill(key + "_upfront_yuan", upfront)
        fill(key + "_per_run_yuan", recurring)

    def use(key):
        button = page.locator(f'[data-use-option="{key}"]')
        button.focus()
        button.press("Enter")
        expect(hint).not_to_contain_text("比较收益")
        expect(head).to_be_focused()

    page.goto(f"{url}/decisions?source=opsd&{QUERY}")
    expect(head).to_be_visible()
    assert not any("priorities" in path for _, path in network)
    head.focus()
    head.press("Enter")
    expect(title).to_contain_text("10% 留余量")
    assert "27.36" in panel.inner_text() and "63/96" in panel.inner_text()
    assert page.locator("[data-option]").count() == 5
    inspect("example")
    page.click(".pr-evidence > summary")
    page.locator(".pr-break summary").first.click()
    assert "2016-11-22" in page.inner_text(".pr-evidence")
    assert "超限" in page.locator(".pr-break").first.inner_text()
    assert "¥27.36" in page.inner_text(".pr-math")
    inspect("historical-hours", 768)
    page.click("#priorityEdit")
    fill("max_review_hours", 96)
    page.click("#priorityForm .primary")
    expect(title).to_contain_text("20%")
    assert "示例成本" in page.inner_text(".pr-policy")
    page.click("#priorityEdit")
    page.uncheck('[name="example"]')
    fill("runs_per_month", 1)
    enter("10", 6, 0.50)
    enter("reserve", 0, 0)
    enter("20", 50, 7)
    page.click("#theme")
    page.emulate_media(reduced_motion="reduce")
    inspect("cost-input", 390)
    page.click("#priorityForm .primary")
    expect(title).to_contain_text("10%")
    expect(title).not_to_contain_text("留余量")
    assert "57.96" in panel.inner_text() and "第 2 月" in panel.inner_text()
    assert "成本待补" in page.inner_text('[data-option="5"]')
    assert "回收太慢" in page.inner_text('[data-option="20"]')
    inspect("ranked-dark", 1440)
    assert "upfront" not in page.url and "max_review" not in page.url
    use("10")
    expect(hint).to_contain_text("录入成本")
    head.click()
    page.click("#priorityEdit")
    fill("10_per_run_yuan", 99)
    page.click("#priorityCancel")
    expect(hint).to_contain_text("录入成本")
    head.click()
    page.click("#opAssign")
    expect(page.locator(".op-priority")).to_contain_text("录入成本")
    for key, text in (("actor", "演练"), ("owner", "一班"), ("reason", "历史可比日"), ("action", "核对移峰限制")):
        page.fill(f'#opNew [name="{key}"]', text)
    page.click("#opNew .primary")
    expect(page.locator("#opExpected")).to_contain_text("5.83")
    expect(page.locator("#opActual")).not_to_contain_text("57.96")
    page.click(".op-priority summary")
    assert "57.96" in page.inner_text(".op-priority") and "第 2 月" in page.inner_text(".op-priority")
    page.screenshot(path=folder / "assigned.png", animations="disabled")
    page.click("#opClose")

    # A different plan, even one under the same rate, cannot inherit the selection.
    page.click('[data-scenario="20"]')
    expect(page.locator("#shiftSaving")).to_have_text("¥9.88")
    expect(hint).not_to_contain_text("录入成本")
    page.click("#opAssign")
    page.wait_for_selector("#opNew")
    assert not page.locator(".op-priority").count()
    page.click("#opClose")
    pending = []
    route = "**/industrial3/priorities"
    page.route(route, lambda request: pending.append(request), times=1)
    with page.expect_request(route):
        head.click()
    page.select_option("#site", "industrial2")
    expect(page.locator("#code")).to_contain_text("industrial2")
    page.fill("#date", "2016-11-29")
    expect(page.locator("#shiftSaving")).to_have_text("¥0.22")
    head.click()
    expect(title).to_contain_text("暂无")
    pending[0].fulfill(status=503, json={"detail": "late"})
    expect(title).to_contain_text("暂无")
    inspect("no-qualifiers", 320)
    page.click("#theme")

    # A failed comparison leaves the hourly plan available and can be retried.
    page.goto(f"{url}/decisions?source=opsd&{QUERY}&lang=en")
    page.route(route, lambda req: req.fulfill(status=503, json={"detail": "test"}), times=1)
    head.click()
    expect(page.locator("#priorityStatus")).to_contain_text("unavailable")
    expect(page.locator("#shiftSaving")).to_have_text("¥5.83")
    page.click("#priorityStatus button")
    expect(title).to_contain_text("buffered")
    inspect("english", 1050)
    page.click('[data-scenario="custom"]')
    page.fill('#shiftForm [name="flex_pct"]', "12")
    page.select_option('#shiftForm [name="block_hours"]', "8")
    page.fill('#shiftForm [name="limit_kw"]', "250")
    page.fill('#shiftForm [name="rates"]', "0.1 " * 12 + "2 " * 12)
    page.click("#shiftForm .primary")
    head.click()
    expect(page.locator("[data-option]")).to_have_count(4)
    assert not page.locator('[data-option="20"]').count()
    page.click("#priorityEdit")
    page.uncheck('[name="example"]')
    fill("max_review_hours", 96)
    enter("5", 0, 0)
    page.click("#priorityForm .primary")
    expect(title).to_contain_text("5%")
    use("5")
    expect(hint).to_contain_text("Entered costs")
    assert page.input_value('#shiftForm [name="flex_pct"]') == "5"
    assert page.input_value('#shiftForm [name="block_hours"]') == "8"
    assert page.input_value('#shiftForm [name="limit_kw"]') == "250"
    assert page.input_value('#shiftForm [name="rates"]').split() == ["0.1"] * 12 + ["2"] * 12
    assert "0.1" not in urlsplit(page.url).query
    page.click("#nextDay")
    expect(hint).not_to_contain_text("Entered costs")
    assert not page.input_value('#shiftForm [name="rates"]')
    page.click("#multiPlant")
    head.click()
    expect(title).to_be_visible()
    inspect("workspace", 1440)

    # Nested static base, real exported assets, no API or ledger.
    preview = folder / "public"
    export(preview)
    assets = {p.name: p for p in preview.iterdir()}

    def static(request):
        name = urlsplit(request.request.url).path.split("/")[-1] or "index.html"
        request.fulfill(path=assets[name])

    page.route("**/published/opsd/**", static)
    network.clear()
    page.goto(f"{url}/published/opsd/?{QUERY}&priority=1&lang=en")
    expect(title).to_contain_text("buffered")
    assert not page.locator("#priorityEdit,#opAssign,#priorityForm").count()
    inspect("public", 1440)
    inspect("public-narrow", 320)
    page.click("#theme")
    inspect("public-dark", 390)
    use("reserve")
    expect(page.locator("#shiftSaving")).to_have_text("¥3.28")
    expect(hint).to_contain_text("Preview")
    assert "scenario=reserve" in page.url
    page.click("#modeBaseline")
    expect(title).to_be_visible()
    assert "5.55" in page.inner_text('[data-option="10"]')
    assert sum(path.endswith(".priorities.json") for _, path in network) == 1
    page.click("#language")
    expect(title).to_contain_text("优先")
    assert all(method == "GET" and "/api/" not in path for method, path in network)
    assert not errors, errors
    return {"screenshots": sorted(p.name for p in folder.glob("*.png")),
            "task_plan_yuan": 5.83, "scenario_net_yuan": 57.96, "errors": errors}


if __name__ == "__main__":
    run_browser(exercise, "opsd-priority", __doc__)
