"""Local remediation ledger for OPSD scenarios. Public snapshots are read-only."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os

from apps import decisions, opsd_plans
from apps.decision_store import Ledger
from domain.energy import grid_review
from domain.energy.load_profile import PlanGap
from domain.energy.remediation import Conflict, advance
from intelligence.optimization.grid_shift import Limits


def today() -> date:
    return datetime.now(timezone.utc).date()


def ledger(site: str) -> Ledger:
    scope = decisions.fingerprint(["opsd-actions-v1", "REAL_OPSD_DE", grid_review.meter_id(site),
                                   os.getenv("ENERGY_DECISIONS_SITE", "")])
    return Ledger(decisions.ledger().path, scope)


def _proposal(site: str, scenario: dict):
    options = scenario.copy()
    day, mode = options.pop("date_utc"), options.pop("mode")
    rates = options.pop("prices_yuan_per_kwh", None)
    try:
        plan = opsd_plans.plan(site, day, mode, Limits(**options), rates)
    except PlanGap as exc:
        raise Conflict(str(exc)) from exc
    pair = opsd_plans.comparison_days(plan)
    return plan, pair, decisions.fingerprint([plan, pair])


def proposal(site: str, scenario: dict) -> dict:
    plan, pair, token = _proposal(site, scenario)
    return {**plan, "plan_token": token, "replay": grid_review.replay_summary(pair)}


def summary(task: dict, latest: dict) -> dict:
    plan = task["snapshot"]["plan"]
    review = latest.get("review", {})
    return {
        "site": plan["site"], "date_utc": plan["date_utc"], "kind": task["kind"],
        "baseline_date": task["snapshot"]["baseline"]["date_utc"],
        "expected_saving_yuan": plan["saving_yuan"], "expected_saved_kwh": plan["saved_kwh"],
        "actual_saving_yuan": review.get("actual_saving_yuan"),
        "actual_saved_kwh": review.get("actual_saved_kwh"),
        "comparable": latest.get("comparable"),
    }


def detail(task: dict) -> dict:
    return {**task, **summary(task, task["events"][-1])}


def assign(site: str, body: dict, actor: str) -> dict:
    plan, pair, token = _proposal(site, body["scenario"])
    if token != body["plan_token"]:
        raise Conflict("changed_plan")
    snapshot = {"plan": plan, "plan_token": token}
    kind = body["kind"]
    if kind == "replay":
        if body.get("baseline") is not None:
            raise ValueError("unexpected_evidence")
        if not pair:
            raise Conflict("no_pair")
        snapshot["baseline"], snapshot["replay_after"] = pair
    else:
        if not body.get("baseline"):
            raise ValueError("need_baseline")
        snapshot["baseline"] = grid_review.measured_day(site, body["baseline"], today())
    first = snapshot["baseline"]["date_utc"]
    if body["due_date"] <= first:
        raise ValueError("early_due")
    key = decisions.fingerprint([site, kind, first])
    task = {k: body[k] for k in ("kind", "owner", "reason", "action", "due_date")}
    try:
        return detail(ledger(site).create(key, {**task, "snapshot": snapshot}, actor))
    except Conflict as exc:
        raise Conflict("already_assigned") from exc


def preview(task: dict, revision: int, after: dict | None) -> dict:
    advance(task, "review", revision)
    snapshot = task["snapshot"]
    if task["kind"] == "replay":
        if after is not None:
            raise ValueError("unexpected_evidence")
        observed = snapshot["replay_after"]
    else:
        if not after:
            raise ValueError("need_after")
        observed = grid_review.measured_day(snapshot["plan"]["site"], after, today())
    implementation = task["events"][-1]
    day = date.fromisoformat(implementation["implemented_on"])
    result = grid_review.compare(snapshot["baseline"], observed, day)
    token = decisions.fingerprint([task["id"], revision, snapshot, implementation, observed, result])
    return {"review": result, "observation": observed, "review_token": token}


def _implementation(task, body):
    first = date.fromisoformat(task["snapshot"]["baseline"]["date_utc"])
    if task["kind"] == "replay":
        if body.get("implemented_on") or body.get("execution_ref"):
            raise ValueError("unexpected_evidence")
        # Mark this as a hypothetical changeover in the historical window.
        day = date.fromisoformat(task["snapshot"]["replay_after"]["date_utc"]) - timedelta(days=1)
        return {"implemented_on": day.isoformat(), "simulated": True}
    if not body.get("implemented_on") or not body.get("execution_ref"):
        raise ValueError("need_execution")
    if not first < date.fromisoformat(body["implemented_on"]) <= today():
        raise ValueError("bad_implementation")
    return {"implemented_on": body["implemented_on"], "execution_ref": body["execution_ref"],
            "simulated": False}


def record(site: str, task_id: str, body: dict, actor: str) -> dict:
    store = ledger(site)
    task = store.get(task_id)
    op, rev = body["operation"], body["revision"]
    advance(task, op, rev)
    fields = {"implement": {"execution_ref", "implemented_on"},
              "review": {"review_token", "after", "comparable"}}
    if body.keys() - {"operation", "revision", "note", "actor"} - fields.get(op, set()):
        raise ValueError("unexpected_evidence")
    event = {"operation": op, "actor": actor, "note": body["note"]}
    claim = None
    if op == "implement":
        event.update(_implementation(task, body))
    if op == "review":
        comparison = preview(task, rev, body.get("after"))
        if comparison["review_token"] != body.get("review_token"):
            raise Conflict("changed_review")
        if task["kind"] == "field":
            if "comparable" not in body:
                raise ValueError("need_confirmation")
            event["comparable"] = body["comparable"]
            if event["comparable"]:
                result = comparison["review"]
                result["actual_saving_yuan"] = result["constant_price_difference_yuan"]
                result["actual_saved_kwh"] = result["difference_kwh"]
                claim = result["after"]["date_utc"]
        elif "comparable" in body:
            raise ValueError("unexpected_evidence")
        event.update(comparison)
    return detail(store.append(task_id, rev, event, review_day=claim))
