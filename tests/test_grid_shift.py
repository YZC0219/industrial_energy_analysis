"""Independent optimality, balance, leakage and failure checks for grid import planning."""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import itertools
import random

import pytest

from domain.energy.load_profile import KWH_SCALE, PlanGap, matching_hours, profile
from intelligence.optimization.grid_shift import Limits, replay_check, schedule


def test_hourly_forecast_is_exact_and_uses_only_frozen_history():
    target = date(2016, 11, 29)
    past = [(target - timedelta(weeks=i)).isoformat() for i in range(1, 5)]
    history = {stamp: dict(date_utc=stamp, hours=[1, 2, 4] + [0] * 21, estimated=[0]*24)
               for stamp in past}
    args = (history, target.isoformat(), "2016-11-27")
    expected = [142857, 285714, 571429] + [0] * 21
    assert profile(matching_hours(*args), 1) == expected
    for stamp in ("2016-11-28", "2016-11-29", "2016-11-30"):
        history[stamp] = {"hours": [1e6] * 24}
    assert profile(matching_hours(*args), 1) == expected
    with pytest.raises(PlanGap, match="missing_history"):
        matching_hours(history, target.isoformat(), target.isoformat())
    for stamp in past:
        history[stamp]["hours"] = [0] * 24
    with pytest.raises(PlanGap, match="empty_profile"):
        profile(matching_hours(*args), 1)
    assert profile(matching_hours(*args), 0) == [0] * 24
    history[past[0]]["estimated"][3] = 1
    with pytest.raises(PlanGap, match="estimated_history"):
        profile(matching_hours(*args), 1)
    del history[past[0]]
    with pytest.raises(PlanGap, match="missing_history"):
        profile(matching_hours(*args), 1)


def test_shift_once_within_window_preserves_kwh_and_peak():
    load = [10, 10, 5, 20, 5, 5] * 4
    price = [2, .5, 1, 0, 0, 0] * 4
    p = schedule([v * KWH_SCALE for v in load], price, Limits(block_hours=3, flex_pct=20))
    assert p["adjusted_kwh"] == [8, 12, 5, 20, 5, 5] * 4
    assert p["moves"] == [[i, i+1, 2] for i in range(0, 24, 6)]
    assert p["shifted_kwh"] == 8 and p["saved_kwh"] == 0
    assert p["before_yuan"] == 120 and p["after_yuan"] == 108 and p["saving_yuan"] == 12
    assert p["peak_before_kw"] == p["peak_after_kw"] == 20
    assert p["adjusted_total_kwh"] == sum(load)
    # The cheap second window is inaccessible unless the operator enlarges the window.
    assert schedule([v*KWH_SCALE for v in load], price, Limits(flex_pct=20))["saving_yuan"] > 12


def test_cap_can_cost_money_and_an_impossible_cap_never_loses_energy():
    load = [12 * KWH_SCALE, 8 * KWH_SCALE, 10 * KWH_SCALE] * 8
    rates = [0, 1, 1] * 8
    assert schedule(load, rates)["moves"] == []
    p = schedule(load, rates, Limits(flex_pct=25, limit_kw=10))
    assert p["peak_after_kw"] == 10 and p["adjusted_kwh"] == [10] * 24
    assert p["saving_yuan"] == -16 and p["saved_kwh"] == 0
    for invalid in (Limits(flex_pct=100, limit_kw=9), Limits(flex_pct=10, limit_kw=10)):
        with pytest.raises(PlanGap, match="infeasible_limit"):
            schedule(load, rates, invalid)


def test_idle_shutdown_is_separate_and_never_refilled():
    load = [10 * KWH_SCALE] * 24
    price = [1] * 18 + [.5] * 3 + [1] * 3
    limits = Limits(idle_kw=3)
    p = schedule(load, price, limits)
    assert p["adjusted_kwh"][18:21] == [7, 7, 7]
    assert p["moves"] == [] and p["saved_kwh"] == 9
    assert p["idle_saving_yuan"] == p["saving_yuan"] == 4.5
    assert p["shift_saving_yuan"] == 0
    with pytest.raises(PlanGap, match="idle_exceeds_load"):
        schedule(load, price, Limits(idle_kw=10.001))
    actual = {"hours": [10]*24, "estimated": [0]*24}
    actual["hours"][18], actual["hours"][23] = 2, 12
    assert replay_check(actual, load, p, limits) == {"idle": [18], "flex": [], "ceiling": [23]}
    actual["estimated"][4] = 1
    assert replay_check(actual, load, p, limits) is None
    assert replay_check({"hours": None}, load, p, limits) is None


