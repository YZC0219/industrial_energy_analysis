"""Tariff provenance, parity between web entry points and strict read-only inputs."""
from copy import deepcopy
import hashlib
import json

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from apps import opsd, opsd_plans
from apps.platform import app
from domain.energy.opsd_tariff import HEADER, PRICE_COLUMN, read_tariffs
from intelligence.optimization.grid_shift import Limits
from tools.opsd_tariffs import export, hourly_table

API = "/api/v2/decisions/opsd/"
PLAN = API + "industrial3/plan"
DAY = "2016-11-29"


def test_price_snapshot_has_provenance_and_keeps_missing_utc_hours():
    data = opsd_plans.TARIFF.read_bytes()
    assert hashlib.sha256(data).hexdigest() == opsd_plans.TARIFF_SHA256
    rates = read_tariffs(data)
    assert (min(rates), max(rates), len(rates)) == ("2015-11-28", "2017-10-12", 685)
    assert {day: [i for i, x in enumerate(row) if x is None]
            for day, row in rates.items() if None in row} == {
                "2016-03-27": [2, 3], "2017-03-26": [2, 3]}
    assert rates[DAY][:4] == [1.0452, 1.0374, 1.0296, 1.0374]
    for raw in (data + data.splitlines()[1], data.replace(b"1.0452", b"NaN", 1),
                data.replace(b"h08_cny_kwh", b"h00_cny_kwh"), data.replace(b"1.0452", b"-1.0", 1)):
        with pytest.raises(ValueError):
            read_tariffs(raw)


def test_utc_conversion_floor_negative_quotes_and_duplicates(tmp_path):
    frame = pd.DataFrame({"utc_timestamp": ["2016-11-30T00:00:00+01:00",
                                           "2016-11-29T01:00:00+01:00",
                                           "2016-11-29T02:00:00+01:00"],
                          PRICE_COLUMN: [-300., 0, 35.67]})
    table = hourly_table(frame, DAY, DAY)
    assert table.columns.tolist() == HEADER
    assert table.iloc[0, :3].tolist() == [DAY, .78, 1.0582]
    assert pd.isna(table.iloc[0, 3]) and table.iloc[0, -1] == .156
    for stamp in ("2016-11-29T00:00:00+00:00", "2016-11-29T00:01:00+00:00"):
        frame.loc[0, "utc_timestamp"] = stamp
        with pytest.raises(ValueError):
            hourly_table(frame, DAY, DAY)
    src = tmp_path / "raw.csv"
    frame.to_csv(src)
    with pytest.raises(ValueError, match="Expected OPSD"):
        export(src, tmp_path / "derived.csv")
    assert not (tmp_path / "derived.csv").exists()


@pytest.mark.parametrize("site,model,forecast,saving", [
    ("industrial1", "last_week", 780.641, 2.63),
    ("industrial2", "weighted4", 59.2796, .22),
    ("industrial3", "ridge", 1997.721788, 5.83),
])
def test_three_sites_both_models_and_all_static_presets(site, model, forecast, saving):
    client = TestClient(app)
    published = client.get("/opsd/" + site + ".2016-11.plans.json")
    assert published.status_code == 200 and published.headers["cache-control"] == "no-store"
    static = published.json()
    assert static["site"] == site and static["price_source"] == PRICE_COLUMN
    selected = static["days"][DAY]
    assert static["presets"]["idle"]["idle_kw"] == 1
    idle = client.post(API+site+"/plan", json={"date_utc": DAY, **static["presets"]["idle"]}).json()
    assert idle["saved_kwh"] == 3 and idle["limits"]["flex_pct"] == 10
    assert idle["adjusted_kwh"] == selected["auto"]["cases"]["idle"]["adjusted_kwh"]
    for mode in ("auto", "baseline"):
        for pct in (5, 10, 20):
            response = client.post(API+site+"/plan", json={"date_utc": DAY, "flex_pct": pct, "mode": mode})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            p = response.json()
            assert p["site"] == site and p["mode"] == mode and p["forecast_as_of"] == "2016-11-27"
            assert p["model"] == (model if mode == "auto" else "median4")
            assert p["hourly_kwh"] == selected[mode]["hourly_kwh"]
            assert p["prices_yuan_per_kwh"] == selected["prices_yuan_per_kwh"]
            assert p["forecast_kwh"] == pytest.approx(sum(p["hourly_kwh"]), abs=1e-6)
            assert p["forecast_kwh"] == p["adjusted_total_kwh"] and p["saved_kwh"] == 0
            batch = selected[mode]
            for key, value in {**batch["base"], **batch["cases"][str(pct)]}.items():
                assert p[key] == value
            if mode == "auto" and pct == 10:
                assert (p["forecast_kwh"], p["saving_yuan"]) == (forecast, saving)


