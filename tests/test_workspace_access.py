"""The public replay, legacy diagnostics and decision queue share the same plant policy."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.platform import app
from apps.diagnostics.real_plant import get_real_bundle


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    policies = {
        key: {"role": role, "subject": key, "allowed_plant_ids": [plant]}
        for key, role, plant in (
            ("german", "plant_viewer", "REAL_OPSD_DE"),
            ("local", "plant_viewer", "P01"),
            ("steel", "plant_admin", "REAL_STEEL_KR"),
        )
    }
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps(policies))
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(Path(__file__).parent / "baseline"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_DB", str(tmp_path / "feedback.sqlite3"))
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "tasks.sqlite3"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_AUDIT_DIR", str(tmp_path / "audit"))
    for key in ("LLM_API_KEY", "LLM_API_URL", "LLM_MODEL"):
        monkeypatch.delenv(key, raising=False)
    demo = tmp_path / "demo.html"
    demo.write_text("P01 demo", encoding="utf-8")
    monkeypatch.setenv("ENERGY_REPORT_HTML", str(demo))
    with TestClient(app) as client:
        yield client


DE = {"Authorization": "Bearer german"}
LOCAL = {"Authorization": "Bearer local"}
KR = {"Authorization": "Bearer steel"}
DIAG = "/api/v1/diagnostics"
DECISIONS = "/api/v2/decisions"


def test_replay_warehouse_alias_and_no_p01_counts(session):
    for path in (DIAG + "?plant_id=OPSD_DE", "/opsd/industrial1.json", "/opsd/industrial1.2016-11.plans.json",
                 "/opsd/industrial1.reviews.json", "/opsd/industrial1.2016-11.priorities.json",
                 DECISIONS + "/opsd/portfolio/summary",
                 DECISIONS + "/opsd/industrial1/drivers.csv",
                 "/real-report/OPSD_DE", DECISIONS + "/opsd/industrial1"):
        assert session.get(path).status_code == 401
        assert session.get(path, headers=LOCAL).status_code == 403
        assert session.get(path, headers=DE).status_code == 200
    public = session.get(DIAG + "?plant_id=OPSD_DE", headers=DE).json()
    assert [site["plant_id"] for site in public["plants"]] == ["OPSD_DE"]
    assert public["total"] == 107
    assert session.get(DIAG + "?plant_id=unknown", headers=DE).status_code == 403
    assert session.get("/report", headers=DE).status_code == 403
    assert session.get("/report", headers=LOCAL).text == "P01 demo"


def test_id_only_links_drafts_questions_and_feedback_are_scoped(session):
    event = get_real_bundle("REAL_STEEL_KR")["items"][0]
    link = f'{DIAG}/{event["id"]}'
    payload = {"incident_id": event["id"], "question": "用电量是多少？"}
    feedback = {"operator": "tester", "status": "confirmed", "reason": "核对记录", "action": "复查"}
    assert session.get(link, headers=KR).status_code == 200
    assert session.get(link, headers=DE).status_code == 404
    assert session.post(link + "/draft", headers=DE).status_code == 404
    assert session.post(link + "/draft", headers=KR).status_code == 200
    assert session.post(DIAG + "/ask", headers=DE, json=payload).status_code == 404
    assert session.post(DIAG + "/ask", headers=KR, json=payload).json()["answer_metrics"]
    assert session.post(DIAG + "/ask", headers=KR, json={"question": "总能耗"}).status_code == 403
    assert session.post(link + "/feedback", headers=DE, json=feedback).status_code == 403
    assert session.post(link + "/feedback", headers=KR, json=feedback).status_code == 200
    assert session.post(link + "/feedback").status_code == 401


def test_legacy_p01_task_access_and_write_permissions(session):
    for path in ("/incidents", "/tasks"):
        assert session.get(DECISIONS + path).status_code == 401
        assert session.get(DECISIONS + path, headers=KR).status_code == 403
        assert session.get(DECISIONS + path, headers=LOCAL).status_code == 200
    queue = session.get(DECISIONS + "/incidents", headers=LOCAL).json()["items"]
    assert len(queue) == 55
    detail = DECISIONS + "/incidents/" + queue[0]["id"]
    assert session.get(detail, headers=LOCAL).status_code == 200
    assert session.get(detail, headers=DE).status_code == 403
    assert session.post(detail + "/tasks", json={}, headers=LOCAL).status_code == 403
    assert session.post(DECISIONS + "/tasks/1/events", json={}, headers=LOCAL).status_code == 403


def test_read_only_plan_uses_meter_permissions(session):
    url = DECISIONS + "/opsd/industrial3/plan"
    inputs = {"date_utc": "2016-11-29"}
    assert session.post(url, json=inputs).status_code == 401
    for headers in (LOCAL, KR):
        assert session.post(url, json=inputs, headers=headers).status_code == 403
    assert session.post(url, json=inputs, headers=DE).status_code == 200
    rank_url = DECISIONS + "/opsd/industrial3/priorities"
    assert session.post(rank_url, json={"scenario": inputs}).status_code == 401
    for headers in (LOCAL, KR):
        assert session.post(rank_url, json={"scenario": inputs}, headers=headers).status_code == 403
    assert session.post(rank_url, json={"scenario": inputs}, headers=DE).status_code == 200
