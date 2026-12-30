"""Integer-cent portfolio MILP with a separate exact crew feasibility check."""
from __future__ import annotations

from collections import Counter
from math import gcd
from time import monotonic

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from .portfolio_schedule import duration, place, release_bounds


class _Model:
    def __init__(self, count: int):
        self.upper = [1] * count
        self.constraints = []

    def constrain(self, row, upper, lower=-np.inf):
        self.constraints.append((row, lower, upper))

    def amounts(self, amounts: list[int], cap: int | None = None) -> list[dict]:
        """Encode a sum in small integer blocks, ordered most significant first.

        Locking a 1-cent difference in a row of billion-cent coefficients can
        exceed the solver's feasibility precision. Carry the excess above the
        cap's low digits into the next column instead. Each residual spans at
        most one radix, so minimizing (or maximizing) blocks lexicographically
        is exactly equivalent to optimizing the original integer sum.
        """
        unit = gcd(*amounts) or 1
        values = [v // unit for v in amounts]
        bound = min(cap // unit, sum(values)) if cap is not None else None
        blocks, carry = [], None
        radix = 10_000
        while max(values) >= radix:
            row = {i: v % radix for i, v in enumerate(values) if v % radix}
            if carry is not None:
                row[carry] = 1
            carry = len(self.upper)
            self.upper.append(len(values))
            row[carry] = -radix
            high = bound % radix if bound is not None else radix - 1
            self.constrain(row, high, high - radix + 1)
            blocks.append(row)
            values = [v // radix for v in values]
            if bound is not None:
                bound //= radix
        row = {i: v for i, v in enumerate(values) if v}
        if carry is not None:
            row[carry] = 1
        if bound is not None:
            self.constrain(row, bound)
        return [row, *reversed(blocks)]

    def minimize(self, objectives: list[dict], deadline: float) -> list[int]:
        """Lock each proven optimum before proceeding. Never publish a partial tie-break."""
        rows = self.constraints.copy()
        n = len(self.upper)
        for objective in objectives:
            if not objective:
                continue
            timeout = deadline - monotonic()
            if timeout <= 0:
                raise ValueError("no_optimal_portfolio")
            matrix = coo_matrix(
                ([v for row, _, _ in rows for v in row.values()],
                 ([i for i, (row, _, _) in enumerate(rows) for _ in row],
                  [col for row, _, _ in rows for col in row])),
                shape=(len(rows), n),
            ).tocsc()
            result = milp(
                c=[objective.get(i, 0) for i in range(n)],
                integrality=np.ones(n), bounds=Bounds(np.zeros(n), self.upper),
                constraints=LinearConstraint(matrix, [lo for _, lo, _ in rows],
                                              [hi for _, _, hi in rows]),
                options={"time_limit": timeout, "mip_rel_gap": 0.0},
            )
            if not result.success:
                raise ValueError("no_optimal_portfolio")
            x = [round(float(v)) for v in result.x]

            def total(row):
                return sum(x[i] * v for i, v in row.items())

            best = total(objective)
            # Recheck exact integer feasibility, previous locks and the dual
            # bound. A gap of a whole integer could hide a better solution.
            if (any(not 0 <= v <= hi for v, hi in zip(x, self.upper, strict=True))
                    or any(not lo <= total(row) <= hi for row, lo, hi in rows)
                    or abs(best - result.fun) > 1e-4
                    or not 0 <= best - result.mip_dual_bound + 1e-5 < 1):
                raise ValueError("no_optimal_portfolio")
            rows.append((objective, best, best))
        return x


def _crew_bounds(model, rows, policy):
    staff, days = policy["staff_limit"], policy["max_lead_days"]
    if policy["schedule_mode"] == "parallel":
        model.constrain({i: r["staff"] for i, r in enumerate(rows)}, staff)
        return
    # Necessary bounds only. Even if all pass, placement may be impossible.
    for group, available in release_bounds(rows, policy):
        model.constrain(group, available)
    reserved = sum(finish * count for finish, count in policy.get("_busy", ()))
    model.constrain({i: r["staff"] * duration(r) for i, r in enumerate(rows)}, staff * days - reserved)
    sizes = {(r["staff"], duration(r)) for r in rows if r["staff"]}
    for size, length in sorted(sizes):
        # Jobs at least this large can be partitioned into at most staff//size
        # non-overlapping sequences. Each sequence fits at most days//length jobs.
        group = {i: 1 for i, r in enumerate(rows) if r["staff"] >= size and duration(r) >= length}
        limit = (staff // size) * (days // length)
        if len(group) > limit:
            model.constrain(group, limit)
    for i, row in enumerate(rows):
        # A pair too large to work together must fit end to end. Add the
        # conflict up front so repeated CSV rows do not trigger repeated solves.
        for j in range(i):
            other = rows[j]
            if (row["group"] != other["group"] and row["staff"] + other["staff"] > staff
                    and duration(row) + duration(other) > days):
                model.constrain({i: 1, j: 1}, 1)
    for size in sorted({size for size, _ in sizes}):
        # At most floor(staff / size) jobs of this size or larger can overlap.
        group = {i: duration(r) for i, r in enumerate(rows) if r["staff"] >= size}
        limit = (staff // size) * days
        if sum(group.values()) > limit:
            model.constrain(group, limit)
    for length in sorted({length for _, length in sizes}):
        # A person can complete at most floor(days / length) such jobs.
        group = {i: r["staff"] for i, r in enumerate(rows) if duration(r) >= length}
        limit = (days // length) * staff
        if sum(group.values()) > limit:
            model.constrain(group, limit)


def _exclude_conflict(model, rows, blocked, ready):
    """Exclude this infeasible multiset of crew demands, including interchangeable IDs."""
    # A late release can make a set impossible even when the same sizes
    # released earlier would fit. Preserve this distinction in every cut.
    sizes = [(r["staff"], duration(r), ready.get(r["id"], 0)) for r in rows]
    required = Counter(sizes[i] for i in blocked)
    if sum(size in required for size in sizes) == len(blocked):
        model.constrain(dict.fromkeys(blocked, 1), len(blocked) - 1)
        return
    flags = {}
    for size, count in required.items():
        matching = {i: 1 for i, shape in enumerate(sizes) if shape == size}
        # Reaching the required count forces this binary flag on. A valid
        # solution must be short of at least one of the conflicting sizes.
        flag = len(model.upper)
        model.upper.append(1)
        flags[flag] = 1
        matching[flag] = -(len(matching) - count + 1)
        model.constrain(matching, count - 1)
    model.constrain(flags, len(flags) - 1)


def solve(eligible: list[dict], policy: dict, deadline: float) -> dict[str, int]:
    """Find the best schedulable set. Every rejected set is provably infeasible."""
    risk_cap = policy["max_total_risk_hours"]
    rows = sorted((r for r in eligible if r["_utility"] > 0
                   and r["_upfront_cents"] <= policy["_budget_cents"]
                   and r["staff"] <= policy["staff_limit"]
                   and (risk_cap is None or r["risk_hours"] <= risk_cap)), key=lambda r: r["id"])
    if len(rows) <= 1:
        return place(rows, policy, deadline) or {}
    n = len(rows)
    model = _Model(n)
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(r["group"], {})[i] = 1
    for group in groups.values():
        if len(group) > 1:
            model.constrain(group, 1)
    if policy["max_projects"] is not None:
        model.constrain(dict.fromkeys(range(n), 1), policy["max_projects"])
    _crew_bounds(model, rows, policy)
    utility = model.amounts([r["_utility"] for r in rows])
    risks = model.amounts([r["risk_hours"] for r in rows], risk_cap)
    costs = model.amounts([r["_upfront_cents"] for r in rows], policy["_budget_cents"])
    leads = model.amounts([r["lead_days"] for r in rows])
    objectives = [{i: -v for i, v in block.items()} for block in utility]
    objectives.extend([*risks, *costs, *leads])
    # Final tie only: prefer smaller IDs in blocks of 14 bits, without a
    # floating perturbation or collisions between equal sums of row indices.
    for start in range(0, n, 14):
        stop = min(start + 14, n)
        objectives.append({i: -(1 << (stop - 1 - i)) for i in range(start, stop)})

    while True:
        x = model.minimize(objectives, deadline)
        chosen = [r for i, r in enumerate(rows) if x[i]]
        starts = place(chosen, policy, deadline)
        if starts is not None:
            return starts
        # No superset can make an unplaceable set feasible. Drop unnecessary
        # jobs from the conflict to avoid re-testing the same blocked core.
        blocked = [i for i in range(n) if x[i] and rows[i]["staff"]]
        for i in blocked.copy():
            smaller = [k for k in blocked if k != i]
            if place([rows[k] for k in smaller], policy, deadline) is None:
                blocked = smaller
        _exclude_conflict(model, rows, blocked, policy.get("_ready", {}))
