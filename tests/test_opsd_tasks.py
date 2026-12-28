"""End-to-end local ledger tests. All field measurements here are synthetic fixtures."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json

from fastapi.testclient import TestClient
import pytest

from apps import opsd_plans, opsd_tasks
from apps.platform import app
from domain.energy.grid_review import template

ROOT = "/api/v2/decisions"
SITE = "industrial3"
METER = f"{ROOT}/opsd/{SITE}"
TASKS = METER + "/tasks"
DAY = "2016-11-29"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(opsd_tasks, "today", lambda: date(2026, 3, 1))
    with TestClient(app) as session:
        yield session


def measured(stamp, load=10, rate=2):
    header = template(SITE).splitlines()[0]
    rows = [f"{SITE},DE_KN_{SITE}_grid_import,{stamp},{h},{load},{rate},measured" for h in range(24)]
    return {"source": "test-meter-" + stamp, "csv": "\n".join([header, *rows])}


def assignment(client, field=False, **options):
    scenario = {"date_utc": DAY, **options}
    p = client.post(METER + "/plan", json=scenario)
    assert p.status_code == 200
    data = {"actor": "周工", "owner": "李工", "action": "调整可移负荷", "reason": "核实峰段负荷",
            "kind": "replay", "scenario": scenario, "due_date": DAY, "plan_token": p.json()["plan_token"]}
    if field:
        data.update(kind="field", baseline=measured("2026-02-10"), due_date="2026-02-12")
    return data


def create(client, **kwargs):
    response = client.post(TASKS, json=assignment(client, **kwargs))
    assert response.status_code == 201, response.text
    return response.json()


def url(task):
    return TASKS + "/" + task["id"]


def record(client, task, op, status=200, **kwargs):
    body = {"operation": op, "actor": "李工", "note": "复核排班及设备范围",
            "revision": task["revision"], **kwargs}
    res = client.post(url(task) + "/events", json=body)
    assert res.status_code == status, res.text
    return res.json()


def preview(client, task, status=200, **kwargs):
    res = client.post(url(task) + "/review", json={"revision": task["revision"], **kwargs})
    assert res.status_code == status, res.text
    return res.json()


def implemented(client):
    task = create(client, field=True)
    started = record(client, task, "start")
    return record(client, started, "implement", implemented_on="2026-02-12", execution_ref="test-17")


def test_historical_workflow_locks_plan_without_crediting_benefits(client, monkeypatch):
    assigned = create(client)
    assert assigned["expected_saving_yuan"] == 5.83
    assert assigned["expected_saved_kwh"] == 0 and assigned["actual_saving_yuan"] is None
    plan = assigned["snapshot"]["plan"]
    assert plan["shifted_kwh"] == 75.376611
    assert client.get(TASKS).json()["items"][0]["id"] == assigned["id"]
    assert client.get(ROOT + "/tasks").json()["items"] == []
    assert client.get(ROOT + "/tasks/" + assigned["id"]).status_code == 404
    other = url(assigned).replace(SITE, "industrial2")
    assert client.get(other).status_code == 404
    assert client.post(other + "/events", json={"actor":"a", "note":"b", "operation":"start",
                                               "revision":1}).status_code == 404
    assert client.post(TASKS, json=assignment(client, reserve=True)).status_code == 409
    # Previously saved work remains reviewable if the reference file is offline.
    monkeypatch.setattr(opsd_plans, "_reference", lambda: {})
    record(client, assigned, "implement", 409)
    current = record(client, assigned, "start")
    record(client, assigned, "cancel", 409)
    for i in range(2):
        current = record(client, current, "log", note=f"Step {i}")
        assert current["status"] == "in_progress"
    record(client, current, "implement", 422, implemented_on="2026-02-12")
    done = record(client, current, "implement")
    assert done["events"][-1]["simulated"] is True
    preview(client, done, 422, after=measured("2026-02-17"))
    data = preview(client, done)
    assert data["review"]["difference_kwh"] == -424
    assert data["review"]["constant_price_difference_yuan"] == -486.16
    record(client, done, "review", 422, comparable=True, review_token=data["review_token"])
    final = record(client, done, "review", review_token=data["review_token"])
    assert final["actual_saving_yuan"] is final["actual_saved_kwh"] is None
    assert final["snapshot"] == assigned["snapshot"]
    assert final["status"] == "reviewed" and final == client.get(url(final)).json()
    assert [e["operation"] for e in final["events"]] == ["assign", "start", "log", "log", "implement", "review"]
    assert all(e["recorded_at"].endswith("+00:00") for e in final["events"])
    record(client, final, "cancel", 409)


@pytest.mark.parametrize("load,comparable,actual", [(9, True, 24), (10, True, 0),
                                                    (11, True, -24), (9, False, None)])
def test_signed_field_results_separate_tariff_and_energy(client, load, comparable, actual):
    task = implemented(client)
    assert task["events"][-1]["execution_ref"] == "test-17"
    after = measured("2026-02-17", load, 1)
    data = preview(client, task, after=after)
    delta = 24 * (10 - load)
    review = data["review"]
    assert review["bill_difference_yuan"] == 240 + delta
    assert review["price_effect_yuan"] == 240 and review["constant_price_difference_yuan"] == delta
    assert review["actual_saving_yuan"] is review["actual_saved_kwh"] is None
    assert client.get(url(task)).json() == task
    final = record(client, task, "review", after=after, comparable=comparable,
                   review_token=data["review_token"])
    result = final["events"][-1]
    assert result["observation"] == data["observation"]
    assert result["review"]["actual_saving_yuan"] == actual
    assert result["review"]["actual_saved_kwh"] == actual
    assert final["actual_saving_yuan"] == actual and final["expected_saving_yuan"] == 5.83
    row = client.get(TASKS).json()["items"][0]
    assert row["actual_saving_yuan"] == actual and row["comparable"] is comparable
    assert "csv" not in str(final) and "snapshot" not in row
    record(client, task, "review", 409, after=after, comparable=True, review_token=data["review_token"])


def test_requires_valid_evidence_dates_and_unchanged_preview(client):
    data = assignment(client, field=True)
    for change in ({"baseline": None}, {"due_date": "2026-02-10"}, {"owner": " "},
                   {"baseline": {"source": "x", "csv": template(SITE)}}, {"actual_saving_yuan": 100},
                   {"baseline": {**data["baseline"], "source": "  "}}, {"kind": "replay"}):
        assert client.post(TASKS, json={**data, **change}).status_code == 422
    assert client.post(TASKS, json={**data, "scenario":{"date_utc":DAY, "flex_pct":20}}).status_code == 409
    assert client.post(TASKS, json={**data, "plan_token":"f"*64}).status_code == 409
    started = record(client, create(client, field=True), "start")
    for when in (None, "2026-02-10", "2026-03-02"):
        record(client, started, "implement", 422, implemented_on=when, execution_ref="exec")
    record(client, started, "implement", 422, implemented_on="2026-02-12")
    record(client, started, "log", 422, execution_ref="ref")
    task = record(client, started, "implement", implemented_on="2026-02-12", execution_ref="exec")
    preview(client, task, 422)
    for stamp in ("2026-02-10", "2026-02-12", "2026-02-18", "2026-03-03"):
        preview(client, task, 422, after=measured(stamp))
    after = measured("2026-02-17")
    token = preview(client, task, after=after)["review_token"]
    record(client, task, "review", 409, after=after, comparable=True)
    record(client, task, "review", 422, after=after, review_token=token)
    for change in ({"actual_saving_yuan":500}, {"comparable":1}, {"comparable":"false"}):
        record(client, task, "review", 422, after=after, review_token=token, **change)
    for changed in (measured("2026-02-17", 11), measured("2026-02-17", 10, 3), {**after,"source":"other"}):
        record(client, task, "review", 409, after=changed, comparable=True, review_token=token)
    assert task == client.get(url(task)).json()


def test_cancellation_releases_key_and_concurrent_start_is_atomic(client, monkeypatch):
    task = create(client, prices_yuan_per_kwh=[.4]*24)
    assert task["snapshot"]["plan"]["price_source"] == "custom"
    assert task["expected_saving_yuan"] == 0
    cancelled = record(client, task, "cancel")
    assert cancelled["status"] == "cancelled"
    record(client, cancelled, "start", 409)
    next_task = create(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: client.post(url(next_task) + "/events", json={
            "revision": 1, "actor": "A", "note": "x", "operation": "start"}).status_code, range(2)))
    assert sorted(replies) == [200, 409]
    assert len(client.get(url(next_task)).json()["events"]) == 2
    monkeypatch.setenv("ENERGY_DECISIONS_SITE", "elsewhere")
    assert client.get(TASKS).json()["items"] == []
    assert client.get(url(next_task)).status_code == 404


def test_cannot_credit_same_measured_day_twice(client):
    one = implemented(client)
    two = client.post(TASKS, json={**assignment(client, field=True), "baseline":measured("2026-02-03")}).json()
    two = record(client, record(client, two, "start"), "implement",
                 implemented_on="2026-02-14", execution_ref="second")
    after = measured("2026-02-17", 8)
    for task, status in ((one,200), (two,409)):
        token = preview(client, task, after=after)["review_token"]
        record(client, task, "review", status, after=after, comparable=True, review_token=token)
    assert client.get(url(two)).json() == two


def test_only_plant_writers_can_mutate_actor_comes_from_identity(client, monkeypatch):
    payload = assignment(client)
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    policies = {key: {"role": role, "subject": key + "-person", "allowed_plant_ids": [site]}
                for key, role, site in (("write","plant_admin","OPSD_DE"),
                                        ("view","plant_viewer","REAL_OPSD_DE"), ("p","plant_admin","P01"))}
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps(policies))
    assert client.get(TASKS).status_code == 401
    client.headers["Authorization"] = "Bearer p"
    assert client.get(TASKS).status_code == client.post(TASKS, json=payload).status_code == 403
    client.headers["Authorization"] = "Bearer view"
    assert client.get(TASKS).json()["can_write"] is False
    assert client.post(TASKS, json=payload).status_code == 403
    assert client.post(METER+"/plan", json=payload["scenario"]).json()["can_write"] is False
    client.headers["Authorization"] = "Bearer write"
    assert client.post(TASKS, json=payload, headers={"Origin":"https://other.invalid"}).status_code == 403
    assert client.post(TASKS, content="{}").status_code == 415
    assert client.get(TASKS).json()["subject"] == "write-person"
    sample = client.get(METER + "/measurement.csv")
    assert sample.content.decode("utf-8-sig") == template(SITE)
    assert sample.headers["cache-control"] == "no-store"
    reply = client.post(TASKS, json=payload)
    item = reply.json()
    assert item["events"][0]["actor"] == "write-person" and reply.headers["cache-control"] == "no-store"
    started = record(client, item, "start", actor="spoof")
    assert started["events"][-1]["actor"] == "write-person"
    client.headers["Authorization"] = "Bearer view"
    assert client.get(url(item)).status_code == 200
    record(client, started, "implement", 403)


def test_no_credit_for_interpolated_readings_and_no_public_task_export(client):
    scenario = {"date_utc": "2016-10-21"}
    day = client.post(METER + "/plan", json=scenario).json()
    assert day["replay"] is None
    request = assignment(client, **scenario)
    denied = client.post(TASKS, json=request)
    assert (denied.status_code, denied.json()["detail"]) == (409, "no_pair")
    assert client.get(TASKS).json()["items"] == []
    data = client.get(f"/opsd/{SITE}.2016-11.plans.json").json()["days"][DAY]
    live = client.post(METER + "/plan", json={"date_utc": DAY}).json()
    assert data["replay"] == live["replay"] == {
        "prior": "2016-11-22", "before_kwh": 2239.75, "after_kwh": 2663.75,
        "difference_kwh": -424.0, "difference_yuan": -486.16,
    }
    for private in ("can_write", "actor", "plan_token", "actual_saving_yuan", "review_token", "owner"):
        assert private not in json.dumps(data)


def test_replay_audit_detects_fabricated_saving_or_wrong_window():
    from tools.audit_opsd_plans import verify_replay

    before = dict(date_utc="2016-11-22", hours=[5]*24)
    after = dict(date_utc=DAY, hours=[6]*24, estimated=[0]*24)
    published = dict(prior="2016-11-22", before_kwh=120, after_kwh=144,
                     difference_kwh=-24, difference_yuan=-12)
    rates = [.5]*24
    verify_replay(before, after, rates, published)
    for change in ({"difference_yuan":12}, {"prior":"2016-11-21"}, {"actual_saving_yuan":-12}):
        with pytest.raises(ValueError, match="Replay comparison"):
            verify_replay(before, after, rates, {**published, **change})
    with pytest.raises(ValueError, match="Invalid replay"):
        verify_replay(before, {**after,"estimated":[1]*24}, rates, published)
