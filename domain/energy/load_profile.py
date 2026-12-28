"""Allocate a frozen daily grid forecast using only the preceding four like weekdays."""
from __future__ import annotations

from datetime import date, timedelta
import math

KWH_SCALE = 1_000_000


class PlanGap(ValueError):
    """A stable reason code for the local workbench and public replay."""


def micro_kwh(value: float) -> int:
    if type(value) not in (float, int) or not 0 <= value <= 1e9 or not math.isfinite(value):
        raise ValueError("Invalid hourly energy")
    return round(value * KWH_SCALE)


def matching_hours(history: dict[str, dict], target: str, as_of: str) -> list[list[int]]:
    """Return integer micro-kWh. The target day and later observations are never inputs."""
    day = date.fromisoformat(target)
    cutoff = day - timedelta(days=day.weekday() + 1)
    if as_of != cutoff.isoformat():
        raise PlanGap("missing_history")
    past = []
    for week in range(1, 5):
        previous = (day - timedelta(weeks=week)).isoformat()
        row = history.get(previous)
        if not row or row["date_utc"] != previous or len(row.get("hours") or []) != 24:
            raise PlanGap("missing_history")
        if len(row.get("estimated") or []) != 24 or any(v != 0 for v in row["estimated"]):
            raise PlanGap("estimated_history")
        past.append([micro_kwh(value) for value in row["hours"]])
    return past


def profile(past: list[list[int]], daily_kwh: float | None) -> list[int]:
    if daily_kwh is None:
        raise PlanGap("missing_history")
    total = micro_kwh(daily_kwh)
    weights = [sum(values) for values in zip(*past, strict=True)]
    denominator = sum(weights)
    if not denominator:
        if total:
            raise PlanGap("empty_profile")
        return weights
    # Largest remainders with stable UTC ties keep the published daily total exact.
    allocation = [divmod(total * w, denominator) for w in weights]
    hours = [q for q, _ in allocation]
    by_remainder = sorted(range(24), key=lambda h: -allocation[h][1])
    for h in by_remainder[:total-sum(hours)]:
        hours[h] += 1
    return hours
