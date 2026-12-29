"""Exercise the local workflow using disposable task databases and synthetic field data."""
from datetime import date, timedelta
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from apps import opsd_periods, opsd_tasks
from apps.platform import app
from tools.verify_opsd_periods_browser import POST, SITE, readings

ROOT = "/api/v2/decisions/opsd"
TOTALS = ROOT + "/portfolio/summary"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "tasks.sqlite3"))
    monkeypatch.setattr(opsd_tasks, "today", lambda: date(2026, 2, 1))
    with TestClient(app) as c:
        yield c


def post(client, path, status=200, **body):
    res = client.post(path, json=body)
    assert res.status_code == status, res.text[:500]
    return res.json()


def assignment(client, site=SITE, *, window=7, day="2016-11-29", field=True, start=None):
    scenario = {"date_utc": day}
    proposal = post(client, f"{ROOT}/{site}/plan", **scenario)
    data = dict(scenario=scenario, plan_token=proposal["plan_token"], window_days=window,
                owner="Team 1", actor="Test", action="Shift", reason="Peak load",
                due_date="2025-02-20", kind="replay")
    if field:
        baseline = readings(site, start=start, days=1 if window == 1 else 28)
        if window == 1:
            baseline.pop("drivers")
        data.update(kind="field", baseline=baseline)
    return data


def path(task):
    return f"{ROOT}/{task['site']}/tasks/{task['id']}"


def event(client, task, operation, status=200, **kw):
    return post(client, path(task)+"/events", status, operation=operation, actor="Test",
                revision=task["revision"], note="Meter and schedule checked", **kw)


def implement(client, site=SITE, **options):
    data = assignment(client, site, **options)
    task = post(client, f"{ROOT}/{site}/tasks", 201, **data)
    started = event(client, task, "start")
    proof = dict(implemented_on="2025-02-04", execution_ref="test-implementation")
    return event(client, started, "implement", **(proof if data["kind"] == "field" else {}))


def preview(client, task, status=200, **kw):
    return post(client, path(task)+"/review", status, revision=task["revision"], **kw)


def finish(client, task, evidence, comparable=True, status=200):
    info = preview(client, task, after=evidence)
    return event(client, task, "review", status, review_token=info["review_token"],
                 after=evidence, comparable=comparable)


@pytest.mark.parametrize("n,delta", [(7, 1), (14, 0), (28, -2)])
def test_signed_correction_snapshot_and_confirmation(client, n, delta):
    task = implement(client, window=n)
    frozen = task["snapshot"]["baseline"]
    assert len(frozen["days"]) == 28 and frozen["model"]["trained_through"] == "2025-02-02"
    data = readings(days=n, after=True, saving=delta)
    proposal = preview(client, task, after=data)
    assert proposal["review"]["actual_saving_yuan"] is task["actual_saved_kwh"] is None
    assert proposal["review"]["adjusted_difference_yuan"] == n*delta*30
    assert client.get(TOTALS).json()["totals"]["pending"] == 1
    changed = readings(days=n, after=True, saving=delta, temp=22)
    assert event(client, task, "review", 409, after=changed, comparable=True,
                 review_token=proposal["review_token"])["detail"] == "changed_review"
    closed = finish(client, task, data)
    assert closed["actual_saved_kwh"] == n*delta*24
    assert closed["actual_saving_yuan"] == n*delta*30
    assert closed["expected_saving_yuan"] == 5.83
    assert client.get(path(task)).json()["snapshot"]["baseline"] == frozen
    report = client.get(TOTALS).json()
    assert report["totals"]["multi_day"]["actual_saving_yuan"] == n*delta*30
    assert report["totals"]["expected_saving_yuan"] == 5.83
    assert len(report["days"]) == n


