import copy
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
import numpy as np
from fastapi.testclient import TestClient
from governance.semantic.catalog import catalog, metric, query
from intelligence.optimization.equipment_schedule import optimize_equipment, demo_inputs
from pipelines.streaming.alert_outbox import Outbox
from pipelines.streaming.alert_quarantine import Quarantine, persist_or_quarantine
from apps.api.app import app

ROOT = Path(__file__).resolve().parents[1]


def test_all_analytical_definitions_and_api(monkeypatch):
    c = catalog()
    assert len([m for m in c["metrics"] if m["aggregation"] == "sql_result"]) == 29
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(ROOT / "tests/baseline"))
    client = TestClient(app)
    for entry in c["queries"]:
        response = client.get("/api/v1/semantic/metrics/analysis_" + entry["id"])
        assert response.status_code == 200
        assert response.json()["rows"] == query(entry["id"], ROOT / "tests/baseline")["rows"]
    assert client.get("/api/v1/semantic/metrics/analysis_Q03?workshop_code=W01").status_code == 422


def test_semantic_schema_drift_and_nonfinite_rejected(tmp_path):
    entry = next(q for q in catalog()["queries"] if q["id"] == "Q01")
    path = tmp_path / entry["artifact"]
    path.write_text("wrong\n1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        query("Q01", tmp_path)
    import csv
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow([c["name"] for c in entry["columns"]])
        writer.writerow(["nan"] * len(entry["columns"]))
    with pytest.raises(ValueError):
        query("Q01", tmp_path)


def test_derived_cost_and_carbon_metrics_use_filtered_sum(tmp_path):
    entry = next(q for q in catalog()["queries"] if q["id"] == "Q28")
    (tmp_path / entry["artifact"]).write_text("日期,车间编码,工序,能源费用_元,碳排放_tCO2\n2026-10-01,W01,熔炼,10,2\n2026-10-01,W07,公用工程,90,8\n", encoding="utf-8")
    assert metric("net_cost_yuan", tmp_path)["value"] == 10
    assert metric("total_carbon_tco2", tmp_path)["value"] == 10


def test_intensity_cannot_add_incompatible_workshop_production(tmp_path):
    entry = next(q for q in catalog()["queries"] if q["id"] == "Q28")
    (tmp_path / entry["artifact"]).write_text("日期,车间编码,工序,综合能耗_tce,产量\n2026-10-01,W01,熔炼,1,10\n2026-10-01,W02,加工,1,100\n", encoding="utf-8")
    with pytest.raises(ValueError, match="one workshop"):
        metric("energy_intensity_kgce", tmp_path)
    assert metric("energy_intensity_kgce", tmp_path, workshop_code="W01")["value"] == 100


def test_quarantine_commits_after_durable_write_and_repair_is_idempotent(tmp_path):
    queue = Outbox(tmp_path / "queue.sqlite", "http://localhost")
    fingerprint = queue.db.execute("SELECT fingerprint FROM route").fetchone()[0]
    quarantine = Quarantine(tmp_path / "bad.sqlite", fingerprint)
    message = SimpleNamespace(topic="alerts", partition=0, offset=4, value=b"bad-json")
    commits = []
    def commit(offsets):
        second = Quarantine(tmp_path / "bad.sqlite", fingerprint)
        assert second.db.execute("SELECT count(*) FROM rejected").fetchone()[0] == 1
        second.db.close()
        commits.append(offsets)
    factory = lambda *a: tuple(a)
    outcome, ident = persist_or_quarantine(queue, quarantine, "test-group", SimpleNamespace(commit=commit), message, factory, factory)
    assert outcome == "quarantined" and commits == [{("alerts", 0): (5, "", -1)}]
    assert quarantine.replay(ident, {"power": 100}, queue) == quarantine.replay(ident, {"power": 100}, queue)
    assert queue.stats() == {"pending": 1}
    assert quarantine.db.execute("SELECT raw,state FROM rejected").fetchone()[:] == (b"bad-json", "replayed")
    with pytest.raises(ValueError, match="different repair"):
        quarantine.replay(ident, {"power": 200}, queue)
    other = Outbox(tmp_path / "other.sqlite", "http://other")
    with pytest.raises(ValueError, match="target"):
        quarantine.replay(ident, {"power": 100}, other)
    other.db.close()
    quarantine.db.close()
    queue.db.close()


def test_failed_quarantine_write_never_commits_offset(tmp_path, monkeypatch):
    queue = Outbox(tmp_path / "queue.sqlite", "http://localhost")
    quarantine = Quarantine(tmp_path / "bad.sqlite", queue.db.execute("SELECT fingerprint FROM route").fetchone()[0])
    def broken(*args):
        raise OSError("disk full")
    monkeypatch.setattr(quarantine, "put", broken)
    commits = []
    with pytest.raises(OSError):
        persist_or_quarantine(queue, quarantine, "group", SimpleNamespace(commit=commits.append),
                              SimpleNamespace(value=b"\xff", topic="alerts", partition=0, offset=0), tuple, tuple)
    assert commits == []
    quarantine.db.close()
    queue.db.close()


def test_repair_intent_survives_partial_enqueue_failure(tmp_path, monkeypatch):
    queue = Outbox(tmp_path / "queue.sqlite", "http://localhost")
    quarantine = Quarantine(tmp_path / "bad.sqlite", queue.db.execute("SELECT fingerprint FROM route").fetchone()[0])
    ident = quarantine.put("group", SimpleNamespace(topic="a", partition=0, offset=0, value=b"bad"), "JSONDecodeError")
    original = queue.enqueue
    def crash_after_write(payload):
        original(payload)
        raise OSError("simulated crash after outbox commit")
    monkeypatch.setattr(queue, "enqueue", crash_after_write)
    with pytest.raises(OSError):
        quarantine.replay(ident, {"power": 100}, queue)
    assert quarantine.db.execute("SELECT state FROM rejected").fetchone()[0] == "replay_pending"
    with pytest.raises(ValueError, match="different repair"):
        quarantine.replay(ident, {"power": 200}, queue)
    monkeypatch.setattr(queue, "enqueue", original)
    quarantine.replay(ident, {"power": 100}, queue)
    assert queue.stats() == {"pending": 1}
    quarantine.db.close()
    queue.db.close()


def test_milp_known_optimum_and_minimum_run():
    equipment = [{"id": "test", "rate": 1, "kwh_per_unit": 1, "on_kw": 0,
                  "startup_cost": 0, "demand": 2, "ramp": 1, "min_up": 2, "max_starts": 1,
                  "baseline_units": [0]*20+[1,1,0,0], "baseline_on": [0]*20+[1,1,0,0]}]
    result = optimize_equipment([.1,.1]+[1]*22, [0]*24, 1, equipment)
    assert result["optimized_cost_yuan"] == pytest.approx(.2)
    assert sum(result["schedules"][0]["units"]) == pytest.approx(2)
    assert sum(result["schedules"][0]["starts"]) == 1


def test_milp_reconciles_process_materials_and_site_limit():
    inputs = demo_inputs()
    result = optimize_equipment(**inputs)
    power = np.array(inputs["base_kw"], float)
    for e, schedule in zip(inputs["equipment"], result["schedules"]):
        units, on = np.array(schedule["units"]), np.array(schedule["on"])
        assert sum(units) == pytest.approx(e["demand"])
        assert np.max(np.abs(np.diff(np.r_[0, units]))) <= e["ramp"] + 1e-6
        assert np.all(units <= e["rate"] * on + 1e-6)
        for t, start in enumerate(schedule["starts"]):
            if start:
                assert sum(on[t:t+e["min_up"]]) == e["min_up"]
        power += units * e["kwh_per_unit"] + on * e["on_kw"]
    assert max(power) <= inputs["site_limit_kw"] + 1e-6
    upstream, downstream = [np.array(s["units"]) for s in result["schedules"]]
    assert np.all(np.cumsum(downstream) <= np.r_[0, np.cumsum(upstream)[:-1]] + 1e-6)
    assert result["optimized_cost_yuan"] < result["baseline_cost_yuan"]
    invalid = copy.deepcopy(inputs)
    invalid["equipment"][0]["min_up"] = 20
    with pytest.raises(ValueError, match="violates"):
        optimize_equipment(**invalid)


def test_milp_min_rate_enforced_and_invalid_rejected():
    equipment = [{
        "id": "furnace", "rate": 10, "min_rate": 4, "kwh_per_unit": 1, "on_kw": 0,
        "startup_cost": 0, "demand": 11, "ramp": 10, "min_up": 2, "max_starts": 1,
        "baseline_units": [0] * 18 + [6, 5, 0, 0, 0, 0],
        "baseline_on": [0] * 18 + [1, 1, 0, 0, 0, 0],
    }]
    result = optimize_equipment([0.1, 0.2] + [1.0] * 22, [0] * 24, 8, equipment)
    units = result["schedules"][0]["units"]
    on = result["schedules"][0]["on"]
    assert result["optimized_cost_yuan"] == pytest.approx(1.5)
    assert units[0] == pytest.approx(7.0)
    assert units[1] == pytest.approx(4.0)
    assert all(q >= 4.0 - 1e-6 if flag else q <= 1e-6 for q, flag in zip(units, on))

    for bad_rate in (11, -1, True, float("nan")):
        bad = copy.deepcopy(equipment)
        bad[0]["min_rate"] = bad_rate
        with pytest.raises(ValueError):
            optimize_equipment([0.1, 0.2] + [1.0] * 22, [0] * 24, 8, bad)

    # min_rate > ramp cannot start from 0 or shut down to 0 within ramp limit.
    bad_ramp = copy.deepcopy(equipment)
    bad_ramp[0]["ramp"] = 3
    with pytest.raises(ValueError, match="ramp"):
        optimize_equipment([0.1, 0.2] + [1.0] * 22, [0] * 24, 8, bad_ramp)

    # Critical boundary: min_rate == ramp is feasible.
    tight_ramp = copy.deepcopy(equipment)
    tight_ramp[0]["ramp"] = 4
    tight_ramp[0]["baseline_units"] = [0] * 17 + [4, 4, 4, 0, 0, 0, 0]
    tight_ramp[0]["baseline_on"] = [0] * 17 + [1, 1, 1, 0, 0, 0, 0]
    tight_ramp[0]["demand"] = 12
    tight_res = optimize_equipment([0.1, 0.2, 0.2] + [1.0] * 21, [0] * 24, 8, tight_ramp)
    assert tight_res["schedules"][0]["units"][0] == pytest.approx(4.0)

    bad_baseline = copy.deepcopy(equipment)
    bad_baseline[0]["baseline_units"] = [0] * 18 + [8, 3, 0, 0, 0, 0]
    with pytest.raises(ValueError, match="violates"):
        optimize_equipment([0.1, 0.2] + [1.0] * 22, [0] * 24, 8, bad_baseline)


def test_milp_min_down_enforced_and_invalid_rejected():
    prices = [0.1, 1.0, 0.15, 0.2] + [1.0] * 20
    equipment = [{
        "id": "press", "rate": 1, "kwh_per_unit": 1, "on_kw": 0.5,
        "startup_cost": 0, "demand": 2, "ramp": 1, "min_up": 1, "min_down": 2, "max_starts": 2,
        "baseline_units": [0] * 18 + [1, 0, 0, 1, 0, 0],
        "baseline_on": [0] * 18 + [1, 0, 0, 1, 0, 0],
    }]
    no_down = copy.deepcopy(equipment)
    no_down[0]["min_down"] = 0
    unconstrained = optimize_equipment(prices, [0] * 24, 2, no_down)
    assert unconstrained["optimized_cost_yuan"] == pytest.approx(0.375)
    assert unconstrained["schedules"][0]["on"][:4] == [1, 0, 1, 0]

    result = optimize_equipment(prices, [0] * 24, 2, equipment)
    on = result["schedules"][0]["on"]
    assert result["optimized_cost_yuan"] == pytest.approx(0.45)
    assert on[:4] == [1, 0, 0, 1]
    for t in range(1, 24):
        if on[t - 1] == 1 and on[t] == 0:
            assert sum(on[t:min(24, t + 2)]) == 0

    bad_baseline = copy.deepcopy(equipment)
    bad_baseline[0]["baseline_units"] = [0] * 18 + [1, 0, 1, 0, 0, 0]
    bad_baseline[0]["baseline_on"] = [0] * 18 + [1, 0, 1, 0, 0, 0]
    with pytest.raises(ValueError, match="violates"):
        optimize_equipment(prices, [0] * 24, 2, bad_baseline)

    for bad_down in (-1, 24, 1.5, True):
        bad = copy.deepcopy(equipment)
        bad[0]["min_down"] = bad_down
        with pytest.raises(ValueError):
            optimize_equipment(prices, [0] * 24, 2, bad)


def test_milp_maintenance_hours_enforced_and_invalid_rejected():
    prices = [0.1, 0.1, 0.2, 0.2] + [1.0] * 20
    equipment = [{
        "id": "kiln", "rate": 1, "kwh_per_unit": 1, "on_kw": 0,
        "startup_cost": 0, "demand": 2, "ramp": 1, "min_up": 2, "max_starts": 1,
        "maintenance_hours": [0, 1],
        "baseline_units": [0] * 20 + [1, 1, 0, 0],
        "baseline_on": [0] * 20 + [1, 1, 0, 0],
    }]
    result = optimize_equipment(prices, [0] * 24, 1, equipment)
    sched = result["schedules"][0]
    assert result["optimized_cost_yuan"] == pytest.approx(0.4)
    assert sched["on"][:4] == [0, 0, 1, 1]
    assert sched["units"][0] == pytest.approx(0.0) and sched["units"][1] == pytest.approx(0.0)

    # Maintenance at hour 1 also prevents starting a min_up=2 run at hour 0.
    split_prices = [0.1, 0.1, 0.1, 0.2, 0.2] + [1.0] * 19
    split_equip = copy.deepcopy(equipment)
    split_equip[0]["maintenance_hours"] = [1]
    split_res = optimize_equipment(split_prices, [0] * 24, 1, split_equip)
    assert split_res["optimized_cost_yuan"] == pytest.approx(0.3)
    assert split_res["schedules"][0]["on"][:4] == [0, 0, 1, 1]

    bad_baseline = copy.deepcopy(equipment)
    bad_baseline[0]["maintenance_hours"] = [20]
    with pytest.raises(ValueError, match="violates"):
        optimize_equipment(prices, [0] * 24, 1, bad_baseline)

    for bad_maint in ([24], [-1], [True], ["1"], 1):
        bad = copy.deepcopy(equipment)
        bad[0]["maintenance_hours"] = bad_maint
        with pytest.raises(ValueError):
            optimize_equipment(prices, [0] * 24, 1, bad)


def test_milp_combined_new_constraints_with_precedence():
    inputs = demo_inputs()
    inputs["equipment"][0].update({"min_rate": 4, "min_down": 2, "maintenance_hours": [0, 1]})
    inputs["equipment"][1].update({"min_rate": 4, "min_down": 2, "maintenance_hours": [0, 1, 2]})
    result = optimize_equipment(**inputs)
    for e, sched in zip(inputs["equipment"], result["schedules"]):
        units, on = np.array(sched["units"]), np.array(sched["on"])
        assert all(q >= e["min_rate"] - 1e-6 if flag else q <= 1e-6 for q, flag in zip(units, on))
        for h in e["maintenance_hours"]:
            assert on[h] == 0 and units[h] == pytest.approx(0.0)
        for t in range(1, 24):
            if on[t - 1] == 1 and on[t] == 0:
                assert sum(on[t:min(24, t + e["min_down"])]) == 0
    assert result["optimized_cost_yuan"] < result["baseline_cost_yuan"]
    assert "日末截断不跨日" in result["assumptions"]
    assert "基线与优化共用约束校验" in result["assumptions"]


def test_milp_review_boundary_interactions():
    # 1) Ramp-down before maintenance hour: hour 1 cannot exceed ramp=5 because hour 2 is forced off.
    ramp_prices = [0.2, 0.1, 0.1, 0.3] + [1.0] * 20
    ramp_equip = [{
        "id": "boiler", "rate": 10, "kwh_per_unit": 1, "on_kw": 0,
        "startup_cost": 0, "demand": 10, "ramp": 5, "min_up": 1, "max_starts": 2,
        "maintenance_hours": [2],
        "baseline_units": [0] * 19 + [5, 5, 0, 0, 0],
        "baseline_on": [0] * 19 + [1, 1, 0, 0, 0],
    }]
    ramp_res = optimize_equipment(ramp_prices, [0] * 24, 10, ramp_equip)
    ramp_units = ramp_res["schedules"][0]["units"]
    assert ramp_units[2] == pytest.approx(0.0)
    assert ramp_units[1] <= 5.0 + 1e-6
    assert ramp_units[0] == pytest.approx(5.0) and ramp_units[1] == pytest.approx(5.0)

    # 2) Maintenance hour counts toward min_down=2, and shutting down into 1h maintenance still keeps next hour off.
    md_prices = [0.1, 0.1, 0.15, 0.2] + [1.0] * 20
    md_equip = [{
        "id": "dryer", "rate": 1, "kwh_per_unit": 1, "on_kw": 0.5,
        "startup_cost": 0, "demand": 2, "ramp": 1, "min_up": 1, "min_down": 2, "max_starts": 2,
        "maintenance_hours": [1],
        "baseline_units": [0] * 18 + [1, 0, 0, 1, 0, 0],
        "baseline_on": [0] * 18 + [1, 0, 0, 1, 0, 0],
    }]
    md_res = optimize_equipment(md_prices, [0] * 24, 2, md_equip)
    assert md_res["schedules"][0]["on"][:4] == [1, 0, 0, 1]
    assert md_res["optimized_cost_yuan"] == pytest.approx(0.45)

    # 3) Single-day truncation at horizon end: shutting down at hour 22 with min_down=3 is valid (finally off).
    end_equip = [{
        "id": "pump", "rate": 1, "kwh_per_unit": 1, "on_kw": 0,
        "startup_cost": 0, "demand": 2, "ramp": 1, "min_up": 2, "min_down": 3, "max_starts": 1,
        "baseline_units": [0] * 20 + [1, 1, 0, 0],
        "baseline_on": [0] * 20 + [1, 1, 0, 0],
    }]
    end_res = optimize_equipment([1.0] * 20 + [0.1, 0.1, 1.0, 1.0], [0] * 24, 1, end_equip)
    assert end_res["schedules"][0]["on"][20:] == [1, 1, 0, 0]
    assert end_res["optimized_cost_yuan"] == pytest.approx(0.2)
