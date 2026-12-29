"""Evaluate complete multi-day windows with a frozen, pre-change weekday baseline."""
from __future__ import annotations

from datetime import date

from domain.energy.grid_adjustment import effects, signal, weekday
from domain.energy.grid_cost import PRICE_SCALE, cost_cents, scaled
from domain.energy.load_profile import KWH_SCALE, micro_kwh


def _shape(weights, total):
    """Keep the baseline's hourly shape and conserve the adjusted daily total exactly."""
    denominator = sum(weights)
    if not denominator:
        return [0] * 24
    parts = [divmod(w * total, denominator) for w in weights]
    values = [q for q, _ in parts]
    order = sorted(range(24), key=lambda h: -parts[h][1])
    for i in order[:total - sum(values)]:
        values[i] += 1
    return values


def _prices(day):
    return [scaled(p, PRICE_SCALE, 1000) for p in day["prices_yuan_per_kwh"]]


def _load(day):
    return [micro_kwh(x) for x in day["hourly_kwh"]]


def references(days):
    groups = [[] for _ in range(7)]
    for d in days:
        groups[weekday(d)].append(d)
    result = []
    for group in groups:
        loads = [_load(day) for day in group]
        weights = [sum(values) for values in zip(*loads, strict=True)]
        mean = (sum(weights) + len(group) // 2) // len(group)
        price = [p for day in group for p in _prices(day)]
        bill = cost_cents([x for row in loads for x in row], price, days=len(group))
        result.append((weights, mean, bill))
    return result


def adjustments(model, refs, days):
    """Any unusable day prevents a corrected claim for the entire period."""
    issues = list(model["issues"])
    changes = []
    if not issues:
        for day in days:
            values, error = effects(model, day)
            if not error:
                production, weather = values
                _, mean, _ = refs[weekday(day)]
                partial, total = mean + production, mean + production + weather
                if min(partial, total) < 0 or (not mean and max(partial, total) > 0):
                    error = "invalid_reference"
                changes.append((partial, total))
            if error and error not in issues:
                issues.append(error)
    return (None if issues else changes), issues


def _day(reference, changes, day):
    weights, mean, original = reference
    rates, load = _prices(day), _load(day)
    base = _shape(weights, mean)
    common, bill = cost_cents(base, rates), cost_cents(load, rates)
    row = dict(baseline_kwh=mean, observed_kwh=sum(load), before_yuan=original, after_yuan=bill,
               difference_kwh=mean-sum(load), bill_difference_yuan=original-bill,
               repriced_before_yuan=common, price_effect_yuan=original-common,
               constant_price_difference_yuan=common-bill)
    if changes is not None:
        prod, adjusted = changes
        after_prod = cost_cents(_shape(weights, prod), rates)
        expected = cost_cents(_shape(weights, adjusted), rates)
        row.update(production_effect_kwh=mean-prod, weather_effect_kwh=prod-adjusted,
                   corrected_baseline_kwh=adjusted, adjusted_difference_kwh=adjusted-sum(load),
                   production_effect_yuan=common-after_prod, weather_effect_yuan=after_prod-expected,
                   corrected_baseline_yuan=expected, adjusted_difference_yuan=expected-bill)
    return row, max(base), max(load)


def _units(row):
    return {k: v / (KWH_SCALE if k.endswith("_kwh") else 100) for k, v in row.items()}


def compare(baseline, observation, implemented_on: date):
    if any(baseline[k] != observation[k] for k in ("site", "meter", "kind", "production_basis")):
        raise ValueError("wrong_meter")
    if baseline["unit"] != observation["unit"]:
        raise ValueError("production_unit")
    if not baseline["date_utc"] < implemented_on.isoformat() < observation["start_utc"]:
        raise ValueError("changeover_in_window")
    days = observation["days"]
    refs = references(baseline["days"])
    model = baseline["model"]
    changes, issues = adjustments(model, refs, days)
    rows, totals = [], {}
    prior_peak, new_peak = 0, 0
    for i, day in enumerate(days):
        values, old, new = _day(refs[weekday(day)], None if issues else changes[i], day)
        prior_peak, new_peak = max(prior_peak, old), max(new_peak, new)
        for k, v in values.items():
            totals[k] = totals.get(k, 0) + v
        rows.append({"date_utc": day["date_utc"], "production": day["production"],
                     "temp_c": day["temp_c"], **_units(values)})
    result = _units(totals)
    if baseline["production_basis"] == "unavailable":
        # The absence of actual production data is not evidence of zero influence.
        for row in [result, *rows]:
            row.update(production_effect_kwh=None, production_effect_yuan=None)
    return {
        "kind": baseline["kind"], "window_days": len(days), "daily": rows,
        "before": {"start_utc": baseline["start_utc"], "date_utc": baseline["date_utc"],
                   "days": len(baseline["days"]), "kwh": result["baseline_kwh"],
                   "cost_yuan": result["before_yuan"], "peak_kw": prior_peak / KWH_SCALE},
        "after": {"start_utc": observation["start_utc"], "date_utc": observation["date_utc"],
                  "days": len(days), "kwh": result["observed_kwh"],
                  "cost_yuan": result["after_yuan"], "peak_kw": new_peak / KWH_SCALE},
        "production_basis": baseline["production_basis"], "unit": baseline["unit"],
        "issues": issues, "adjusted_difference_kwh": None, "adjusted_difference_yuan": None,
        "actual_saving_yuan": None, "actual_saved_kwh": None, **result,
        **signal(model, result.get("adjusted_difference_kwh"), len(days)),
    }