def test_flat_prices_no_flex_zero_demand_and_rounding():
    load = [2*KWH_SCALE, 5*KWH_SCALE] * 12
    for p in (schedule([0]*24, [0, 1]*12), schedule(load, [1]*24),
              schedule(load, [0, 1]*12, Limits(flex_pct=0))):
        assert p["moves"] == [] and p["saving_yuan"] == p["saved_kwh"] == 0
    assert schedule([KWH_SCALE]+[0]*23, [.005]*24)["before_yuan"] == .01


def test_optimum_matches_exhaustive_search_including_ties_and_caps():
    rng = random.Random(1847)
    # Tiny integer micro-kWh grids make exhaustive enumeration possible without a solver.
    for _ in range(120):
        x = [rng.randrange(1, 8) for _ in range(3)]
        c = [rng.randrange(4) for _ in x]
        pct = rng.choice((0, 20, 50, 100))
        cap = rng.randrange(1, max(x)+1)
        limits = Limits(flex_pct=pct, block_hours=3, limit_kw=cap/KWH_SCALE)
        ranges = [range(v-v*pct//100, min(cap, v+v*pct//100)+1) for v in x]
        def score(allocation):
            return (sum(a*b for a, b in zip(allocation, c)),
                    sum(abs(a-b) for a, b in zip(allocation, x)))
        choices = [score(y) for y in itertools.product(*ranges) if sum(y) == sum(x)]
        if not choices:
            with pytest.raises(PlanGap, match="infeasible_limit"):
                schedule(x * 8, c * 8, limits)
        else:
            p = schedule(x * 8, c * 8, limits)
            assert score([round(v*KWH_SCALE) for v in p["adjusted_kwh"][:3]]) == min(choices)


def test_random_schedules_conserve_every_block_and_reconcile_to_cents():
    rng = random.Random(2310)
    for _ in range(100):
        raw = [rng.randrange(2_000_000, 90_000_001) for _ in range(24)]
        prices = [rng.randrange(0, 30_000) / 10_000 for _ in raw]
        limits = Limits(block_hours=rng.choice([3, 6, 8, 12, 24]),
                        flex_pct=rng.randrange(101), idle_kw=1.5)
        p = schedule(raw, prices, limits)
        planned = [round(x*KWH_SCALE) for x in p["adjusted_kwh"]]
        initial = [x - (1_500_000 if 18 <= h < 21 else 0) for h, x in enumerate(raw)]
        replay = initial.copy()
        for source, destination, amount in p["moves"]:
            assert source // limits.block_hours == destination // limits.block_hours
            assert prices[source] > prices[destination]
            assert not 18 <= destination < 21
            replay[source] -= round(amount*KWH_SCALE)
            replay[destination] += round(amount*KWH_SCALE)
        assert replay == planned
        assert all(100 * abs(a-b) <= b*limits.flex_pct for a, b in zip(planned, initial))
        assert sum(planned) == sum(initial) and max(planned) <= max(raw)
        def cost(load):
            v = sum(Decimal(n)*Decimal(str(rate)) for n, rate in zip(load, prices)) / KWH_SCALE
            return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        assert Decimal(str(p["before_yuan"])) == cost(raw)
        assert Decimal(str(p["after_yuan"])) == cost(planned)
        assert Decimal(str(p["shift_saving_yuan"])) == cost(initial) - cost(planned)
        assert Decimal(str(p["saving_yuan"])) == cost(raw) - cost(planned)


def test_reserve_uses_minimum_flex_and_maximum_load_for_incoming_energy():
    forecast = [10*KWH_SCALE, 10*KWH_SCALE, 20*KWH_SCALE] * 8
    prices = [2, 0, 1] * 8
    past = [forecast.copy() for _ in range(4)]
    past[2][0] = 2*KWH_SCALE
    past[3][1] = 19_900_000
    standard = schedule(forecast, prices, Limits(block_hours=3))
    buffered = schedule(forecast, prices, Limits(reserve=True, block_hours=3), past=past)
    assert standard["adjusted_kwh"][:3] == [9, 11, 20]
    assert buffered["adjusted_kwh"][:3] == [9.9, 10.1, 20]
    past[3][1] = 10*KWH_SCALE
    assert schedule(forecast, prices, Limits(reserve=True, block_hours=3), past=past)["adjusted_kwh"][0] == 9.8
    past[0][1] = 21*KWH_SCALE
    assert schedule(forecast, prices, Limits(reserve=True), past=past)["adjusted_kwh"][1] == 10
    with pytest.raises(PlanGap, match="missing_history"):
        schedule(forecast, prices, Limits(reserve=True))
    with pytest.raises(PlanGap, match="idle_exceeds_history"):
        schedule(forecast, prices, Limits(reserve=True, idle_kw=3, idle_start=0, idle_end=1), past=past)
