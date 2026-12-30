"""Exact 0-1 MILP cross-plant energy investment portfolio optimizer.

All monetary arithmetic uses integer cents. Mutual exclusivity is enforced per group
(typically one site/day), ensuring mutually exclusive plans are never double-counted.
"""
from __future__ import annotations

from time import monotonic

from domain.energy.grid_cost import scaled
from .portfolio_milp import solve
from .portfolio_schedule import duration, reconcile

STATUS_ORDER = (
    "selected",
    "replaced_by_group",
    "resource_constrained",
    "review",
    "incomplete",
    "uneconomic",
    "unavailable",
)


def _int_nonneg(value, name: str, limit: int = 10**9) -> int:
    if type(value) is not int or not 0 <= value <= limit:
        raise ValueError(f"invalid_{name}")
    return value


def _cents_nonneg(value, name: str, limit: int = 10**12) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"invalid_{name}")
    return scaled(value, 100, limit)


def _cents_signed(value, name: str, limit: int = 10**12) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"invalid_{name}")
    sign = -1 if value < 0 else 1
    return sign * scaled(abs(value), 100, limit)


def _screen(candidate: dict, policy: dict) -> dict:
    # Re-solving an audited candidate list must not retain a previous time slot.
    row = {k: v for k, v in candidate.items()
           if k not in {"start_day", "end_day", "risk_adjusted_utility_yuan"}}
    cid = str(row.get("id", "")).strip()
    site = str(row.get("site", "")).strip()
    group = str(row.get("group") or site).strip()
    if not cid or not site or not group:
        raise ValueError("invalid_candidate")
    row["id"], row["site"], row["group"] = cid, site, group

    if row.get("error") or row.get("available") is False:
        return {**row, "selected": False, "status": "unavailable",
                "reasons": [str(row.get("error") or "unavailable")]}

    upfront = row.get("upfront_yuan")
    net = row.get("net_yuan")
    staff = _int_nonneg(row.get("staff", 0), "staff", 100000)
    lead_days = _int_nonneg(row.get("lead_days", 0), "lead_days", 3650)
    risk_hours = _int_nonneg(row.get("risk_hours", 0), "risk_hours", 100000)
    payback = row.get("payback_runs")
    if payback is not None:
        _int_nonneg(payback, "payback_runs", 100000)
    requires_idle = bool(row.get("requires_idle_confirm", False))
    confirm_idle = row.get("confirm_idle") is True

    upfront_cents = None if upfront is None else _cents_nonneg(upfront, "upfront_yuan")
    net_cents = None if net is None else _cents_signed(net, "net_yuan")
    saving_raw = row.get("saving_yuan")
    saving_cents = None if saving_raw is None else _cents_signed(saving_raw, "saving_yuan")

    reasons = []
    if upfront_cents is None or net_cents is None:
        reasons.append("cost")
    elif net_cents <= 0:
        reasons.append("uneconomic")
    if policy["max_payback_runs"] is not None:
        if payback is None and net_cents is not None and net_cents > 0 and upfront_cents and upfront_cents > 0:
            reasons.append("payback")
        elif payback is not None and payback > policy["max_payback_runs"]:
            reasons.append("payback")
    if duration({"lead_days": lead_days, "staff": staff}) > policy["max_lead_days"]:
        reasons.append("lead_time")
    if risk_hours > policy["max_risk_hours"]:
        reasons.append("risk")
    if requires_idle and not confirm_idle:
        reasons.append("idle")

    if "cost" in reasons:
        status = "incomplete"
    elif "uneconomic" in reasons:
        status = "uneconomic"
    elif reasons:
        status = "review"
    else:
        status = "eligible"

    return {
        **row,
        "staff": staff,
        "lead_days": lead_days,
        "risk_hours": risk_hours,
        "payback_runs": payback,
        "requires_idle_confirm": requires_idle,
        "confirm_idle": confirm_idle,
        "_upfront_cents": upfront_cents,
        "_net_cents": net_cents,
        "_utility": None if net_cents is None else net_cents - policy["_risk_penalty_cents"] * risk_hours,
        "_saving_cents": saving_cents,
        "selected": False,
        "status": status,
        "reasons": reasons,
    }


