"""Independent OPSD channels for checking grid-import changes, never for summing loads."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from typing import NamedTuple

# Direction is an expected relationship to imports, not a wiring diagram.
# Never combine PV, storage or potentially overlapping area / equipment meters.
CHANNELS = {
    "industrial1": ("pv_1", "pv_2"),
    "industrial2": ("pv", "storage_charge", "storage_decharge"),
    "industrial3": (
        "area_offices", "area_room_1", "area_room_2", "area_room_3", "area_room_4",
        "compressor", "cooling_aggregate", "cooling_pumps", "dishwasher", "ev",
        "machine_1", "machine_2", "machine_3", "machine_4", "machine_5", "pv_facade",
        "pv_roof", "refrigerator", "ventilation",
    ),
}
HOUR_WH = [f"h{i:02}_wh" for i in range(24)]
HEADER = ["site", "date_utc", "channel", "estimated_intervals", *HOUR_WH]


class Reading(NamedTuple):
    estimated: int
    wh: tuple[int, ...]


def read_channels(raw: bytes) -> dict:
    """Only complete, reconciled channel days are in the compact file."""
    reader = csv.reader(io.StringIO(raw.decode("utf-8")))
    if next(reader, None) != HEADER:
        raise ValueError("Unexpected OPSD channel schema")
    series = {}
    for site, day, name, estimates, *values in reader:
        key = site, day, name
        if (site not in CHANNELS or name not in CHANNELS[site] or key in series
                or date.fromisoformat(day).isoformat() != day or len(values) != 24):
            raise ValueError("Invalid or duplicate channel day")
        row = Reading(int(estimates), tuple(map(int, values)))
        if not 0 <= row.estimated <= 1440 or min(row.wh) < 0 or max(row.wh) > 60 * 50000:
            raise ValueError("Invalid hourly channel data")
        series[key] = row
    return series


def _window(today: dict, prior: dict, direction: int) -> tuple[dict, list[int]]:
    """Three consecutive UTC hours with the largest change in the direction of the day."""
    current, previous = ([round(1000 * kwh) for kwh in item["hours"]] for item in (today, prior))
    shifts = [direction * (now - then) for now, then in zip(current, previous, strict=True)]
    first = max(range(22), key=lambda i: sum(shifts[i:i+3]))
    block = slice(first, first + 3)
    return {
        "start_hour": first, "end_hour": first + 3,
        "today_kwh": sum(current[block]) / 1000, "prior_kwh": sum(previous[block]) / 1000,
        "delta_kwh": direction * sum(shifts[block]) / 1000,
        "hourly_delta_kwh": [direction * x / 1000 for x in shifts[block]],
    }, shifts[block]


def _corroborate(site, today, prior, direction, window, shifts, readings):
    """Rank a single lead. Coincident movement is not measured causal contribution."""
    comparable = skipped = 0
    best, best_score = None, 0
    block = slice(window["start_hour"], window["end_hour"])
    for name in CHANNELS[site]:
        a = readings.get((site, today, name))
        b = readings.get((site, prior, name))
        if a is None or b is None:
            continue
        if a.estimated or b.estimated:
            skipped += 1
            continue
        comparable += 1
        inverse = name.startswith("pv") or name == "storage_decharge"
        sign = -direction if inverse else direction
        daily_wh = sum(a.wh) - sum(b.wh)
        if daily_wh * sign <= 0:
            continue
        changes = [(x-y) * sign for x, y in zip(a.wh[block], b.wh[block], strict=True)]
        if sum(changes) <= 0:
            continue
        # Require two matching hours and overlap >=10% of the grid move in that direction.
        overlap = [max(0, min(g, c)) for g, c in zip(shifts, changes, strict=True)]
        score = sum(overlap)
        matches = sum(x > 0 for x in overlap)
        if matches < 2 or 10 * score < sum(max(0, x) for x in shifts) or score <= best_score:
            continue
        best_score = score
        best = {
            "channel": name, "meter": f"DE_KN_{site}_{name}", "inverse": inverse,
            "today_kwh": sum(a.wh[block]) / 1000, "prior_kwh": sum(b.wh[block]) / 1000,
            "delta_kwh": sign * sum(changes) / 1000, "daily_delta_kwh": daily_wh / 1000,
            "matching_hours": matches, "aligned": [x > 0 for x in overlap],
            "hourly_delta_kwh": [sign * x / 1000 for x in changes],
        }
    return {
        "lead": best, "checked": comparable, "estimated": skipped,
        "missing": len(CHANNELS[site]) - comparable - skipped,
    }


def attribute(site: str, today: dict, prior: dict | None, forecast: dict, readings: dict | None,
              *, estimated_history: bool) -> dict | None:
    """Explain a flagged day's signed error without assigning an unobserved equipment cause."""
    if forecast["status"] not in ("high", "low"):
        return None
    if (not prior or today.get("hours") is None or prior.get("hours") is None
            or date.fromisoformat(today["date_utc"]) - date.fromisoformat(prior["date_utc"]) != timedelta(days=7)):
        return {"reason": "no_pair"}
    # A - F = (A - W) + (W - F). W is measured, not an hourly forecast.
    movement = round(today["actual_kwh"] - prior["actual_kwh"], 6)
    reference = round(prior["actual_kwh"] - forecast["forecast_kwh"], 6)
    error = forecast["error_kwh"]
    if abs(movement + reference - error) > 1e-6:
        raise ValueError("Forecast and attribution do not reconcile")
    evidence = {
        "prior_date": prior["date_utc"], "grid_delta_kwh": movement,
        "reference_gap_kwh": reference,
    }
    if any(today["estimated"]) or any(prior["estimated"]) or estimated_history:
        return dict(evidence, reason="estimates")
    if forecast["limit_kwh"] == 0:
        return dict(evidence, reason="zero_limit")
    if movement * error <= 0 or abs(reference) >= abs(movement):
        return dict(evidence, reason="reference")
    direction = 1 if movement > 0 else -1
    window, shifts = _window(today, prior, direction)
    evidence["window"] = window
    if readings is None:
        return dict(evidence, reason="missing_context")
    check = _corroborate(site, today["date_utc"], prior["date_utc"], direction, window, shifts, readings)
    return dict(evidence, reason="coincidence" if check["lead"] else "grid_only", channels=check)