def test_evidence_requirements_and_low_confidence_close_without_credit(client):
    body = assignment(client)
    api = f"{ROOT}/{SITE}/tasks"
    for bad in (0, 8, 28.0, "14", True):
        post(client, api, 422, **{**body, "window_days": bad})
    body["baseline"].pop("drivers")
    assert post(client, api, 422, **body)["detail"] == "need_drivers"
    task = implement(client)
    for params, issue in [({"days": 14}, "window_length"), ({"unit":"kg"}, "production_unit"),
                          ({"start":date(2025, 2, 4)}, "changeover_in_window")]:
        evidence = readings(after=True, **{"days":7, **params})
        assert preview(client, task, 422, after=evidence)["detail"] == issue
    outside = readings(after=True, days=7, production=30)
    assert finish(client, task, outside, status=409)["detail"] == "unreliable_adjustment"
    closed = finish(client, task, outside, comparable=False)
    assert closed["actual_saving_yuan"] is None and closed["status"] == "reviewed"
    assert closed["events"][-1]["review"]["issues"] == ["production_range"]
    totals = client.get(TOTALS).json()["totals"]
    assert totals["uncredited"] == 1 and totals["confirmed"]["actual_saving_yuan"] is None


def test_portfolio_includes_only_selected_meter_days_and_scopes(client, monkeypatch):
    assert client.get(TOTALS).json()["totals"]["confirmed"]["actual_saving_yuan"] is None
    assert client.get(TOTALS + "?start=2025-02-11&end=2025-02-10").status_code == 422
    for site, delta in (("industrial1", 2), ("industrial2", -1)):
        finish(client, implement(client, site), readings(site, after=True, days=7, saving=delta))
    finish(client, implement(client), readings(after=True, days=7), comparable=False)
    pending = implement(client, start=date(2024, 12, 30))
    event(client, implement(client, start=date(2024, 12, 2)), "cancel")
    data = client.get(TOTALS+"?start=2025-02-11&end=2025-02-12").json()
    totals = data["totals"]
    assert len(data["days"]) == 4 and all(d["window_days"] == 7 for d in data["days"])
    assert [row["confirmed"]["actual_saving_yuan"] for row in data["items"]] == [120, -60, None]
    assert (totals["pending"], totals["uncredited"], totals["cancelled"]) == (1, 1, 1)
    assert totals["confirmed"]["actual_saving_yuan"] == 60
    assert totals["confirmed"]["actual_saved_kwh"] == 48
    assert totals["confirmed"]["meter_days"] == 4
    assert totals["confirmed"]["tasks"] == 2
    assert totals["field_tasks"] == 4
    assert totals["expected_saving_yuan"] == 2.63 + 0.22 + 5.83 * 2
    assert totals["single_day"]["actual_saving_yuan"] is None
    assert all(k not in json.dumps(data) for k in ("source", "actor", "evidence", "owner", "snapshot"))
    before = client.get(TOTALS+"?end=2025-02-09").json()
    assert not before["days"] and before["totals"]["expected_saving_yuan"] == totals["expected_saving_yuan"]
    assert client.get(TOTALS+"?start=2025-02-16").json()["totals"]["confirmed"]["meter_days"] == 2
    monkeypatch.setenv("ENERGY_DECISIONS_SITE", "unrelated")
    assert client.get(TOTALS).json()["totals"]["field_tasks"] == 0
    assert client.get(path(pending)).status_code == 404


def test_existing_single_day_and_partial_overlap_rolls_back_all_claims(client):
    old = implement(client, window=1, start=date(2025, 1, 12))  # Sunday, same weekday as Feb 16
    evidence = readings(days=1, start=POST + timedelta(days=6), price=1)
    evidence.pop("drivers")
    # A task recorded by the previous release has no window_days field.
    with sqlite3.connect(opsd_tasks.ledger(SITE).path) as db:
        db.execute("UPDATE decision_tasks SET payload=json_remove(payload,'$.window_days')")
    actual = finish(client, old, evidence)["actual_saving_yuan"]
    assert actual == 0
    new = implement(client)
    overlap = readings(days=7, after=True)
    assert finish(client, new, overlap, status=409)["detail"] == "review_day_used"
    assert client.get(path(new)).json()["status"] == "implemented"
    earlier = readings(days=7, after=True, start=POST-timedelta(days=1))
    finish(client, new, earlier)
    totals = client.get(TOTALS).json()["totals"]
    assert totals["single_day"]["actual_saving_yuan"] == 0
    assert totals["single_day"]["production_effect_yuan"] is None
    assert totals["multi_day"]["actual_saving_yuan"] == 210
    assert totals["confirmed"]["meter_days"] == 8
    assert totals["confirmed"]["actual_saving_yuan"] == 210


