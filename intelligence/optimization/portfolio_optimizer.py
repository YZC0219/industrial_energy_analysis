"""Exact 0-1 MILP cross-plant energy investment portfolio optimizer.

All monetary arithmetic uses integer cents. Mutual exclusivity is enforced per group
(typically one site/day), ensuring mutually exclusive plans are never double-counted.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from domain.energy.grid_cost import scaled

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
    row = {**candidate}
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
    if lead_days > policy["max_lead_days"]:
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
        "_saving_cents": saving_cents,
        "selected": False,
        "status": status,
        "reasons": reasons,
    }


def _solve_milp(eligible: list[dict], policy: dict) -> tuple[list[int], bool]:
    n = len(eligible)
    if n == 0:
        return [], True
    budget_cents = policy["_budget_cents"]
    staff_limit = policy["staff_limit"]
    max_total_risk = policy["max_total_risk_hours"]
    max_projects = policy["max_projects"]
    risk_penalty_cents = policy["_risk_penalty_cents"]

    utilities = np.array(
        [e["_net_cents"] - risk_penalty_cents * e["risk_hours"] for e in eligible],
        dtype=float,
    )
    upfronts = np.array([e["_upfront_cents"] for e in eligible], dtype=float)
    staffs = np.array([e["staff"] for e in eligible], dtype=float)
    risks = np.array([e["risk_hours"] for e in eligible], dtype=float)
    leads = np.array([e["lead_days"] for e in eligible], dtype=float)

    rows, col_ids, vals, ub = [], [], [], []

    def add_row(coeffs: dict[int, float], limit: float):
        r = len(ub)
        for col, val in coeffs.items():
            rows.append(r)
            col_ids.append(col)
            vals.append(float(val))
        ub.append(float(limit))

    # 1. Resource caps
    add_row({i: upfronts[i] for i in range(n)}, budget_cents)
    add_row({i: staffs[i] for i in range(n)}, staff_limit)
    if max_total_risk is not None:
        add_row({i: risks[i] for i in range(n)}, max_total_risk)
    if max_projects is not None:
        add_row({i: 1.0 for i in range(n)}, max_projects)

    # 2. Mutual exclusivity per group
    groups: dict[str, list[int]] = {}
    for i, item in enumerate(eligible):
        groups.setdefault(item["group"], []).append(i)
    for idxs in groups.values():
        if len(idxs) > 1:
            add_row({i: 1.0 for i in idxs}, 1.0)

    # Drop candidates with non-positive risk-adjusted utility so we never pick a net-negative choice.
    upper_bounds = np.array([1.0 if utilities[i] > 0 else 0.0 for i in range(n)], dtype=float)
    if not np.any(upper_bounds > 0):
        return [0] * n, True

    matrix = coo_matrix((vals, (rows, col_ids)), shape=(len(ub), n)).tocsc()
    lower = np.full(len(ub), -np.inf)
    upper = np.array(ub, dtype=float)
    integrality = np.ones(n, dtype=int)
    bounds = Bounds(np.zeros(n), upper_bounds)

    # Pass 1: maximize exact integer-cent risk-adjusted net utility.
    res1 = milp(
        c=-utilities,
        integrality=integrality,
        bounds=bounds,
        constraints=LinearConstraint(matrix, lower, upper),
        options={"time_limit": 15, "mip_rel_gap": 0.0},
    )
    if not res1.success:
        raise ValueError("no_optimal_portfolio")
    x = np.rint(res1.x).astype(int)
    best_utility = int(sum(int(utilities[i]) * int(x[i]) for i in range(n)))
    if best_utility <= 0:
        return [0] * n, True

    # Exact sequential lexicographic tie-breaking (risk -> upfront cents -> lead days)
    # without composite float64 scaling overflow or index-sum collisions.
    secondary_optimal = True
    if n > 1:
        r_acc, c_acc, v_acc, u_acc = list(rows), list(col_ids), list(vals), list(ub)
        r_util = len(u_acc)
        r_acc.extend([r_util] * n)
        c_acc.extend(range(n))
        v_acc.extend(float(-utilities[i]) for i in range(n))
        u_acc.append(float(-best_utility))

        for vec in (risks, upfronts, leads):
            mat_k = coo_matrix((v_acc, (r_acc, c_acc)), shape=(len(u_acc), n)).tocsc()
            res_k = milp(
                c=vec,
                integrality=integrality,
                bounds=bounds,
                constraints=LinearConstraint(mat_k, np.full(len(u_acc), -np.inf), np.array(u_acc, dtype=float)),
                options={"time_limit": 15, "mip_rel_gap": 0.0},
            )
            if not res_k.success:
                secondary_optimal = False
                break
            xk = np.rint(res_k.x).astype(int)
            uk = int(sum(int(utilities[i]) * int(xk[i]) for i in range(n)))
            if uk < best_utility:
                secondary_optimal = False
                break
            best_k = int(sum(int(vec[i]) * int(xk[i]) for i in range(n)))
            cur_k = int(sum(int(vec[i]) * int(x[i]) for i in range(n)))
            if best_k <= cur_k:
                x = xk
            r_idx = len(u_acc)
            r_acc.extend([r_idx] * n)
            c_acc.extend(range(n))
            v_acc.extend(float(vec[i]) for i in range(n))
            u_acc.append(float(min(best_k, cur_k)))

    return [int(v) for v in x], secondary_optimal


def _verify_selection(eligible: list[dict], chosen_flags: list[int], policy: dict) -> None:
    chosen = [item for item, flag in zip(eligible, chosen_flags, strict=True) if flag == 1]
    if any(flag not in (0, 1) for flag in chosen_flags):
        raise ValueError("nonbinary_portfolio")
    seen_groups = set()
    for item in chosen:
        if item["group"] in seen_groups:
            raise ValueError("group_exclusivity_violation")
        seen_groups.add(item["group"])
    if sum(item["_upfront_cents"] for item in chosen) > policy["_budget_cents"]:
        raise ValueError("budget_violation")
    if sum(item["staff"] for item in chosen) > policy["staff_limit"]:
        raise ValueError("staff_violation")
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
) -> dict:
    """Solve the cross-plant 0-1 portfolio selection problem and explain every decision."""
    if not isinstance(candidates, list):
        raise ValueError("invalid_candidates")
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
    flags, secondary_optimal = _solve_milp(eligible, policy)
    _verify_selection(eligible, flags, policy)

    selected_groups = set()
    for item, flag in zip(eligible, flags, strict=True):
        if flag == 1:
            item["selected"] = True
            item["status"] = "selected"
            selected_groups.add(item["group"])

    total_upfront_cents = sum(item["_upfront_cents"] for item in eligible if item["selected"])
    total_net_cents = sum(item["_net_cents"] for item in eligible if item["selected"])
    total_saving_cents = sum(item["_saving_cents"] or 0 for item in eligible if item["selected"])
    total_staff = sum(item["staff"] for item in eligible if item["selected"])
    total_risk = sum(item["risk_hours"] for item in eligible if item["selected"])
    selected_items = [item for item in eligible if item["selected"]]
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
        if item["_net_cents"] - penalty_cents * item["risk_hours"] <= 0:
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
            if item["staff"] > rem_staff:
                reasons.append("staff")
                binding.add("staff")
            if rem_risk is not None and item["risk_hours"] > rem_risk:
                reasons.append("total_risk")
                binding.add("total_risk")
            if rem_projects is not None and rem_projects <= 0:
                reasons.append("max_projects")
                binding.add("max_projects")
            if not reasons:
                reasons.append("tradeoff")
        item["reasons"] = reasons

    def clean(row: dict) -> dict:
        return {k: v for k, v in row.items() if not k.startswith("_")}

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
        "summary": {
            "candidate_count": len(ordered),
            "eligible_count": len(eligible),
            "selected_count": len(selected_clean),
            "total_upfront_yuan": total_upfront_cents / 100,
            "remaining_budget_yuan": rem_budget_cents / 100,
            "budget_utilization_pct": round(100.0 * total_upfront_cents / budget_cents, 2) if budget_cents > 0 else 0.0,
            "total_net_yuan": total_net_cents / 100,
            "total_single_run_saving_yuan": total_saving_cents / 100,
            "total_staff": total_staff,
            "remaining_staff": rem_staff,
            "staff_utilization_pct": round(100.0 * total_staff / staff_cap, 2) if staff_cap > 0 else 0.0,
            "max_lead_days": max_selected_lead,
            "total_lead_days": sum(item["lead_days"] for item in selected_items),
            "total_risk_hours": total_risk,
            "remaining_risk_hours": rem_risk,
            "binding_constraints": sorted(binding),
            "primary_optimal": True,
            "secondary_optimal": secondary_optimal,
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
    budget_points: list[float] | None = None,
) -> list[dict]:
    """Compute exact MILP budget-sensitivity frontier across sorted budget caps."""
    current_cents = _cents_nonneg(budget_yuan, "budget_yuan")
    penalty_cents = _cents_nonneg(risk_penalty_yuan, "risk_penalty_yuan")
    if budget_points is None:
        if current_cents == 0:
            cap_cents = [0]
        else:
            raw = [round(current_cents * frac) for frac in (0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5)]
            cap_cents = sorted(set(raw))
    else:
        if not isinstance(budget_points, list) or not 1 <= len(budget_points) <= 20:
            raise ValueError("invalid_budget_points")
        cap_cents = sorted({_cents_nonneg(v, "budget_point") for v in budget_points})

    points = []
    prev_utility = None
    for cents in cap_cents:
        solved = optimize_portfolio(
            candidates,
            budget_yuan=cents / 100,
            staff_limit=staff_limit,
            max_lead_days=max_lead_days,
            max_risk_hours=max_risk_hours,
            max_total_risk_hours=max_total_risk_hours,
            max_projects=max_projects,
            max_payback_runs=max_payback_runs,
            risk_penalty_yuan=risk_penalty_yuan,
        )
        s = solved["summary"]
        net_cents = _cents_signed(s["total_net_yuan"], "total_net_yuan")
        utility = net_cents - penalty_cents * s["total_risk_hours"]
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
            "total_staff": s["total_staff"],
            "total_risk_hours": s["total_risk_hours"],
            "roi_pct": round(100.0 * s["total_net_yuan"] / upfront, 2) if upfront > 0 else None,
            "binding_constraints": s["binding_constraints"],
        })
    return points
