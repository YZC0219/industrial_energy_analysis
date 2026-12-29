"""Business examples independent of OPSD and FastAPI."""
from copy import deepcopy

import pytest

from intelligence.optimization.plan_priority import prioritize, stress
from intelligence.optimization.grid_shift import Limits


def offer(key, saving, hours=0, idle=0):
    return {"key": key, "saving_yuan": saving, "limits": {"idle_kw": idle},
            "risk": {"hours": hours}}


def cost(upfront, each, confirm=False):
    return {"upfront_yuan": upfront, "per_run_yuan": each, "confirm_idle": confirm}


def compare(offers, costs, runs=12, payback=6, hours=24):
    return prioritize(offers, costs, runs=runs, max_payback_runs=payback, max_review_hours=hours)


def test_screen_then_compare_cash_at_the_same_horizon():
    offers = [offer("a", 20, 25), offer("b", 5), offer("c", 8, 24),
              offer("d", 14), offer("e", 22, idle=1)]
    costs = {"a": cost(0, 1), "b": cost(0, 2), "c": cost(6, 4),
             "d": cost(85, 0), "e": cost(0, 0)}
    before = deepcopy((offers, costs))
    results = compare(offers, costs)
    assert (offers, costs) == before
    assert [(r["key"], r["rank"]) for r in results if r["rank"]] == [("c", 1), ("b", 2)]
    best = results[0]
    assert best["net_yuan"] == 42 and best["payback_runs"] == 2
    assert best["margin_yuan"] == 4 and best["total_cost_yuan"] == 54
    assert results[1]["payback_runs"] == 0
    flags = {r["key"]: r["reasons"] for r in results}
    assert flags == {"a": ["risk"], "b": [], "c": [], "d": ["payback"], "e": ["idle"]}
    assert compare(offers, costs, hours=25)[0]["key"] == "a"
    assert compare(offers, costs, payback=7)[0]["key"] == "d"
    costs["e"] = cost(0, 0, True)
    assert compare(offers, costs)[0]["key"] == "e"
    costs["e"] = cost(0, 20, True)
    assert compare(offers, costs)[0]["key"] == "c"


def test_exact_cents_loss_break_even_unknown_cost_and_no_silent_winner():
    offers = [offer("a", 0.31), offer("b", 0.31), offer("c", 1), offer("d", -1),
              offer("e", 10), offer("f", 0), {"key": "no", "error": "infeasible_limit"}]
    costs = {"a": cost(0.60, 0.21), "b": cost(0.61, 0.21), "c": cost(1, 1),
             "d": cost(0, 0), "e": cost(None, 2), "f": cost(0, 0)}
    rows = {r["key"]: r for r in compare(offers, costs, runs=6)}
    assert all(r["rank"] is None for r in rows.values())
    assert rows["a"]["payback_runs"] == 6 and rows["a"]["net_yuan"] == 0
    assert rows["b"]["payback_runs"] == 7 and rows["b"]["net_yuan"] == -0.01
    assert rows["c"]["payback_runs"] is None and rows["c"]["net_yuan"] == -1
    assert rows["d"]["net_yuan"] == -6 and rows["d"]["payback_runs"] is None
    assert rows["e"]["reasons"] == ["cost"] and rows["e"]["net_yuan"] is None
    assert rows["f"]["payback_runs"] is None
    assert rows["no"]["reasons"] == ["infeasible_limit"]
    assert compare(offers[:1], {})[0]["status"] == "incomplete"
    assert compare(offers[:1], {"a": cost(0, 0)})[0]["net_yuan"] == 3.72


def test_ties_break_by_risk_payback_outlay_then_stable_id():
    offers = [offer("a", 1, 2), offer("b", 1.5, 1), offer("c", 2, 1),
              offer("e", 1, 1), offer("d", 1, 1)]
    costs = {"a": cost(0, 0), "b": cost(6, 0), "c": cost(12, 0),
             "d": cost(0, 0), "e": cost(0, 0)}
    first = compare(offers, costs)
    assert [r["net_yuan"] for r in first] == [12] * 5
    assert [r["key"] for r in first] == ["d", "e", "b", "c", "a"]
    assert compare(offers[::-1], costs) == first


@pytest.mark.parametrize("bad", [-0.01, 0.001, True, "1", float("inf"), float("nan"), 10**12])
def test_no_negative_or_fractional_cents_or_type_coercion(bad):
    with pytest.raises(ValueError):
        compare([offer("a", 9)], {"a": cost(bad, 0)})


def test_hours_count_once_when_cap_and_flex_fail_together():
    past = [[10_000_000] * 24 for _ in range(4)]
    for row in past:
        row[4] = 11_000_000
    plan = {"adjusted_kwh": [8, 12] + [10] * 22, "ceiling_kw": 10}
    evidence = stress([10_000_000] * 24, past, plan, Limits())
    assert evidence.pop("checks") == [{"idle": [], "flex": [0, 1], "ceiling": [1, 4]}] * 4
    assert evidence == {"hours": 12, "by_day": [3, 3, 3, 3], "idle": 0, "flex": 8,
                        "ceiling": 8, "prior_over_cap": 4}
    with pytest.raises(ValueError):
        stress([10_000_000] * 24, past[:3], plan, Limits())
