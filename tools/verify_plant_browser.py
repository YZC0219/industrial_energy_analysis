"""Exercise the shared plant workspace in Chrome, including slow and out-of-order responses."""
from __future__ import annotations

import re
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

from tools.verify_decision_browser import run_browser


def _query(url):
    return {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}


def _fits(body):
    viewport, width = body.evaluate("() => [innerWidth, document.documentElement.scrollWidth]")
    assert 0 < width <= viewport, (width, viewport)


@contextmanager
def _delay_first(page, pattern):
    """Hold the first response until the user has made a second selection."""
    pending = []

    def delay(route):
        if not pending:
            pending.append(route)
        else:
            route.continue_()

    page.route(pattern, delay)
    try:
        yield
        assert pending, pattern
    finally:
        for route in pending:
            route.continue_()
        page.unroute(pattern, delay)


def exercise(page, base, folder):
    errors = []
    page.set_default_timeout(20000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda res: errors.append(f"{res.status} {res.url}") if res.status >= 400 else None)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
    page.emulate_media(reduced_motion="reduce")
    page.goto(base + "/applications")
    for target in ("/decisions", "/decisions/docs", "/opsd/", "/report", "/docs"):
        assert page.locator(f'a[href="{target}"]').count() == 1, target

    page.goto(base + "/opsd/?forecast=baseline")
    frame = page.frame_locator("#workFrame")

    def count(n):
        frame.locator("#count").filter(has_text=re.compile(rf"^{n} 条$")).wait_for(state="attached")
        frame.locator("#detail .evidence-box").first.wait_for(state="attached")

    def pillar(name):
        page.locator(f'[data-pillar="{name}"]').click()

    def view(name):
        frame.locator(f'[data-view="{name}"][aria-pressed=true]').wait_for(state="attached")

    count(107)
    for width, height in ((1440, 1000), (768, 960), (390, 844), (320, 640)):
        page.set_viewport_size({"width": width, "height": height})
        _fits(page.locator("body"))
        _fits(frame.locator("body"))
        page.screenshot(path=folder / f"diagnostics-{width}.png")
    second = frame.locator("#list > button").nth(1)
    second.press("Enter")
    frame.locator("#list > button.active").wait_for()
    assert "active" in second.get_attribute("class").split()
    page.locator("#theme").click()
    assert frame.locator("html").get_attribute("data-theme") == "dark"
    page.set_viewport_size({"width": 390, "height": 844})
    pillar("report")
    view("report")
    _fits(frame.locator("body"))
    assert frame.locator("#filterbar").evaluate(
        "bar => bar.getBoundingClientRect().bottom <= document.querySelector('.page').getBoundingClientRect().top + 1"
    ), "The embedded filter bar covers the report heading"
    assert frame.locator("#energy-scene").evaluate("c => c.width > 0 && c.height > 0")
    page.screenshot(path=folder / "report-dark.png")
    page.set_viewport_size({"width": 1440, "height": 1000})

    # Both documents have the same path. Toggling the old baseline DOM would lose the dashboard.
    pattern = "**/real-report/OPSD_DE?**forecast=auto**"
    with _delay_first(page, pattern):
        with page.expect_request(pattern):
            page.select_option("#forecastSelect", "auto", no_wait_after=True)
        pillar("dash")
        target = _query(page.locator("#workFrame").get_attribute("src"))
        assert target["view"] == "dash" and target["forecast"] == "auto", target
    view("dash")
    assert frame.locator("body").evaluate("() => REPORT.source_info.forecast") == "auto"
    assert "1273/1629" in frame.locator("body").inner_text()
    page.screenshot(path=folder / "dashboard-dark.png")
    page.locator("#theme").click()
    pillar("diagnostics")
    count(98)
    with page.context.expect_page() as opened:
        page.locator("#openRaw").click()
    separate = opened.value
    try:
        separate.locator("#count").filter(has_text="98 条").wait_for(state="attached")
        assert _query(separate.url) == {"plant_id": "OPSD_DE", "forecast": "auto"}
    finally:
        separate.close()

    # An old plant's results must never replace the current plant or stay clickable while loading.
    pattern = "**/api/v1/diagnostics?**plant_id=REAL_STEEL_KR**"
    with page.expect_response(pattern) as delayed:
        with _delay_first(page, pattern):
            with page.expect_request(pattern):
                page.select_option("#realPlantSelect", "REAL_STEEL_KR")
            assert frame.locator("#list > button").count() == 0
            page.select_option("#realPlantSelect", "REAL_HYBRID_24")
            count(15)
    assert delayed.value.json()["plant_id"] == "REAL_STEEL_KR"
    count(15)
    assert _query(page.url)["plant"] == "REAL_HYBRID_24"
    pillar("report")
    view("report")
    assert "13/24" in frame.locator("#source-quality-note").inner_text()
    assert frame.locator("body").evaluate("() => REPORT.scope.plant_id") == "REAL_HYBRID_24"
    page.locator("#plantLink").click()
    frame.locator("#energy-scene").wait_for(state="attached")
    page.wait_for_function("document.querySelector('#workFrame').contentWindow.location.pathname === '/report'")
    pillar("diagnostics")
    count(55)
    page.locator("#publicLink").click()
    count(15)

    page.goto(base + "/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=baseline")
    link = page.locator('#multiPlant[href*="industrial3"]')
    link.wait_for()
    page.goto(base + link.get_attribute("href"))
    page.wait_for_function("document.querySelector('#date')?.value === '2016-11-29'")
    page.locator("#modeAuto").click()
    assert page.locator("#site").input_value() == "industrial3"
    params = _query(page.locator("#openRaw").get_attribute("href"))
    assert (params["forecast"], params["site"], params["date"]) == ("auto", "industrial3", "2016-11-29")
    page.screenshot(path=folder / "replay.png")
    pillar("diagnostics")
    count(98)
    pillar("replay")
    assert page.locator("#date").input_value() == "2016-11-29"

    counts = {"OPSD_DE": 107, "REAL_STEEL_KR": 25, "REAL_FACTORY_25": 57, "REAL_HYBRID_24": 15}
    for plant, n in counts.items():
        page.goto(f"{base}/real-report/{plant}?view=ops")
        embedded = page.frame_locator("#dash-ops-frame")
        embedded.locator("#count").filter(has_text=f"{n} 条").wait_for(state="attached")
        src = page.locator("#dash-ops-frame").evaluate("node => node.src")
        assert src.startswith(base + "/diagnostics?") and _query(src)["plant_id"] == plant, src
        assert page.evaluate("REPORT.scope.plant_id") == plant
    assert not errors, errors
    return {"diagnostics": counts, "automatic": 98, "simulated": 55, "replay": params, "errors": errors}


if __name__ == "__main__":
    run_browser(exercise, "plant-browser", __doc__, with_report=True)
