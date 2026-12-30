"""Reschedule the unstarted subset of a signed investment plan, in relative days."""
from __future__ import annotations

from time import monotonic

from domain.energy.grid_cost import scaled
from .portfolio_milp import solve
from .portfolio_optimizer import _verify_selection
from .portfolio_schedule import duration, place, reconcile


def cents(value):
    return scaled(abs(value), 100, 10**14) * (-1 if value < 0 else 1)


def _summary(rows, key, penalty):
    # Profit compares exactly the same pending scope on both sides.
    # Capacity additionally includes workers already occupied by started work.
    active = [row for row in rows if row["stage"] == "assigned" and not row[key]["deferred"]]
    net = sum(cents(row[key]["net_yuan"]) for row in active)
    risk = sum(row["risk_hours"] for row in active)
    changes = {}
    last = staff_days = staff = peak = 0
    for row in rows:
        window = row["reservation"] if row["stage"] == "in_progress" else row[key]
        if row["stage"] not in ("assigned", "in_progress") or window["deferred"] or not window["start_day"]:
            continue
        start, end = window["start_day"], window["end_day"]
        last = max(last, end)
        changes[start] = changes.get(start, 0) + row["staff"]
        changes[end + 1] = changes.get(end + 1, 0) - row["staff"]
        staff_days += row["staff"] * (end - start + 1)
    for day in sorted(changes):
        staff += changes[day]
        peak = max(peak, staff)
    return {
        "selected_count": len(active), "net_yuan": net / 100,
        "upfront_yuan": sum(cents(row["upfront_yuan"]) for row in active) / 100,
        "risk_hours": risk, "risk_adjusted_utility_yuan": (net - risk * penalty) / 100,
        "peak_staff": peak, "staff_days": staff_days, "completion_days": last,
    }


def _deviations(rows, policy, conditions):
    """Compare remaining booked crew against actual availability, not the staffing cap alone."""
    today, restore = conditions["as_of_day"], conditions["restore_day"]
    end = policy["max_lead_days"]
    demand = [0] * (end + 2)
    for row in rows:
        if row["stage"] not in {"assigned", "in_progress"}:
            continue
        window = row.get("reservation", row["before"])
        if window["deferred"] or not window["start_day"] or window["end_day"] < today:
            continue
        demand[max(today, window["start_day"])] += row["staff"]
        demand[min(window["end_day"], end) + 1] -= row["staff"]
    short = []
    booked = 0
    for day in range(today, end + 1):
        booked += demand[day]
        available = policy["staff_limit"] if restore and day >= restore else conditions["staff_limit"]
        if booked > available:
            short.append((day, booked - available))
    return {
        "first_shortage_day": short[0][0] if short else None,
        "peak_shortage": max((gap for _, gap in short), default=0), "shortage_days": len(short),
        "late_count": sum(r.get("late_days", 0) > 0 for r in rows),
        "overrun_count": sum(r.get("overrun_days", 0) > 0 for r in rows),
        "below_target_count": sum("low_return" in r["reasons"] for r in rows),
        "field_references": sum((r.get("evidence") or {}).get("kind") == "verified_field" for r in rows),
    }


def _prior_starts(rows, policy):
    """Avoid shuffling an existing feasible calendar without an economic reason."""
    starts = {}
    for row in rows:
        start = row["before"]["start_day"]
        if start is None:
            return None
        offset = start - policy["_today"] if start else 0
        if offset < policy["_ready"][row["id"]]:
            return None
        starts[row["id"]] = offset
    changes = {}
    staff = sum(count for _, count in policy["_busy"])
    for end, count in policy["_busy"]:
        changes[end] = changes.get(end, 0) - count
    for row in rows:
        day = starts[row["id"]]
        end = day + duration(row)
        if end > policy["max_lead_days"]:
            return None
        changes[day] = changes.get(day, 0) + row["staff"]
        changes[end] = changes.get(end, 0) - row["staff"]
    for d in sorted(changes):
        staff += changes[d]
        if staff > policy["staff_limit"]:
            return None
    return starts


def _select(rows, rules, penalty):
    deadline = monotonic() + 15
    eligible = []
    for item in rows:
        if item["stage"] != "assigned":
            continue
        utility = cents(item["adjusted_net_yuan"]) - penalty * item["risk_hours"]
        if utility <= 0:
            item["reasons"].append("nonpositive")
        elif item.get("over_payback"):
            item["reasons"].append("payback")
        elif not duration(item) and rules["_ready"][item["id"]] > 0:
            # Day-zero milestones cannot be executed while their site is unavailable.
            item["reasons"].append("not_ready")
        elif place([item], rules, deadline) is None:
            released = rules["_ready"][item["id"]]
            reason = "window" if released + duration(item) > rules["max_lead_days"] else "capacity"
            item["reasons"].append(reason)
        else:
            eligible.append({**item, "_utility": utility, "_upfront_cents": cents(item["upfront_yuan"])})
    # All eligible projects belong to the approved set. With strictly positive
    # utility, including all of them is optimal whenever placement succeeds.
    starts = _prior_starts(eligible, rules)
    if starts is None:
        starts = place(eligible, rules, deadline)
    if starts is None:
        starts = solve(eligible, rules, deadline)
    selected = [r for r in eligible if r["id"] in starts]
    _verify_selection(selected, rules)
    for row in eligible:
        if row["id"] not in starts:
            row["reasons"].append("shared_capacity")
    return starts


