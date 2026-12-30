"""Exact non-preemptive scheduling for a shared pool of interchangeable staff."""
from __future__ import annotations

from functools import lru_cache
from itertools import groupby
from time import monotonic


def duration(row: dict) -> int:
    """A same-day intervention still reserves its crew for one daily time slot."""
    return max(row["lead_days"], int(row["staff"] > 0))


def release_bounds(rows, policy):
    """Staff-days available after each earliest start, net of fixed assignments."""
    ready = policy.get("_ready", {})
    if not ready:
        return
    for day in sorted({ready[r["id"]] for r in rows if ready.get(r["id"], 0) > 0}):
        required = {i: r["staff"] * duration(r) for i, r in enumerate(rows)
                    if ready.get(r["id"], 0) >= day and r["staff"]}
        available = policy["staff_limit"] * (policy["max_lead_days"] - day)
        available -= sum(max(0, finish - day) * staff for finish, staff in policy.get("_busy", ()))
        if sum(required.values()) > available:
            yield required, available


def place(rows: list[dict], policy: dict, deadline: float) -> dict[str, int] | None:
    """Return zero-based starts, or None only after proving no schedule fits.

    Branch in nondecreasing start order. For any feasible order, starting the
    next job at its earliest feasible time cannot delay a later job: all prior
    jobs finish no later than in the original schedule. Thus enumerating these
    orders suffices, without a binary variable per project per calendar day.
    """
    limit, horizon = policy["staff_limit"], policy["max_lead_days"]
    # During replanning the unfinished work and any temporary shortage
    # occupy capacity from the first day. Their end times are fixed.
    initial = tuple(sorted(policy.get("_busy", ())))
    ready = policy.get("_ready", {})
    starts = {r["id"]: ready.get(r["id"], 0) for r in rows}
    if any(starts[r["id"]] + duration(r) > horizon or r["staff"] > limit for r in rows):
        return None
    if sum(r["staff"] for r in rows) + sum(s for _, s in initial) <= limit:
        return starts
    if policy["schedule_mode"] == "parallel":
        return None

    # Jobs of the same size are interchangeable. Assign their IDs only after
    # the search, so identical jobs do not create factorially many branches.
    ids = {}
    for r in sorted(rows, key=lambda x: x["id"], reverse=True):
        if r["staff"]:
            ids.setdefault((duration(r), r["staff"], starts[r["id"]]), []).append(r["id"])
    sizes = tuple(sorted(ids, key=lambda pair: (-pair[0] * pair[1], -pair[0], -pair[1], pair[2])))

    # Waiting while people are idle permanently uses up part of the horizon.
    # Track these lost person-days, especially for near-full schedules.
    slack = limit * horizon - sum(duration(r) * r["staff"] for r in rows)
    slack -= sum(finish * staff for finish, staff in initial)
    if slack < 0 or any(release_bounds(rows, policy)):
        return None

    @lru_cache(maxsize=8192)
    def search(counts, now, busy, spare, first):
        if monotonic() >= deadline:
            raise ValueError("no_optimal_portfolio")
        if not any(counts):
            return ()
        # busy entries are (exclusive finish, headcount), sorted by finish.
        free = limit - sum(staff for _, staff in busy)
        for i, (days, staff, release) in enumerate(sizes):
            if not counts[i]:
                continue
            start, available, pos, left = now, free, 0, spare
            while available < staff or start < release:
                # Waiting for a site must also release any crews that finish in the meantime.
                event = busy[pos][0] if pos < len(busy) else horizon
                next_start = min(event, release) if available >= staff else event
                left -= (next_start - start) * available
                start = next_start
                while pos < len(busy) and busy[pos][0] == start:
                    available += busy[pos][1]
                    pos += 1
            if start + days > horizon:
                # Even an otherwise empty future cannot accommodate this job.
                return None
            # Simultaneous starts commute. Only visit their canonical order.
            if left < 0 or (start == now and i < first):
                continue
            remaining = counts[:i] + (counts[i] - 1,) + counts[i + 1:]
            pending = tuple(sorted((*busy[pos:], (start + days, staff))))
            tail = search(remaining, start, pending, left, i)
            if tail is not None:
                return ((i, start), *tail)
        return None

    try:
        order = search(tuple(len(ids[size]) for size in sizes), 0, initial, slack, 0)
    finally:
        search.cache_clear()
    if order is None:
        return None
    for i, start in order:
        starts[ids[sizes[i]].pop()] = start
    return starts


def reconcile(rows: list[dict], starts: dict[str, int], policy: dict) -> list[dict]:
    """Check the witness independently at every change in daily occupancy.

    Output day numbers are inclusive, starting at 1. Day 0 is reserved for
    crew-free instantaneous milestones. No dates are inferred from meter data.
    """
    if set(starts) != {r["id"] for r in rows}:
        raise ValueError("schedule_violation")
    events = []
    for row in rows:
        key, days = row["id"], duration(row)
        start = starts[key]
        if (type(start) is not int or start < 0 or start + days > policy["max_lead_days"]
                or (start and (not days or policy["schedule_mode"] == "parallel"))):
            raise ValueError("schedule_violation")
        row["start_day"] = start + 1 if days else 0
        row["end_day"] = start + days
        if days:
            events.extend([(start, key, row["staff"]), (start + days, key, None)])

    intervals, active = [], {}
    previous = 0
    for day, changes in groupby(sorted(events), key=lambda e: e[0]):
        if active:
            intervals.append({"start_day": previous + 1, "end_day": day,
                              "staff": sum(active.values()), "project_ids": sorted(active)})
        for _, key, staff in changes:
            if staff is None:
                del active[key]
            else:
                active[key] = staff
        if sum(active.values()) > policy["staff_limit"]:
            raise ValueError("staff_violation")
        previous = day
    return intervals