def _verify_selection(chosen: list[dict], policy: dict) -> None:
    if len({r["group"] for r in chosen}) != len(chosen):
        raise ValueError("group_exclusivity_violation")
    if any(r["_utility"] <= 0 for r in chosen):
        raise ValueError("utility_violation")
    if sum(item["_upfront_cents"] for item in chosen) > policy["_budget_cents"]:
        raise ValueError("budget_violation")
    if policy["max_total_risk_hours"] is not None:
        if sum(item["risk_hours"] for item in chosen) > policy["max_total_risk_hours"]:
            raise ValueError("total_risk_violation")
    if policy["max_projects"] is not None and len(chosen) > policy["max_projects"]:
        raise ValueError("max_projects_violation")


def optimize_portfolio(
    candidates: list[dict],
    *,
    budget_yuan: float,
    staff_limit: int,
    max_lead_days: int,
    max_risk_hours: int,
    max_total_risk_hours: int | None = None,
    max_projects: int | None = None,
    max_payback_runs: int | None = None,
    risk_penalty_yuan: float = 0.0,
    schedule_mode: str = "parallel",
    _deadline: float | None = None,
) -> dict:
    """Solve the cross-plant 0-1 portfolio selection problem and explain every decision."""
    if not isinstance(candidates, list) or not all(isinstance(c, dict) for c in candidates):
        raise ValueError("invalid_candidates")
    if schedule_mode not in ("parallel", "staggered"):
        raise ValueError("invalid_schedule_mode")
    ids = [str(c.get("id", "")).strip() for c in candidates]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate_candidate_id")

    budget_cents = _cents_nonneg(budget_yuan, "budget_yuan")
    staff_cap = _int_nonneg(staff_limit, "staff_limit", 100000)
    lead_cap = _int_nonneg(max_lead_days, "max_lead_days", 3650)
    risk_cap = _int_nonneg(max_risk_hours, "max_risk_hours", 100000)
    total_risk_cap = None if max_total_risk_hours is None else _int_nonneg(max_total_risk_hours, "max_total_risk_hours", 10**6)
    proj_cap = None if max_projects is None else _int_nonneg(max_projects, "max_projects", 1000)
    if proj_cap == 0:
        raise ValueError("invalid_max_projects")
    payback_cap = None if max_payback_runs is None else _int_nonneg(max_payback_runs, "max_payback_runs", 100000)
    penalty_cents = _cents_nonneg(risk_penalty_yuan, "risk_penalty_yuan")

    policy = {
        "budget_yuan": budget_cents / 100,
        "schedule_mode": schedule_mode,
        "staff_limit": staff_cap,
        "max_lead_days": lead_cap,
        "max_risk_hours": risk_cap,
        "max_total_risk_hours": total_risk_cap,
        "max_projects": proj_cap,
        "max_payback_runs": payback_cap,
        "risk_penalty_yuan": penalty_cents / 100,
        "_budget_cents": budget_cents,
        "_risk_penalty_cents": penalty_cents,
    }

    screened = [_screen(c, policy) for c in candidates]
    eligible = [r for r in screened if r["status"] == "eligible"]
    starts = solve(eligible, policy, _deadline if _deadline is not None else monotonic() + 15)
    selected_items = [item for item in eligible if item["id"] in starts]
    _verify_selection(selected_items, policy)
    schedule = reconcile(selected_items, starts, policy)
    selected_groups = {r["group"] for r in selected_items}
    for item in selected_items:
        item.update(selected=True, status="selected")

    total_upfront_cents = sum(item["_upfront_cents"] for item in selected_items)
    total_net_cents = sum(item["_net_cents"] for item in selected_items)
    total_saving_cents = sum(item["_saving_cents"] or 0 for item in selected_items)
    total_staff = max((segment["staff"] for segment in schedule), default=0)
    staff_days = sum(duration(item) * item["staff"] for item in selected_items)
    total_risk = sum(item["risk_hours"] for item in selected_items)
    max_selected_lead = max((item["lead_days"] for item in selected_items), default=0)

    rem_budget_cents = budget_cents - total_upfront_cents
    rem_staff = staff_cap - total_staff
    rem_risk = None if total_risk_cap is None else total_risk_cap - total_risk
    rem_projects = None if proj_cap is None else proj_cap - len(selected_items)

    binding: set[str] = set()
    for item in eligible:
        if item["selected"]:
            continue
        reasons = []
        if item["_utility"] <= 0:
            item["status"] = "uneconomic"
            item["reasons"] = ["risk_adjusted_nonpositive"]
            continue
        if item["group"] in selected_groups:
            item["status"] = "replaced_by_group"
            reasons.append("group_exclusivity")
            binding.add("group_exclusivity")
        else:
            item["status"] = "resource_constrained"
            if item["_upfront_cents"] > rem_budget_cents:
                reasons.append("budget")
                binding.add("budget")
            if item["staff"] > (rem_staff if schedule_mode == "parallel" else staff_cap):
                reasons.append("staff")
                binding.add("staff")
            if rem_risk is not None and item["risk_hours"] > rem_risk:
                reasons.append("total_risk")
                binding.add("total_risk")
            if rem_projects is not None and rem_projects <= 0:
                reasons.append("max_projects")
                binding.add("max_projects")
            if schedule_mode == "staggered" and "staff" not in reasons:
                # If every other cap allows this strictly positive addition,
                # an optimal set can only exclude it for lack of a feasible slot.
                if not reasons or staff_days + duration(item) * item["staff"] > staff_cap * lead_cap:
                    reasons.append("schedule")
                    binding.add("schedule")
            if not reasons:
                reasons.append("tradeoff")
        item["reasons"] = reasons

    def clean(row: dict) -> dict:
        clean_row = {k: v for k, v in row.items() if not k.startswith("_")}
        if row.get("_utility") is not None:
            clean_row["risk_adjusted_utility_yuan"] = row["_utility"] / 100
        return clean_row

    ordered = [clean(r) for r in screened]
    ordered.sort(key=lambda r: (
        STATUS_ORDER.index(r["status"]),
        -(r.get("net_yuan") or 0.0),
        r.get("risk_hours", 0),
        r.get("upfront_yuan") or 0.0,
        r["id"],
    ))
    selected_clean = [r for r in ordered if r["selected"]]
    public_policy = {k: v for k, v in policy.items() if not k.startswith("_")}

    return {
        "policy": public_policy,
        "schedule": schedule,
        "summary": {
            "candidate_count": len(ordered),
            "eligible_count": sum(r["_utility"] > 0 for r in eligible),
            "selected_count": len(selected_clean),
            "total_upfront_yuan": total_upfront_cents / 100,
            "remaining_budget_yuan": rem_budget_cents / 100,
            "budget_utilization_pct": round(100.0 * total_upfront_cents / budget_cents, 2) if budget_cents > 0 else 0.0,
            "total_net_yuan": total_net_cents / 100,
            "total_single_run_saving_yuan": total_saving_cents / 100,
            "risk_adjusted_utility_yuan": (total_net_cents - penalty_cents * total_risk) / 100,
            "risk_deduction_yuan": penalty_cents * total_risk / 100,
            "total_staff": total_staff,
            "peak_staff": total_staff,
            "staff_assignments": sum(r["staff"] for r in selected_items),
            "staff_days": staff_days,
            "completion_days": max((r["end_day"] for r in selected_items), default=0),
            "remaining_staff": rem_staff,
            "staff_utilization_pct": round(100.0 * total_staff / staff_cap, 2) if staff_cap > 0 else 0.0,
            "max_lead_days": max_selected_lead,
            "total_lead_days": sum(item["lead_days"] for item in selected_items),
            "total_risk_hours": total_risk,
            "remaining_risk_hours": rem_risk,
            "binding_constraints": sorted(binding),
            "primary_optimal": True,
            "secondary_optimal": True,
            "reconciled": True,
        },
        "selected": selected_clean,
        "candidates": ordered,
    }


