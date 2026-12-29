"""End-to-end checks for the read-only, published industrial meter sample."""
from collections import Counter
from datetime import date, timedelta
import json
from statistics import median

from fastapi.testclient import TestClient
import pytest

from apps import opsd
from apps.platform import app
from tools.audit_opsd_periods import audit as audit_periods
from tools.audit_opsd_priorities import audit as audit_priorities
from tools.export_opsd_page import ASSETS, export

API = "/api/v2/decisions/opsd/"
SITES = {
    "industrial1": (685, 683, 655, 627, 36, 12, 132.006, 103.864),
    "industrial2": (471, 469, 441, 413, 20, 7, 9.600, 9.941),
    "industrial3": (480, 477, 449, 421, 12, 20, 276.781, 307.038),
}


@pytest.mark.parametrize("site", SITES)
def test_replay_every_forecast_and_flag(site):
    response = TestClient(app).get(API + site)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload["meter"] == f"DE_KN_{site}_grid_import"
    assert (payload["unit"], payload["time_zone"]) == ("kWh", "UTC")
    days, summary = payload["days"], payload["summary"]
    keys = ("valid_days", "scored_days", "screened_days", "high_days", "low_days",
            "mae_kwh", "last_week_mae_kwh")
    assert (len(days), *(summary[k] for k in keys)) == SITES[site]
    counts = Counter(d["status"] for d in days)
    assert counts["high"] == summary["high_days"] and counts["low"] == summary["low_days"]
    first = date.fromisoformat(days[0]["date_utc"])
    for i, row in enumerate(days):
        day = date.fromisoformat(row["date_utc"])
        assert day == first + timedelta(days=i)
        cutoff = date.fromisoformat(row["forecast_as_of"])
        assert cutoff.weekday() == 6 and 1 <= (day-cutoff).days <= 7
        assert len(row["estimated"]) == 24 and all(0 <= n <= 60 for n in row["estimated"])
        prior = [days[i-n]["actual_kwh"] for n in (7, 14, 21, 28) if i >= n]
        if len(prior) < 4 or None in prior:
            assert row["forecast_kwh"] is None
        else:
            assert row["forecast_kwh"] == pytest.approx(median(prior))
        if row["actual_kwh"] is None:
            assert row["status"] == "unavailable" and row["hours"] is None
            assert row["error_kwh"] is None and row["week_change"] is None
            assert any(row["quality"].values())
            continue
        assert len(row["hours"]) == 24
        assert sum(row["hours"]) == pytest.approx(row["actual_kwh"])
        if row["week_change"] is not None:
            change = row["week_change"]
            assert change["daily_delta_kwh"] == pytest.approx(row["actual_kwh"] - row["last_week_kwh"])
            shifts = [round(a - b, 3) for a, b in zip(row["hours"], days[i-7]["hours"])]
            assert shifts[change["hour"]] == max(shifts, key=abs) == change["delta_kwh"]
        if row["forecast_kwh"] is None:
            assert row["status"] == "insufficient_history"
            continue
        error = round(row["actual_kwh"] - row["forecast_kwh"], 6)
        assert row["error_kwh"] == error
        history = sorted(abs(x["error_kwh"]) for x in days[max(0, i-56):i]
                         if x["error_kwh"] is not None)
        if len(history) < 28:
            assert row["limit_kwh"] is None and row["status"] == "calibrating"
        else:
            rank, fraction = divmod((len(history)-1) * 95, 100)
            limit = history[rank] + (history[rank+1]-history[rank])*fraction/100
            assert row["limit_kwh"] == pytest.approx(limit, abs=1e-6)
            status = "high" if error > limit else "low" if error < -limit else "normal"
            assert row["status"] == status


def test_no_site_fallthrough_or_task_writes(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path / "no-csv"))
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "ledger.sqlite"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_DB", str(tmp_path / "feedback.sqlite"))
    client = TestClient(app)
    assert client.get(API + "industrial1").status_code == 200
    assert client.get(API + "W05").status_code == 422
    assert client.get(API + "industrial3_pv").status_code == 422
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        rejected = client.request(method, API + "industrial1", json={})
        assert rejected.status_code == 405 and rejected.headers["allow"] == "GET"
    assert not list(tmp_path.iterdir())
    page = client.get("/decisions?source=opsd")
    assert "本地工厂" in page.text and "模拟工厂" not in page.text
    assert len(client.get("/openapi.json").json()["paths"]) == 33
    assert list(client.get("/decisions/openapi.json").json()["paths"][API+"{site}"]) == ["get"]


def test_missing_or_changed_snapshot_never_reuses_cache(monkeypatch, tmp_path):
    client = TestClient(app)
    assert client.get(API + "industrial1").status_code == 200
    snapshot = tmp_path / "fake.csv"
    monkeypatch.setattr(opsd, "SNAPSHOT", snapshot)
    assert client.get(API + "industrial1").status_code == 503
    snapshot.write_bytes(b"bad")
    result = client.get(API + "industrial1")
    assert result.status_code == 503 and str(tmp_path) not in result.text
    assert client.get("/decisions").status_code == 200


def test_public_export_is_identical_to_api_and_contains_no_plant_data(tmp_path):
    target = tmp_path / "opsd"
    export(target)
    client = TestClient(app)
    files = {"index.html", *ASSETS, *(site + ".json" for site in SITES)}
    for site in SITES:
        reviews = site + ".reviews.json"
        files.add(reviews)
        periods = (target / reviews).read_bytes()
        assert periods == client.get("/opsd/" + reviews).content
        assert len(periods) < 300_000
        assert set(json.loads(periods)) == {"site", "days", "baseline_days", "production_basis"}
        assert not any(k in periods for k in (b"task_id", b"source", b"actual_saving", b"driver_source"))
        raw = (target / (site+".json")).read_bytes()
        for month in {row["date_utc"][:7] for row in json.loads(raw)["days"]}:
            priority_name = f"{site}.{month}.priorities.json"
            files.add(priority_name)
            priorities = (target / priority_name).read_bytes()
            assert len(priorities) < 300_000
            assert priorities == client.get("/opsd/" + priority_name).content
            assert not any(k in priorities for k in (b"token", b"owner", b"task_id", b"actual_saving", b"entered"))
            name = f"{site}.{month}.plans.json"
            files.add(name)
            plans = (target / name).read_bytes()
            assert len(plans) < 300_000
            assert all(day.startswith(month + "-") for day in json.loads(plans)["days"])
            assert plans == client.get("/opsd/" + name).content
            assert set(json.loads(plans)) == {"site", "month", "price_source", "days", "presets"}
        assert raw == client.get(API + site).content
        assert not {"tasks", "token", "actor", "workshop"} & json.loads(raw).keys()
    ranks = audit_priorities(target)
    assert [(ranks[s]["comparisons"], ranks[s]["feasible"], ranks[s]["with_choice"]) for s in sorted(SITES)] == [
        (940, 4700, 404), (705, 3411, 0), (686, 3430, 520),
    ]
    checked = audit_periods(target)
    assert [(checked[s]["windows"], checked[s]["adjusted"]) for s in sorted(SITES)] == [
        (1381, 287), (1274, 53), (957, 89)
    ]
    assert {f.name for f in target.iterdir()} == files
    for name in ASSETS:
        assert client.get("/decisions/"+name).content == (target/name).read_bytes()
    with pytest.raises(FileExistsError):
        export(target)
