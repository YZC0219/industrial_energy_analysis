"""Read-only historical shift scenarios. Both live and static views use the same solver."""
from __future__ import annotations

from dataclasses import asdict, replace
from functools import lru_cache
import hashlib
import json

from apps import opsd
from domain.energy.grid_review import replay_pair, replay_summary
from domain.energy.load_profile import KWH_SCALE, PlanGap, matching_hours, profile
from domain.energy.opsd_tariff import PRICE_COLUMN, read_tariffs
from intelligence.optimization.grid_shift import Limits, replay_check, schedule

TARIFF = opsd.SNAPSHOT.with_name("reference_hourly_cny.csv")
TARIFF_SHA256 = "4e4bf17cd9f6bdc54a9667adf77fb6be87434f00dc1c3b2e0a301434d4d1add3"
PRESETS = {str(p): Limits(flex_pct=p) for p in (5, 10, 20)}
PRESETS["reserve"] = Limits(reserve=True)
PRESETS["idle"] = Limits(idle_kw=1)  # Explicit opt-in to 18:00–21:00 UTC curtailment.


@lru_cache(maxsize=1)
def _tariffs(raw: bytes) -> dict:
    return read_tariffs(raw) if hashlib.sha256(raw).hexdigest() == TARIFF_SHA256 else {}


def _reference() -> dict:
    try:
        return _tariffs(TARIFF.read_bytes())
    except OSError:
        return {}


@lru_cache(maxsize=3)
def _history(raw: bytes) -> dict:
    return {row["date_utc"]: row for row in json.loads(raw)["days"]}


def _prior(history, row):
    if row["auto"]["as_of"] != row["forecast_as_of"]:
        raise PlanGap("missing_history")
    return matching_hours(history, row["date_utc"], row["forecast_as_of"])


def _scenario(row, past, forecast, prices, limits):
    result = schedule(forecast, prices, limits, past=past)
    review = replay_check(row, forecast, result, limits)
    result["review"] = review
    result["review_count"] = len(set().union(*review.values())) if review is not None else None
    return result


def _comparison(case):
    return {k: case[k] for k in ("shifted_kwh", "saving_yuan", "review_count")}


def forecast_inputs(site: str, date_utc: str, mode: str, prices_yuan_per_kwh=None):
    """One frozen input set for single plans and alternatives on the same day."""
    if mode not in ("auto", "baseline"):
        raise ValueError("Unknown forecast policy")
    try:
        history = _history(opsd.site_json(site))
    except ValueError as exc:
        raise RuntimeError("Invalid OPSD snapshot") from exc
    if date_utc not in history:
        raise LookupError("unknown_date")
    row = history[date_utc]
    past = _prior(history, row)
    forecast = profile(past, (row["auto"] if mode == "auto" else row)["forecast_kwh"])
    custom = prices_yuan_per_kwh is not None
    prices = prices_yuan_per_kwh if custom else _reference().get(date_utc)
    if not prices:
        raise PlanGap("missing_prices")
    return row, past, forecast, prices


def plan(site: str, date_utc: str, mode: str, limits: Limits,
         prices_yuan_per_kwh: list[float] | None = None) -> dict:
    """The server owns the forecast. The caller can change only rates and constraints."""
    row, past, forecast, prices = forecast_inputs(site, date_utc, mode, prices_yuan_per_kwh)
    custom = prices_yuan_per_kwh is not None
    result = _scenario(row, past, forecast, prices, limits)
    if limits in (PRESETS["10"], PRESETS["reserve"]):
        other = replace(limits, reserve=not limits.reserve)
        result["comparison"] = _comparison(_scenario(row, past, forecast, prices, other))
    return {
        "site": site, "date_utc": date_utc, "mode": mode,
        "model": row["auto"]["model"] if mode == "auto" else "median4",
        "forecast_as_of": row["forecast_as_of"], "forecast_kwh": sum(forecast) / KWH_SCALE,
        "hourly_kwh": [v / KWH_SCALE for v in forecast], "limits": asdict(limits),
        "price_source": "custom" if custom else PRICE_COLUMN, "prices_yuan_per_kwh": prices,
        **result,
    }


def comparison_days(plan: dict):
    site = plan["site"]
    history = _history(opsd.site_json(site))
    return replay_pair(history, site, plan["date_utc"], plan["prices_yuan_per_kwh"])


def _preset_day(history, site, row, prices):
    result = {"prices_yuan_per_kwh": prices}
    try:
        past = _prior(history, row)
        for mode in ("baseline", "auto"):
            forecast = profile(past, (row["auto"] if mode == "auto" else row)["forecast_kwh"])
            if not prices or None in prices:
                raise PlanGap("missing_prices")
            if mode == "auto" and row["auto"]["model"] == "median4":
                continue  # The browser uses the identical baseline entry in this case.
            cases = {}
            for key, limits in PRESETS.items():
                try:
                    cases[key] = _scenario(row, past, forecast, prices, limits)
                except PlanGap as exc:
                    cases[key] = {"error": str(exc)}
            for key, alternative in (("10", "reserve"), ("reserve", "10")):
                cases[key]["comparison"] = _comparison(cases[alternative])
            # All public presets start with the same bill, peak and power ceiling.
            common = {k: cases["10"][k] for k in ("before_yuan", "peak_before_kw", "ceiling_kw")}
            for case in cases.values():
                if "error" not in case:
                    for field in common:
                        del case[field]
            result[mode] = {"hourly_kwh": [v / KWH_SCALE for v in forecast], "base": common, "cases": cases}
    except PlanGap as exc:
        return {"error": str(exc)}
    result["replay"] = replay_summary(replay_pair(history, site, row["date_utc"], prices))
    return result


@lru_cache(maxsize=3)
def _presets(site: str, raw: bytes, tariff: bytes) -> dict[str, bytes]:
    rates = _tariffs(tariff)
    if not rates:
        raise ValueError("Check the OPSD hourly tariff before publishing")
    history = _history(raw)
    months = {}
    for day, row in history.items():
        months.setdefault(day[:7], {})[day] = _preset_day(history, site, row, rates.get(day))
    meta = {"site": site, "price_source": PRICE_COLUMN,
            "presets": {key: asdict(lim) for key, lim in PRESETS.items()}}
    return {
        month: json.dumps({**meta, "month": month, "days": days},
                          separators=(",", ":"), allow_nan=False).encode()
        for month, days in months.items()
    }


def monthly_plans(site: str) -> dict[str, bytes]:
    """Public schedules are split by month. Check both pins before returning any month."""
    return _presets(site, opsd.site_json(site), TARIFF.read_bytes()).copy()