def test_downloadable_templates_check_boundaries_and_match_parser(client):
    meter = f"{ROOT}/{SITE}/"
    for kind, count in (("measurement", 24), ("drivers", 1)):
        url = meter + kind + ".csv"
        for n in (7, 14, 28, 56, 84):
            r = client.get(url + f"?days={n}&start=2024-02-27")
            assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
            rows = r.content.decode("utf-8-sig").splitlines()
            assert len(rows) == count * n + 1
            assert "2024-02-29" in rows[2 * count + 1]
        for query in ("?days=8", "?days=14&start=9999-12-31", "?start=2025-02-29"):
            assert client.get(url + query).status_code == 422


@pytest.mark.parametrize("site,start,basis", [
    ("industrial1", "2016-12-01", "unavailable"),
    ("industrial2", "2016-12-01", "unavailable"),
    (SITE, "2016-03-12", "machine_proxy"),
])
def test_public_windows_match_saved_replay_without_any_field_claim(client, site, start, basis, monkeypatch):
    periods = client.get(f"/opsd/{site}.reviews.json").json()
    assert periods["production_basis"] == basis
    for n in (7, 14, 28):
        task = implement(client, site, day=start, field=False, window=n)
        info = preview(client, task)
        result = info["review"]
        row = periods["days"][start]["periods"][str(n)]
        assert row["end"] == result["after"]["date_utc"]
        assert row["issues"] == result["issues"]
        assert row["observed_kwh"] == result["observed_kwh"]
        assert row["reference_kwh"] == result["baseline_kwh"]
        assert row["adjusted_difference_kwh"] == result["adjusted_difference_kwh"]
        for key in ("corrected_baseline_kwh", "production_effect_kwh", "weather_effect_kwh",
                    "mean_gap_kwh", "within_error"):
            assert row.get(key) == result.get(key)
        if not row["issues"]:
            assert periods["days"][start]["holdout_mae_kwh"] == task["snapshot"]["baseline"]["model"]["holdout_mae_kwh"]
        if basis == "unavailable":
            assert result["production_effect_yuan"] is None
            assert all(d["production_effect_kwh"] is None for d in result["daily"])
        assert result["production_basis"] == basis
        assert (result["daily"][0]["production"] is None) == (basis == "unavailable")
        if site == SITE and n == 7:
            assert row["adjusted_difference_kwh"] == 562.192437
            assert row["mean_gap_kwh"] == 80.313205 and row["within_error"] is True
            assert periods["days"][start]["holdout_mae_kwh"] == 108.312791
        if site == SITE and n == 14:
            assert row["mean_gap_kwh"] == 111.063626 and row["within_error"] is False
        if site == SITE and n == 28:
            assert row["issues"] and row["adjusted_difference_kwh"] is None
            assert "within_error" not in row
        event(client, task, "review", 422, comparable=True, review_token=info["review_token"])
        final = event(client, task, "review", review_token=info["review_token"])
        assert final["actual_saving_yuan"] is None
    totals = client.get(TOTALS).json()["totals"]
    assert totals["rehearsals"] == 3 and not totals["field_tasks"]
    assert totals["expected_saving_yuan"] is totals["confirmed"]["actual_saving_yuan"] is None
    monkeypatch.setattr(opsd_periods, "WEATHER", opsd_periods.opsd.CONTEXT)
    assert client.get(f"/opsd/{site}.reviews.json").status_code == 503
    assert client.get(path(task)).json() == final  # snapshots survive missing source files


def test_unavailable_window_never_shortened_or_backfilled(client):
    data = assignment(client, "industrial1", window=28, day="2016-03-12", field=False)
    assert post(client, f"{ROOT}/industrial1/tasks", 409, **data)["detail"] == "no_window"
    assert client.get(f"{ROOT}/industrial1/tasks").json()["items"] == []


