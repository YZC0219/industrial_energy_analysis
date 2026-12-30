"""Read-only deviation previews and atomic, append-only scheduling decisions."""
from __future__ import annotations

import json

from apps import decisions, opsd_tasks, portfolio_evidence, portfolio_ledger
from apps.decision_store import Ledger
from apps.portfolio_ledger import _check_plan, _encode, _now, _work_window
from domain.energy.remediation import Conflict
from intelligence.optimization.portfolio_replan import reschedule
from intelligence.optimization.portfolio_schedule import duration

STAGES = {"assigned", "in_progress", "implemented", "reviewed", "cancelled"}


def _links(prop, items):
    if prop["status"] == "approved" and not prop["dispatch"]:
        return {}
    rows = (prop["dispatch"] or {}).get("tasks") or []
    links = {r.get("item_id"): r for r in rows}
    if (prop["status"] != "dispatched" or prop["snapshot"]["source"] != "opsd"
            or len({r.get("task_id") for r in rows}) != len(items) or len(rows) != len(items)
            or set(links) != {item["id"] for item in items}):
        raise Conflict("replan_link_changed")
    return links


def _linked_task(db, prop, link, item, current):
    site = item["site"]
    scope = opsd_tasks.ledger(site).scope
    row = db.execute("""
        SELECT t.*, e.payload AS latest FROM decision_tasks t
        JOIN decision_events e ON t.id=e.task_id AND t.revision=e.revision
        WHERE t.scope=? AND t.id=?
    """, (scope, link.get("task_id"))).fetchone()
    if not row:
        raise Conflict("replan_link_changed")
    data = json.loads(row["payload"])
    ref = data.get("portfolio_ref") or {}
    snapshot = data.get("snapshot") or {}
    plan = snapshot.get("plan") or {}
    dispatch = prop["dispatch"]
    baseline = (snapshot.get("baseline") or {}).get("date_utc")
    if (dispatch.get("kind") != "replay" or dispatch.get("window_days") not in (1, 7, 14, 28)
            or dispatch["kind"] != link.get("kind") or dispatch["window_days"] != link.get("window_days")
            or not baseline or link.get("baseline_date") != baseline
            or row["case_key"] != opsd_tasks.assignment_key(site, dispatch["kind"], baseline, dispatch["window_days"])
            or row["case_key"] != link.get("case_key") or row["status"] not in STAGES
            or site != link.get("site") or site != plan.get("site")
            or plan.get("date_utc") != prop["snapshot"]["date_utc"]
            or plan.get("saving_yuan") != item["saving_yuan"] or not snapshot.get("plan_token")
            or ref.get("proposal_id") != prop["id"] or ref.get("item_id") != item["id"]
            or ref.get("portfolio_token") != prop["snapshot"]["portfolio_token"]
            or any(v.get("option_key") != item["option_key"] or _work_window(v) != _work_window(item)
                   for v in (link, ref))
            or link.get("kind") != data.get("kind") or link.get("window_days") != data.get("window_days")
            or data.get("execution_plan", item["approved"]) != current):
        raise Conflict("replan_link_changed")
    options = portfolio_evidence.field_options(db, scope, snapshot) if row["status"] == "assigned" else []
    return {
        "task_id": row["id"], "task_revision": row["revision"], "stage": row["status"],
        "reference_options": options,
    }


def _defaults(policy, prior, items):
    base = prior["conditions"] if prior else {
        "as_of_day": 1, "staff_limit": policy["staff_limit"], "restore_day": None,
        "remaining_days": {}, "ready_days": {}, "references": {},
    }
    waiting = [r for r in items if r["stage"] == "assigned"]
    return {
        **base,
        "ready_days": {r["site"]: base["ready_days"][r["site"]] for r in waiting if r["site"] in base["ready_days"]},
        "remaining_days": {r["id"]: base["remaining_days"].get(r["id"], max(1, duration(r)))
                           for r in items if r["stage"] == "in_progress"},
        "references": {r["id"]: base["references"][r["id"]] for r in waiting if r["id"] in base["references"]},
    }


def _frame(db, repo, proposal_id, revision=None):
    prop = repo.read_in_tx(db, proposal_id)
    if revision is not None and revision != prop["revision"]:
        raise Conflict("stale_revision")
    if prop["status"] not in {"approved", "dispatched"}:
        raise Conflict("invalid_transition")
    snap = prop["snapshot"]
    _check_plan(snap)
    if not snap.get("selected") or "schedule" not in snap:
        raise Conflict("missing_schedule")
    history = portfolio_ledger.replan_history(prop)
    prior = history[-1]["plan"] if history else None
    previous = {r["id"]: r["after"] for r in prior["items"]} if prior else {}
    links = _links(prop, snap["selected"])
    items = []
    for item in snap["selected"]:
        approved = {**_work_window(item), "net_yuan": item["net_yuan"], "deferred": False}
        before = previous.get(item["id"], approved)
        row = {**item, "approved": approved, "before": before, "stage": "assigned",
               "task_id": None, "task_revision": None, "reference_options": []}
        if links:
            row.update(_linked_task(db, prop, links[item["id"]], row, before))
        items.append(row)
    return {
        "proposal_id": proposal_id, "title": prop["title"], "status": prop["status"],
        "revision": prop["revision"], "portfolio_token": snap["portfolio_token"],
        "policy": snap["policy"], "runs": snap.get("runs"), "source": snap["source"],
        "conditions": _defaults(snap["policy"], prior, items), "items": items, "history": history,
        "device_control": False,
    }


