"""Playwright browser acceptance for cross-plant investment portfolio optimization."""
from __future__ import annotations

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
    assert "不控制现场设备" in page.inner_text("#opOptResult")
    inspect("opsd-zh-desktop")

    # 2. Tighten budget from 15 to 8 -> automatically picks Site 3 (27.36) over Site 1 (10.44)
    page.fill('#opOptForm [name="budget_yuan"]', "8")
    page.click("#opOptRun")
    expect(page.locator("#opOptNet")).to_contain_text("27.36")
    assert page.locator("#opOptSelected tbody tr").count() == 1
    page.click("#opOptAll summary")
    assert "预算不足" in page.inner_text("#opOptCandidates")
    inspect("opsd-tight-mobile", 390, 844)
    inspect("opsd-tight-compact", 320, 720)

    # 3. Switch to CNY 100k multi-plant enterprise demo -> exact 154,500.00 net, 97,000.00 upfront, 8/8 staff
    page.click("#opOptModeCustom")
    expect(page.locator("#opOptNet")).to_contain_text("154,500.00")
    expect(page.locator("#opOptBudget")).to_contain_text("97,000.00")
    expect(page.locator("#opOptStaff")).to_have_text("8 / 8")
    assert page.locator("#opOptSelected tbody tr").count() == 4
    inspect("enterprise-100k-desktop", 1440, 960)

    # 4. English + dark theme check
    page.click("#opClose")
    page.click("#theme")
    page.click("#language")
    page.click("#opTasks")
    page.click("#opPortfolioOpt")
    expect(page.locator("#opOptNet")).to_contain_text("37.80")
    assert "no device control" in page.inner_text("#opOptResult").lower()
    inspect("opsd-en-dark", 1440, 960)
    inspect("opsd-en-dark-mobile", 390, 844)

    return {"errors": errors, "wrong": wrong}


if __name__ == "__main__":
    run_browser(exercise, "portfolio-opt-browser", __doc__)
