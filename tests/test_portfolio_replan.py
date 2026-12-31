"""Independent calendar and end-to-end tests for execution changes."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from apps.opsd_portfolio_plan import DEFAULT_OPSD_POLICY, ENTERPRISE_DEMO
from apps.platform import app

BASE = "/api/v2/decisions/opsd"
OPT = BASE + "/portfolio/optimize"
PROPOSALS = BASE + "/portfolio/proposals"
OPS = {**DEFAULT_OPSD_POLICY, "schedule_mode": "staggered", "staff_limit": 1}
A, B = "industrial1:reserve", "industrial3:reserve"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    db = tmp_path / "portfolio.db"
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(db))
    with TestClient(app) as s:
        yield s, db


def post(s, url, body, status=200, **kwargs):
    response = s.post(url, json=body, **kwargs)
    assert response.status_code == status, (url, response.text[:300])
    return response.json()


def approved(s, policy=OPS, dispatch=True):
    result = post(s, OPT, policy)
    prop = post(s, PROPOSALS, dict(request=policy, title="错峰改造", actor="经理", rationale="演练",
                                   portfolio_token=result["portfolio_token"]), 201)
    path = PROPOSALS + "/" + prop["id"]
    post(s, path + "/events", dict(operation="approve", revision=1, actor="主管", note="批准"))
    if dispatch:
        send(s, path, 2)
    return path


def send(s, path, revision):
    return post(s, path + "/dispatch", dict(revision=revision, owner="工程组", actor="值长", window_days=7))


def tasks(s, path):
    return {a["item_id"]: f"{BASE}/{a['site']}/tasks/{a['task_id']}"
            for a in s.get(path).json()["dispatch"]["tasks"]}


def simulate(s, path, revision=3, **changes):
    context = s.get(path + "/replan").json()
    args = {**context["conditions"], **changes}
    req = {"revision": revision, "conditions": args}
    preview = post(s, path + "/replan/preview", req)
    return preview, {**req, "actor": "调度员", "note": "按新约束调整", "preview_token": preview["preview_token"]}


def by_id(plan):
    return {r["id"]: r for r in plan["items"]}


def event(s, task, op, rev, status=200):
    return post(s, task + "/events", dict(operation=op, revision=rev, actor="值长", note="执行"), status)


def test_site_delay_preview_then_apply_preserves_approved_snapshot_and_old_events(client):
    s, db = client
    path = approved(s)
    before = s.get(path).json()
    initial_tasks = tasks(s, path)
    expected = s.get(path + "/execution").json()["expected"]
    raw = db.read_bytes()
    preview, req = simulate(s, path, ready_days={"industrial1": 8})
    assert raw == db.read_bytes()
    assert preview["device_control"] is False and preview["can_apply"]
    rows = by_id(preview)
    assert rows[A]["before"]["start_day"] == 1 and rows[A]["after"]["start_day"] == 8
    assert rows[B]["after"]["end_day"] == 7
    assert "site_delay" in rows[A]["reasons"]
    assert preview["after"]["net_yuan"] == 37.8 and preview["after"]["peak_staff"] == 1
    assert preview["delta"]["net_yuan"] == 0
    updated = post(s, path + "/replan", req)
    assert updated["revision"] == 4 and updated["status"] == "dispatched"
    current = s.get(path).json()
    assert current["snapshot"] == before["snapshot"] and current["dispatch"] == before["dispatch"]
    assert current["events"][:3] == before["events"]
    assert current["events"][-1]["operation"] == "replan"
    assert tasks(s, path) == initial_tasks
    assigned = s.get(initial_tasks[A]).json()
    assert assigned["portfolio_ref"]["start_day"] == 1
    assert assigned["execution_plan"]["start_day"] == 8
    assert assigned["events"][-1]["operation"] == "replan"
    trace = s.get(path + "/execution").json()
    assert trace["expected"] == expected
    assert trace["expected"]["total_net_yuan"] == 37.8
    assert by_id(s.get(path + "/replan").json())[A]["before"] == rows[A]["after"]
    assert post(s, path + "/replan", req, 409)["detail"] == "stale_revision"


def test_shortage_then_restore_deferred_tasks_require_new_plan(client):
    s, _ = client
    path = approved(s, DEFAULT_OPSD_POLICY)
    assigned = tasks(s, path)
    adjusted, req = simulate(s, path, staff_limit=1, as_of_day=2)
    assert adjusted["before"]["net_yuan"] == 37.8
    assert adjusted["after"]["net_yuan"] == 27.36 and adjusted["delta"]["net_yuan"] == -10.44
    assert by_id(adjusted)[A]["after"]["deferred"]
    assert "staff_shortage" in adjusted["reasons"]
    assert adjusted["deviations"]["first_shortage_day"] == 2
    assert adjusted["deviations"]["peak_shortage"] == 1
    assert adjusted["deviations"]["late_count"] == 2
    assert by_id(adjusted)[A]["late_days"] == 1
    post(s, path + "/replan", req)
    assert event(s, assigned[A], "start", 2, 409)["detail"] == "task_deferred"
    resumed, req2 = simulate(s, path, 4, restore_day=3)
    assert resumed["after"]["net_yuan"] == 37.8
    assert by_id(resumed)[A]["after"]["deferred"] is False
    assert resumed["after"]["peak_staff"] == 2
    post(s, path + "/replan", req2)
    assert event(s, assigned[A], "start", 3)["status"] == "in_progress"
    assert s.get(path + "/replan").json()["history"][-1]["revision"] == 5


def test_snapshot_stale_after_start_and_running_crew_is_reserved(client):
    s, _ = client
    path = approved(s)
    assigned = tasks(s, path)
    _, stale = simulate(s, path, ready_days={"industrial3": 9})
    event(s, assigned[A], "start", 1)
    assert post(s, path + "/replan", stale, 409)["detail"] == "changed_replan"
    current = s.get(assigned[A]).json()
    plan, req = simulate(s, path, as_of_day=4, remaining_days={A: 5})
    assert by_id(plan)[A]["stage"] == "in_progress"
    assert by_id(plan)[B]["after"]["deferred"]
    assert plan["before"]["net_yuan"] == 27.36 and plan["after"]["net_yuan"] == 0
    assert plan["after"]["staff_days"] == 5
    assert by_id(plan)[A]["overrun_days"] == 1
    assert plan["deviations"]["first_shortage_day"] == 8
    assert plan["deviations"]["shortage_days"] == 1
    blocked, bad = simulate(s, path, staff_limit=0, remaining_days={A: 1})
    assert not blocked["can_apply"] and "running_capacity" in blocked["reasons"]
    assert post(s, path + "/replan", bad, 409)["detail"] == "locked_work_conflict"
    post(s, path + "/replan", req)
    assert s.get(assigned[A]).json() == current
    event(s, assigned[A], "implement", 2)
    later, _ = simulate(s, path, 4)
    assert by_id(later)[A]["stage"] == "implemented"
    assert later["after"]["net_yuan"] == 27.36


def reference_task(s, *, saving=2, comparable=True, reserve=True, site="industrial3", window_days=1):
    """Exercise the field workflow with synthetic readings, not a mock of the eligibility rule."""
    from domain.energy.grid_review import template

    def evidence(day, delta):
        header = template(site).splitlines()[0]
        rows = [f"{site},DE_KN_{site}_grid_import,{day},{h},{10 - (delta if h == 0 else 0)},1,measured"
                for h in range(24)]
        return {"source": "synthetic test", "csv": "\n".join([header, *rows])}

    path = BASE + "/" + site
    scenario = {"date_utc": OPS["date_utc"], "reserve": reserve}
    proposal = post(s, path + "/plan", scenario)
    if window_days > 1:
        from tools.verify_opsd_periods_browser import readings
        before = readings(site)
        after = readings(site, days=window_days, after=True, saving=saving)
    else:
        before = evidence("2025-02-10", 0)
        after = evidence("2025-02-17", saving)
    task = post(s, path + "/tasks", dict(
        scenario=scenario, plan_token=proposal["plan_token"], actor="值长", owner="班组", kind="field",
        due_date="2025-02-12", action="调整负荷", reason="对比", baseline=before, window_days=window_days,
    ), 201)
    url = path + "/tasks/" + task["id"]
    event(s, url, "start", 1)
    post(s, url + "/events", dict(operation="implement", revision=2, actor="a", note="b",
                                  implemented_on="2025-02-04" if window_days > 1 else "2025-02-12", execution_ref="demo"))
    check = post(s, url + "/review", dict(revision=3, after=after))
    post(s, url + "/events", dict(operation="review", revision=3, actor="a", note="核验", after=after,
                                  review_token=check["review_token"], comparable=comparable))
    return task["id"]


@pytest.mark.parametrize(("saving", "adjusted", "delay"), [(2, 12, False), (1.25, 3, True), (0, -12, True),
                                                            (-1, -24, True), (5, 27.36, False)])
def test_same_plan_field_only_revalues_estimates_never_recredits(saving, adjusted, delay, client):
    s, _ = client
    path = approved(s)
    field = reference_task(s, saving=saving)
    totals = s.get(BASE + "/portfolio/summary").json()
    reference = {"field_task_id": field}
    options = by_id(s.get(path + "/replan").json())
    assert options[B]["reference_options"][0]["average_day_yuan"] == saving
    assert not options[A]["reference_options"]
    plan, req = simulate(s, path, references={B: reference})
    row = by_id(plan)[B]
    assert row["after"]["net_yuan"] == adjusted
    assert row["after"]["deferred"] is delay
    assert row["evidence"]["kind"] == "verified_field"
    assert row["evidence"]["credited_to_portfolio_actuals"] is False
    assert row["evidence"]["difference_per_run_yuan"] == round(saving - 3.28, 2)
    assert ("low_return" in row["reasons"]) is (saving < 3.28)
    assert ("payback" in row["reasons"]) is (saving == 1.25)
    assert plan["after"]["net_yuan"] == round(10.44 + (0 if delay else adjusted), 2)
    assert plan["deviations"]["below_target_count"] == int(saving < 3.28)
    assert plan["deviations"]["field_references"] == 1
    post(s, path + "/replan", req)
    assert s.get(BASE + "/portfolio/summary").json() == totals
    trace = s.get(path + "/execution").json()
    assert trace["verified_actual"]["actual_saving_yuan"] is None
    assert trace["expected"]["total_net_yuan"] == 37.8
    again, _ = simulate(s, path, 4)
    assert again["delta"]["net_yuan"] == 0 and not again["can_apply"]
    assert by_id(again)[B]["after"] == row["after"]
    restored, _ = simulate(s, path, 4, references={})
    assert restored["after"]["net_yuan"] == 37.8


@pytest.mark.parametrize("change", [dict(comparable=False), dict(reserve=False), dict(site="industrial1")])
def test_refuses_replay_unconfirmed_and_other_plans(client, change):
    s, _ = client
    path = approved(s)
    foreign = reference_task(s, **change)
    ctx = s.get(path + "/replan").json()
    for key in [foreign, by_id(ctx)[B]["task_id"]]:
        args = {**ctx["conditions"], "references": {B: {"field_task_id": key}}}
        assert post(s, path + "/replan/preview", dict(revision=3, conditions=args), 409)["detail"] == "unmatched_field_result"


def test_still_approved_dispatch_uses_effective_schedule_and_retains_link(client):
    s, _ = client
    path = approved(s, dispatch=False)
    original = s.get(path).json()
    _, req = simulate(s, path, 2, ready_days={"industrial1": 21})
    post(s, path + "/replan", req)
    assert s.get(path).json()["status"] == "approved"
    send(s, path, 3)
    task = s.get(tasks(s, path)[A]).json()
    assert task["execution_plan"]["deferred"] and task["portfolio_ref"]["start_day"] == 1
    event(s, tasks(s, path)[A], "start", 1, 409)
    assert s.get(path).json()["snapshot"] == original["snapshot"]
    fresh, _ = simulate(s, path, 4, ready_days={})
    assert by_id(fresh)[A]["before"]["deferred"] and fresh["after"]["net_yuan"] == 37.8


def test_custom_replans_only_approved_items_and_reported_net_is_labelled(client):
    s, _ = client
    policy = {**ENTERPRISE_DEMO["policy"], "projects": ENTERPRISE_DEMO["projects"], "source": "custom"}
    path = approved(s, policy, dispatch=False)
    snap = s.get(path).json()["snapshot"]
    item = snap["selected"][0]
    manual = {item["id"]: {"source": "厂内月报 · 本周期全成本", "reported_net_yuan": 0}}
    trial, req = simulate(s, path, 2, references=manual)
    assert set(by_id(trial)) == {i["id"] for i in snap["selected"]}
    row = by_id(trial)[item["id"]]
    assert row["after"]["deferred"] and row["evidence"]["kind"] == "reported"
    assert not row["evidence"]["credited_to_portfolio_actuals"]
    assert trial["delta"]["net_yuan"] == -item["net_yuan"]
    post(s, path + "/replan", req)
    assert s.get(path).json()["snapshot"] == snap
    assert post(s, path + "/dispatch", dict(revision=3, owner="a", actor="b"), 409)["detail"] == "custom_portfolio_not_dispatchable"


def test_permissions_subject_scope_and_client_cannot_override_plan(client, monkeypatch):
    s, _ = client
    path = approved(s)
    _, req = simulate(s, path, staff_limit=0)
    preview = {k: req[k] for k in ("revision", "conditions")}
    assert post(s, path + "/replan", dict(req, items=[]), 422)
    assert post(s, path + "/replan", dict(req, note="  "), 422)
    assert post(s, path + "/replan", dict(req, preview_token="0" * 64), 409)
    bad = dict(req, conditions=dict(req["conditions"], staff_limit=1))
    assert post(s, path + "/replan", bad, 409)["detail"] == "changed_replan"
    monkeypatch.setenv("ENERGY_DECISIONS_SITE", "other")
    assert s.get(path + "/replan").status_code == 404
    monkeypatch.delenv("ENERGY_DECISIONS_SITE")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "viewer": {"subject": "auditor", "role": "plant_viewer", "allowed_plant_ids": ["REAL_OPSD_DE"]},
        "admin": {"subject": "chief", "role": "plant_admin", "allowed_plant_ids": ["REAL_OPSD_DE"]},
        "other": {"subject": "other", "role": "plant_admin", "allowed_plant_ids": ["P01"]},
    }))
    v, a, other = [{"Authorization": "Bearer " + key} for key in ["viewer", "admin", "other"]]
    assert s.get(path + "/replan", headers=v).json()["can_write"] is False
    assert s.get(path + "/replan", headers=other).status_code == 403
    assert post(s, path + "/replan/preview", preview, headers=v)["can_apply"]
    post(s, path + "/replan/preview", preview, 403, headers=other)
    for h in [v, other]:
        post(s, path + "/replan", req, 403, headers=h)
    post(s, path + "/replan", req, headers=a)
    assert s.get(path, headers=v).json()["events"][-1]["actor"] == "chief"
    for task in s.get(path, headers=a).json()["dispatch"]["tasks"]:
        url = BASE + "/" + task["site"] + "/tasks/" + task["task_id"]
        assert s.get(url, headers=v).json()["events"][-1]["actor"] == "chief"


def test_strict_scope_constraints_and_history_clock(client):
    s, _ = client
    path = approved(s)
    original, body = simulate(s, path)
    assert not original["can_apply"] and "unchanged" in original["reasons"]
    post(s, path + "/replan", body, 409)
    for changes in [
        dict(staff_limit=2), dict(staff_limit=True), dict(staff_limit=-1),
        dict(as_of_day=0), dict(as_of_day=15), dict(restore_day=15), dict(restore_day=1),
        dict(ready_days={"other": 1}), dict(ready_days={"industrial1": False}), dict(remaining_days={A: 3}),
        dict(references={"other": {"source": "a", "reported_net_yuan": 1}}),
        dict(references={A: {"source": "a", "reported_net_yuan": 0.001}}),
        dict(references={A: {"reported_net_yuan": 1}}),
        dict(references={A: {"field_task_id": "0" * 32, "reported_net_yuan": 1, "source": "a"}}),
        dict(budget_yuan=1e9),
    ]:
        req = {"revision": 3, "conditions": {**body["conditions"], **changes}}
        post(s, path + "/replan/preview", req, 422)
    _, body = simulate(s, path, as_of_day=3)
    post(s, path + "/replan", body)
    req = {"revision": 4, "conditions": {**body["conditions"], "as_of_day": 2}}
    assert post(s, path + "/replan/preview", req, 422)["detail"] == "day_before_last_replan"


def test_concurrent_apply_is_atomic_and_duplicate_rejected(client):
    s, db = client
    path = approved(s)
    _, req = simulate(s, path, ready_days={"industrial1": 7})
    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(lambda _: s.post(path + "/replan", json=req).status_code, range(2)))
    assert sorted(codes) == [200, 409]
    with sqlite3.connect(db) as sql:
        assert sql.execute("SELECT revision FROM decision_tasks").fetchall() == [(2,), (2,)]
        assert sql.execute("SELECT COUNT(*) FROM portfolio_proposal_events").fetchone() == (4,)


def test_replan_failure_rolls_back_both_factory_updates(client, monkeypatch):
    from apps.decision_store import Ledger
    s, db = client
    path = approved(s)
    _, req = simulate(s, path, staff_limit=0)
    before = db.read_bytes()
    record = Ledger._record
    attempted = []

    def fail_second(conn, task_id, revision, detail):
        attempted.append(task_id)
        record(conn, task_id, revision, detail)
        if len(attempted) == 2:
            raise sqlite3.OperationalError("injected")

    monkeypatch.setattr(Ledger, "_record", staticmethod(fail_second))
    post(s, path + "/replan", req, 503)
    assert len(attempted) == 2 and db.read_bytes() == before


def test_edits_between_solve_and_write_are_detected(client, monkeypatch):
    from apps import portfolio_replans, opsd_tasks
    s, _ = client
    path = approved(s)
    assigned = tasks(s, path)
    _, req = simulate(s, path, staff_limit=0)
    original = portfolio_replans._preview

    def start(frame, conditions):
        plan = original(frame, conditions)
        opsd_tasks.record("industrial1", assigned[A].split("/")[-1],
                          {"operation": "start", "revision": 1, "note": "a"}, "u")
        return plan

    monkeypatch.setattr(portfolio_replans, "_preview", start)
    assert post(s, path + "/replan", req, 409)["detail"] == "changed_replan"
    assert s.get(path).json()["revision"] == 3 and s.get(assigned[B]).json()["revision"] == 1


def test_closed_tasks_cannot_return_and_running_window_is_hard(client):
    s, _ = client
    path = approved(s)
    assigned = tasks(s, path)
    event(s, assigned[A], "start", 1)
    blocked, _ = simulate(s, path, as_of_day=14, remaining_days={A: 2})
    assert not blocked["can_apply"] and "running_window" in blocked["reasons"]
    event(s, assigned[B], "cancel", 1)
    closed, _ = simulate(s, path)
    assert not closed["can_apply"] and "nothing_pending" in closed["reasons"]
    assert by_id(closed)[B]["stage"] == "cancelled"


@pytest.mark.parametrize("tamper", ["approval", "history", "task", "duplicate", "missing_event", "case_key"])
def test_reject_broken_links_and_modified_history(client, tamper):
    s, db = client
    path = approved(s)
    _, req = simulate(s, path, as_of_day=3)
    post(s, path + "/replan", req)
    with sqlite3.connect(db) as sql:
        if tamper == "task":
            sql.execute("UPDATE decision_tasks SET scope='other'")
        elif tamper == "missing_event":
            sql.execute("DELETE FROM portfolio_proposal_events WHERE revision=2")
        elif tamper == "case_key":
            saved = json.loads(sql.execute("SELECT payload FROM portfolio_proposals").fetchone()[0])
            link = saved["dispatch"]["tasks"][0]
            link["case_key"] = "broken"
            sql.execute("UPDATE decision_tasks SET case_key='broken' WHERE id=?", (link["task_id"],))
            sql.execute("UPDATE portfolio_proposals SET payload=?", (json.dumps(saved),))
        elif tamper == "history":
            sql.execute("UPDATE portfolio_proposal_events SET payload=json_set(payload, '$.plan.after.net_yuan', 1) "
                        "WHERE revision=4")
        else:
            saved = json.loads(sql.execute("SELECT payload FROM portfolio_proposals").fetchone()[0])
            if tamper == "approval":
                saved["snapshot"]["selected"][0]["net_yuan"] = 0
            else:
                saved["dispatch"]["tasks"][0] = saved["dispatch"]["tasks"][1]
            sql.execute("UPDATE portfolio_proposals SET payload=?", (json.dumps(saved),))
    assert s.get(path + "/replan").status_code == 409


def test_multi_day_evidence_uses_adjusted_daily_amount_and_requires_claimed_days(client):
    s, db = client
    path = approved(s)
    field = reference_task(s, saving=0.07, window_days=7)
    # 0.07 kWh per hour × 24 × 1.25 CNY/kWh = 2.10 CNY/day, not 14.70 per run.
    ref = {B: {"field_task_id": field}}
    preview, req = simulate(s, path, references=ref)
    row = by_id(preview)[B]
    assert row["evidence"]["observed_total_yuan"] == 14.7
    assert row["evidence"]["average_day_yuan"] == 2.1
    assert row["adjusted_net_yuan"] == 13.2  # (2.10 − 0.50) × 12 − 6.00
    assert preview["deviations"]["below_target_count"] == 1
    with sqlite3.connect(db) as sql:
        sql.execute("DELETE FROM decision_review_days WHERE task_id=? AND day='2025-02-10'", (field,))
    assert post(s, path + "/replan", req, 409)["detail"] == "unmatched_field_result"
    assert by_id(s.get(path + "/replan").json())[B]["reference_options"] == []


def test_limited_staff_without_overlapping_bookings_is_not_a_shortage(client):
    s, _ = client
    path = approved(s, DEFAULT_OPSD_POLICY)
    trial, _ = simulate(s, path, as_of_day=8, staff_limit=1)
    assert trial["deviations"]["peak_shortage"] == 0
    assert trial["deviations"]["first_shortage_day"] is None
    assert trial["deviations"]["late_count"] == 2
    assert trial["after"]["net_yuan"] == 27.36


def test_jwt_replan_uses_authenticated_subject_in_both_ledgers(client, monkeypatch):
    from apps.api import auth
    s, _ = client
    path = approved(s)
    assigned = tasks(s, path)
    _, req = simulate(s, path, staff_limit=0)
    monkeypatch.setenv("ENERGY_AUTH_MODE", "jwt")
    monkeypatch.setenv("ENERGY_JWT_SECRET", "replan-test-only-" + "x" * 40)
    monkeypatch.setenv("ENERGY_JWT_USERS_JSON", json.dumps({"planner": {
        "subject": "shift-manager", "role": "plant_admin", "allowed_plant_ids": ["REAL_OPSD_DE"],
        "password_hash": auth.hash_password("test-password", iterations=100_000),
    }}))
    token = post(s, "/api/v2/decisions/auth/login", {"username": "planner", "password": "test-password"})
    headers = {"Authorization": "Bearer " + token["access_token"]}
    post(s, path + "/replan", req, headers=headers)
    for url in (path, *assigned.values()):
        assert s.get(url, headers=headers).json()["events"][-1]["actor"] == "shift-manager"
