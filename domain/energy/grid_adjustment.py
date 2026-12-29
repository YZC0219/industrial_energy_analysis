"""Pre-intervention, weekday-matched adjustment of daily grid imports."""
from __future__ import annotations

from datetime import date

import numpy as np

from domain.energy.load_profile import KWH_SCALE, micro_kwh

BASE_TEMP_C = 18
HOLDOUT_DAYS = 7
MAX_WAPE_PCT = 20
MAX_CONDITION = 100
FACTORS = ("production", "heating", "cooling")


def features(day):
    temp = day["temp_c"]
    return [day["production"], max(BASE_TEMP_C - temp, 0), max(temp - BASE_TEMP_C, 0)]


def weekday(day):
    return date.fromisoformat(day["date_utc"]).weekday()


def _matrix(days):
    # Missing production is allowed only in an explicitly weather-only public replay.
    x = np.array([[p if p is not None else 0, heat, cool]
                  for p, heat, cool in map(features, days)], dtype=float)
    y = np.array([sum(micro_kwh(v) for v in day["hourly_kwh"]) / KWH_SCALE for day in days])
    return x, y, np.array([weekday(d) for d in days])


def _estimate(x, y, week):
    """Remove each weekday's mean before fitting the slopes. No ridge fallback on singular data."""
    groups = np.eye(7)[week].T
    means = groups / groups.sum(axis=1, keepdims=True)
    x_mean, y_mean = means @ x, means @ y
    centered = x - x_mean[week]
    scale = np.sqrt(np.mean(centered**2, axis=0))
    varying = scale > 1e-9
    slopes = np.zeros(3)
    condition = 1.0
    if varying.any():
        design = centered[:, varying] / scale[varying]
        coef, _, rank, values = np.linalg.lstsq(design, y - y_mean[week], rcond=None)
        if rank != design.shape[1] or values[0] > MAX_CONDITION * values[-1]:
            return None
        condition = float(values[0] / values[-1])
        slopes[varying] = coef / scale[varying]
    return slopes, varying, x_mean, y_mean, condition


def fit(days: list[dict]) -> dict:
    """Freeze model, support and chronological holdout scores using baseline rows alone."""
    if len(days) not in (28, 56, 84):
        raise ValueError("baseline_length")
    x, y, week = _matrix(days)
    stop = len(days) - HOLDOUT_DAYS
    info = {
        "method": "weekday_degree_days_v1", "balance_c": BASE_TEMP_C,
        "baseline_days": len(days), "trained_through": days[-1]["date_utc"],
        "holdout_start": days[stop]["date_utc"], "holdout_days": HOLDOUT_DAYS,
        "max_wape_pct": MAX_WAPE_PCT, "holdout_wape_pct": None, "weekday_wape_pct": None,
        "holdout_mae_kwh": None,
        "production_range": [min(x[:, 0]), max(x[:, 0])] if days[0]["production"] is not None else None,
        "temperature_range_c": [min(d["temp_c"] for d in days), max(d["temp_c"] for d in days)],
        "coefficients": None, "issues": [],
    }
    full = _estimate(x, y, week)
    train = _estimate(x[:stop], y[:stop], week[:stop])
    if full is None or train is None:
        return {**info, "issues": ["confounded"]}
    beta, varying, x_mean, y_mean, condition = full
    info.update(
        condition_number=round(condition, 6),
        coefficients={k: round(float(v), 12) if supported else None
                      for k, v, supported in zip(FACTORS, beta, varying, strict=True)},
        weekday_inputs=x_mean.tolist(), weekday_kwh=y_mean.tolist(),
    )
    issues = info["issues"]
    if varying[0] and beta[0] < -1e-9:
        issues.append("negative_production")
    slopes, supported, train_x, train_y, _ = train
    if np.any(varying & ~supported):
        issues.append("untested_driver")
    valid = week[stop:]
    plain = train_y[valid]
    predicted = plain + (x[stop:] - train_x[valid]) @ slopes
    observed = y[stop:]
    if observed.sum() <= 0:
        issues.append("empty_holdout")
    else:
        def wape(values):
            return round(float(100 * np.abs(observed - values).sum() / observed.sum()), 6)

        score, reference = wape(predicted), wape(plain)
        info.update(holdout_wape_pct=score, weekday_wape_pct=reference,
                    holdout_mae_kwh=round(float(np.mean(np.abs(observed - predicted))), 6))
        if score > MAX_WAPE_PCT or score > reference:
            issues.append("weak_holdout")
    return info


def signal(model, net_import_gap, count):
    """Compare like units. This scale check neither tests significance nor evaluates cost shifting."""
    mae = model.get("holdout_mae_kwh")
    if net_import_gap is None or mae is None:
        return {}
    magnitude = round(abs(net_import_gap) / count, 6)
    return {"mean_gap_kwh": magnitude, "within_error": 0 < mae and magnitude <= mae}


def effects(model, day):
    """Return signed additions to expected imports in micro-kWh, never fitted on the outcome."""
    prod, heat, cool = features(day)
    if model["production_range"] is not None:
        low, high = model["production_range"]
        if prod is None or not low <= prod <= high:
            return None, "production_range"
    low, high = model["temperature_range_c"]
    if not low <= day["temp_c"] <= high:
        return None, "temperature_range"
    means = model["weekday_inputs"][weekday(day)]
    changes = []
    for name, value, mean in zip(FACTORS, [prod, heat, cool], means, strict=True):
        slope = model["coefficients"][name]
        delta = (value if value is not None else 0) - mean
        if slope is None and abs(delta) > 1e-9:
            return None, "unsupported_driver"
        changes.append((slope or 0) * delta)
    return (round(changes[0] * KWH_SCALE), round((changes[1] + changes[2]) * KWH_SCALE)), None