def _check_calendar(rows, policy, conditions):
    """Second pass over the entire calendar, including fixed work and staff recovery."""
    jobs, starts = [], {}
    today = conditions["as_of_day"]
    for row in rows:
        if row["stage"] not in ("assigned", "in_progress"):
            continue
        window = row["reservation"] if row["stage"] == "in_progress" else row["after"]
        if window["deferred"]:
            continue
        day = window["start_day"]
        if row["stage"] == "assigned":
            first = max(today, conditions["ready_days"].get(row["site"], 1))
            if duration(row) and (day < first or window["end_day"] - day + 1 != duration(row)):
                raise ValueError("schedule_violation")
            jobs.append(dict(row))
        else:
            jobs.append({**row, "lead_days": conditions["remaining_days"][row["id"]]})
        starts[row["id"]] = max(0, day - 1)
    intervals = reconcile(jobs, starts, {**policy, "schedule_mode": "staggered"})
    for interval in intervals:
        restore = conditions["restore_day"]
        if restore is None or interval["start_day"] < restore:
            if interval["staff"] > conditions["staff_limit"]:
                raise ValueError("staff_violation")
    return intervals


def reschedule(items: list[dict], policy: dict, conditions: dict) -> dict:
    """All inputs except operating conditions come from the server-side approval."""
    today, limit = conditions["as_of_day"], conditions["staff_limit"]
    restore = conditions["restore_day"]
    end = policy["max_lead_days"]
    if not 1 <= today <= max(1, end) or not 0 <= limit <= policy["staff_limit"]:
        raise ValueError("outside_approval")
    if restore is not None and not today < restore <= end:
        raise ValueError("invalid_restore_day")
    running = [r for r in items if r["stage"] == "in_progress"]
    waiting = [r for r in items if r["stage"] == "assigned"]
    if set(conditions["remaining_days"]) != {r["id"] for r in running}:
        raise ValueError("need_remaining_days")
    if set(conditions["ready_days"]) - {r["site"] for r in waiting}:
        raise ValueError("invalid_replan_site")

    penalty = cents(policy["risk_penalty_yuan"])
    horizon = max(0, end - today + 1)
    full = policy["staff_limit"] if restore else limit
    # A loss of staff up to the recovery day is a fixed reservation, not an
    # average reduction spread over the full window.
    busy = [(restore - today, full - limit)] if restore and full > limit else []
    ready, rows, causes, conflicts = {}, [], [], []
    if limit < policy["staff_limit"]:
        causes.append("staff_shortage")
    if sum(r["staff"] for r in running) > limit:
        conflicts.append("running_capacity")
    for item in items:
        row = {**item, "reasons": [], "after": dict(item["before"])}
        rows.append(row)
        if item["stage"] == "in_progress":
            remaining = conditions["remaining_days"][item["id"]]
            last = today + remaining - 1
            if last > end and "running_window" not in conflicts:
                conflicts.append("running_window")
            if item["staff"]:
                busy.append((remaining, item["staff"]))
            row["reservation"] = {"start_day": today, "end_day": last, "deferred": False}
            row["overrun_days"] = max(0, last - item["before"]["end_day"])
            row["reasons"].append("running_locked")
            continue
        if item["stage"] != "assigned":
            row["reasons"].append("closed")
            continue
        first = conditions["ready_days"].get(item["site"], 1)
        ready[item["id"]] = max(0, first - today)
        planned = item["before"]["start_day"]
        row["late_days"] = max(0, today - planned) if planned else 0
        if row["late_days"]:
            row["reasons"].append("late_start")
        if first > today:
            row["reasons"].append("site_delay")
        if cents(item["adjusted_net_yuan"]) < cents(item["net_yuan"]):
            row["reasons"].append("low_return")
        causes.extend(row["reasons"])

    base = {"before": _summary(rows, "before", penalty), "items": rows,
            "deviations": _deviations(rows, policy, conditions),
            "running_staff": sum(r["staff"] for r in running),
            "remaining_count": len(waiting), "reasons": list(dict.fromkeys(causes + conflicts))}
    if conflicts or not waiting:
        if not waiting:
            base["reasons"].append("nothing_pending")
        return {**base, "can_apply": False, "after": None, "delta": None, "schedule": []}

    rules = {**policy, "staff_limit": full, "max_lead_days": horizon, "schedule_mode": "staggered",
             "_budget_cents": cents(policy["budget_yuan"]), "_busy": tuple(busy),
             "_ready": ready, "_today": today}
    starts = _select(rows, rules, penalty)
    for row in rows:
        if row["stage"] != "assigned":
            continue
        start, finish = None, None
        deferred = row["id"] not in starts
        if not deferred:
            start = today + starts[row["id"]] if duration(row) else 0
            finish = start + duration(row) - 1 if start else 0
            if row["before"]["deferred"]:
                row["reasons"].append("resumed")
            elif start != row["before"]["start_day"] and not row["reasons"]:
                row["reasons"].append("crew_shift")
        row["after"] = {"start_day": start, "end_day": finish, "deferred": deferred,
                        "net_yuan": row["adjusted_net_yuan"], "staff": row["staff"]}
    schedule = _check_calendar(rows, policy, conditions)
    after = _summary(rows, "after", penalty)
    if sum((p["end_day"] - p["start_day"] + 1) * p["staff"] for p in schedule) != after["staff_days"]:
        raise ValueError("schedule_violation")
    delta = {key: ((cents(value) - cents(base["before"][key])) / 100 if key.endswith("_yuan")
                   else value - base["before"][key]) for key, value in after.items()}
    return {**base, "can_apply": True, "after": after, "delta": delta, "schedule": schedule}