def test_two_writers_cannot_split_overlapping_windows(client):
    from concurrent.futures import ThreadPoolExecutor

    tasks = [implement(client), implement(client, start=date(2024, 12, 30))]
    jobs = []
    for i, task in enumerate(tasks):
        after = readings(days=7, after=True, start=POST+timedelta(days=6*i))
        previewed = preview(client, task, after=after)
        jobs.append((path(task)+"/events", dict(actor="A", note="checked", operation="review",
                    revision=task["revision"], after=after, comparable=True,
                    review_token=previewed["review_token"])))
    with ThreadPoolExecutor(max_workers=2) as writers:
        responses = list(writers.map(lambda job: client.post(job[0], json=job[1]), jobs))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert next(r for r in responses if r.status_code==409).json()["detail"] == "review_day_used"
    summary = client.get(TOTALS).json()
    assert summary["totals"]["confirmed"]["meter_days"] == 7
    assert summary["totals"]["pending"] == 1
    assert summary["totals"]["confirmed"]["actual_saving_yuan"] == 210
    with sqlite3.connect(opsd_tasks.ledger(SITE).path) as db:
        claims = set(db.execute("SELECT task_id,day FROM decision_review_days"))
    assert claims == {(r["task_id"], r["date_utc"]) for r in summary["days"]}


def test_correction_does_not_turn_into_gross_bill_savings(client):
    # Higher output and a cheaper tariff can hide a worse result.
    task = implement(client)
    reviewed = finish(client, task, readings(days=7, after=True, saving=-1))
    actual = reviewed["events"][-1]["review"]
    assert actual["bill_difference_yuan"] == 1794
    assert actual["price_effect_yuan"] == 5319
    assert actual["production_effect_yuan"] == -1395
    assert actual["weather_effect_yuan"] == -1920
    assert actual["actual_saving_yuan"] == -210
    one = client.get(TOTALS+"?start=2025-02-13&end=2025-02-13").json()
    row = one["totals"]["multi_day"]
    assert row["meter_days"] == 1 and row["actual_saving_yuan"] == -30
    assert row["bill_difference_yuan"] == sum(row[k+"_yuan"] for k in (
        "price_effect", "production_effect", "weather_effect", "actual_saving"))


def test_missing_context_disables_proxy_without_downgrading_to_weather_only(client, tmp_path, monkeypatch):
    bad = tmp_path / "bad-meter-context.csv"
    bad.write_bytes(b"")
    monkeypatch.setattr(opsd_periods.opsd, "CONTEXT", bad)
    assert client.get(f"/opsd/{SITE}.reviews.json").status_code == 503
    assert client.get("/opsd/industrial1.reviews.json").status_code == 200


def test_priority_is_frozen_but_never_multiplied_into_verified_portfolio(client):
    data = assignment(client, window=7)
    request = {"scenario": data["scenario"], "terms": {
        "runs": 12, "max_review_hours": 96, "max_payback_runs": 6,
        "costs": {"10": {"upfront_yuan": 6, "per_run_yuan": 0.5}},
    }}
    ranked = post(client, f"{ROOT}/{SITE}/priorities", **request)
    assert ranked["recommended"] == "10" and ranked["items"][0]["net_yuan"] == 57.96
    data["priority"] = {"key": "10", "request": request, "priority_token": ranked["priority_token"]}
    task = post(client, f"{ROOT}/{SITE}/tasks", 201, **data)
    started = event(client, task, "start")
    done = event(client, started, "implement", implemented_on="2025-02-04", execution_ref="test-shift")
    closed = finish(client, done, readings(days=7, after=True, saving=-1))
    assert closed["snapshot"]["priority"] == {**ranked, "selected": "10"}
    report = client.get(TOTALS).json()
    assert report["totals"]["expected_saving_yuan"] == 5.83
    assert report["totals"]["confirmed"]["actual_saving_yuan"] == -210
    assert "priority" not in json.dumps(report) and "upfront_yuan" not in json.dumps(report)