def portfolio_frontier(
    candidates: list[dict],
    *,
    budget_yuan: float,
    staff_limit: int,
    max_lead_days: int,
    max_risk_hours: int,
    max_total_risk_hours: int | None = None,
    max_projects: int | None = None,
    max_payback_runs: int | None = None,
    risk_penalty_yuan: float = 0.0,
    schedule_mode: str = "parallel",
    budget_points: list[float] | None = None,
) -> list[dict]:
    """Compute exact MILP budget-sensitivity frontier across sorted budget caps."""
    return _frontier(candidates, dict(
        budget_yuan=budget_yuan, staff_limit=staff_limit, max_lead_days=max_lead_days,
        max_risk_hours=max_risk_hours, max_total_risk_hours=max_total_risk_hours,
        max_projects=max_projects, max_payback_runs=max_payback_runs,
        risk_penalty_yuan=risk_penalty_yuan, schedule_mode=schedule_mode,
    ), budget_points, monotonic() + 15)


def optimize_with_frontier(candidates: list[dict], **policy) -> dict:
    """Share a solve deadline and the exact current point across all UI scenarios."""
    deadline = monotonic() + 15
    current = optimize_portfolio(candidates, **policy, _deadline=deadline)
    points = _frontier(candidates, policy, None, deadline, current=current, max_budget=10**9)
    return {**current, "frontier": points}


