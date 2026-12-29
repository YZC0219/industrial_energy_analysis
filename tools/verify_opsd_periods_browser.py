"""Browser regression for multi-day verification. Never use these synthetic readings in a real ledger."""
import csv
from datetime import date, timedelta
from decimal import Decimal

SITE = "industrial3"
START = date(2025, 1, 6)
POST = date(2025, 2, 10)


def readings(site=SITE, *, days=28, after=False, saving=1, production=16, temp=24,
             start=None, unit="t", price=None):
    """Synthetic fixture with an exact, known energy law independent of the fitting code."""
    hours = ["site,meter,date_utc,hour_utc,import_kwh,price_yuan_per_kwh,quality"]
    drivers = ["site,meter,date_utc,production,unit,mean_temp_c,quality"]
    origin = start or (POST if after else START)
    rate = price if price is not None else (1.25 if after else 2)
    for i in range(days):
        day = origin + timedelta(days=i)
        qty = production if after else 5 + (i * 7) % 17
        c = temp if after else (10, 12, 15, 18, 20, 22, 24, 26)[i % 8]
        use = 5 + day.weekday() + 2 * qty + max(18-c, 0) + 3 * max(c-18, 0)
        if after:
            use -= saving
        key = f"{site},DE_KN_{site}_grid_import,{day}"
        hours.extend(f"{key},{hour},{use},{rate},measured" for hour in range(24))
        drivers.append(f"{key},{qty},{unit},{c},measured")
    return {"source": "Synthetic meter fixture", "csv": "\n".join(hours),
            "drivers": {"source": "Synthetic daily log", "csv": "\n".join(drivers)}}


