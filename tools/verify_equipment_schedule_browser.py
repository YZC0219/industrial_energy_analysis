"""Exercise the equipment tab on a private decision server."""
from tools.verify_decision_browser import run_browser


def exercise(page, url, folder):
    errors, network = [], []
    endpoint = url + "/api/v2/decisions/equipment-schedule"
    expecting_conflict = False

    def console(message):
        if message.type != "error":
            return
        if (expecting_conflict and message.location["url"] == endpoint + "/simulate"
                and message.text.startswith("Failed to load resource: the server responded with a status of 422")
                and not network):
            network.append(message.text)
        else:
            errors.append(message.text)

    def unexpected(response):
        if response.status >= 400 and not (expecting_conflict and response.status == 422
                                           and response.url == endpoint + "/simulate"):
            errors.append(f"{response.status} {response.url}")

    page.on("console", console)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", unexpected)
    page.emulate_media(reduced_motion="reduce")
    page.goto(url + "/decisions")
    with page.expect_response(endpoint + "/demo") as demo:
        page.click('[data-tab="equipment"]')
    assert demo.value.ok
    assert page.input_value('[name="site_limit_kw"]') == "320"
    assert page.locator(".eq-card").count() == 2
    assert "仅试算不控制现场设备" in page.inner_text(".eq-form")
    rate = page.locator('[name="heat.min_rate"]')
    hours = page.locator('[name="heat.maintenance_hours"]')
    run = page.get_by_role("button", name="试算设备排程")
    alert = page.locator('.eq-form [role="alert"]')
    rows = page.locator("#body tbody tr")

    def simulate(status=200):
        with page.expect_response(endpoint + "/simulate") as event:
            run.click()
        response = event.value
        assert response.request.method == "POST"
        assert response.status == status, response.text()
        if status == 200:
            page.locator(".eq-summary").wait_for()
            assert rows.count() == 24
            assert response.json()["assumptions"] in page.inner_text("#body")
            assert page.locator(".eq-summary strong").count() == 4
        return response

    simulate()
    rate.fill("5")
    page.fill('[name="heat.min_down"]', "4")
    hours.fill("0,1,5")
    assert not rows.count()
    response = simulate()
    heat = next(e for e in response.request.post_data_json["equipment"] if e["id"] == "heat")
    assert (heat["min_rate"], heat["min_down"], heat["maintenance_hours"]) == (5, 4, [0, 1, 5])
    for h in (0, 1, 5):
        assert rows.nth(h).locator(".eq-maint").count() == 2
    assert "开机" in rows.nth(8).inner_text()

    widths = [1440, 768, 390]
    for theme in ("light", "dark"):
        if theme == "dark":
            page.click("#theme")
            assert page.get_attribute("html", "data-theme") == theme
        for width in widths:
            page.set_viewport_size({"width": width, "height": 960})
            assert page.evaluate("""() => [document.documentElement, document.querySelector('#detail'),
                ...document.querySelectorAll('button,select,h1,h2')].every(el =>
                !el.clientWidth || el.scrollWidth <= el.clientWidth)"""), (theme, width)
            page.locator(".eq-form").screenshot(path=folder / f"{theme}-{width}.png")
            page.locator(".eq-summary").screenshot(path=folder / f"summary-{theme}-{width}.png")

    hours.fill("1.5")
    run.click()
    alert.wait_for()
    assert "整数" in alert.inner_text() and hours.evaluate("el=>el===document.activeElement")
    hours.fill("8")
    expecting_conflict = True
    conflict = simulate(422)
    alert.wait_for()
    assert conflict.json()["detail"] in alert.inner_text()
    expecting_conflict = False
    page.get_by_role("button", name="重置示例").click()
    page.wait_for_function("""() => document.querySelector('[name="heat.min_rate"]')?.value === '0'""")
    assert not alert.is_visible() and hours.input_value() == ""
    simulate()
    assert not errors, errors
    return dict(widths=widths, themes=["light", "dark"], errors=errors,
                expected_422=conflict.json()["detail"], chromium_network_log=network)


if __name__ == "__main__":
    run_browser(exercise, "equipment-browser", __doc__)
