"""Tests for cross-plant portfolio approval ledger, tamper verification, state machine & auth."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from apps.api.app import app as legacy
from apps.opsd_portfolio_plan import DEFAULT_OPSD_POLICY, ENTERPRISE_DEMO
from apps.platform import app

OPT = "/api/v2/decisions/opsd/portfolio/optimize"
PROPOSALS = "/api/v2/decisions/opsd/portfolio/proposals"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    ledger = tmp_path / "decisions.sqlite3"
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(ledger))
    with TestClient(app) as session:
        yield session, ledger


def test_empty_ledger_never_creates_sqlite_on_read(client):
    session, ledger = client
    res = session.get(PROPOSALS)
    assert res.status_code == 200 and res.json()["items"] == []
    assert not ledger.exists()
    assert session.get(PROPOSALS + "/missing123").status_code == 404
    assert not ledger.exists()


def test_full_approval_lifecycle_and_optimistic_concurrency(client):
    session, ledger = client
    opt = session.post(OPT, json=DEFAULT_OPSD_POLICY).json()
    created = session.post(PROPOSALS, json={
        "title": "Q4 三厂移峰组合立项",
        "actor": "能源经理",
        "rationale": "核对 2016-11-29 冻结预测，预算 15 元内优选工厂 1 与工厂 3",
        "request": DEFAULT_OPSD_POLICY,
        "portfolio_token": opt["portfolio_token"],
    })
    assert created.status_code == 201 and ledger.exists()
    item = created.json()
    pid = item["id"]
    assert item["status"] == "proposed" and item["revision"] == 1
    assert item["snapshot"]["portfolio_token"] == opt["portfolio_token"]
    assert [e["operation"] for e in item["events"]] == ["submit"]

    listing = session.get(PROPOSALS).json()
    assert len(listing["items"]) == 1 and listing["items"][0]["id"] == pid
    assert listing["items"][0]["total_net_yuan"] == pytest.approx(37.8)

    # Approve revision 1 -> revision 2
    approved = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "approve", "revision": 1, "actor": "厂长", "note": "同意按预算执行",
    })
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved" and approved.json()["revision"] == 2

    # Stale revision 1 must be rejected with 409
    stale = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "withdraw", "revision": 1, "actor": "厂长", "note": "旧版本冲突",
    })
    assert stale.status_code == 409 and stale.json()["detail"] == "stale_revision"

    # Invalid transition: approved cannot be rejected
    bad_tr = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "reject", "revision": 2, "actor": "厂长", "note": "已批准不能退回",
    })
    assert bad_tr.status_code == 409 and bad_tr.json()["detail"] == "invalid_transition"

    # Approved can be withdrawn -> revision 3 (terminal)
    withdrawn = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "withdraw", "revision": 2, "actor": "厂长", "note": "预算临时冻结",
    })
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "withdrawn" and withdrawn.json()["revision"] == 3
    assert [e["operation"] for e in withdrawn.json()["events"]] == ["submit", "approve", "withdraw"]

    # Terminal withdrawn rejects any further event
    after = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "approve", "revision": 3, "actor": "厂长", "note": "尝试重新批准",
    })
    assert after.status_code == 409


def test_tamper_detection_empty_portfolio_and_custom_reject(client):
    session, _ = client
    custom_req = {
        "source": "custom",
        **ENTERPRISE_DEMO["policy"],
        "projects": copy.deepcopy(ENTERPRISE_DEMO["projects"]),
    }
    opt = session.post(OPT, json=custom_req).json()

    # Tampering request budget while reusing old token must fail with 409
    tampered = session.post(PROPOSALS, json={
        "title": "篡改测试",
        "actor": "测试员",
        "rationale": "修改预算但沿用旧指纹",
        "request": {**custom_req, "budget_yuan": 80000.0},
        "portfolio_token": opt["portfolio_token"],
    })
    assert tampered.status_code == 409 and tampered.json()["detail"] == "changed_portfolio"

    # Empty portfolio (budget 0 -> 0 selected) cannot be submitted for approval
    zero_req = {**DEFAULT_OPSD_POLICY, "budget_yuan": 0.0}
    zero_opt = session.post(OPT, json=zero_req).json()
    empty = session.post(PROPOSALS, json={
        "title": "空组合",
        "actor": "测试员",
        "rationale": "预算为零",
        "request": zero_req,
        "portfolio_token": zero_opt["portfolio_token"],
    })
    assert empty.status_code == 409 and empty.json()["detail"] == "empty_portfolio"

    # Valid custom submission -> reject -> terminal
    ok = session.post(PROPOSALS, json={
        "title": "10 万元多厂组合立项",
        "actor": "规划组",
        "rationale": "4 项组合净收益 154,500 元",
        "request": custom_req,
        "portfolio_token": opt["portfolio_token"],
    })
    assert ok.status_code == 201
    pid = ok.json()["id"]
    rej = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "reject", "revision": 1, "actor": "财务部", "note": "请补充三厂施工报价",
    })
    assert rej.status_code == 200 and rej.json()["status"] == "rejected"


def test_token_auth_and_subject_binding(client, monkeypatch):
    session, _ = client
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "viewer": {"subject": "opsd_viewer", "role": "plant_viewer", "allowed_plant_ids": ["REAL_OPSD_DE"]},
        "admin": {"subject": "opsd_admin", "role": "plant_admin", "allowed_plant_ids": ["REAL_OPSD_DE"]},
        "other": {"subject": "p01_admin", "role": "plant_admin", "allowed_plant_ids": ["P01"]},
    }))
    h_view = {"Authorization": "Bearer viewer"}
    h_admin = {"Authorization": "Bearer admin"}
    h_other = {"Authorization": "Bearer other"}

    opt = session.post(OPT, json=DEFAULT_OPSD_POLICY, headers=h_view).json()
    payload = {
        "title": "权限测试组合",
        "actor": "spoofed_name",
        "rationale": "验证写权限与身份绑定",
        "request": DEFAULT_OPSD_POLICY,
        "portfolio_token": opt["portfolio_token"],
    }
    assert session.get(PROPOSALS).status_code == 401
    assert session.get(PROPOSALS, headers=h_other).status_code == 403
    assert session.get(PROPOSALS, headers=h_view).json()["can_write"] is False
    assert session.post(PROPOSALS, json=payload, headers=h_view).status_code == 403
    assert session.post(PROPOSALS, json=payload, headers=h_other).status_code == 403

    created = session.post(PROPOSALS, json=payload, headers=h_admin)
    assert created.status_code == 201
    # In token mode, authenticated subject overrides self-reported actor!
    assert created.json()["actor"] == "opsd_admin"
    pid = created.json()["id"]
    assert session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "approve", "revision": 1, "actor": "spoofed", "note": "ok",
    }, headers=h_view).status_code == 403
    approved = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "approve", "revision": 1, "actor": "spoofed", "note": "核准",
    }, headers=h_admin)
    assert approved.status_code == 200 and approved.json()["events"][-1]["actor"] == "opsd_admin"

    # v1 OpenAPI strictly frozen at 33 paths
    assert len(session.get("/openapi.json").json()["paths"]) == 33
    assert session.get("/openapi.json").json()["paths"] == legacy.openapi()["paths"]
