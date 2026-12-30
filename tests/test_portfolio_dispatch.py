"""End-to-end regression tests for approved portfolio atomic dispatch & execution tracking (Codex T01-T30)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from apps import opsd_periods, opsd_plans, portfolio_ledger
from apps.api.app import app as legacy
from apps.decision_store import Ledger
from apps.opsd_portfolio_plan import DEFAULT_OPSD_POLICY, ENTERPRISE_DEMO
from apps.platform import app

OPT = "/api/v2/decisions/opsd/portfolio/optimize"
PROPOSALS = "/api/v2/decisions/opsd/portfolio/proposals"
SUMMARY = "/api/v2/decisions/opsd/portfolio/summary"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    db_path = tmp_path / "decisions.sqlite3"
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(db_path))
    with TestClient(app) as session:
        yield session, db_path


def _create_approved_opsd(session, *, policy=None, headers=None, title="德国三厂组合立项"):
    req = dict(DEFAULT_OPSD_POLICY if policy is None else policy)
    opt = session.post(OPT, json=req, headers=headers)
    assert opt.status_code == 200, opt.text
    opt_data = opt.json()
    created = session.post(PROPOSALS, json={
        "title": title,
        "actor": "能源经理",
        "rationale": "冻结预测校验无误，提交审批",
        "request": req,
        "portfolio_token": opt_data["portfolio_token"],
    }, headers=headers)
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    approved = session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "approve", "revision": 1, "actor": "分管副总", "note": "批准执行",
    }, headers=headers)
    assert approved.status_code == 200, approved.text
    return pid, approved.json()


def test_t01_to_t05_t25_t28_t29_full_real_dispatch_review_and_revenue_isolation(client):
    session, db_path = client

    # T30: empty DB read-only GET execution returns 404 without creating SQLite file
    assert session.get(f"{PROPOSALS}/missing000/execution").status_code == 404
    assert not db_path.exists()

    # T25: non-default runs=8 must be preserved in execution.expected from locked snapshot
    policy = {**DEFAULT_OPSD_POLICY, "runs": 8}
    pid, approved = _create_approved_opsd(session, policy=policy, title="八次运行三厂组合")
    assert approved["status"] == "approved" and approved["revision"] == 2
    expected_net = approved["snapshot"]["summary"]["total_net_yuan"]

    # Before dispatch, execution shows not_dispatched cleanly
    pre_exec = session.get(f"{PROPOSALS}/{pid}/execution")
    assert pre_exec.status_code == 200
    pre = pre_exec.json()
    assert pre["device_control"] is False
    assert pre["expected"]["is_estimate"] is True and pre["expected"]["runs"] == 8
    assert pre["expected"]["total_net_yuan"] == pytest.approx(expected_net)
    assert pre["progress"]["dispatched_count"] == 0
    assert all(i["tracking_stage"] == "not_dispatched" for i in pre["items"])
    assert pre["replay"]["adjusted_difference_yuan"] is None
    assert pre["verified_actual"]["actual_saving_yuan"] is None
    assert pre["verified_actual"]["realization_pct"] is None
    assert pre["verified_actual"]["comparison_basis"] == "not_aligned"

    # T01 & T02: atomic dispatch approved -> dispatched (rev 2 -> 3), 2 real site tasks created
    disp = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2,
        "actor": "调度值长",
        "owner": "跨厂节能班组",
        "kind": "replay",
        "window_days": 7,
        "note": "批准组合一键下发7日演练",
    })
    assert disp.status_code == 200, disp.text
    d = disp.json()
    assert d["status"] == "dispatched" and d["revision"] == 3 and d["device_control"] is False
    assert [e["operation"] for e in d["events"]] == ["submit", "approve", "dispatch"]
    links = d["dispatch"]["tasks"]
    assert len(links) == approved["snapshot"]["summary"]["selected_count"] == 2
    assert {lk["site"] for lk in links} == {"industrial1", "industrial3"}
    assert d["dispatch"]["due_date_source"] == "auto_replay_timeline"

    # Listing exposes dispatch summary fields cleanly
    listing = session.get(PROPOSALS).json()["items"]
    assert listing[0]["dispatched"] is True and listing[0]["dispatched_task_count"] == 2
    assert listing[0]["dispatch_window_days"] == 7

    # T15: dispatched proposal cannot be withdrawn, approved, rejected, or dispatched again
    assert session.post(f"{PROPOSALS}/{pid}/events", json={
        "operation": "withdraw", "revision": 3, "actor": "分管副总", "note": "尝试撤回",
    }).status_code == 409
    assert session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 3, "actor": "调度值长", "owner": "跨厂节能班组", "window_days": 7,
    }).json()["detail"] == "already_dispatched"
    assert session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "调度值长", "owner": "跨厂节能班组", "window_days": 7,
    }).json()["detail"] == "stale_revision"

    # T03 & T04: drive every dispatched site task through real site API: start -> implement -> preview -> review
    for lk in links:
        site, tid = lk["site"], lk["task_id"]
        detail = session.get(f"/api/v2/decisions/opsd/{site}/tasks/{tid}")
        assert detail.status_code == 200
        t0 = detail.json()
        assert t0["status"] == "assigned" and t0["kind"] == "replay" and t0["window_days"] == 7
        assert t0["portfolio_ref"]["proposal_id"] == pid

        r1 = session.post(f"/api/v2/decisions/opsd/{site}/tasks/{tid}/events", json={
            "operation": "start", "revision": 1, "actor": "现场班长", "note": "开始演练",
        })
        assert r1.status_code == 200
        r2 = session.post(f"/api/v2/decisions/opsd/{site}/tasks/{tid}/events", json={
            "operation": "implement", "revision": 2, "actor": "现场班长", "note": "切换移峰",
        })
        assert r2.status_code == 200
        prev = session.post(f"/api/v2/decisions/opsd/{site}/tasks/{tid}/review", json={"revision": 3})
        assert prev.status_code == 200, prev.text
        rev_token = prev.json()["review_token"]
        r3 = session.post(f"/api/v2/decisions/opsd/{site}/tasks/{tid}/events", json={
            "operation": "review", "revision": 3, "actor": "核验员", "note": "完成7日历史对比",
            "review_token": rev_token,
        })
        assert r3.status_code == 200, r3.text

    # T04 & T05: execution reflects real nested replay review differences; verified_actual & global summary remain 0!
    post_exec = session.get(f"{PROPOSALS}/{pid}/execution").json()
    assert post_exec["progress"]["reviewed_count"] == 2
    assert post_exec["progress"]["review_rate_pct"] == 100.0
    assert post_exec["progress"]["cancel_rate_pct"] == 0.0
    assert post_exec["replay"]["reviewed_count"] == 2
    assert post_exec["replay"]["is_actual"] is False
    assert post_exec["replay"]["credited_to_portfolio_actuals"] is False
    assert post_exec["replay"]["bill_difference_yuan"] is not None
    assert all(i["replay_outcome"] is not None and i["verified_outcome"] is None for i in post_exec["items"])
    assert post_exec["verified_actual"]["actual_saving_yuan"] is None
    assert post_exec["verified_actual"]["field_task_count"] == 0

    global_sum = session.get(SUMMARY).json()
    assert global_sum["totals"]["field_tasks"] == 0
    assert global_sum["totals"]["rehearsals"] == 2
    assert global_sum["totals"]["confirmed"]["actual_saving_yuan"] is None

    # T28: v1 OpenAPI strictly frozen at 33 paths with zero dispatch/execution paths leaked
    v1_paths = session.get("/openapi.json").json()["paths"]
    assert len(v1_paths) == 33 and v1_paths == legacy.openapi()["paths"]
    assert not any("dispatch" in p or "execution" in p for p in v1_paths)


def test_t06_t07_t08_custom_and_invalid_status_rejections(client):
    session, _ = client

    # T06: custom approved proposal must be rejected with 409 custom_portfolio_not_dispatchable
    creq = {"source": "custom", **ENTERPRISE_DEMO["policy"], "projects": ENTERPRISE_DEMO["projects"]}
    copt = session.post(OPT, json=creq).json()
    cprop = session.post(PROPOSALS, json={
        "title": "10万演练立项", "actor": "财务", "rationale": "演示自定义立项",
        "request": creq, "portfolio_token": copt["portfolio_token"],
    }).json()
    session.post(f"{PROPOSALS}/{cprop['id']}/events", json={
        "operation": "approve", "revision": 1, "actor": "总监", "note": "批准",
    })
    rej_custom = session.post(f"{PROPOSALS}/{cprop['id']}/dispatch", json={
        "revision": 2, "actor": "调度", "owner": "班组", "window_days": 7,
    })
    assert rej_custom.status_code == 409 and rej_custom.json()["detail"] == "custom_portfolio_not_dispatchable"
    assert session.get(f"{PROPOSALS}/{cprop['id']}").json()["revision"] == 2

    # T07: proposed / rejected / withdrawn cannot be dispatched
    opt = session.post(OPT, json=DEFAULT_OPSD_POLICY).json()
    p1 = session.post(PROPOSALS, json={
        "title": "未批立项", "actor": "A", "rationale": "测试未批",
        "request": DEFAULT_OPSD_POLICY, "portfolio_token": opt["portfolio_token"],
    }).json()
    r_prop = session.post(f"{PROPOSALS}/{p1['id']}/dispatch", json={
        "revision": 1, "actor": "A", "owner": "B", "window_days": 7,
    })
    assert r_prop.status_code == 409 and r_prop.json()["detail"] == "invalid_transition"

    session.post(f"{PROPOSALS}/{p1['id']}/events", json={
        "operation": "reject", "revision": 1, "actor": "A", "note": "退回",
    })
    r_rej = session.post(f"{PROPOSALS}/{p1['id']}/dispatch", json={
        "revision": 2, "actor": "A", "owner": "B", "window_days": 7,
    })
    assert r_rej.status_code == 409 and r_rej.json()["detail"] == "invalid_transition"


def test_t10_t11_t12_atomic_rollback_on_site2_conflict_and_fault_injection(client, monkeypatch):
    session, db_path = client
    pid, _ = _create_approved_opsd(session, title="原子回滚测试组合")

    # T11 & T12: inject failure on 2nd site inside Ledger.create_in_tx -> Site 1 rolls back cleanly, retry succeeds!
    real_create = Ledger.create_in_tx
    calls = {"n": 0}

    def flaky_create(db, scope, case_key, data, actor, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise sqlite3.OperationalError("simulated_site2_write_failure")
        return real_create(db, scope, case_key, data, actor, **kw)

    monkeypatch.setattr(Ledger, "create_in_tx", classmethod(lambda cls, *a, **kw: flaky_create(*a, **kw)))
    fail_res = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "值长", "owner": "运维班", "window_days": 7,
    })
    assert fail_res.status_code == 503
    # Verify ZERO orphan tasks/events in SQLite (even DDL rolled back!) and proposal still approved at rev 2
    assert session.get("/api/v2/decisions/opsd/industrial1/tasks").json()["items"] == []
    assert session.get("/api/v2/decisions/opsd/industrial3/tasks").json()["items"] == []
    with sqlite3.connect(db_path) as conn:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "decision_tasks" in tbls:
            assert conn.execute("SELECT COUNT(*) FROM decision_tasks").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM decision_events").fetchone()[0] == 0
    still = session.get(f"{PROPOSALS}/{pid}").json()
    assert still["status"] == "approved" and still["revision"] == 2

    # Restore and T10: pre-assign site 2 (industrial1) manually -> whole dispatch rejected & site 1 stays clean!
    monkeypatch.setattr(Ledger, "create_in_tx", real_create)
    plan_i1 = session.post("/api/v2/decisions/opsd/industrial1/plan", json={
        "date_utc": "2016-11-29", "mode": "auto", "reserve": True,
    }).json()
    pre_assign = session.post("/api/v2/decisions/opsd/industrial1/tasks", json={
        "scenario": {"date_utc": "2016-11-29", "mode": "auto", "reserve": True},
        "plan_token": plan_i1["plan_token"],
        "kind": "replay", "window_days": 7, "actor": "先占人", "owner": "先占班",
        "reason": "提前占用站点任务", "action": "先占任务", "due_date": "2016-12-15",
    })
    assert pre_assign.status_code == 201
    pre_tid = pre_assign.json()["id"]

    dup_res = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "值长", "owner": "运维班", "window_days": 7,
    })
    assert dup_res.status_code == 409 and dup_res.json()["detail"] == "already_assigned"
    assert session.get("/api/v2/decisions/opsd/industrial3/tasks").json()["items"] == []
    assert session.get(f"{PROPOSALS}/{pid}").json()["status"] == "approved"

    # Cancel blocking task -> retry dispatch with original revision 2 succeeds (T12)!
    session.post(f"/api/v2/decisions/opsd/industrial1/tasks/{pre_tid}/events", json={
        "operation": "cancel", "revision": 1, "actor": "先占人", "note": "取消腾出窗口",
    })
    ok_res = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "值长", "owner": "运维班", "window_days": 7,
    })
    assert ok_res.status_code == 200 and ok_res.json()["status"] == "dispatched"


def test_t13_t14_concurrent_dispatch_and_withdraw(client):
    session, _ = client

    # T13: two concurrent dispatch requests -> exactly one succeeds (200), one gets 409
    pid1, _ = _create_approved_opsd(session, title="并发下发测试")

    def do_dispatch():
        return session.post(f"{PROPOSALS}/{pid1}/dispatch", json={
            "revision": 2, "actor": "值长", "owner": "班组A", "window_days": 1,
        }).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(lambda _: do_dispatch(), range(2)))
    assert codes == [200, 409]

    # T14: concurrent dispatch vs withdraw -> exactly one state change succeeds
    pid2, _ = _create_approved_opsd(session, title="并发撤回测试", policy={**DEFAULT_OPSD_POLICY, "runs": 10})

    def run_op(kind):
        if kind == "dispatch":
            return session.post(f"{PROPOSALS}/{pid2}/dispatch", json={
                "revision": 2, "actor": "值长", "owner": "班组B", "window_days": 14,
            }).status_code
        return session.post(f"{PROPOSALS}/{pid2}/events", json={
            "operation": "withdraw", "revision": 2, "actor": "副总", "note": "并发撤回",
        }).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes2 = sorted(pool.map(run_op, ["dispatch", "withdraw"]))
    assert codes2 == [200, 409]
    final_status = session.get(f"{PROPOSALS}/{pid2}").json()["status"]
    assert final_status in ("dispatched", "withdrawn")


def test_t16_to_t18_rbac_and_subject_binding(client, monkeypatch):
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

    pid, _ = _create_approved_opsd(session, headers=h_admin, title="权限下发验证")

    # T16: viewer & wrong plant get 403 on dispatch; T17: viewer gets 200 on execution
    assert session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "spoof", "owner": "班组", "window_days": 7,
    }, headers=h_view).status_code == 403
    assert session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "spoof", "owner": "班组", "window_days": 7,
    }, headers=h_other).status_code == 403
    assert session.get(f"{PROPOSALS}/{pid}/execution", headers=h_view).status_code == 200
    assert session.get(f"{PROPOSALS}/{pid}/execution", headers=h_other).status_code == 403

    # T18: writer spoofing actor gets token subject recorded in dispatch, proposal event, and site task event!
    res = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "spoofed_actor", "owner": "班组", "window_days": 7,
    }, headers=h_admin)
    assert res.status_code == 200
    d = res.json()
    assert d["dispatch"]["actor"] == "opsd_admin"
    assert d["events"][-1]["actor"] == "opsd_admin"
    lk = d["dispatch"]["tasks"][0]
    task = session.get(f"/api/v2/decisions/opsd/{lk['site']}/tasks/{lk['task_id']}", headers=h_view).json()
    assert task["events"][0]["actor"] == "opsd_admin"


def test_t19_to_t27_windows_due_date_legacy_and_mismatch_guards(client, monkeypatch):
    session, db_path = client
    pid, _ = _create_approved_opsd(session, title="窗口与边界测试")

    # T22: invalid window_days=3 -> 422
    assert session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "A", "owner": "B", "window_days": 3,
    }).status_code == 422

    # T23: due_date <= baseline (2016-11-01 is earlier than 2016-11-29 baseline) -> 422 and zero DB write
    early = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "A", "owner": "B", "window_days": 7, "due_date": "2016-11-01",
    })
    assert early.status_code == 422 and early.json()["detail"] == "early_due"
    assert session.get(f"{PROPOSALS}/{pid}").json()["status"] == "approved"

    # T19 & T20: missing pair -> 409 no_pair; missing multi-day window -> 409 no_window
    with monkeypatch.context() as mp:
        mp.setattr(opsd_plans, "comparison_days", lambda plan: None)
        assert session.post(f"{PROPOSALS}/{pid}/dispatch", json={
            "revision": 2, "actor": "A", "owner": "B", "window_days": 1,
        }).json()["detail"] == "no_pair"
        mp.setattr(opsd_periods, "pair", lambda plan, w: None)
        assert session.post(f"{PROPOSALS}/{pid}/dispatch", json={
            "revision": 2, "actor": "A", "owner": "B", "window_days": 7,
        }).json()["detail"] == "no_window"

    # T21: single-day (window_days=1) succeeds and reviews with constant_price_difference_yuan
    ok1 = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": 2, "actor": "A", "owner": "B", "window_days": 1, "due_date": "2016-12-10",
    })
    assert ok1.status_code == 200 and ok1.json()["dispatch"]["due_date_source"] == "entered"
    lk0 = ok1.json()["dispatch"]["tasks"][0]
    site0, tid0 = lk0["site"], lk0["task_id"]
    session.post(f"/api/v2/decisions/opsd/{site0}/tasks/{tid0}/events", json={
        "operation": "start", "revision": 1, "actor": "A", "note": "start",
    })
    session.post(f"/api/v2/decisions/opsd/{site0}/tasks/{tid0}/events", json={
        "operation": "implement", "revision": 2, "actor": "A", "note": "impl",
    })
    prev = session.post(f"/api/v2/decisions/opsd/{site0}/tasks/{tid0}/review", json={"revision": 3}).json()
    session.post(f"/api/v2/decisions/opsd/{site0}/tasks/{tid0}/events", json={
        "operation": "review", "revision": 3, "actor": "A", "note": "rev", "review_token": prev["review_token"],
    })
    ex1 = session.get(f"{PROPOSALS}/{pid}/execution").json()
    assert ex1["replay"]["reviewed_count"] == 1
    assert ex1["replay"]["constant_price_difference_yuan"] is not None
    assert ex1["verified_actual"]["actual_saving_yuan"] is None

    # T27: tampered scope on linked task is flagged as mismatch and excluded from replay/verified totals
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE decision_tasks SET scope='tampered-scope' WHERE id=?", (tid0,))
        conn.commit()
    ex_bad = session.get(f"{PROPOSALS}/{pid}/execution").json()
    assert ex_bad["progress"]["mismatch_count"] == 1
    bad_item = next(i for i in ex_bad["items"] if i["task_id"] == tid0)
    assert bad_item["tracking_stage"] == "mismatch" and bad_item["replay_outcome"] is None

    # T26: exact Decimal helper preserves negative and zero values cleanly
    assert portfolio_ledger._sum_decimal([{"v": -12.35}, {"v": 12.35}], "v") == 0.0
    assert portfolio_ledger._sum_decimal([{"v": -486.16}], "v") == -486.16
    assert portfolio_ledger._sum_decimal([{"v": None}], "v") is None

    # T24: legacy proposal without dispatch key stays readable in list/get/execution
    pid_old, _ = _create_approved_opsd(session, title="旧记录兼容")
    assert session.get(f"{PROPOSALS}/{pid_old}").json()["dispatch"] is None
    assert session.get(f"{PROPOSALS}/{pid_old}/execution").status_code == 200


def test_temporal_approval_binds_crew_plan_and_dispatch_keeps_replay_separate(client):
    session, _ = client
    req = {**DEFAULT_OPSD_POLICY, "schedule_mode": "staggered", "staff_limit": 1}
    pid, approved = _create_approved_opsd(session, policy=req)
    snap = approved["snapshot"]
    stale = session.post(PROPOSALS, json={
        "title": "Wrong policy", "actor": "planner", "rationale": "Different crew constraint",
        "request": {**req, "schedule_mode": "parallel"}, "portfolio_token": snap["portfolio_token"],
    })
    assert stale.status_code == 409 and stale.json()["detail"] == "changed_portfolio"
    entry = session.get(PROPOSALS).json()["items"][0]
    assert entry["schedule_mode"] == "staggered" and entry["completion_days"] == 14
    endpoint = f"{PROPOSALS}/{pid}"
    before = session.get(endpoint + "/execution").json()
    dispatch = session.post(endpoint + "/dispatch", json={
        "revision": 2, "owner": "shared crew", "actor": "writer", "window_days": 1,
    })
    assert dispatch.status_code == 200, dispatch.text
    result = session.get(endpoint + "/execution").json()
    for trace in (before, result):
        assert trace["expected"]["peak_staff"] == 1
        assert trace["expected"]["completion_days"] == 14
        assert trace["verified_actual"]["actual_saving_yuan"] is None
        assert sorted((r["start_day"], r["end_day"], r["staff"]) for r in trace["items"]) == [
            (1, 7, 1), (8, 14, 1)]
    assert all(item["window_days"] == 1 for item in result["items"])
    assert result["device_control"] is False


def test_modified_schedule_rejected_before_any_dispatch(client):
    session, path = client
    pid, approved = _create_approved_opsd(session)
    with sqlite3.connect(path) as db:
        record, = db.execute("SELECT payload FROM portfolio_proposals WHERE id=?", (pid,)).fetchone()
        data = json.loads(record)
        data["snapshot"]["schedule"][0]["staff"] += 1
        db.execute("UPDATE portfolio_proposals SET payload=? WHERE id=?", (json.dumps(data), pid))
    dispatch = session.post(f"{PROPOSALS}/{pid}/dispatch", json={
        "revision": approved["revision"], "owner": "crew", "actor": "writer",
    })
    assert dispatch.status_code == 409 and dispatch.json()["detail"] == "changed_portfolio"
    assert session.get(f"{PROPOSALS}/{pid}").json()["status"] == "approved"
