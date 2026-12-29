"""No hindsight, no fabricated inputs and no transfer of estimates into savings claims."""
from copy import deepcopy
import json

from fastapi.testclient import TestClient
import pytest

from apps import opsd, opsd_priorities
from apps.platform import app

SITE = "industrial3"
DAY = "2016-11-29"
METER = "/api/v2/decisions/opsd/" + SITE
ENDPOINT = METER + "/priorities"
QUERY = {"scenario": {"date_utc": DAY}}
TERMS = {"runs": 12, "max_payback_runs": 6, "max_review_hours": 96,
         "costs": {"10": {"upfront_yuan": 6, "per_run_yuan": 0.50},
                   "reserve": {"upfront_yuan": 0, "per_run_yuan": 0}}}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "tasks.sqlite3"))
    with TestClient(app) as session:
        yield session


def indexed(result):
    return {r["key"]: r for r in result["items"]}


@pytest.mark.parametrize("site", ["industrial1", "industrial2", "industrial3"])
@pytest.mark.parametrize("mode", ["auto", "baseline"])
def test_public_examples_match_live_plans_for_all_meters_and_policies(client, site, mode):
    base = "/api/v2/decisions/opsd/" + site
    query = {"scenario": {"date_utc": DAY, "mode": mode}}
    response = client.post(base + "/priorities", json=query)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["cost_source"] == "example" and result["site"] == site
    assert result["forecast_as_of"] == "2016-11-27"
    assert result["reference_dates"] == ["2016-11-22", "2016-11-15", "2016-11-08", "2016-11-01"]
    assert len(result.pop("priority_token")) == 64
    public = client.get(f"/opsd/{site}.2016-11.priorities.json")
    assert public.headers["cache-control"] == "no-store"
    assert public.json()["days"][DAY][mode] == result
    assert set(indexed(result)) == {"5", "10", "20", "reserve", "idle"}
    for key, action in indexed(result).items():
        plan = client.post(base + "/plan", json={**query["scenario"], **action["limits"]}).json()
        assert action["saving_yuan"] == plan["saving_yuan"]
        assert action["saved_kwh"] == plan["saved_kwh"]
        assert action["shifted_kwh"] == plan["shifted_kwh"]
        assert "review_count" not in action
        assert sum(action["risk"]["by_day"]) == action["risk"]["hours"]
        if key == "idle":
            assert "idle" in action["reasons"] and action["rank"] is None
    if site == "industrial3" and mode == "auto":
        assert result["recommended"] == "reserve"
        best = result["items"][0]
        assert best["saving_yuan"] == 3.28 and best["risk"]["by_day"] == [7, 0, 1, 0]
        assert best["risk"]["hours"] == best["risk"]["prior_over_cap"] == 8
        assert best["net_yuan"] == 27.36 and best["payback_runs"] == 3
        large = indexed(result)["20"]
        assert large["risk"]["hours"] == 63 and large["reasons"] == ["risk"]
        assert large["saving_yuan"] == 9.88 and large["net_yuan"] == 106.56
    if site == "industrial2":
        assert result["recommended"] is None


def test_no_future_or_target_day_readings_in_order_evidence_or_token(client, monkeypatch):
    expected = client.post(ENDPOINT, json=QUERY).json()
    raw = json.loads(opsd.site_json(SITE))
    for row in raw["days"]:
        if row["date_utc"] > expected["forecast_as_of"]:
            row.update(hours=[10_000] * 24, estimated=[1] * 24, actual_kwh=240_000)
    monkeypatch.setattr(opsd, "site_json", lambda _: json.dumps(raw).encode())
    assert client.post(ENDPOINT, json=QUERY).json() == expected
    ref = next(r for r in raw["days"] if r["date_utc"] == "2016-11-15")
    ref["hours"][3] += 1
    assert client.post(ENDPOINT, json=QUERY).json()["priority_token"] != expected["priority_token"]
    ref["estimated"][1] = 1
    gap = client.post(ENDPOINT, json=QUERY)
    assert gap.status_code == 409 and gap.json()["detail"] == "estimated_history"


