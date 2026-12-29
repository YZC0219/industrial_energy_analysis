"""Independently check each published choice against its schedule and earlier meter readings."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING
import json
from pathlib import Path

from apps import opsd
from tools.audit_opsd_plans import dec, load_calendar

EXAMPLE = {"runs": 12, "max_payback_runs": 6, "max_review_hours": 24}


def _risk(reference, hours, adjusted, ceiling, limits):
    # Independently compare the deltas in kWh, including flexible energy after shutdown.
    cap = dec(ceiling)
    delta = [dec(b) - dec(a) for a, b in zip(hours, adjusted, strict=True)]
    checks, counts = [], []
    prior_over = 0
    for values in reference:
        flags = {"idle": [], "flex": [], "ceiling": []}
        for h, (reading, change) in enumerate(zip(values, delta, strict=True)):
            actual = dec(reading)
            off = limits["idle_kw"] if limits["idle_start"] <= h < limits["idle_end"] else 0
            if actual < off:
                flags["idle"].append(h)
            elif abs(change + off) * 100 > (actual - off) * limits["flex_pct"]:
                flags["flex"].append(h)
            if actual + change > cap:
                flags["ceiling"].append(h)
            prior_over += actual > cap
        checks.append(flags)
        counts.append(len({h for group in flags.values() for h in group}))
    return {"hours": sum(counts), "by_day": counts, "checks": checks, "prior_over_cap": prior_over,
            **{k: sum(len(day[k]) for day in checks) for k in ("idle", "flex", "ceiling")}}


def _check_action(action, limits, batch, reference):
    plan = batch["cases"][action["key"]]
    if limits != action["limits"]:
        raise ValueError("limits")
    if "error" in plan:
        if (action.get("error") != plan["error"] or action["status"] != "unavailable"
                or action["reasons"] != [plan["error"]] or action["rank"] is not None):
            raise ValueError("infeasible option")
        return None
    base = batch["base"]
    risk = _risk(reference, batch["hourly_kwh"], plan["adjusted_kwh"], base["ceiling_kw"], limits)
    if risk != action["risk"]:
        raise ValueError("reference hours")
    gross = dec(base["before_yuan"]) - dec(plan["after_yuan"])
    margin = gross - Decimal("0.50")
    net = 12 * margin - 6
    recovery = int((6 / margin).to_integral_value(rounding=ROUND_CEILING)) if margin > 0 else None
    expected = {"saving_yuan": float(gross), "per_run_yuan": 0.5, "upfront_yuan": 6, "total_cost_yuan": 12,
                "net_yuan": float(net), "margin_yuan": float(margin), "payback_runs": recovery,
                "shifted_kwh": plan["shifted_kwh"], "saved_kwh": plan["saved_kwh"], "confirm_idle": False}
    if any(action[k] != v for k, v in expected.items()):
        raise ValueError("cash or quantities")
    reasons = set()
    if net <= 0:
        reasons.add("nonpositive")
    if recovery is not None and recovery > 6:
        reasons.add("payback")
    if risk["hours"] > 24:
        reasons.add("risk")
    if limits["idle_kw"]:
        reasons.add("idle")
    status = "uneconomic" if net <= 0 else "review" if reasons else "eligible"
    if action["status"] != status or set(action["reasons"]) != reasons:
        raise ValueError("screening")
    if reasons:
        if action["rank"] is not None:
            raise ValueError("excluded option ranked")
        return None
    return -net, risk["hours"], recovery, action["key"]


def verify_result(result, site, row, mode, history, calendar):
    day = row["date_utc"]
    dates = [(date.fromisoformat(day) - timedelta(days=i)).isoformat() for i in (7, 14, 21, 28)]
    prices = calendar["days"][day]["prices_yuan_per_kwh"]
    forecast = row if mode == "baseline" else row["auto"]
    expected = {"site": site, "date_utc": day, "mode": mode, "cost_source": "example",
                "model": "median4" if mode == "baseline" else row["auto"]["model"],
                "forecast_as_of": row["forecast_as_of"], "forecast_kwh": forecast["forecast_kwh"],
                "version": "opsd-priority-v1", "reference_dates": dates, "policy": EXAMPLE,
                "prices_yuan_per_kwh": prices, "price_source": calendar["price_source"]}
    if ({k: v for k, v in result.items() if k not in ("items", "recommended")} != expected
            or max(dates) > result["forecast_as_of"]):
        raise ValueError("wrong forecast or example scope")
    reference = [history[d]["hours"] for d in dates]
    batch = calendar["days"][day][mode]
    rows = result["items"]
    if Counter(a["key"] for a in rows) != Counter(calendar["presets"].keys()):
        raise ValueError("option coverage")
    qualified = []
    for item in rows:
        value = _check_action(item, calendar["presets"][item["key"]], batch, reference)
        if value:
            qualified.append(value)
    ordered = [v[-1] for v in sorted(qualified)]
    actual = [(r["key"], r["rank"]) for r in rows if r["rank"] is not None]
    if (actual != [(key, i) for i, key in enumerate(ordered, 1)]
            or [r["key"] for r in rows[:len(ordered)]] != ordered
            or result["recommended"] != (ordered[0] if ordered else None)):
        raise ValueError("incorrect winner or rank order")


def audit(folder: Path):
    summary = {}
    expected_files = set()
    for site in ("industrial1", "industrial2", "industrial3"):
        meter = json.loads((folder / f"{site}.json").read_bytes())
        if meter != json.loads(opsd.site_json(site)):
            raise ValueError(f"{site} meter differs from pinned inputs")
        history = {r["date_utc"]: r for r in meter["days"]}
        calendar = load_calendar(meter, folder)
        totals = Counter(comparisons=0, feasible=0, blocked_days=0, with_choice=0, no_choice=0)
        for month in sorted({d[:7] for d in history}):
            name = f"{site}.{month}.priorities.json"
            expected_files.add(name)
            doc = json.loads((folder / name).read_bytes())
            if (doc["site"] != site or doc["month"] != month
                    or set(doc["days"]) != {d for d in history if d[:7] == month}):
                raise ValueError(f"{name} calendar mismatch")
            for stamp, modes in doc["days"].items():
                plan = calendar["days"][stamp]
                if "error" in plan:
                    if modes != {"error": plan["error"]}:
                        raise ValueError(f"{name} {stamp} missing inputs")
                    totals["blocked_days"] += 1
                    continue
                required = {"baseline"} if history[stamp]["auto"]["model"] == "median4" else {"baseline", "auto"}
                if set(modes) != required:
                    raise ValueError(f"{name} {stamp} forecast policies")
                for mode, result in modes.items():
                    try:
                        verify_result(result, site, history[stamp], mode, history, calendar)
                    except (ValueError, KeyError) as exc:
                        raise ValueError(f"{name} {stamp} {mode} · {exc}") from exc
                    totals["comparisons"] += 1
                    totals["feasible"] += sum("error" not in item for item in result["items"])
                    totals["with_choice" if result["recommended"] else "no_choice"] += 1
        summary[site] = dict(totals)
    if {p.name for p in folder.glob("*.priorities.json")} != expected_files:
        raise ValueError("Unexpected ranking exports")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-dir", type=Path, required=True)
    print(json.dumps(audit(parser.parse_args().public_dir), indent=2))