def _frontier(candidates, policy, budget_points, deadline, *, current=None, max_budget=10**12):
    current_cents = _cents_nonneg(policy["budget_yuan"], "budget_yuan")
    if budget_points is None:
        cap_cents = sorted({min(round(current_cents * i / 4), max_budget * 100)
                            for i in (0, 1, 2, 3, 4, 5, 6)})
    else:
        if not isinstance(budget_points, list) or not 1 <= len(budget_points) <= 20:
            raise ValueError("invalid_budget_points")
        cap_cents = sorted({_cents_nonneg(v, "budget_point") for v in budget_points})

    points = []
    prev_utility = None
    for cents in cap_cents:
        if current is not None and cents == current_cents:
            solved = current
        else:
            solved = optimize_portfolio(candidates, **{**policy, "budget_yuan": cents / 100},
                                        _deadline=deadline)
        s = solved["summary"]
        utility = sum(_cents_signed(r["risk_adjusted_utility_yuan"], "utility")
                      for r in solved["selected"])
        if prev_utility is not None and utility < prev_utility:
            raise ValueError("nonmonotonic_frontier")
        prev_utility = utility
        upfront = s["total_upfront_yuan"]
        points.append({
            "budget_yuan": cents / 100,
            "is_current": cents == current_cents,
            "selected_count": s["selected_count"],
            "selected_ids": [r["id"] for r in solved["selected"]],
            "total_upfront_yuan": upfront,
            "total_net_yuan": s["total_net_yuan"],
            "risk_adjusted_utility_yuan": s["risk_adjusted_utility_yuan"],
            "total_staff": s["total_staff"],
            "peak_staff": s["peak_staff"],
            "completion_days": s["completion_days"],
            "total_lead_days": s["total_lead_days"],
            "total_risk_hours": s["total_risk_hours"],
            "roi_pct": round(100.0 * s["total_net_yuan"] / upfront, 2) if upfront > 0 else None,
            "binding_constraints": s["binding_constraints"],
        })
    return points