def test_inputs_are_local_and_never_assume_unknown_cost_is_zero(client, tmp_path):
    response = client.post(ENDPOINT, json={**QUERY, "terms": TERMS}).json()
    data = indexed(response)
    assert response["cost_source"] == "entered" and response["recommended"] == "10"
    assert data["10"]["net_yuan"] == 57.96 and data["reserve"]["net_yuan"] == 39.36
    assert data["20"]["net_yuan"] is None and data["20"]["rank"] is None
    empty = client.post(ENDPOINT, json={**QUERY, "terms": {**TERMS, "costs": {}}}).json()
    assert empty["recommended"] is None and all(r["status"] == "incomplete" for r in empty["items"])
    assert not (tmp_path / "tasks.sqlite3").exists()
    assert client.post(ENDPOINT, json=QUERY).json()["cost_source"] == "example"


def test_custom_tariff_limits_and_idle_are_never_silently_relaxed(client):
    params = {"date_utc": DAY, "flex_pct": 12, "block_hours": 8, "idle_kw": 0.5,
              "idle_start": 14, "idle_end": 16, "limit_kw": 250,
              "prices_yuan_per_kwh": [0.1] * 12 + [2] * 12}
    query = {"scenario": params, "custom": True}
    result = client.post(ENDPOINT, json=query).json()
    assert result["price_source"] == "custom" and result["recommended"] is None
    assert set(indexed(result)) == {"custom", "buffered", "5", "10"}
    for item in result["items"]:
        limits = item["limits"]
        assert limits["flex_pct"] <= 12
        for field in ("block_hours", "idle_kw", "idle_start", "idle_end", "limit_kw"):
            assert limits[field] == params[field]
        assert "idle" in item["reasons"]
        plan = client.post(METER + "/plan", json={**params, **limits}).json()
        assert item["saving_yuan"] == plan["saving_yuan"]
    entered = {**TERMS, "costs": {"custom": {"upfront_yuan": 0, "per_run_yuan": 0, "confirm_idle": True}}}
    assert client.post(ENDPOINT, json={**query, "terms": entered}).json()["recommended"] == "custom"
    params["reserve"] = True
    result = client.post(ENDPOINT, json=query).json()
    assert all(row["limits"]["reserve"] for row in result["items"])
    params["limit_kw"] = 1
    none = client.post(ENDPOINT, json=query).json()
    assert none["recommended"] is None and all(row["error"] == "infeasible_limit" for row in none["items"])


def test_flat_prices_history_gaps_and_unavailable_days(client):
    flat = {"scenario": {"date_utc": DAY, "prices_yuan_per_kwh": [0] * 24}}
    result = client.post(ENDPOINT, json=flat).json()
    assert result["recommended"] is None and all(r["saving_yuan"] == 0 for r in result["items"])
    for day, status in [("2016-02-11", 409), ("2017-03-26", 409), ("2030-01-01", 404)]:
        assert client.post(ENDPOINT, json={"scenario": {"date_utc": day}}).status_code == status
    assert client.get("/opsd/industrial3.2019-01.priorities.json").status_code == 404
    assert client.post(ENDPOINT, headers={"Origin": "http://external.test"}, json=QUERY).status_code == 403
    assert client.post(ENDPOINT, content="{}").status_code == 415


@pytest.mark.parametrize("change", [
    {"costs": {"reserve": {"upfront_yuan": 0.001}}},
    {"costs": {"reserve": {"per_run_yuan": -1}}},
    {"costs": {"reserve": {"confirm_idle": "yes"}}},
    {"costs": {"reserve": {"saving_yuan": 100}}},
    {"costs": {"custom": {"upfront_yuan": 1}}},
    {"costs": {"unknown": {}}}, {"runs": 0}, {"runs": True}, {"runs": 10001},
    {"max_payback_runs": -1}, {"max_review_hours": 97}, {"max_review_hours": "50"},
    {"priority_token": "fake"}, {"actual_saving_yuan": 30},
    {"runs_per_month": 32}, {"runs_per_month": 0}, {"runs_per_month": True},
])
def test_reject_foreign_options_untrusted_outcomes_and_unusable_policy(client, change):
    invalid = {**QUERY, "terms": {**TERMS, **change}}
    assert client.post(ENDPOINT, json=invalid).status_code == 422


