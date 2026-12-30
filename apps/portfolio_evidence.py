"""Evidence for a scheduling scenario. No new claims on observed meter days."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import json

from apps import decisions, opsd_plans, opsd_portfolio, opsd_portfolio_plan
from domain.energy.remediation import Conflict
from intelligence.optimization.plan_priority import _cash
from intelligence.optimization.portfolio_replan import cents


def _same_plan(saved, snapshot):
    # Dispatch presets used idle_kw=0 while ShiftScenario serializes 0.0.
    # Verify both original fingerprints independently; never rewrite a historical token.
    plan, linked = saved.get("plan"), snapshot["plan"]
    if not plan or plan != linked:
        return False
    if decisions.fingerprint(opsd_portfolio_plan._json_numbers(plan)) != decisions.fingerprint(
            opsd_portfolio_plan._json_numbers(linked)):
        return False
    pair = opsd_plans.comparison_days(linked)
    return (saved.get("plan_token") == decisions.fingerprint([plan, pair])
            and snapshot["plan_token"] == decisions.fingerprint([linked, pair]))


def field_options(db, scope: str, snapshot: dict) -> list[dict]:
    """Only a separately reviewed field task for this exact scenario can serve as a reference."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='decision_review_days'").fetchone():
        return []
    records = db.execute("""
        SELECT t.id, t.payload, e.payload AS latest
        FROM decision_tasks t JOIN decision_events e ON e.task_id=t.id AND e.revision=t.revision
        WHERE t.scope=? AND t.status='reviewed' ORDER BY t.rowid DESC
    """, (scope,))
    options = []
    for record in records:
        task_id = record["id"]
        data = json.loads(record["payload"])
        saved = data.get("snapshot") or {}
        if data.get("kind") != "field" or not _same_plan(saved, snapshot):
            continue
        event = json.loads(record["latest"])
        obs = opsd_portfolio.verified_field_observations(
            task_id, snapshot["plan"]["site"], "reviewed", data, event,
        )
        if not obs:
            continue
        dates = sorted(r["date_utc"] for r in obs)
        claimed = [r[0] for r in db.execute(
            "SELECT day FROM decision_review_days WHERE scope=? AND task_id=? ORDER BY day", (scope, task_id)
        )]
        if dates != claimed or any(r["actual_saving_yuan"] is None for r in obs):
            continue
        total = sum(Decimal(str(r["actual_saving_yuan"])) for r in obs)
        daily = (total / len(obs)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        options.append({
            "field_task_id": task_id, "observed_days": len(obs),
            "first_day": dates[0], "last_day": dates[-1],
            "observed_total_yuan": float(total), "average_day_yuan": float(daily),
            "difference_per_run_yuan": (int(daily * 100) - cents(snapshot["plan"]["saving_yuan"])) / 100,
        })
    return options


def adjust(row: dict, reference: dict | None, runs: int | None, payback_cap: int | None) -> dict:
    """Apply downside evidence at most once, against the original approval, never a prior haircut."""
    options = row["reference_options"]
    item = {k: v for k, v in row.items() if k != "reference_options"}
    if not reference:
        return {**item, "adjusted_net_yuan": row["net_yuan"], "evidence": None}

    investment = cents(item["upfront_yuan"])
    if reference.get("field_task_id"):
        field = next((o for o in options if o["field_task_id"] == reference["field_task_id"]), None)
        if field is None or not runs:
            raise Conflict("unmatched_field_result")
        cash = _cash(field["average_day_yuan"], item["upfront_yuan"], item["per_run_yuan"], runs)
        estimate, payback = cents(cash["net_yuan"]), cash["payback_runs"]
        evidence = {"kind": "verified_field", **field, "runs": runs, "approved_per_run_yuan": item["saving_yuan"]}
    else:
        # A reported net covers the entire approval horizon, including all costs.
        estimate = cents(reference["reported_net_yuan"])
        margin = estimate + investment
        payback = (investment * runs + margin - 1) // margin if runs and margin > 0 else None
        evidence = {"kind": "reported", **reference}
    approved = cents(row["net_yuan"])
    return {
        **item, "adjusted_net_yuan": min(approved, estimate) / 100,
        "over_payback": payback_cap is not None and payback is not None and payback > payback_cap,
        "evidence": {**evidence, "projected_net_yuan": estimate / 100,
                     "net_difference_yuan": (estimate - approved) / 100, "payback_runs": payback,
                     "credited_to_portfolio_actuals": False},
    }
