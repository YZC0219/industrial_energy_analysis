"""Exercise assignment, execution evidence and reviews in a private, disposable ledger."""
from tools.verify_decision_browser import run_browser

DAY = "2016-11-29"
SITE = "industrial3"


def exercise(page, url, folder):
    from playwright.sync_api import expect

    errors, rejected = [], []
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" and
            "422" not in msg.text else None)
    page.on("response", lambda res: (rejected if res.status == 422 else errors).append(
        [res.url, res.status]) if res.status >= 400 else None)

    def inspect(name, width=1440, height=960):
        page.set_viewport_size({"width":width, "height":height})
        page.wait_for_function("() => !document.querySelector('#opBody[aria-busy]')")
        overflow = page.evaluate("""() => [...document.querySelectorAll(
          'html,article,button,section,aside,h1,h2,#opDesk,#opBody,#opDesk label,#opDesk form,#opDesk fieldset')]
          .filter(e=>e.clientWidth>0 && e.scrollWidth>e.clientWidth+2)
          .map(e=>[e.id||e.tagName,e.clientWidth,e.scrollWidth])""")
        page.screenshot(path=folder / (name + ".png"), animations="disabled")
        assert not overflow, overflow

    def input_text(key, value):
        page.fill(f'#opDesk [name="{key}"]', value)

    def fill_assignment(field):
        if field:
            page.select_option('#opDesk [name="kind"]', "field")
            page.select_option('#opDesk [name="window_days"]', "1")  # legacy one-day comparison
        input_text("actor", "测试记录员" if not field else "Test operator")
        input_text("owner", "设备一班" if not field else "Demo shift A")
        input_text("reason", "核实负荷和时段" if not field else "Synthetic readings for a browser test")
        input_text("action", "核对夜班设备的可移负荷" if not field else "Verify flexible load on test equipment")

    def save(note, actor="Test operator"):
        input_text("actor", actor)
        input_text("note", note)
        page.click("#opSave")
        page.wait_for_selector("#opActual")

    def perform(op, note):
        page.click(f'[data-operation="{op}"]')
        save(note, "演练员")

    def csv_file(stamp, demand, price, source):
        rows = [header] + [
            f"{SITE},DE_KN_{SITE}_grid_import,{stamp},{h},{demand},{price},measured" for h in range(24)]
        input_text("source", source)
        page.set_input_files('#opDesk [name="meterFile"]',
                             {"name":"synthetic.csv","mimeType":"text/csv","buffer":"\n".join(rows).encode()})

    page.goto(f"{url}/decisions?source=opsd&site={SITE}&date={DAY}&view=shift")
    expect(page.locator("#shiftReplay")).to_contain_text("486.16")
    inspect("plan")
    page.focus("#opTasks")
    page.keyboard.press("Enter")
    page.wait_for_selector(".op-empty")
    page.keyboard.press("Escape")
    expect(page.locator("#opTasks")).to_be_focused()
    page.click("#opAssign")
    fill_assignment(False)
    inspect("assign")
    page.click("#opNew .primary")
    expect(page.locator("#opExpected")).to_have_text("¥5.83")
    perform("start", "检查负荷约束")
    perform("log", "按小时核对 <img src=x> 与排班")
    assert page.locator("#opLog img").count() == 0 and "<img" in page.inner_text("#opLog")
    perform("implement", "完成演练")
    page.click('[data-operation="review"]')
    page.click("#opPreview")
    page.wait_for_selector("#opCompare")
    assert "−¥486.16" in page.inner_text(".op-deltas")
    save("仅作历史回放", "核验员")
    expect(page.locator("#opActual")).to_have_text("演练不计收益")
    assert page.locator("#opLog li").count() == 5
    page.focus("#opCurve")
    page.keyboard.press("End")
    assert page.get_attribute("#opCurve", "aria-valuenow") == "23"
    page.keyboard.press("ArrowLeft")
    assert "22:00 UTC" in page.get_attribute("#opCurve", "aria-valuetext")
    inspect("replay", 768)
    page.click("#opClose")
    page.select_option("#site", "industrial2")
    expect(page.locator("#code")).to_contain_text("industrial2")
    page.click("#opTasks")
    page.wait_for_selector(".op-empty")
    page.click("#opClose")

    # Exercise the other shell, different language, smaller screen and real upload controls.
    pending = []
    meter = f"{url}/api/v2/decisions/opsd/{SITE}"
    page.route(meter, lambda route: pending.append(route))
    page.goto(f"{url}/decisions?source=opsd&site={SITE}&date={DAY}&view=shift&lang=en")
    page.wait_for_selector("#loadState")
    link = page.get_attribute("#multiPlant", "href")
    assert "view=shift" in link and "lang=en" in link and DAY in link and SITE in link
    assert pending, "Expected a pending meter request"
    pending[0].continue_()
    page.unroute(meter)
    page.click("#multiPlant")
    expect(page.locator("#opAssign")).to_have_text("Assign task")
    page.click("#theme")
    page.emulate_media(reduced_motion="reduce")
    page.click("#opAssign")
    fill_assignment(True)
    with page.expect_download() as download:
        page.click("#opField a")
    target = folder / "blank.csv"
    download.value.save_as(target)
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    header = lines[0]
    assert len(lines) == 25 and "industrial3" in lines[1]
    csv_file("2025-02-04", 10, 2, "Test A")
    input_text("due_date", "2025-02-06")
    inspect("field-mobile", 390, 844)
    page.click("#opNew .primary")
    expect(page.locator("#opActual")).to_have_text("Unverified")
    page.click('[data-operation="start"]')
    save("Begin test")
    page.click('[data-operation="log"]')
    save("Checked limits")
    page.click('[data-operation="implement"]')
    input_text("implemented_on", "2025-02-06")
    input_text("execution_ref", "TEST-001")
    save("Implementation test")
    page.click('[data-operation="review"]')
    csv_file("2025-02-12", 9, 1, "Wrong weekday")
    page.click("#opPreview")
    expect(page.locator("#opError")).to_contain_text("same day of the week")
    csv_file("2025-02-11", 9, 1, "Test B")
    page.click("#opPreview")
    expect(page.locator(".op-deltas")).to_contain_text("¥24.00")
    inspect("preview-small", 320, 740)
    assert page.locator(".op-totals").evaluate("e=>e.offsetWidth<=e.parentElement.clientWidth+1")
    page.click("#opReplace")
    csv_file("2025-02-11", 11, 1, "Test C")
    page.click("#opPreview")
    expect(page.locator(".op-deltas")).to_contain_text("−¥24.00")
    page.click("#opSave")
    assert page.is_visible("#opEvent")  # A reviewer must make an explicit choice.
    page.select_option('#opDesk [name="comparable"]', "yes")
    save("Matched output and shifts in synthetic fixture")
    expect(page.locator("#opActual")).to_have_text("−¥24.00")
    assert "TEST-001" in page.inner_text("#opLog")
    assert "Extra imports 24 kWh" in page.inner_text(".op-benefits")
    inspect("field-dark", 1440)
    inspect("field-result-mobile", 390, 844)
    page.click("#opBack")
    expect(page.locator(".op-list button")).to_have_count(2)
    page.select_option("#opFilter", "assigned")
    assert page.is_visible("#opNoMatch")
    page.select_option("#opFilter", "reviewed")
    assert page.locator(".op-list button:visible").count() == 2
    inspect("list", 390, 844)
    page.keyboard.press("Escape")
    page.reload()
    page.click("#opTasks")
    page.locator(".op-list button").first.click()
    expect(page.locator("#opActual")).to_have_text("−¥24.00")
    assert "TEST-001" not in page.url and "Test C" not in page.url
    page.click("#opClose")
    page.click("#language")
    page.click("#opTasks")
    page.locator(".op-list button").first.click()
    expect(page.locator("#opActual")).to_have_text("−¥24.00")
    expect(page.locator(".op-benefits")).to_contain_text("多购 24 kWh")
    page.locator(".op-review details summary").click()
    assert page.locator(".op-review details tbody tr").count() == 24
    page.locator(".op-review details summary").click()
    inspect("field-zh", 1440)
    page.locator("#opCurve").scroll_into_view_if_needed()
    assert page.locator("#opCurve svg rect").count() == 25
    inspect("field-curve", 768)
    page.click("#opClose")
    page.click("#theme")
    page.click("#nextDay")
    page.click("#opAssign")
    fill_assignment(False)
    page.click("#opNew .primary")
    page.click('[data-operation="cancel"]')
    save("另行安排", "演练员")
    expect(page.locator(".op-state")).to_have_text("已取消")
    assert not page.locator("[data-operation]").count()
    assert len(rejected) == 1 and rejected[0][0].endswith("/review"), rejected
    assert not errors, errors
    return {"site":SITE, "date":DAY, "historical_credit":None, "synthetic_field_yuan":-24,
            "errors":errors, "screenshots":sorted(p.name for p in folder.glob("*.png"))}


if __name__ == "__main__":
    run_browser(exercise, "opsd-tasks", __doc__)