def exercise(page, url, folder):
    from playwright.sync_api import expect

    errors, wrong = [], []
    page.set_default_timeout(30000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda res: wrong.append((res.url, res.status)) if res.status >= 400 else None)

    def inspect(name, width=1440, height=960):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function("() => !document.querySelector('#opBody[aria-busy]')")
        page.screenshot(path=folder / (name + ".png"), animations="disabled")
        overflow = page.evaluate("""() => [...document.querySelectorAll(
          'html,article,button,section,aside,h1,h2,#opDesk,#opBody,#opDesk label,#opDesk form,#opDesk fieldset')]
          .filter(e=>e.clientWidth>0 && e.scrollWidth>e.clientWidth+2)
          .map(e=>[e.id||e.tagName,e.clientWidth,e.scrollWidth])""")
        assert not overflow, overflow
        assert not page.is_visible("#opError"), page.inner_text("#opError")
        assert not errors and not wrong, (errors, wrong)

    def visit(site, stamp, language="zh"):
        page.goto(f"{url}/decisions?source=opsd&site={site}&date={stamp}&view=shift&lang={language}")
        page.wait_for_selector("#opAssign")

    def fill(key, value):
        page.fill(f'#opDesk [name="{key}"]', value)

    def upload(data):
        fill("source", data["source"])
        fill("driverSource", data["drivers"]["source"]+" <img src=x>")
        for field, content in (("meterFile", data["csv"]), ("driverFile", data["drivers"]["csv"])):
            page.set_input_files(f'#opDesk [name="{field}"]',
                                 {"name":"test.csv","mimeType":"text/csv","buffer":content.encode()})

    def step(action):
        page.click(f'[data-operation="{action}"]')
        if action == "implement" and page.is_visible("[name=implemented_on]"):
            fill("implemented_on", "2025-02-04")
            fill("execution_ref", "SYNTHETIC-001")
        if action == "review":
            return
        save()

    def save():
        fill("actor", "验收员")
        fill("note", "核对班次与记录")
        page.click("#opSave")
        page.wait_for_selector("#opActual")

    def assign():
        for key, text in (("actor","Test"),("owner","Shift team"),("action","Test load shift"),
                          ("reason","Check meter and conditions")):
            fill(key, text)
        page.click("#opNew .primary")
        page.wait_for_selector("#opActual")
        assert page.locator("#opModel img").count() == 0
        step("start")
        step("implement")
        step("review")

    visit(SITE, "2016-03-12")
    page.click("#shiftPeriods summary")
    expect(page.locator("#periodDelta")).to_have_text("562.192 kWh")
    expect(page.locator("#shiftPeriods .period-error")).to_contain_text("80.313 kWh")
    expect(page.locator("#shiftPeriods .period-error")).to_contain_text("108.313 kWh")
    assert page.is_visible("#shiftPeriods .period-warning")
    page.click("#shiftPeriods [data-days='14']")
    expect(page.locator("#periodDelta")).to_have_text("1,554.891 kWh")
    expect(page.locator("#shiftPeriods .period-error")).to_contain_text("111.064 kWh")
    assert page.locator("#shiftPeriods .period-warning").count() == 0
    page.locator("#shiftPeriods").scroll_into_view_if_needed()
    inspect("public-comparison")
    page.click("#shiftPeriods [data-days='28']")
    expect(page.locator("#periodDelta")).to_have_text("—")
    assert page.is_visible("#shiftPeriods .period-warning")
    page.click("#shiftPeriods [data-days='7']")
    page.click("#periodAssign")
    expect(page.locator("#opNew [name=window_days]")).to_have_value("7")
    assign()
    page.click("#opPreview")
    page.wait_for_selector("#opResult #opCurve")
    assert page.locator("[name=comparable]").count() == 0
    expect(page.locator("#opResult .period-error")).to_contain_text("80.313 kWh")
    assert page.is_visible("#opResult .period-warning")
    page.click("#opModel summary")
    inspect("historical", 768)
    save()
    expect(page.locator("#opActual")).to_contain_text("演练")
    page.click("#opBack")
    page.click("#opPortfolio")
    expect(page.locator("#opNet")).to_have_text("—")
    inspect("empty",320,720)
    page.click("#opClose")

    for site, saving in (("industrial1", 2), ("industrial2", -1)):
        visit(site, "2016-11-29", "en" if saving<0 else "zh")
        page.emulate_media(reduced_motion="reduce")
        page.click("#opAssign")
        page.select_option("#opDesk [name=kind]", "field")
        expect(page.locator("#opDesk [name=window_days]")).to_have_value("7")
        fill("templateStart", "2025-01-06")
        if saving > 0:
            for selector, length in (("opMeterLink",673), ("opDriverLink",29)):
                with page.expect_download() as result:
                    page.click("#"+selector)
                target = folder / f"{selector}.csv"
                result.value.save_as(target)
                rows = target.read_text(encoding="utf-8-sig").splitlines()
                assert len(rows)==length and "2025-02-02" in rows[-1]
            inspect("upload",390,844)
        upload(readings(site))
        assign()
        if saving>0:
            upload(readings(site, after=True, days=7, production=30))
            page.click("#opPreview")
            page.wait_for_selector("#opConfirm [name=comparable]")
            options = page.locator("#opConfirm [name=comparable]")
            assert options.locator('[value=yes]').evaluate("el => el.disabled"), options.inner_html()
            expect(page.locator("[name=comparable]")).to_have_value("no")
            inspect("blocked",1440)
            page.click("#opReplace")
        upload(readings(site, after=True, days=7, saving=saving))
        page.click("#opPreview")
        page.wait_for_selector("#opResult #opCurve")
        assert not page.locator("#opResult img").count()
        assert not page.locator("[name=comparable] [value=yes]").evaluate("el => el.disabled")
        page.locator("#opCurve").press("End")
        assert "2025-02-16" in page.get_attribute("#opCurve", "aria-valuetext")
        page.locator("#opCurve").press("Home")
        assert "2025-02-10" in page.get_attribute("#opCurve", "aria-valuetext")
        assert page.locator("#opDayBills tbody tr").count()==7
        page.select_option("[name=comparable]", "yes")
        inspect("preview-"+site)
        save()
        expect(page.locator("#opActual")).to_have_text("¥420.00" if saving>0 else "−¥210.00")
        inspect("verified-"+site)
        page.click("#opClose")

    page.click("#theme")
    page.click("#opTasks")
    page.click("#opPortfolio")
    expect(page.locator("#opNet")).to_have_text("¥210.00")
    expect(page.locator("#opNetKwh")).to_have_text("168 kWh")
    assert page.locator("#opSiteTotals tbody tr").count()==3
    assert "SYNTHETIC" not in page.url
    page.click("#opEffects summary")
    inspect("portfolio-en-dark")
    fill("start","2025-02-13")
    fill("end","2025-02-14")
    page.click("#opDates .primary")
    expect(page.locator("#opNet")).to_have_text("¥60.00")
    expect(page.locator("#opNetKwh")).to_have_text("48 kWh")
    page.click("#opObservations summary")
    assert page.locator("#opMeterDays tbody tr").count()==4
    with page.expect_download() as download:
        page.click("#opDownload")
    exported = folder / "actuals.csv"
    download.value.save_as(exported)
    with exported.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 4 and sum(Decimal(row["actual_saving_yuan"]) for row in rows) == 60
    assert {row["date_utc"] for row in rows} == {"2025-02-13", "2025-02-14"}
    assert {"owner", "source", "actor", "expected_saving_yuan"}.isdisjoint(rows[0])
    page.locator("#opBody").evaluate("el => el.scrollTop=0")
    inspect("filtered",390,844)
    inspect("compact",320,720)
    page.click("#opClear")
    expect(page.locator("#opNet")).to_have_text("¥210.00")
    page.click("#opClose")
    page.click("#theme")
    page.click("#language")
    page.click("#opTasks")
    page.click("#opPortfolio")
    expect(page.locator("#opTitle")).to_have_text("跨厂收益汇总")
    expect(page.locator("#opNet")).to_have_text("¥210.00")
    inspect("portfolio-zh")
    page.keyboard.press("Escape")
    expect(page.locator("#opTasks")).to_be_focused()
    return {"synthetic_yuan":210,"two_days_yuan":60,"errors":errors,"http_errors":wrong,
            "screenshots":sorted(p.name for p in folder.glob("*.png"))}


if __name__ == "__main__":
    from tools.verify_decision_browser import run_browser
    run_browser(exercise, "opsd-periods", __doc__)
