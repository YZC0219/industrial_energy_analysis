"""Exercise the opt-in app against committed inputs and a per-test local ledger."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import shutil

from fastapi.testclient import TestClient
import pytest

from apps import decisions
from apps.platform import app
from apps.api.app import app as original

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "tests/baseline"
V2 = "/api/v2/decisions"
TASKS = V2 + "/tasks"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(BASE))
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "tasks.sqlite3"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_DB", str(tmp_path / "feedback.sqlite3"))
    with TestClient(app) as c:
        yield c


def selected(client):
    items = client.get(V2 + "/incidents").json()["items"]
    event = next(e for e in items if e["workshop_code"] == "W05" and
                 e["event_date"] == "2025-11-01" and e["period"] == "month")
    url = V2 + "/incidents/" + event["id"]
    response = client.get(url)
    assert response.status_code == 200
    return url, response.json()


def assignment(snapshot):
    return {"token": snapshot["token"], "actor": "核查员", "owner": "一班",
            "reason": "核对产量和设备记录", "action": "按班次检查", "due_date": "2025-12-07"}


def step(client, url, op, revision, expected=200, **extra):
    response = client.post(url + "/events", json={"actor": "一班", "note": "已核对",
                           "operation": op, "revision": revision, **extra})
    assert response.status_code == expected, response.text[:300]
    return response.json()


def test_original_contract_and_ui(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert len(paths) == 33 and paths == original.openapi()["paths"]
    assert all(p.startswith(V2) for p in client.get("/decisions/openapi.json").json()["paths"])
    assert client.get("/diagnostics").status_code == client.get("/").status_code == 200
    page = client.get("/decisions")
    assert "工业能源智能决策平台" in page.text and "Content-Security-Policy" in page.headers
    assert client.get("/", follow_redirects=False).headers["location"] == "/decisions"
    assert "可视化入口" in client.get("/applications").text
    assert client.get(TASKS).json() == {"items": []} and not decisions.ledger().path.exists()
    for asset in ("workspace.js", "workspace.css", "evidence.js", "mark.svg"):
        assert client.get("/decisions/" + asset).status_code == 200
    assert client.get("/decisions/platform.py").status_code == 404
    assert client.get(V2 + "/incidents/unknown").status_code == 404
    assert client.get(TASKS + "/unknown").status_code == 404


def test_queue_and_all_legacy_incidents_match_or_explicitly_lack_history(client, monkeypatch):
    # Freeze only this test's data fetches to exercise every rule on exactly one input batch.
    monkeypatch.setattr(decisions.diagnostics, "incidents", lru_cache()(decisions.diagnostics.incidents))
    monkeypatch.setattr(decisions, "read_csv", lru_cache()(decisions.read_csv))
    q = client.get(V2 + "/incidents").json()
    assert q["demo"] and len(q["items"]) == 55
    legacy = client.get("/api/v1/diagnostics?limit=200").json()
    assert [e["id"] for e in q["items"]] == [e["id"] for e in legacy["items"]]
    blocked = []
    for event in q["items"]:
        detail = client.get(V2 + "/incidents/" + event["id"]).json()
        assert detail["incident"]["workshop_code"] == event["workshop_code"]
        if detail["blockers"]:
            assert not detail["analysis"] and not detail["forecast"]
            assert "缺少" in detail["blockers"][0]
            blocked.append((event["event_date"], event["workshop_code"]))
        else:
            assert len(detail["baseline"]) == 28
            assert detail["forecast"]["as_of"] == detail["cutoff"]
    assert sorted(blocked) == [("2024-01-01", code) for code in ("W04", "W05", "W06")]


def test_end_to_end_preview_and_review_with_a_real_negative_difference(client, monkeypatch):
    path, s = selected(client)
    assert not s["blockers"] and s["incident"]["value"] == 29.44
    a = s["analysis"]
    assert a["before"]["shutdown_days"] == 8 and a["after"]["shutdown_days"] == 0
    assert a["quantity_effect_tce"] == pytest.approx(29.510419, abs=1e-6)
    assert a["intensity_effect_tce"] == pytest.approx(12.408972, abs=1e-6)
    assert s["forecast"]["energy_tce"] == pytest.approx(44.1917315)

    hourly = client.get(path + "/hourly.csv", params={"token": s["token"]})
    assert hourly.status_code == 200
    plan = {"source": "模拟", "csv": hourly.content.decode("utf-8-sig"),
            "site_limit_kw": 400, "kwh_per_unit": 20}
    preview = client.post(path + "/simulation", json={"token": s["token"], "plan": plan}).json()
    assert preview["outcome"]["scenario_difference_yuan"] == 860
    body = {**assignment(s), "plan": plan, "plan_token": preview["token"]}
    wrong = {**body, "plan": {**plan, "source": "已发生变更"}}
    assert client.post(path + "/tasks", json=wrong).status_code == 409
    response = client.post(path + "/tasks", json=body)
    assert response.status_code == 201
    assert client.post(path + "/tasks", json=body).status_code == 409
    url = TASKS + "/" + response.json()["id"]
    step(client, url, "implement", 1, 409, implemented_on="2025-12-01")
    step(client, url, "start", 1)
    step(client, url, "cancel", 1, 409)
    step(client, url, "implement", 2, 422, implemented_on="2025-11-30")
    step(client, url, "implement", 2, 422, implemented_on="9999-01-01")
    step(client, url, "implement", 2, implemented_on="2025-12-01")
    review = client.get(url + "/review").json()
    assert review["review"]["after"]["start"] == "2025-12-02"
    assert review["review"]["adjusted_difference_tce"] == pytest.approx(-21.714601)
    step(client, url, "review", 3, 409, review_token="0"*64)
    saved = step(client, url, "review", 3, review_token=review["token"])
    assert saved["events"][-1]["review"] == review["review"]
    assert saved["status"] == "reviewed" and len(saved["events"]) == 4
    assert "scenario_difference_yuan" not in saved["events"][-1]["review"]
    assert saved["plan"]["inputs"] == plan
    assert client.get(url).json() == saved
    step(client, url, "cancel", 4, 409)
    # Switching the site must hide the task, even in the same SQLite file.
    monkeypatch.setenv("ENERGY_DECISIONS_SITE", "other-site")
    assert client.get(url).status_code == 404
    assert client.get(TASKS).json()["items"] == []


def test_changed_source_and_ambiguous_workshops_fail_closed(client, tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    for q in ("Q03", "Q07", "Q16", "Q22", "Q28"):
        shutil.copy(next(BASE.glob(q + "*.csv")), source)
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(source))
    url, s = selected(client)
    assert not s["demo"]
    template = client.get(url + "/hourly.csv", params={"token": s["token"]})
    assert template.content.decode("utf-8-sig").splitlines()[1].endswith("0,,,,,,,")
    daily = next(source.glob("Q28*.csv"))
    text = daily.read_text(encoding="utf-8-sig")
    daily.write_text(text.replace("19675.52", "19670.52"), encoding="utf-8")
    assert client.post(url + "/tasks", json=assignment(s)).status_code == 409
    roster = next(source.glob("Q03*.csv"))
    with roster.open("a", encoding="utf-8") as stream:
        stream.write("W99,表面处理车间,测试,1,1,1,1,1,1\n")
    # A later row wins the legacy name lookup. Neither old nor new ID may create a task.
    assert client.get(url).status_code == 404
    fresh_event = next(e for e in client.get(V2 + "/incidents").json()["items"]
                       if e["workshop"] == "表面处理车间" and e["event_date"] == "2025-11-01")
    url = V2 + "/incidents/" + fresh_event["id"]
    fresh = client.get(url).json()
    assert "唯一" in fresh["blockers"][0] and fresh["analysis"] is None
    assert client.post(url + "/tasks", json=assignment(fresh)).status_code == 409
    assert not client.get(TASKS).json()["items"]


def test_diagnostic_feedback_has_precedence_over_stale_assignment(client):
    url, s = selected(client)
    feedback = {"operator": "李", "status": "false_positive", "reason": "计量误差", "action": ""}
    response = client.post("/api/v1/diagnostics/" + s["incident"]["id"] + "/feedback", json=feedback)
    assert response.status_code == 200
    assert client.post(url + "/tasks", json=assignment(s)).status_code == 409
    latest = client.get(url).json()
    assert latest["feedback"]["reason"] == "计量误差"
    assert "误报" in latest["blockers"][0]
    assert client.post(url + "/tasks", json=assignment(latest)).status_code == 409


def test_site_change_requires_fresh_assignment_and_false_positive_stops_execution(client, monkeypatch):
    url, s = selected(client)
    original = assignment(s)
    with monkeypatch.context() as other:
        other.setenv("ENERGY_DECISIONS_SITE", "unrelated site")
        assert client.post(url + "/tasks", json=original).status_code == 409
    created = client.post(url + "/tasks", json=original)
    assert created.status_code == 201
    task = TASKS + "/" + created.json()["id"]
    step(client, task, "start", 1)
    feedback = {"operator": "黄", "status": "false_positive", "reason": "复查误报"}
    assert client.post("/api/v1/diagnostics/" + s["incident"]["id"] + "/feedback", json=feedback).status_code == 200
    step(client, task, "implement", 2, 409, implemented_on="2025-12-01")
    assert step(client, task, "cancel", 2)["status"] == "cancelled"


@pytest.mark.parametrize("change", [{"actor": "   "}, {"owner": ""}, {"due_date": "2026-02-29"},
                                    {"due_date": 0}, {"status": "reviewed"}, {"review": 10000}])
def test_validation_precedes_writes(client, change):
    payload = assignment({"token": "a"*64})
    url = V2 + "/incidents/test/tasks"
    assert client.post(url, json={**payload, **change}).status_code == 422
    assert not client.get(TASKS).json()["items"]


def test_cross_origin_form_posts_rejected(client):
    url = V2 + "/incidents/id/tasks"
    assert client.post(url, json={}, headers={"origin": "http://somewhere.invalid"}).status_code == 403
    assert client.post(url, data={"name": "x"}).status_code == 415
