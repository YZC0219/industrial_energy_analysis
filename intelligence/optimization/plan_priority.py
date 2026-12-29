"""Compare mutually exclusive actions on one forecast. All arithmetic uses integer cents."""
from __future__ import annotations

from domain.energy.grid_cost import scaled
from domain.energy.load_profile import KWH_SCALE, micro_kwh
from intelligence.optimization.grid_shift import Limits, replay_check

REVIEW_HOURS = 4 * 24
ORDER = ("eligible", "review", "incomplete", "uneconomic", "unavailable")


def stress(forecast: list[int], past: list[list[int]], plan: dict, limits: Limits) -> dict:
    """Replay fixed deltas on the same four weekdays that supplied the profile.

    Count a clock hour once even if several limits bind. These are in-sample
    constraint checks, not probabilities or independent validation.
    """
    if len(past) != 4 or any(len(day) != 24 for day in past):
        raise ValueError("missing_history")
    totals = {"idle": 0, "flex": 0, "ceiling": 0}
    by_day, details = [], []
    cap = micro_kwh(plan["ceiling_kw"])
    for day in past:
        # matching_hours has already required exact, non-estimated readings.
        row = {"hours": [n / KWH_SCALE for n in day], "estimated": [0] * 24}
        flags = replay_check(row, forecast, plan, limits)
        by_day.append(len(set().union(*flags.values())))
        details.append(flags)
        for rule in totals:
            totals[rule] += len(flags[rule])
    return {"hours": sum(by_day), "by_day": by_day, "checks": details, **totals,
            "prior_over_cap": sum(n > cap for day in past for n in day)}


def _cash(saving, upfront, each, runs):
    out = dict(margin_yuan=None, net_yuan=None, total_cost_yuan=None, payback_runs=None)
    investment = scaled(upfront, 100, 10**9) if upfront is not None else None
    recurring = scaled(each, 100, 10**9) if each is not None else None
    if recurring is None:
        return out
    gross = scaled(abs(saving), 100, 10**12) * (-1 if saving < 0 else 1)
    margin = gross - recurring
    out["margin_yuan"] = margin / 100
    if investment is not None:
        out["net_yuan"] = (margin * runs - investment) / 100
        out["total_cost_yuan"] = (investment + recurring * runs) / 100
        if margin > 0:
            out["payback_runs"] = (investment + margin - 1) // margin
    return out


def _evaluate(offer, cost, runs, max_payback_runs, max_review_hours):
    row = {**offer, "rank": None}
    if "error" in offer:
        return {**row, "status": "unavailable", "reasons": [offer["error"]]}
    upfront, each = cost.get("upfront_yuan"), cost.get("per_run_yuan")
    money = _cash(offer["saving_yuan"], upfront, each, runs)
    confirmed = cost.get("confirm_idle") is True
    reasons = []
    if money["net_yuan"] is None:
        reasons.append("cost")
    elif money["net_yuan"] <= 0:
        reasons.append("nonpositive")
    if money["payback_runs"] is not None and money["payback_runs"] > max_payback_runs:
        reasons.append("payback")
    if offer["risk"]["hours"] > max_review_hours:
        reasons.append("risk")
    if offer["limits"]["idle_kw"] and not confirmed:
        reasons.append("idle")
    if "cost" in reasons:
        status = "incomplete"
    elif "nonpositive" in reasons:
        status = "uneconomic"
    else:
        status = "review" if reasons else "eligible"
    return {**row, **money, "upfront_yuan": upfront, "per_run_yuan": each, "confirm_idle": confirmed,
            "status": status, "reasons": reasons}


def _order(row):
    return (ORDER.index(row["status"]), -(row.get("net_yuan") or 0),
            row.get("risk", {}).get("hours", REVIEW_HOURS),
            row["payback_runs"] if row.get("payback_runs") is not None else float("inf"),
            row.get("upfront_yuan") or 0, row["key"])


def prioritize(offers: list[dict], costs: dict, *, runs: int, max_payback_runs: int,
               max_review_hours: int, runs_per_month: int | None = None) -> list[dict]:
    """Return a stable shortlist and every exclusion, including the no-action case."""
    keys = {offer["key"] for offer in offers}
    if len(keys) != len(offers) or costs.keys() - keys:
        raise ValueError("unknown_option")
    if (type(runs) is not int or not 1 <= runs <= 10000
            or type(max_payback_runs) is not int or not 0 <= max_payback_runs <= 10000
            or runs_per_month is not None and (type(runs_per_month) is not int or not 1 <= runs_per_month <= 31)
            or type(max_review_hours) is not int or not 0 <= max_review_hours <= REVIEW_HOURS):
        raise ValueError("invalid_policy")
    rows = [_evaluate(offer, costs.get(offer["key"], {}), runs, max_payback_runs, max_review_hours)
            for offer in offers]
    rows.sort(key=_order)
    for number, row in enumerate(rows, 1):
        recovery = row.get("payback_runs")
        if runs_per_month is not None and recovery and recovery <= runs:
            row["payback_month"] = (recovery + runs_per_month - 1) // runs_per_month
        if row["status"] == "eligible":
            row["rank"] = number
    return rows
