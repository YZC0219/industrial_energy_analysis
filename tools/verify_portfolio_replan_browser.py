"""Replan an isolated dispatch in a Chromium browser. Never write to the user's demo ledger."""
from __future__ import annotations

from tools.verify_decision_browser import run_browser


def exercise(page, url, folder):
    from playwright.sync_api import expect

    errors, failed, sizes = [], [], []
    page.set_default_timeout(10000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda res: failed.append((res.status, res.url)) if res.status >= 400 else None)
    base = f"{url}/api/v2/decisions/opsd/portfolio"

    def post(route, data):
        response = page.request.post(base + route, data=data)
        assert response.ok, response.text()
        return response.json()

    policy = page.request.get(base + "/optimize/defaults").json()["opsd_policy"]
    selected = post("/optimize", policy)
    proposal = post("/proposals", dict(title="三厂设备检修 · 日班", actor="审核员", rationale="浏览器验收",
                                       request=policy, portfolio_token=selected["portfolio_token"]))
    path = "/proposals/" + proposal["id"]
    post(path + "/events", dict(operation="approve", actor="厂长", note="核定", revision=1))
    post(path + "/dispatch", dict(actor="值长", owner="甲班", revision=2))

    def inspect(name, width=1440, height=960, top=False):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function("() => !document.querySelector('#opBody[aria-busy]')")
        if top:
            page.locator("#opBody").evaluate("el=>el.scrollTop=0")
        page.screenshot(path=folder / f"{name}.png", animations="disabled")
        overflow = page.evaluate("""() => [...document.querySelectorAll(
            '#opBody,#opReplan,#opReplan :is(section,button,summary,li,form,fieldset,.rp-grid,.rp-band,.rp-totals)'
        )].filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+1)
          .map(e=>[e.id||e.className||e.tagName, e.clientWidth,e.scrollWidth])""")
        assert not overflow, (name, overflow)
        assert not page.is_visible("#opError"), page.inner_text("#opError")
        sizes.append(name)

    def enter():
        page.click("#opTasks")
        page.click("#opPortfolioOpt")
        button = page.locator("[data-replan]").first
        button.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#rpControls")).to_be_visible()

    page.goto(f"{url}/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift&lang=zh")
    enter()
    inspect("current", top=True)
    form = page.locator("#rpControls")
    form.locator("[name=staff_limit]").fill("1")
    form.locator("[name=as_of_day]").fill("2")
    page.click("#rpPreview")
    panel = page.locator("#rpResult")
    expect(panel).to_contain_text("27.36")
    expect(panel).to_contain_text("−¥10.44")
    expect(panel).to_contain_text("第 2 天起，共 6 天缺人，最多缺 1 人")
    expect(panel).to_be_focused()
    inspect("shortage", top=True)
    form.locator("[name=restore_day]").fill("3")
    expect(page.locator("#rpApply")).to_have_count(0)
    page.click("#rpPreview")
    expect(panel.locator(".rp-totals")).to_contain_text("37.80")
    form.locator("[name=restore_day]").fill("")
    form.locator("[data-ready=industrial1]").fill("11")
    page.click("#rpPreview")
    expect(panel).to_contain_text("剩余工期不足")
    page.fill("#rpConfirm [name=actor]", "值长")
    page.fill("#rpConfirm [name=note]", "一厂延后，三厂先开工 <留档>")
    page.click("#rpApply")
    expect(page.locator("#rpStatus")).to_contain_text("v4")
    page.click(".rp-history summary")
    expect(page.locator(".rp-history")).to_contain_text("三厂先开工 <留档>")
    page.locator(".rp-history").scroll_into_view_if_needed()
    inspect("history")
    page.click("#opBack")
    expect(page.locator(".rp-entry")).to_contain_text("已调整 1 次")
    held = page.locator("[data-exec-site=industrial1]")
    expect(held).to_contain_text("当前 · 暂缓")
    with page.context.expect_page() as tab:
        held.locator("a.op-jump").click()
    task = tab.value
    expect(task.locator("#opCurrentWindow")).to_contain_text("暂缓")
    expect(task.locator("#opWorkWindow")).to_contain_text("第 1–7 天")
    expect(task.locator("[data-operation=start]")).to_have_count(0)
    expect(task.locator("#opLog")).to_contain_text("调整排期")
    task.screenshot(path=folder / "held-task.png", animations="disabled")
    task.close()
    page.click("#opClose")
    page.click("#theme")
    page.click("#language")
    page.emulate_media(reduced_motion="reduce")
    enter()
    form.locator("[name=staff_limit]").fill("2")
    form.locator("[data-ready=industrial1]").fill("5")
    page.click("#rpEvidence summary")
    evidence = form.locator("[data-basis]").first
    evidence.locator("select").select_option("manual")
    evidence.locator("[data-net]").fill("12")
    evidence.locator("[data-origin]").fill("Site review #35")
    page.click("#rpPreview")
    expect(panel).to_contain_text("Rescheduled from hold")
    expect(panel).to_contain_text("Site review #35")
    expect(panel).to_contain_text("Return below approval")
    for width in [320, 390, 768, 1440]:
        inspect(f"en-form-{width}", width, 900, True)
        panel.evaluate("e=>e.scrollIntoView({block:'start'})")
        inspect(f"en-plan-{width}", width, 900)
    page.fill("#rpConfirm [name=actor]", "Planner")
    page.fill("#rpConfirm [name=note]", "Crew restored")
    page.locator("#rpApply").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#rpStatus")).to_contain_text("v5")
    page.click("#rpRefresh")
    expect(page.locator(".rp-history > details")).to_have_count(2)
    current = page.request.get(base + path).json()
    assert current["snapshot"] == proposal["snapshot"]
    assert [e["operation"] for e in current["events"]] == ["submit", "approve", "dispatch", "replan", "replan"]
    # Select a comparable, separately reviewed week without double-counting the observation.
    from tools.verify_opsd_periods_browser import readings
    meter = f"{url}/api/v2/decisions/opsd/industrial3"

    def site_post(route, payload):
        res = page.request.post(meter + route, data=payload)
        assert res.ok, res.text()
        return res.json()

    scenario = {"date_utc": policy["date_utc"], "reserve": True}
    day = site_post("/plan", scenario)
    ref = site_post("/tasks", dict(scenario=scenario, kind="field", plan_token=day["plan_token"],
                                   window_days=7, actor="Planner", owner="Test", due_date="2025-02-10",
                                   action="Test", reason="Synthetic readings", baseline=readings()))
    ref_url = "/tasks/" + ref["id"]
    reference = dict(actor="Planner", note="Synthetic reading test")
    site_post(ref_url + "/events", dict(reference, operation="start", revision=1))
    site_post(ref_url + "/events", dict(reference, operation="implement", revision=2,
                                        implemented_on="2025-02-04", execution_ref="test"))
    after = readings(days=7, after=True, saving=0.07)
    result = site_post(ref_url + "/review", dict(revision=3, after=after))
    site_post(ref_url + "/events", dict(reference, operation="review", revision=3, comparable=True,
                                        review_token=result["review_token"], after=after))
    page.click("#rpRefresh")
    expect(page.locator("#rpEvidence")).to_contain_text("1 below-target")
    evidence.locator("select").select_option(ref["id"])
    page.click("#rpPreview")
    expect(panel).to_contain_text("Observed/day ¥2.10")
    expect(panel).to_contain_text("¥13.20")
    expect(panel).to_contain_text("¥23.64")
    inspect("en-field-reference", top=True)
    page.fill("#rpConfirm [name=actor]", "Planner")
    page.fill("#rpConfirm [name=note]", "Reference the reviewed week")
    page.click("#rpApply")
    expect(page.locator("#rpStatus")).to_contain_text("v6")
    trace = page.request.get(base + path + "/execution").json()
    assert trace["verified_actual"]["actual_saving_yuan"] is None
    assert trace["expected"]["total_net_yuan"] == 37.8
    current = page.request.get(base + path).json()
    assert current["snapshot"] == proposal["snapshot"]
    # A previously selected field reference can lose eligibility. Never silently
    # substitute the higher approved estimate when the editor reloads.
    def missing_reference(route):
        response = route.fetch()
        frame = response.json()
        for row in frame["items"]:
            row["reference_options"] = []
        route.fulfill(response=response, json=frame)

    page.route(base + path + "/replan", missing_reference, times=1)
    page.click("#rpRefresh")
    expect(evidence.locator("select")).to_have_value("unavailable")
    assert not evidence.locator("select").evaluate("el=>el.checkValidity()")
    expect(panel).to_contain_text("¥13.20")
    expect(evidence).to_contain_text("no longer eligible")
    inspect("unavailable-review", top=True)
    evidence.locator("select").select_option("")
    assert evidence.locator("select").evaluate("el=>el.checkValidity()")
    page.click("#rpPreview")
    expect(panel.locator(".rp-totals")).to_contain_text("¥37.80")
    assert not failed and not errors, (failed, errors)
    return dict(views=sizes, errors=errors, failed=failed, revisions=current["revision"])


if __name__ == "__main__":
    run_browser(exercise, "portfolio-replan-browser", __doc__)