def test_no_hindsight_only_review_uses_new_readings(monkeypatch):
    args = ("industrial3", DAY, "auto", Limits())
    p = opsd_plans.plan(*args)
    assert p["before_yuan"] == 2228.03 and p["after_yuan"] == 2222.20
    assert p["shifted_kwh"] == 75.376611 and p["review"]["flex"]
    rows = deepcopy(opsd_plans._history(opsd.site_json("industrial3")))
    for day, row in rows.items():
        if day >= DAY:
            row.update(hours=None, actual_kwh=None, status="unavailable")
    monkeypatch.setattr(opsd_plans, "_history", lambda _: rows)
    updated = opsd_plans.plan(*args)
    assert updated == {**p, "review": None, "review_count": None,
                       "comparison": {**p["comparison"], "review_count": None}}


def test_custom_scenarios_are_ephemeral_and_have_no_local_or_p01_dependency(monkeypatch, tmp_path):
    for k in ("ENERGY_DECISIONS_DB", "ENERGY_DIAGNOSTICS_DB", "ENERGY_OUTPUT_DIR"):
        monkeypatch.setenv(k, str(tmp_path/k))
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    client = TestClient(app)
    r = client.post(PLAN, json={"date_utc": DAY, "idle_kw": 5})
    p = r.json()
    assert p["saved_kwh"] == 15 and p["adjusted_total_kwh"] == 1982.721788
    # The intermediate bill rounds to 2,211.46. Both differences reconcile to the cent.
    assert p["idle_saving_yuan"] == 16.57 and p["shift_saving_yuan"] == 5.79
    assert p["saving_yuan"] == 22.36 and p["after_yuan"] == 2205.67
    rates = [0]*24
    flat = client.post(PLAN, json={"date_utc": DAY, "prices_yuan_per_kwh": rates}).json()
    assert flat["price_source"] == "custom" and flat["moves"] == []
    assert flat["saving_yuan"] == flat["before_yuan"] == flat["saved_kwh"] == 0
    assert client.post(PLAN, json={"date_utc": DAY}).json()["saving_yuan"] == 5.83
    assert not list(tmp_path.iterdir())


def test_gap_or_stale_price_cache_does_not_fabricate_prices(tmp_path, monkeypatch):
    client = TestClient(app)
    assert client.post(PLAN, json={"date_utc": DAY}).status_code == 200
    assert client.get("/opsd/industrial3.2016-11.plans.json").status_code == 200
    def check_missing(stamp):
        r = client.post(PLAN, json={"date_utc": stamp})
        assert r.status_code == 409 and r.json()["detail"] == "missing_prices"
        r = client.post(PLAN, json={"date_utc": stamp, "prices_yuan_per_kwh": [1]*24})
        assert r.status_code == 200 and r.json()["shifted_kwh"] == 0
    check_missing("2017-03-26")
    changed = tmp_path / "bad.csv"
    monkeypatch.setattr(opsd_plans, "TARIFF", changed)
    for exists in (False, True):
        if exists:
            changed.write_bytes(b"changed")
        check_missing(DAY)
        assert client.get("/opsd/industrial3.2016-11.plans.json").status_code == 503
        assert client.get(API+"industrial3").status_code == 200


