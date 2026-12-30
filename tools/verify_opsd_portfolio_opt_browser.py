"""Playwright browser acceptance for cross-plant portfolio optimization, frontier, editor & CSV export."""
from __future__ import annotations

import csv
import json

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

    # 1b. Submit German 3-site portfolio -> approve -> one-click atomic dispatch -> verify execution tracker!
    page.click("#opOptProposeBox summary")
    page.fill('#opOptProposeForm [name="title"]', "德国三厂组合一键下发验收")
    page.fill('#opOptProposeForm [name="actor"]', "能源经理")
    page.fill('#opOptProposeForm [name="rationale"]', "2016-11-29 三厂最优组合，预算 15 元内优选工厂 1 与 3")
    page.click("#opOptProposeBtn")
    expect(page.locator("#opOptProposals")).to_contain_text("德国三厂组合一键下发验收")
    expect(page.locator("#opOptProposals")).to_contain_text("待审批 · v1")
    opsd_card = page.locator('.op-prop-card', has_text="德国三厂组合一键下发验收")
    opsd_card.locator('.op-prop-form [name="actor"]').fill("分管副总")
    opsd_card.locator('.op-prop-form [name="note"]').fill("批准并下发各厂演练")
    opsd_card.locator('.op-prop-form button[value="approve"]').click()
    expect(opsd_card).to_contain_text("已批准 · v2")
    opsd_card.locator('.op-dispatch-box summary').click()
    opsd_card.locator('.op-dispatch-form [name="owner"]').fill("跨厂节能班组")
    opsd_card.locator('.op-dispatch-form [name="actor"]').fill("调度值长")
    opsd_card.locator('.op-dispatch-form button[type="submit"]').click()
    expect(opsd_card).to_contain_text("已下发 · v3")
    expect(opsd_card.locator(".op-exec-box")).to_be_visible()
    expect(opsd_card.locator(".op-exec-box")).to_contain_text("执行追踪 · 2/2")
    assert opsd_card.locator(".op-exec-row").count() == 2
    assert opsd_card.locator(".op-exec-row a.op-jump").count() == 2
    inspect("opsd-dispatched-desktop")
    inspect("opsd-dispatched-mobile", 390, 844)

    # 2. Click frontier pill (budget 7.5 = 50% of 15) -> picks Site 3 (27.36)
    page.click('[data-frontier-budget="7.5"]')
    expect(page.locator("#opOptNet")).to_contain_text("27.36")
    assert page.locator("#opOptSelected tbody tr").count() == 1
    page.click("#opOptAll summary")
    assert "预算不足" in page.inner_text("#opOptCandidates")
    inspect("opsd-frontier-mobile", 390, 844)
    inspect("opsd-frontier-compact", 320, 720)

    # 3. Switch to CNY 100k multi-plant demo -> exact 154,500.00 net, 97,000.00 upfront, 8/8 staff
    page.click("#opOptModeCustom")
    expect(page.locator("#opOptNet")).to_contain_text("154,500.00")
    expect(page.locator("#opOptBudget")).to_contain_text("97,000.00")
    expect(page.locator("#opOptStaff")).to_have_text("8 / 8")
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
    assert len(snap["portfolio_token"]) == 64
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

    return {"errors": errors, "wrong": wrong}


if __name__ == "__main__":
    run_browser(exercise, "portfolio-opt-browser", __doc__)
