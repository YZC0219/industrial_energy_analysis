"""Playwright browser acceptance for cross-plant portfolio optimization, frontier, editor & CSV export."""
from __future__ import annotations

import csv
import json
import re

from apps.opsd_portfolio_plan import _portfolio_token
from tools.verify_decision_browser import run_browser


def exercise(page, url, folder):
    from playwright.sync_api import expect

    errors, wrong = [], []
    page.set_default_timeout(25000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda res: wrong.append((res.url, res.status)) if res.status >= 400 else None)

    def inspect(name, width=1440, height=960):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function("() => !document.querySelector('#opBody[aria-busy]')")
        page.screenshot(path=folder / f"{name}.png", animations="disabled")
        overflow = page.evaluate("""() => [...document.querySelectorAll(
          'html,article,button,section,aside,h1,h2,#opDesk,#opBody,#opDesk label,#opDesk form')]
          .filter(e=>e.clientWidth>0 && e.scrollWidth>e.clientWidth+2)
          .map(e=>[e.id||e.tagName,e.clientWidth,e.scrollWidth])""")
        assert not overflow, (name, overflow)
        assert not page.is_visible("#opError"), page.inner_text("#opError")
        assert not errors and not wrong, (errors, wrong)

    # 1. Chinese default view on German 3-site frozen forecasts (2016-11-29)
    page.goto(f"{url}/decisions?source=opsd&site=industrial3&date=2016-11-29&mode=auto&view=shift&lang=zh")
    page.wait_for_selector("#opTasks")
    page.click("#opTasks")
    page.wait_for_selector("#opPortfolioOpt")
    page.click("#opPortfolioOpt")
    expect(page.locator("#opOptNet")).to_contain_text("37.80")
    expect(page.locator("#opOptBudget")).to_contain_text("12.00")
    expect(page.locator("#opOptStaff")).to_have_text("2 / 2")
    assert page.locator("#opOptSelected tbody tr").count() == 2
    assert page.locator("#opOptSelected a.op-jump").count() == 2
    expect(page.locator("#opOptFrontierSvg")).to_be_visible()
    assert "不控制现场设备" in page.inner_text("#opOptResult")
    inspect("opsd-zh-desktop")

    # The daily limit is a peak. Reusing one crew on days 8–14 recovers the second site.
    form = page.locator("#opOptForm")
    form.locator('[name="staff_limit"]').fill("1")
    expect(page.locator("#opOptDirty")).to_be_visible()
    expect(page.locator("#opOptExportJson")).to_be_disabled()
    expect(page.locator("#opOptProposeBox")).to_be_hidden()
    page.click("#opOptRun")
    expect(page.locator("#opOptNet")).to_contain_text("27.36")
    form.locator('[name="schedule_mode"]').select_option("staggered")
    page.click("#opOptRun")
    expect(page.locator("#opOptNet")).to_contain_text("37.80")
    expect(page.locator("#opOptStaff")).to_have_text("1 / 1")
    expect(page.locator("#opOptDirty")).to_be_hidden()
    chart = page.locator("#opOptSchedule")
    expect(chart).to_contain_text("第 8–14 天")
    bars = chart.locator("li svg rect").evaluate_all(
        "rs=>rs.map(r=>[r.getAttribute('x'),r.getAttribute('width'),r.getBoundingClientRect().width])")
    assert [b[:2] for b in bars] == [["0%", "50%"], ["50%", "50%"]] and min(b[2] for b in bars) > 20
    chart.locator("summary").focus()
    page.keyboard.press("Enter")
    expect(chart.locator("tbody tr")).to_have_count(2)
    inspect("crew-zh-desktop")
    with page.expect_download() as dl:
        page.click("#opOptExportJson")
    dl.value.save_as(folder / "opsd-scheduled.json")
    locked = json.loads((folder / "opsd-scheduled.json").read_text(encoding="utf-8"))
    assert _portfolio_token(locked) == locked["portfolio_token"]
    assert locked["runs"] == 12 and locked["summary"]["staff_days"] == 14
    with page.expect_download() as dl:
        page.click("#opOptExportCsv")
    dl.value.save_as(folder / "opsd-scheduled.csv")
    with (folder / "opsd-scheduled.csv").open(encoding="utf-8-sig", newline="") as f:
        intervals = sorted((int(r["start_day"]), int(r["end_day"])) for r in csv.DictReader(f)
                           if r["selected"] == "true")
    assert intervals == [(1, 7), (8, 14)]
    # Check an actual click in a separate tab without losing the in-progress workbench.
    jump = page.locator("#opOptSelected a.op-jump").first
    with page.context.expect_page() as tab:
        jump.click()
    linked = tab.value
    expect(linked.locator('[data-scenario="reserve"]')).to_have_attribute("aria-pressed", "true")
    assert "site=industrial3" in linked.url and "date=2016-11-29" in linked.url
    linked.close()
    form.locator('[name="risk_penalty_yuan"]').fill("0.25")
    page.click("#opOptRun")
    expect(page.locator("#opOptUtility")).to_contain_text("35.05")
    expect(page.locator("#opOptFrontierSvg")).to_have_attribute("aria-label", "不同预算下的风险折减后净收益")
    inspect("crew-adjusted-desktop")
    form.locator('[name="risk_penalty_yuan"]').fill("0")
    page.click("#opOptRun")
    expect(page.locator("#opOptUtility")).to_have_count(0)

    # 1b. Submit German 3-site portfolio -> approve -> one-click atomic dispatch -> verify execution tracker!
    page.click("#opOptProposeBox summary")
    page.fill('#opOptProposeForm [name="title"]', "德国三厂组合一键下发验收")
    page.fill('#opOptProposeForm [name="actor"]', "能源经理")
    page.fill('#opOptProposeForm [name="rationale"]', "2016-11-29 三厂最优组合，预算 15 元内优选工厂 1 与 3")
    page.click("#opOptProposeBtn")
    expect(page.locator("#opOptProposals")).to_contain_text("德国三厂组合一键下发验收")
    expect(page.locator("#opOptProposals")).to_contain_text("待审批 · v1")
    opsd_card = page.locator('.op-prop-card', has_text="德国三厂组合一键下发验收")
    expect(opsd_card).to_be_focused()
    expect(opsd_card).to_be_in_viewport()
    opsd_card.locator(".op-locked > summary").click()
    expect(opsd_card.locator(".op-schedule")).to_contain_text("第 8–14 天")
    opsd_card.locator(".op-locked > summary").click()
    opsd_card.locator('.op-prop-form [name="actor"]').fill("分管副总")
    opsd_card.locator('.op-prop-form [name="note"]').fill("批准并下发各厂演练")
    opsd_card.locator('.op-prop-form button[value="approve"]').click()
    expect(opsd_card).to_contain_text("已批准 · v2")
    expect(opsd_card).to_be_focused()
    opsd_card.locator('.op-dispatch-box summary').click()
    opsd_card.locator('.op-dispatch-form [name="owner"]').fill("跨厂节能班组")
    opsd_card.locator('.op-dispatch-form [name="actor"]').fill("调度值长")
    opsd_card.locator('.op-dispatch-form button[type="submit"]').click()
    expect(opsd_card).to_contain_text("已下发 · v3")
    expect(opsd_card).to_be_focused()
    expect(opsd_card.locator(".op-exec-box")).to_be_visible()
    expect(opsd_card.locator(".op-exec-box")).to_contain_text("执行追踪 · 2/2")
    assert opsd_card.locator(".op-exec-row").count() == 2
    assert opsd_card.locator(".op-exec-row a.op-jump").count() == 2
    expect(opsd_card.locator(".op-exec-box")).to_contain_text("计划 第 8–14 天")
    opsd_card.locator(".op-exec-box").scroll_into_view_if_needed()
    inspect("opsd-dispatched-desktop")
    page.set_viewport_size({"width": 390, "height": 844})
    opsd_card.locator(".op-exec-box").scroll_into_view_if_needed()
    inspect("opsd-dispatched-mobile", 390, 844)

    # Link to the exact assignment, scoped to this meter. A mismatched site gets its own list.
    rows = opsd_card.locator(".op-exec-row")
    for row in rows.all():
        assert row.inner_text().count("工厂 ") == 1
        link = row.locator("a.op-jump")
        href = link.get_attribute("href")
        task_id = href.split("#task-")[1]
        site = row.get_attribute("data-exec-site")
        with page.context.expect_page() as popup:
            link.click()
        task = popup.value
        expect(task.locator("#opTitle")).to_have_text("整改详情")
        expect(task.locator("#opBody")).to_contain_text(f"№ {task_id[:8]}")
        expect(task.locator("#opBody")).to_contain_text("跨厂节能班组")
        span = "第 1–7 天" if site == "industrial1" else "第 8–14 天"
        expect(task.locator("#opWorkWindow")).to_contain_text(f"{span} · 1 人")
        assert "#task-" not in task.url
        task.screenshot(path=folder / f"assignment-{site}.png", animations="disabled")
        task.goto(url + href.replace(f"site={site}", "site=industrial2"))
        expect(task.locator("#opTitle")).to_have_text("整改台账")
        expect(task.locator("#opBody")).not_to_contain_text(task_id[:8])
        task.close()
    expect(opsd_card).to_be_visible()

    # 2. Click frontier pill (budget 7.5 = 50% of 15) -> picks Site 3 (27.36)
    page.click('[data-frontier-budget="7.5"]')
    expect(page.locator("#opOptNet")).to_contain_text("27.36")
    assert page.locator("#opOptSelected tbody tr").count() == 1
    page.click("#opOptAll summary")
    assert "预算不足" in page.inner_text("#opOptCandidates")
    inspect("opsd-frontier-mobile", 390, 844)
    inspect("opsd-frontier-compact", 320, 720)

    # 3. A missing tracker response can be retried without resubmitting or losing inputs.
    page.route("**/proposals/*/execution", lambda route: route.fulfill(
        status=200, content_type="application/json", body="null"), times=2)
    page.click("#opOptModeCustom")
    expect(opsd_card.locator(".op-reload-exec")).to_be_visible()
    if not form.locator('[name="staff_limit"]').is_visible():
        page.click("#opOptSettings > summary")
    form.locator('[name="staff_limit"]').fill("5")
    opsd_card.locator(".op-reload-exec").click()
    expect(page.locator("#opError")).to_be_visible()
    opsd_card.locator(".op-reload-exec").click()
    expect(page.locator("#opError")).to_be_hidden()
    expect(opsd_card).to_contain_text("执行追踪 · 2/2")
    expect(form.locator('[name="staff_limit"]')).to_have_value("5")
    expect(page.locator("#opOptDirty")).to_be_visible()
    form.locator('[name="staff_limit"]').fill("8")

    # CNY 100k multi-plant demo -> exact 154,500.00 net, 97,000.00 upfront, 8/8 staff
    expect(page.locator("#opOptNet")).to_contain_text("154,500.00")
    expect(page.locator("#opOptBudget")).to_contain_text("97,000.00")
    expect(page.locator("#opOptStaff")).to_have_text("8 / 8")
    expect(page.locator(".op-opt-kpis")).to_contain_text("候选 8 项 · 初筛通过 6 项 · 入选 4 项")
    assert page.locator("#opOptSelected tbody tr").count() == 4
    expect(page.locator("#opOptFrontierSvg")).to_be_visible()

    # 4. Export CSV and verify UTF-8 content & estimate flag
    with page.expect_download() as dl:
        page.click("#opOptExportCsv")
    csv_path = folder / "portfolio-export.csv"
    dl.value.save_as(csv_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 8
    assert sum(1 for r in rows if r["selected"] == "true") == 4
    assert all(r["is_estimate"] == "true" for r in rows)

    # 4b. Export approval snapshot JSON and verify SHA-256 portfolio_token & structure
    with page.expect_download() as jdl:
        page.click("#opOptExportJson")
    json_path = folder / "portfolio-snapshot.json"
    jdl.value.save_as(json_path)
    snap = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(snap["portfolio_token"]) == 64 and _portfolio_token(snap) == snap["portfolio_token"]
    assert snap["device_control"] is False and snap["is_estimate"] is True
    assert snap["summary"]["total_net_yuan"] == 154500.0 and len(snap["frontier"]) == 7
    assert snap["portfolio_token"][:12] in page.inner_text("#opOptToken")

    # 5. Add a high-value custom project inside the editor -> immediately re-optimizes and beats 154,500!
    page.click("#opOptEditor summary")
    page.fill('#opOptAddForm [name="site"]', "P04")
    page.fill('#opOptAddForm [name="group"]', "P04:pv")
    page.fill('#opOptAddForm [name="title"]', "四厂屋顶光伏")
    page.fill('#opOptAddForm [name="upfront_yuan"]', "10000")
    page.fill('#opOptAddForm [name="net_yuan"]', "50000")
    page.fill('#opOptAddForm [name="staff"]', "1")
    page.fill('#opOptAddForm [name="lead_days"]', "10")
    page.fill('#opOptAddForm [name="risk_hours"]', "2")
    page.click("#opOptAddBtn")
    expect(page.locator("#opOptNet")).not_to_contain_text("154,500.00")
    assert "四厂屋顶光伏" in page.inner_text("#opOptSelected")
    inspect("enterprise-100k-edited", 1440, 960)

    # 5b. Batch import a fresh multi-plant CSV file -> replaces projects and solves immediately
    page.click("#opOptEditor summary")
    batch_csv = (
        "id,site,group,title,upfront_yuan,net_yuan,saving_yuan,staff,lead_days,risk_hours,payback_runs,requires_idle_confirm,confirm_idle\r\n"
        "CSV-A,P05,P05:led,五厂智能照明改造,20000.00,45000.00,5416.67,2,10,3,4,false,false\r\n"
        "CSV-B,P06,P06:heat,六厂空压余热回收,35000.00,82000.00,9750.00,3,20,5,5,false,false\r\n"
    )
    page.set_input_files("#opOptCsvFile", {
        "name": "batch-plants.csv", "mimeType": "text/csv", "buffer": batch_csv.encode("utf-8-sig"),
    })
    expect(page.locator("#opOptNet")).to_contain_text("127,000.00")
    assert "五厂智能照明改造" in page.inner_text("#opOptSelected")
    assert "六厂空压余热回收" in page.inner_text("#opOptSelected")
    inspect("batch-csv-imported", 1440, 960)

    # 5c. Submit imported portfolio for approval -> persists in SQLite -> approve v1 -> v2!
    page.click("#opOptProposeBox summary")
    page.fill('#opOptProposeForm [name="title"]', "五六厂批量导入组合立项")
    page.fill('#opOptProposeForm [name="actor"]', "能源总监")
    page.fill('#opOptProposeForm [name="rationale"]', "总投入 5.5 万元，预计净收益 12.7 万元")
    page.click("#opOptProposeBtn")
    expect(page.locator("#opOptProposals")).to_contain_text("五六厂批量导入组合立项")
    expect(page.locator("#opOptProposals")).to_contain_text("待审批 · v1")
    page.fill('.op-prop-form [name="actor"]', "分管副总")
    page.fill('.op-prop-form [name="note"]', "核验指纹无误，批准实施")
    page.click('.op-prop-form button[value="approve"]')
    expect(page.locator("#opOptProposals")).to_contain_text("已批准 · v2")
    inspect("proposal-approved", 1440, 960)

    # 6. Reset defaults restores original 8 projects and 154,500.00
    page.click("#opOptReset")
    expect(page.locator("#opOptNet")).to_contain_text("154,500.00")

    # 7. English + dark theme check
    page.click("#opClose")
    page.click("#theme")
    page.click("#language")
    page.click("#opTasks")
    page.click("#opPortfolioOpt")
    expect(page.locator("#opOptNet")).to_contain_text("37.80")
    expect(page.locator("#opOptFrontierSvg")).to_be_visible()
    assert "no device control" in page.inner_text("#opOptResult").lower()
    inspect("opsd-en-dark", 1440, 960)
    inspect("opsd-en-dark-mobile", 390, 844)

    # Recalculate in the narrow layout. Exercise dark mode, keyboard and reduced motion.
    page.emulate_media(reduced_motion="reduce")
    form.locator('[name="staff_limit"]').fill("1")
    form.locator('[name="schedule_mode"]').select_option("staggered")
    page.click("#opOptRun")
    expect(page.locator("#opOptStaff")).to_have_text("1 / 1")
    expect(chart).to_contain_text("Days 8–14")
    assert chart.locator("li rect").first.evaluate("r=>getComputedStyle(r).animationName") == "none"
    assert page.locator("#opOptSelected a.op-jump").first.get_attribute("href").find("lang=en") > 0
    for w in (320, 390, 768, 1440):
        page.locator("#opBody").evaluate("e=>e.scrollTop=0")
        inspect(f"crew-en-dark-{w}", w, 960)
    page.locator("#opOptSettings summary").click()
    form.locator('[name="staff_limit"]').fill("0")
    page.click("#opOptRun")
    expect(page.locator("#opOptNet")).to_contain_text("0.00")
    expect(page.locator("#opOptSchedule")).to_have_count(0)
    expect(page.locator("#opOptProposeBox")).to_have_count(0)
    inspect("empty-portfolio")

    # A later day only covered by Site 1 must not fall back to the three-meter example.
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{url}/decisions?source=opsd&site=industrial1&date=2017-08-02&mode=auto&view=shift&lang=zh")
    page.click("#opTasks")
    page.click("#opPortfolioOpt")
    expect(page.locator("#opOptNet")).to_contain_text("8.04")
    expect(form.locator('[name="date_utc"]')).to_have_value("2017-08-02")
    expect(page.locator("#opSkippedSites")).to_contain_text("工厂 2 (当日无电表记录)、工厂 3 (当日无电表记录)")
    expect(page.locator("#opOptSelected tbody tr")).to_have_count(1)
    expect(page.locator("#opOptSelected a.op-jump")).to_have_attribute(
        "href", re.compile("site=industrial1&date=2017-08-02"))
    expect(page.locator("#opSkippedSites")).to_be_in_viewport()
    inspect("partial-coverage-zh", 390, 844)
    return {"errors": errors, "wrong": wrong}


if __name__ == "__main__":
    run_browser(exercise, "portfolio-opt-browser", __doc__)
