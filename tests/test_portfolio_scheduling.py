"""Counterexamples for joint project selection, crew allocation and integer-cent ties."""
import itertools
import random
from copy import deepcopy
from decimal import Decimal

import pytest

from intelligence.optimization.portfolio_optimizer import optimize_portfolio, portfolio_frontier

CAPS = dict(budget_yuan=100, staff_limit=2, max_lead_days=4, max_risk_hours=10)


def project(key, staff=2, days=2, net=10, cost=1, risk=0, group=None):
    return dict(id=key, site=key, group=group or key, upfront_yuan=cost, net_yuan=net,
                staff=staff, lead_days=days, risk_hours=risk)


def solve(rows, **changes):
    return optimize_portfolio(rows, **{**CAPS, "schedule_mode": "staggered", **changes})


def check_schedule(res):
    """Rebuild every day's occupancy without the production scheduler or sparse intervals."""
    p, sm = res["policy"], res["summary"]
    calendar = [[] for _ in range(p["max_lead_days"])]
    for row in res["selected"]:
        days = max(row["lead_days"], int(row["staff"] > 0))
        if not days:
            assert row["start_day"] == row["end_day"] == 0
            continue
        assert 1 <= row["start_day"] <= row["end_day"] <= len(calendar)
        assert row["end_day"] - row["start_day"] + 1 == days
        for day in range(row["start_day"] - 1, row["end_day"]):
            calendar[day].append(row["id"])
    staff = {row["id"]: row["staff"] for row in res["selected"]}
    loads = [sum(staff[k] for k in day) for day in calendar]
    assert max(loads, default=0) == sm["peak_staff"] == sm["total_staff"] <= p["staff_limit"]
    assert sum(loads) == sm["staff_days"]
    assert sm["remaining_staff"] + sm["peak_staff"] == p["staff_limit"]
    assert sm["completion_days"] == max((i + 1 for i, d in enumerate(calendar) if d), default=0)
    seen = set()
    for seg in res["schedule"]:
        for i in range(seg["start_day"] - 1, seg["end_day"]):
            assert i not in seen and sorted(calendar[i]) == seg["project_ids"]
            assert loads[i] == seg["staff"]
            seen.add(i)
    assert seen == {i for i, d in enumerate(calendar) if d}


def test_same_team_can_finish_both_only_with_enough_days():
    rows = [project("B", net=20), project("A", net=30)]
    original = deepcopy(rows)
    assert optimize_portfolio(rows, **CAPS)["summary"]["total_net_yuan"] == 30
    res = solve(rows)
    check_schedule(res)
    assert res["summary"]["total_net_yuan"] == 50
    assert res["summary"]["staff_assignments"] == 4
    assert [(x["start_day"], x["end_day"]) for x in res["schedule"]] == [(1, 2), (3, 4)]
    tight = solve(rows, max_lead_days=3)
    assert tight["summary"]["total_net_yuan"] == 30
    assert "schedule" in tight["candidates"][1]["reasons"]
    assert solve(rows, max_projects=1)["summary"]["selected_count"] == 1
    assert rows == original


def test_joint_optimization_rejects_infeasible_staff_days_and_replaces_the_conflict():
    # 4 x 4 + 1 x 2 = 18 <= 4 x 5, but the large project blocks four entire days.
    # The shorter alternative from the second site makes a feasible pair.
    rows = [project("A", 4, 4, 70), project("B", 1, 2, 60, group="B"),
            project("B2", 2, 1, 59, group="B")]
    res = solve(rows, staff_limit=4, max_lead_days=5)
    assert {r["id"] for r in res["selected"]} == {"A", "B2"}
    assert res["summary"]["total_net_yuan"] == 129
    check_schedule(res)
    # Largest staff-day first gets stuck. Starting the 3-day project earlier fits all four.
    jobs = [project(str(i), *job) for i, job in enumerate([(2, 2), (4, 1), (1, 3), (1, 1)])]
    both = solve(jobs, staff_limit=4, max_lead_days=5)
    assert both["summary"]["selected_count"] == 4
    check_schedule(both)


