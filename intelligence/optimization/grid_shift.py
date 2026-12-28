"""Exact, energy-conserving load shifts within independent UTC work windows."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from domain.energy.load_profile import KWH_SCALE, PlanGap, micro_kwh

PRICE_SCALE = 10_000
WINDOWS = (3, 6, 8, 12, 24)


def _scaled(value: float, scale: int, maximum: int) -> int:
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError("Value out of range")
    units = Decimal(str(value)) * scale
    if units != int(units):
        raise ValueError("Excess decimal places")
    return int(units)


@dataclass(frozen=True)
class Limits:
    flex_pct: int = 10
    reserve: bool = False
    block_hours: int = 6
    limit_kw: float | None = None
    idle_kw: float = 0
    idle_start: int = 18
    idle_end: int = 21

    def __post_init__(self):
        if (type(self.reserve) is not bool
                or any(type(x) is not int for x in (self.flex_pct, self.block_hours, self.idle_start, self.idle_end))
                or not 0 <= self.flex_pct <= 100 or self.block_hours not in WINDOWS
                or not 0 <= self.idle_start < self.idle_end <= 24):
            raise ValueError("Invalid shift limits")
        if self.limit_kw is not None and not _scaled(self.limit_kw, KWH_SCALE, 10**9):
            raise ValueError("Expected a positive site limit")
        _scaled(self.idle_kw, KWH_SCALE, 10**9)


def _cost_cents(load: list[int], rates: list[int]) -> int:
    units = sum(k * p for k, p in zip(load, rates, strict=True))
    divisor = KWH_SCALE * PRICE_SCALE // 100
    return (units + divisor // 2) // divisor


def _allocate(hours, rates, base, result, upper) -> None:
    # A min-cost flow with one balance constraint. Within each price tier restore
    # existing demand first, avoiding gratuitous transfers at equal prices.
    if any(upper[h] < result[h] for h in hours):
        raise PlanGap("infeasible_limit")
    remaining = sum(base[h] - result[h] for h in hours)
    segments = []
    for h in hours:
        existing = min(base[h], upper[h])
        segments.append((rates[h], 0, h, existing - result[h]))
        segments.append((rates[h], 1, h, upper[h] - existing))
    for _, _, h, capacity in sorted(segments):
        amount = min(remaining, capacity)
        result[h] += amount
        remaining -= amount
        if not remaining:
            break
    if remaining:
        raise PlanGap("infeasible_limit")


def _moves(hours, rates, base, result):
    """Match each shifted unit once, most expensive source to cheapest destination."""
    destinations = iter(sorted((rates[h], h) for h in hours if result[h] > base[h]))
    available = 0
    for _, source in sorted((-rates[h], h) for h in hours if result[h] < base[h]):
        remaining = base[source] - result[source]
        while remaining:
            if not available:
                _, dest = next(destinations)
                available = result[dest] - base[dest]
            amount = min(remaining, available)
            yield source, dest, amount
            available -= amount
            remaining -= amount


def _reserve(past, limits, cap, base, lower, upper):
    """Use the smallest flexible amount and least receiving headroom in the four prior days."""
    if not past or len(past) != 4 or any(len(row) != 24 for row in past):
        raise PlanGap("missing_history")
    for h, values in enumerate(zip(*past, strict=True)):
        cut = micro_kwh(limits.idle_kw) if limits.idle_start <= h < limits.idle_end else 0
        if min(values) < cut:
            raise PlanGap("idle_exceeds_history")
        safe = (min(values) - cut) * limits.flex_pct // 100
        headroom = max(0, cap - (max(values) - cut))
        lower[h] = max(lower[h], base[h] - safe)
        upper[h] = min(upper[h], base[h] + min(safe, headroom))


def schedule(forecast: list[int], prices: list[float], limits: Limits = Limits(),
             *, past: list[list[int]] | None = None) -> dict:
    """All power limits refer to one-hour average kW. No access to the actual day."""
    if len(forecast) != 24 or any(type(v) is not int or v < 0 for v in forecast):
        raise ValueError("Expected 24 forecast hours in micro-kWh")
    if len(prices) != 24 or None in prices:
        raise PlanGap("missing_prices")
    rates = [_scaled(p, PRICE_SCALE, 1000) for p in prices]
    cap = max(forecast)
    if limits.limit_kw is not None:
        cap = min(cap, micro_kwh(limits.limit_kw))
    idle = micro_kwh(limits.idle_kw)
    base = forecast.copy()
    for h in range(limits.idle_start, limits.idle_end):
        base[h] -= idle
        if base[h] < 0:
            raise PlanGap("idle_exceeds_load")

    flex = [v * limits.flex_pct // 100 for v in base]
    result = [v - f for v, f in zip(base, flex, strict=True)]
    # Never fill hours reserved for shutdown. A tighter cap can force costly transfers.
    upper = [min(cap, v if forecast[h] > v else v + flex[h]) for h, v in enumerate(base)]
    if limits.reserve:
        _reserve(past, limits, cap, base, result, upper)
    moves = []
    for first in range(0, 24, limits.block_hours):
        hours = range(first, first + limits.block_hours)
        _allocate(hours, rates, base, result, upper)
        moves.extend(_moves(hours, rates, base, result))

    before, stopped, after = (_cost_cents(load, rates) for load in (forecast, base, result))
    return {
        "adjusted_kwh": [v / KWH_SCALE for v in result],
        "moves": [[a, b, n / KWH_SCALE] for a, b, n in moves],
        "shifted_kwh": sum(n for _, _, n in moves) / KWH_SCALE,
        "saved_kwh": (sum(forecast) - sum(result)) / KWH_SCALE,
        "adjusted_total_kwh": sum(result) / KWH_SCALE,
        "peak_before_kw": max(forecast) / KWH_SCALE, "peak_after_kw": max(result) / KWH_SCALE,
        "ceiling_kw": cap / KWH_SCALE,
        "before_yuan": before / 100, "after_yuan": after / 100,
        "idle_saving_yuan": (before - stopped) / 100, "shift_saving_yuan": (stopped - after) / 100,
        "saving_yuan": (before - after) / 100,
    }


def replay_check(row: dict, forecast: list[int], plan: dict, limits: Limits) -> dict[str, list[int]] | None:
    """Screen a frozen proposal against later readings. Never resize it using hindsight."""
    if not row["hours"] or any(row["estimated"]):
        return None
    review = {"idle": [], "flex": [], "ceiling": []}
    for h, reading in enumerate(row["hours"]):
        actual = micro_kwh(reading)
        change = micro_kwh(plan["adjusted_kwh"][h]) - forecast[h]
        cut = micro_kwh(limits.idle_kw) if limits.idle_start <= h < limits.idle_end else 0
        if actual < cut:
            review["idle"].append(h)
        elif abs(change + cut) > (actual - cut) * limits.flex_pct // 100:
            review["flex"].append(h)
        if actual + change > micro_kwh(plan["ceiling_kw"]):
            review["ceiling"].append(h)
    return review
