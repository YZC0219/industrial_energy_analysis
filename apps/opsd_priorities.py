"""Decision support on one OPSD meter-day. No target-day observations enter the comparison."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date, timedelta
from functools import lru_cache
import json

from apps import opsd, opsd_plans
from domain.energy.load_profile import KWH_SCALE, PlanGap, micro_kwh
from domain.energy.opsd_tariff import PRICE_COLUMN
from domain.energy.remediation import Conflict
from intelligence.optimization.grid_shift import Limits, schedule
from intelligence.optimization.plan_priority import prioritize, stress

VERSION = "opsd-priority-v1"
EXAMPLE = {"runs": 12, "max_payback_runs": 6, "max_review_hours": 24}


def _options(base: Limits, custom: bool) -> dict[str, Limits]:
    if not custom:
        if base != Limits():
            raise ValueError("use_custom_limits")
        return opsd_plans.PRESETS
    # Keep the operator's cap, window, idle schedule and reserve requirements.
    # Never silently assume a larger flexible share or a new shutdown.
    options = {"custom": base}
    if not base.reserve and base.flex_pct:
        options["buffered"] = replace(base, reserve=True)
    for pct in (5, 10, 20):
        if pct < base.flex_pct:
            options[str(pct)] = replace(base, flex_pct=pct)
    return options


def _solve(forecast, past, prices, options):
    cases = {}
    for key, limits in options.items():
        try:
            cases[key] = schedule(forecast, prices, limits, past=past)
        except PlanGap as exc:
            cases[key] = {"error": str(exc)}
    return cases


def _compare(site, row, mode, past, forecast, prices, options, cases, terms=None, *, custom_rates=False):
    offers = []
    for key, limits in options.items():
        plan = cases[key]
        offer = {"key": key, "limits": asdict(limits)}
        if "error" in plan:
            offer["error"] = plan["error"]
        else:
            offer.update(saving_yuan=plan["saving_yuan"], saved_kwh=plan["saved_kwh"],
                         shifted_kwh=plan["shifted_kwh"], risk=stress(forecast, past, plan, limits))
        offers.append(offer)
    policy = EXAMPLE.copy() if terms is None else {k: v for k, v in terms.items() if v is not None}
    costs = "example" if terms is None else policy.pop("costs")
    example = costs == "example"
    if example:
        costs = {k: {"upfront_yuan": 6, "per_run_yuan": 0.50} for k in options}
    items = prioritize(offers, costs, **policy)
    day = date.fromisoformat(row["date_utc"])
    return {
        "version": VERSION, "site": site, "date_utc": row["date_utc"], "mode": mode,
        "model": row["auto"]["model"] if mode == "auto" else "median4",
        "forecast_as_of": row["forecast_as_of"], "forecast_kwh": sum(forecast) / KWH_SCALE,
        "reference_dates": [(day - timedelta(weeks=i)).isoformat() for i in range(1, 5)],
        "price_source": "custom" if custom_rates else PRICE_COLUMN, "prices_yuan_per_kwh": prices,
        "cost_source": "example" if example else "entered", "policy": policy,
        "recommended": next((r["key"] for r in items if r["rank"] == 1), None),
        "items": items,
    }


def compare(site: str, request: dict) -> dict:
    from apps.decisions import fingerprint

    params = request["scenario"].copy()
    day, mode = params.pop("date_utc"), params.pop("mode", "auto")
    rates = params.pop("prices_yuan_per_kwh", None)
    options = _options(Limits(**params), request.get("custom", False))
    try:
        row, past, forecast, prices = opsd_plans.forecast_inputs(site, day, mode, rates)
        if None in prices:
            raise PlanGap("missing_prices")
        cases = _solve(forecast, past, prices, options)
        result = _compare(site, row, mode, past, forecast, prices, options, cases,
                          request.get("terms"), custom_rates=rates is not None)
    except PlanGap as exc:
        raise Conflict(str(exc)) from exc
    # Binding covers the inputs and all frozen alternatives, never later observations.
    token = fingerprint([result, past, forecast, cases])
    return {**result, "priority_token": token}


def checked(plan: dict, selection: dict) -> dict:
    """Only a fresh, eligible alternative matching the assigned plan may carry a rank."""
    result = compare(plan["site"], selection["request"])
    match = next((r for r in result["items"] if r["key"] == selection["key"]), None)
    if (result["priority_token"] != selection["priority_token"] or not match or not match["rank"]
            or match["limits"] != plan["limits"] or match["saving_yuan"] != plan["saving_yuan"]
            or any(result[k] != plan[k] for k in ("date_utc", "mode", "model", "forecast_kwh",
                                                 "forecast_as_of", "price_source", "prices_yuan_per_kwh"))):
        raise Conflict("changed_priority")
    return {**result, "selected": match["key"]}


@lru_cache(maxsize=12)
def _published(raw: bytes, monthly: bytes) -> bytes:
    """Build a read-only example directly from the exact plans shipped to Pages."""
    calendar = json.loads(monthly)
    site = calendar["site"]
    history = opsd_plans._history(raw)
    days = {}
    for stamp, record in calendar["days"].items():
        if "error" in record:
            days[stamp] = {"error": record["error"]}
            continue
        row = history[stamp]
        past = opsd_plans._prior(history, row)
        days[stamp] = {}
        for mode in ("baseline", "auto"):
            if mode not in record:
                continue  # Identical median4 predictions share the baseline block.
            batch = record[mode]
            forecast = [micro_kwh(v) for v in batch["hourly_kwh"]]
            cases = {k: {**batch["base"], **case} for k, case in batch["cases"].items()}
            days[stamp][mode] = _compare(site, row, mode, past, forecast, record["prices_yuan_per_kwh"],
                                         opsd_plans.PRESETS, cases)
    return json.dumps({"site": site, "month": calendar["month"], "days": days},
                      allow_nan=False, separators=(",", ":")).encode()


def public_month(site: str, month: str) -> bytes | None:
    monthly = opsd_plans.monthly_plans(site).get(month)
    return _published(opsd.site_json(site), monthly) if monthly else None