def test_zero_day_staff_is_not_free_and_no_crew_milestones_remain_possible():
    rows = [project("X", 1, 0), project("Y", 1, 0), project("Z", 0, 0)]
    res = solve(rows, staff_limit=1, max_lead_days=1)
    assert res["summary"]["selected_count"] == 2
    check_schedule(res)
    none = solve(rows, staff_limit=0, max_lead_days=0)
    assert [r["id"] for r in none["selected"]] == ["Z"]
    check_schedule(none)
    with pytest.raises(ValueError, match="schedule_mode"):
        solve(rows, schedule_mode="split")


def test_input_order_does_not_choose_between_economic_ties():
    rows = [project(k, group="one") for k in "CAB"]
    results = [solve(list(order)) for order in itertools.permutations(rows)]
    assert all(res == results[0] for res in results)
    assert results[0]["selected"][0]["id"] == "A"


@pytest.mark.parametrize("base", [1_000_000, 999_999_999])
def test_a_cent_is_not_rounding_noise_and_prior_optima_stay_locked(base):
    # The previous optimizer could silently drop its tie-break and choose 2,5 (4 h risk).
    entries = [(5, 3, 5, 2), (2, 3, 2, 2), (11, 2, 5, 2),
               (8, 2, 3, 1), (7, 2, 5, 1), (8, 2, 4, 2)]
    rows = [project(str(i), 1, d, base + cents / 100, cost, r)
            for i, (cents, cost, d, r) in enumerate(entries)]
    res = optimize_portfolio(rows, budget_yuan=5, staff_limit=3, max_lead_days=6, max_risk_hours=6)
    assert [r["id"] for r in res["selected"]] == ["2", "3"]
    assert res["summary"]["total_risk_hours"] == 3
    assert res["summary"]["secondary_optimal"] is True
    # Budget and utility both have high-order and low-order components.
    caps = {**CAPS, "budget_yuan": base}
    pair = [project("A", 1, 1, 11, base - .01), project("B", 1, 1, 9, .02)]
    assert optimize_portfolio(pair, **caps)["summary"]["total_net_yuan"] == 11
    pair[1]["upfront_yuan"] = .01
    assert optimize_portfolio(pair, **caps)["summary"]["total_net_yuan"] == 20


def test_frontier_tracks_utility_even_when_nominal_net_decreases():
    rows = [project("A", 1, 1, 100, 10, 9, "g"), project("B", 1, 1, 95, 15, 1, "g")]
    points = portfolio_frontier(rows, **CAPS, schedule_mode="staggered",
                                risk_penalty_yuan=1, budget_points=[10, 15])
    assert [pt["total_net_yuan"] for pt in points] == [100, 95]
    assert [pt["risk_adjusted_utility_yuan"] for pt in points] == [91, 94]
    assert [pt["peak_staff"] for pt in points] == [1, 1]


def test_exhaustive_start_dates_against_seeded_small_instances():
    """Brute-force every project start, including no start, across independent factories."""
    rng = random.Random(37481)
    for _ in range(32):
        caps = dict(max_lead_days=rng.randint(2, 5), staff_limit=rng.randint(1, 4),
                    budget_yuan=rng.randint(2, 9), max_total_risk_hours=rng.randint(1, 8),
                    max_projects=rng.randint(2, 5), risk_penalty_yuan=rng.choice([0, .25, 1]))
        rows = [project(str(i), rng.randint(1, 3), rng.randint(1, 4), rng.randint(1, 30) / 4,
                        rng.randint(1, 4), rng.randint(0, 3), str(i % 4)) for i in range(5)]
        horizon = caps["max_lead_days"]
        choices = [[None, *range(horizon - r["lead_days"] + 1)] for r in rows]

        def score(picks):
            risk = sum(r["risk_hours"] for r in picks)
            net = sum(Decimal(str(r["net_yuan"])) for r in picks)
            return (net - Decimal(str(caps["risk_penalty_yuan"])) * risk, -risk,
                    -sum(r["upfront_yuan"] for r in picks), -sum(r["lead_days"] for r in picks))

        best = score([])
        for starts in itertools.product(*choices):
            pairs = [(s, r) for s, r in zip(starts, rows) if s is not None]
            chosen = [r for s, r in pairs]
            if len(chosen) > caps["max_projects"] or len({r["group"] for r in chosen}) != len(chosen):
                continue
            value = score(chosen)
            if value <= best or -value[1] > caps["max_total_risk_hours"] or -value[2] > caps["budget_yuan"]:
                continue
            if all(sum(r["staff"] for s, r in pairs if s <= d < s + r["lead_days"]) <= caps["staff_limit"]
                   for d in range(horizon)):
                best = value
        result = solve(rows, **caps)
        assert score(result["selected"]) == best, (caps, rows, result)
        check_schedule(result)