def test_invalid_inputs_and_infeasible_plans():
    client = TestClient(app)
    for wrong in ({"reserve": 1}, {"mode": "ridge"}, {"forecast_kwh": 0}, {"actual_kwh": 1}, {"flex_pct": "1"},
                  {"limit_kw": 0}, {"block_hours": 5}, {"idle_kw": -1}, {"idle_start": 19, "idle_end": 19},
                  {"date_utc": "20161129"}, {"flex_pct": True}, {"flex_pct": 101}, {"idle_kw": 1e-7}):
        assert client.post(PLAN, json={"date_utc": DAY, **wrong}).status_code == 422
    for wrong in ([1]*23, [1]*25, [False]*24, [.12345]*24, [-1]*24, [None]*24, ["1"]*24):
        assert client.post(PLAN, json={"date_utc": DAY, "prices_yuan_per_kwh": wrong}).status_code == 422
    for params, code in [({"idle_kw": 99}, "idle_exceeds_load"), ({"limit_kw": 3}, "infeasible_limit"),
                         ({"date_utc": "2016-02-15"}, "missing_history")]:
        r = client.post(PLAN, json={"date_utc": DAY, **params})
        assert (r.status_code, r.json()["detail"]) == (409, code)
    assert client.post(PLAN, json={"date_utc": "2024-01-01"}).status_code == 404
    assert client.post(API+"P01/plan", json={"date_utc": DAY}).status_code == 422
    assert client.get("/opsd/P01.2016-11.plans.json").status_code == 404
    assert client.get("/opsd/industrial1.2099-05.plans.json").status_code == 404
    assert client.post(PLAN, json={"date_utc": DAY}, headers={"Origin": "https://other.invalid"}).status_code == 403
    assert client.post(PLAN, content="{}").status_code == 415


def test_buffered_plan_has_an_explicit_cost_tradeoff_between_like_for_like_assumptions():
    inputs = {"date_utc": DAY, "reserve": True}
    r = TestClient(app).post(PLAN, json=inputs)
    assert r.status_code == 200
    plan = r.json()
    assert plan["saving_yuan"] == 3.28 and plan["shifted_kwh"] == 46.825
    assert plan["review_count"] == 11 and plan["review"]["flex"] == []
    assert plan["comparison"] == {"saving_yuan": 5.83, "shifted_kwh": 75.376611, "review_count": 21}
    case = json.loads(opsd_plans.monthly_plans("industrial3")["2016-11"])["days"][DAY]["auto"]["cases"]["reserve"]
    assert all(plan[k] == v for k, v in case.items())


def test_audit_rejects_invented_savings_wrong_hour_and_silently_dropped_day():
    from tools.audit_opsd_plans import audit, load_calendar

    site = "industrial3"
    meters = json.loads(opsd.site_json(site))
    archive = load_calendar(meters)
    assert audit(meters, archive) == {
        "eligible_days": 423, "review_days": 415, "checked_cases": 3430,
        "10_hours_to_review": 5217, "reserve_hours_to_review": 2731,
        "10_days_without_flags": 0, "reserve_days_without_flags": 55,
        "10_scenario_cents": 189516, "reserve_scenario_cents": 101333,
    }
    stamp = next(k for k, v in archive["days"].items() if "error" not in v)
    original = archive["days"][stamp]
    case = original["baseline"]["cases"]["10"]
    case["saving_yuan"] += .01
    with pytest.raises(ValueError, match="Bill"):
        audit(meters, archive)
    original["prices_yuan_per_kwh"][0] += .01
    with pytest.raises(ValueError, match="tariff"):
        audit(meters, archive)
    archive["days"][stamp] = {"error": "missing_history"}
    with pytest.raises(ValueError, match="availability"):
        audit(meters, archive)


def test_corrupt_meter_cannot_be_bypassed_with_manual_rates(tmp_path, monkeypatch):
    client = TestClient(app)
    params = {"date_utc": DAY, "prices_yuan_per_kwh": [1] * 24}
    assert client.post(PLAN, json=params).status_code == 200
    bad = tmp_path / "different-meter.csv"
    bad.write_bytes(b"unexpected")
    monkeypatch.setattr(opsd, "SNAPSHOT", bad)
    assert client.post(PLAN, json=params).status_code == 503
    assert client.get("/opsd/industrial3.2016-11.plans.json").status_code == 503
