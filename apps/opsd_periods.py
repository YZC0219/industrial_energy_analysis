"""UTC historical verification windows. No field inputs or task database access."""
from __future__ import annotations

import csv
from datetime import date, timedelta
from functools import lru_cache
import hashlib
import io
import json
import math

from apps import opsd, opsd_plans
from domain.energy import grid_adjustment, grid_readings, grid_review, grid_window
from domain.energy.load_profile import KWH_SCALE, micro_kwh

WEATHER = opsd.SNAPSHOT.with_name("konstanz_weather_utc.csv")
WEATHER_SHA256 = "821d3f7a0d28765d4d9b77d035120faced0578a0a8eaac27a3fb69748961b10b"
SOURCE = "Open-Meteo ERA5 · Konstanz · UTC"
MACHINES = {f"machine_{i}" for i in range(1, 6)}
BASELINE = 28


def _checked(raw, expected):
    if hashlib.sha256(raw).hexdigest() != expected:
        raise RuntimeError("driver_snapshot")
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))


@lru_cache(maxsize=1)
def _temperatures(raw):
    rows = _checked(raw, WEATHER_SHA256)
    table = {row["date_utc"]: float(row["mean_temp_c"]) for row in rows}
    if len(table) != 685 or not all(math.isfinite(v) for v in table.values()):
        raise RuntimeError("driver_snapshot")
    return table


@lru_cache(maxsize=1)
def _machines(raw):
    table = {}
    for row in _checked(raw, opsd.CONTEXT_SHA256):
        if row["site"] != "industrial3" or row["channel"] not in MACHINES:
            continue
        if int(row["estimated_intervals"]) != 0:
            continue
        total = sum(int(row[f"h{h:02d}_wh"]) for h in range(24))
        table.setdefault(row["date_utc"], {})[row["channel"]] = total
    return {d: sum(channels.values()) / 1000 for d, channels in table.items()
            if channels.keys() == MACHINES}


@lru_cache(maxsize=3)
def _readings(site, raw, weather, channels):
    temperatures = _temperatures(weather)
    machines = _machines(channels) if site == "industrial3" else {}
    ready = {}
    for stamp, row in opsd_plans._history(raw).items():
        day = grid_review.historical_day(site, row, [])
        if day and stamp in temperatures and (site != "industrial3" or stamp in machines):
            ready[date.fromisoformat(stamp)] = {**day, "production": machines.get(stamp),
                                                "temp_c": temperatures[stamp]}
    return ready


def _inputs(site):
    return (site, opsd.site_json(site), WEATHER.read_bytes(),
            opsd.CONTEXT.read_bytes() if site == "industrial3" else b"")


def _period(data, first, length, prices):
    records = []
    for i in range(length):
        day = data.get(first + timedelta(days=i))
        if not day:
            return None
        records.append({**day, "prices_yuan_per_kwh": prices})
    if records[0]["site"] == "industrial3":
        return grid_readings.window(records, "machine_proxy", "kWh", SOURCE + " · OPSD machine_1–5")
    return grid_readings.window(records, "unavailable", None, SOURCE)


def pair(plan, days):
    if days not in grid_readings.WINDOWS:
        raise ValueError("window_length")
    data = _readings(*_inputs(plan["site"]))
    first = date.fromisoformat(plan["date_utc"])
    rates = plan["prices_yuan_per_kwh"]
    baseline = _period(data, first - timedelta(days=BASELINE + 1), BASELINE, rates)
    observed = _period(data, first, days, rates)
    if baseline and observed:
        return grid_readings.freeze(baseline), observed
    return None


@lru_cache(maxsize=3)
def _archive(site, raw, weather, channels):
    """Public comparisons contain energy only, independent of the price or plan selected."""
    data = _readings(site, raw, weather, channels)
    calendar = {}
    for first in sorted(data):
        prior = _period(data, first - timedelta(days=BASELINE + 1), BASELINE, [0] * 24)
        if not prior:
            continue
        entry = {}
        model = grid_adjustment.fit(prior["days"])
        refs = grid_window.references(prior["days"])
        for length in grid_readings.WINDOWS:
            later = _period(data, first, length, [0] * 24)
            if not later:
                break
            days = later["days"]
            changes, issues = grid_window.adjustments(model, refs, days)
            base = sum(refs[grid_adjustment.weekday(day)][1] for day in days)
            actual = sum(micro_kwh(x) for d in days for x in d["hourly_kwh"])
            corrected = sum(x[1] for x in changes) if changes else None
            entry[str(length)] = {
                "end": later["date_utc"], "reference_kwh": base / KWH_SCALE,
                "observed_kwh": actual / KWH_SCALE, "issues": issues,
                "adjusted_difference_kwh": (corrected - actual) / KWH_SCALE if changes else None,
                "mean_temp_c": round(sum(day["temp_c"] for day in days) / length, 2),
            }
            if changes:
                intermediate = sum(x[0] for x in changes)
                item = entry[str(length)]
                item.update(corrected_baseline_kwh=corrected / KWH_SCALE,
                            weather_effect_kwh=(intermediate - corrected) / KWH_SCALE)
                if site == "industrial3":
                    item["production_effect_kwh"] = (base - intermediate) / KWH_SCALE
                item.update(grid_adjustment.signal(model, item["adjusted_difference_kwh"], length))
        if entry:
            calendar[first.isoformat()] = {
                "start": prior["start_utc"], "end": prior["date_utc"],
                "holdout_wape_pct": model["holdout_wape_pct"], "periods": entry,
            }
            if any(not row["issues"] for row in entry.values()):
                calendar[first.isoformat()]["holdout_mae_kwh"] = model["holdout_mae_kwh"]
    return json.dumps({"site": site, "baseline_days": BASELINE, "days": calendar,
                       "production_basis": "machine_proxy" if site == "industrial3" else "unavailable"},
                      separators=(",", ":"), allow_nan=False).encode()


def public_json(site):
    return _archive(*_inputs(site))