def context(proposal_id: str, revision: int | None = None) -> dict:
    repo = portfolio_ledger.store()
    if not repo.path.is_file():
        raise LookupError("proposal_not_found")
    with repo.connection() as db:
        db.execute("BEGIN")
        return _frame(db, repo, proposal_id, revision)


def _compute(frame, conditions):
    if conditions["as_of_day"] < frame["conditions"]["as_of_day"]:
        raise ValueError("day_before_last_replan")
    refs = conditions["references"]
    pending = {r["id"] for r in frame["items"] if r["stage"] == "assigned"}
    if refs.keys() - pending:
        raise ValueError("invalid_replan_reference")
    policy = frame["policy"]
    rows = [portfolio_evidence.adjust(r, refs.get(r["id"]), frame["runs"], policy["max_payback_runs"])
            for r in frame["items"]]
    result = reschedule(rows, policy, conditions)
    if (result["can_apply"] and frame["conditions"] == conditions
            and all(r["before"] == r["after"] for r in result["items"])):
        result["can_apply"] = False
        result["reasons"].append("unchanged")
    return {
        **result, "conditions": conditions, "revision": frame["revision"],
        "proposal_id": frame["proposal_id"], "portfolio_token": frame["portfolio_token"],
        "device_control": False, "is_estimate": True,
    }


def _preview(frame, conditions):
    plan = _compute(frame, conditions)
    return {**plan, "preview_token": decisions.fingerprint(["replan-v1", frame, plan])}


def preview(proposal_id: str, body: dict) -> dict:
    return _preview(context(proposal_id, body["revision"]), body["conditions"])


def _record_task(db, row, event, revision):
    scope = opsd_tasks.ledger(row["site"]).scope
    key = (row["task_id"], scope, row["task_revision"])
    saved = db.execute("SELECT payload FROM decision_tasks WHERE id=? AND scope=? AND revision=? AND status='assigned'",
                       key).fetchone()
    if not saved:
        raise Conflict("changed_replan")
    payload = {**json.loads(saved["payload"]), "execution_plan": row["after"]}
    db.execute("UPDATE decision_tasks SET payload=?, revision=revision+1 WHERE id=? AND scope=? AND revision=?",
               (_encode(payload), *key))
    Ledger._record(db, row["task_id"], row["task_revision"] + 1, {
        "operation": "replan", "actor": event["actor"], "note": event["note"], "proposal_revision": revision,
        "execution_plan": row["after"], "previous_plan": row["before"], "reasons": row["reasons"],
    })


def apply(proposal_id: str, body: dict, actor: str) -> dict:
    """Solve outside SQLite. Compare all inputs again under the one shared writer lock."""
    frame = context(proposal_id, body["revision"])
    try:
        plan = _preview(frame, body["conditions"])
    except ValueError as exc:
        # A task may have started or closed since the user's preview.
        if str(exc) in {"need_remaining_days", "invalid_replan_site", "invalid_replan_reference"}:
            raise Conflict("changed_replan") from exc
        raise
    if plan["preview_token"] != body["preview_token"]:
        raise Conflict("changed_replan")
    if not plan["can_apply"]:
        if "unchanged" in plan["reasons"]:
            raise Conflict("unchanged")
        raise Conflict("nothing_pending" if not plan["remaining_count"] else "locked_work_conflict")
    repo = portfolio_ledger.store()
    revision = body["revision"] + 1
    event = {"operation": "replan", "actor": actor, "note": body["note"], "status": frame["status"],
             "plan": plan, "plan_token": decisions.fingerprint(plan)}
    with repo.connection(write=True) as db:
        if _frame(db, repo, proposal_id, body["revision"]) != frame:
            raise Conflict("changed_replan")
        stamp = _now()
        for row in plan["items"]:
            if row["task_id"] and row["stage"] == "assigned":
                _record_task(db, row, event, revision)
        db.execute("UPDATE portfolio_proposals SET revision=?,updated_at=? WHERE id=? AND scope=? AND revision=?",
                   (revision, stamp, proposal_id, repo.scope, body["revision"]))
        db.execute("INSERT INTO portfolio_proposal_events(proposal_id,revision,recorded_at,payload) VALUES(?,?,?,?)",
                   (proposal_id, revision, stamp, _encode(event)))
    return {"revision": revision, "status": frame["status"], "proposal_id": proposal_id,
            "recorded_at": stamp, "device_control": False, "plan": plan}