def test_optional_rank_is_bound_to_plan_and_does_not_replace_savings(client):
    request = {**QUERY, "terms": TERMS}
    result = client.post(ENDPOINT, json=request).json()
    plan = client.post(METER + "/plan", json=QUERY["scenario"]).json()
    selection = {"request": request, "priority_token": result["priority_token"], "key": "10"}
    task = {"action": "调整负荷", "actor": "调度", "owner": "值班员", "reason": "试算",
            "due_date": DAY, "kind": "replay", "plan_token": plan["plan_token"],
            "scenario": QUERY["scenario"], "priority": selection}
    url = METER + "/tasks"
    changed = deepcopy(request)
    changed["terms"]["costs"]["10"]["upfront_yuan"] = 1000
    for patch in ({"key": "reserve"}, {"key": "20"}, {"priority_token": "f" * 64}, {"request": changed}):
        response = client.post(url, json={**task, "priority": {**selection, **patch}})
        assert response.status_code == 409 and response.json()["detail"] == "changed_priority"
    assert client.get(url).json()["items"] == []
    resp = client.post(url, json=task)
    assert resp.status_code == 201, resp.text
    item = resp.json()
    assert item["snapshot"]["priority"] == {**result, "selected": "10"}
    assert item["expected_saving_yuan"] == 5.83 and item["actual_saving_yuan"] is None
    assert client.get(url + "/" + item["id"]).json()["snapshot"] == item["snapshot"]
    assert "priority" not in client.get(url).json()["items"][0]


def test_cannot_attach_ineligible_priority_to_its_own_plan(client):
    data = client.post(ENDPOINT, json=QUERY).json()
    plan = client.post(METER + "/plan", json=QUERY["scenario"]).json()
    assert indexed(data)["10"]["reasons"] == ["risk"]
    with pytest.raises(ValueError, match="changed_priority"):
        opsd_priorities.checked(plan, {"request": QUERY, "priority_token": data["priority_token"], "key": "10"})


def test_policy_can_be_changed_without_treating_examples_as_entered_costs(client):
    query = {**QUERY, "terms": {**TERMS, "costs": "example"}}
    page = client.post(ENDPOINT, json=query).json()
    assert page["cost_source"] == "example" and page["recommended"] == "20"
    assert page["policy"]["max_review_hours"] == 96
    assert indexed(page)["reserve"]["net_yuan"] == 27.36
    assert indexed(page)["idle"]["reasons"] == ["idle"]
    assert client.post(ENDPOINT, json={**QUERY, "terms": {**TERMS, "costs": None}}).status_code == 422


def test_published_comparison_audit_catches_tampered_cash_hours_and_recommendation(client):
    from tools.audit_opsd_priorities import verify_result

    history = {r["date_utc"]: r for r in client.get(METER).json()["days"]}
    plans = client.get(f"/opsd/{SITE}.2016-11.plans.json").json()
    result = client.get(f"/opsd/{SITE}.2016-11.priorities.json").json()["days"][DAY]["auto"]
    args = (SITE, history[DAY], "auto", history, plans)
    verify_result(result, *args)
    false_net = deepcopy(result)
    false_net["items"][0]["net_yuan"] += 0.01
    with pytest.raises(ValueError, match="cash"):
        verify_result(false_net, *args)
    false_risk = deepcopy(result)
    false_risk["items"][0]["risk"]["checks"][0]["ceiling"].clear()
    with pytest.raises(ValueError, match="reference hours"):
        verify_result(false_risk, *args)
    with pytest.raises(ValueError, match="winner"):
        verify_result({**result, "recommended": "20"}, *args)


def test_payback_month_requires_an_explicit_cadence_and_recovery_in_horizon(client):
    query = {**QUERY, "terms": {**TERMS, "costs": "example"}}
    base = client.post(ENDPOINT, json=query).json()
    assert "payback_month" not in indexed(base)["reserve"]
    query["terms"]["runs_per_month"] = 2
    monthly = client.post(ENDPOINT, json=query).json()
    assert indexed(monthly)["reserve"]["payback_runs"] == 3
    assert indexed(monthly)["reserve"]["payback_month"] == 2
    assert indexed(monthly)["10"]["payback_month"] == 1
    assert base["priority_token"] != monthly["priority_token"]
    assert base["recommended"] == monthly["recommended"]
    query["terms"]["runs"] = 2
    short = client.post(ENDPOINT, json=query).json()
    assert "payback_month" not in indexed(short)["reserve"]
    zero = client.post(ENDPOINT, json={**QUERY, "terms": {**TERMS, "runs_per_month": 2}}).json()
    assert "payback_month" not in indexed(zero)["reserve"]