def test_failed_subproblem_never_produces_an_optimal_label(monkeypatch):
    from types import SimpleNamespace
    from intelligence.optimization import portfolio_milp

    original = portfolio_milp.milp
    calls = []

    def timeout(**kwargs):
        calls.append(kwargs["c"])
        if len(calls) == 2:
            return SimpleNamespace(success=False)
        return original(**kwargs)

    monkeypatch.setattr(portfolio_milp, "milp", timeout)
    with pytest.raises(ValueError, match="no_optimal_portfolio"):
        solve([project("X", risk=1), project("Y", risk=2)])
    assert len(calls) == 2


def test_emitted_schedule_has_an_independent_capacity_guard(monkeypatch):
    from intelligence.optimization import portfolio_optimizer

    monkeypatch.setattr(portfolio_optimizer, "solve", lambda *_: {"A": 0, "B": 1})
    with pytest.raises(ValueError, match="staff_violation"):
        solve([project("A"), project("B")])
    monkeypatch.setattr(portfolio_optimizer, "solve", lambda *_: {"A": 3})
    with pytest.raises(ValueError, match="schedule_violation"):
        solve([project("A")])


def test_one_hundred_projects_and_long_horizon_use_sparse_intervals():
    rows = [project(f"P{k:03}", 1, 36) for k in range(100)]
    res = solve(rows, max_lead_days=3650, staff_limit=1, max_projects=100)
    assert len(res["schedule"]) == 100
    assert res["summary"]["staff_days"] == res["summary"]["completion_days"] == 3600
    check_schedule(res)


def test_cli_emits_a_single_json_report():
    import json
    import subprocess
    import sys

    cmd = subprocess.run([sys.executable, "-m", "tools.verify_portfolio_runtime"],
                         check=True, capture_output=True, text=True, encoding="utf-8")
    report = json.loads(cmd.stdout)
    assert report["staggered_frontier_points_verified"] == 14
    assert report["opsd_shared_crew_net_yuan"] == 37.8
    assert report["enterprise_shared_crew_net_yuan"] == 154500


def test_repeated_sizes_conflict_beyond_pairwise_limits_and_stale_windows():
    # A and B occupy all four people for at least three common days. C needs
    # two contiguous days, impossible even though every pair fits and 18 < 20.
    rows = [project(f"{key}-{i}", staff, days, net, group=key)
            for key, staff, days, net in [("A", 1, 4, 50), ("B", 3, 4, 60), ("C", 1, 2, 40)]
            for i in range(9)]
    res = solve(rows, max_lead_days=5, staff_limit=4)
    assert [r["id"] for r in res["selected"]] == ["B-0", "A-0"]
    assert all("schedule" in r["reasons"] for r in res["candidates"] if r["group"] == "C")
    check_schedule(res)
    changed = solve(res["candidates"], max_lead_days=5, staff_limit=1)
    assert all("start_day" not in r and "end_day" not in r for r in changed["candidates"] if not r["selected"])


def test_identical_projects_need_whole_contiguous_slots_not_fractional_person_days():
    # At most two projects fit alongside each other, and each lane fits only two.
    rows = [project(f"P{i:03}", 2, 2) for i in range(100)]
    res = solve(rows, max_lead_days=5, staff_limit=5)
    assert [r["id"] for r in res["selected"]] == ["P000", "P001", "P002", "P003"]
    check_schedule(res)
