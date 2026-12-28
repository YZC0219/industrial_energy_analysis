"""Audit published schedules from the reported transfers, rates and frozen meter replay."""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

from apps import opsd, opsd_plans
from domain.energy.opsd_tariff import PRICE_COLUMN, read_tariffs


def dec(v):
    return Decimal(str(v))


def verify_case(p, hourly, rates, limits):
    """Reconstruct the whole day without importing any scheduling functions."""
    if len(hourly) != 24 or len(rates) != 24:
        raise ValueError("Incomplete hourly data")
    base = list(map(dec, hourly))
    price = list(map(dec, rates))
    stop = range(limits["idle_start"], limits["idle_end"]) if limits["idle_kw"] else ()
    idle = dec(limits["idle_kw"])
    reduced = [v - (idle if h in stop else 0) for h, v in enumerate(base)]
    after, moved = reduced.copy(), Decimal(0)
    for a, b, qty in p["moves"]:
        if (not 0 <= a < 24 or not 0 <= b < 24 or qty <= 0 or b in stop
                or a // limits["block_hours"] != b // limits["block_hours"] or price[a] <= price[b]):
            raise ValueError("Invalid public transfer")
        after[a] -= dec(qty)
        after[b] += dec(qty)
        moved += dec(qty)
    if after != list(map(dec, p["adjusted_kwh"])) or moved != dec(p["shifted_kwh"]):
        raise ValueError("Transfers do not reconstruct the proposed day")
    if (max(after) > max(base) or min(after) < 0 or sum(reduced) != sum(after)
            or sum(after) != dec(p["adjusted_total_kwh"])
            or sum(base)-sum(after) != dec(p["saved_kwh"])
            or any(abs(a-b)*100 > b*limits["flex_pct"] for a, b in zip(after, reduced))):
        raise ValueError("Inconsistent energy or power limits")

    def cost(values):
        return sum(x*y for x, y in zip(values, price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    first, middle, last = cost(base), cost(reduced), cost(after)
    expected = (first, last, first-last, first-middle, middle-last)
    fields = ("before_yuan", "after_yuan", "saving_yuan", "idle_saving_yuan", "shift_saving_yuan")
    if expected != tuple(dec(p[k]) for k in fields):
        raise ValueError("Bill does not reconcile")


def verify_replay(before, after, rates, published):
    """Independently price the two observed days, never the two forecast curves."""
    if not after["hours"] or any(after["estimated"]):
        if published is not None:
            raise ValueError("Invalid replay evidence")
        return

    def bill(row):
        cost = sum(dec(v) * dec(p) for v, p in zip(row["hours"], rates, strict=True))
        return cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    a, b = (sum(map(dec, row["hours"])) for row in (before, after))
    expected = {"prior": before["date_utc"], "before_kwh": float(a), "after_kwh": float(b),
                "difference_kwh": float(a - b), "difference_yuan": float(bill(before) - bill(after))}
    if expected != published:
        raise ValueError("Replay comparison does not match measured loads and rates")


def audit(meters, plans):
    if meters["site"] != plans["site"] or {r["date_utc"] for r in meters["days"]} != plans["days"].keys():
        raise ValueError("Site or calendar mismatch")
    if (plans["price_source"] != PRICE_COLUMN
            or set(plans["presets"]) != {"5", "10", "20", "reserve", "idle"}):
        raise ValueError("Unexpected public scenarios")
    rates = read_tariffs(opsd_plans.TARIFF.read_bytes())
    totals = {"eligible_days": 0, "checked_cases": 0, "review_days": 0}
    for i, row in enumerate(meters["days"]):
        stamp = row["date_utc"]
        published = plans["days"][stamp]
        prior = [meters["days"][i-lag] for lag in (7, 14, 21, 28) if i >= lag]
        eligible = (len(prior) == 4 and None not in rates[stamp]
                    and all(r["hours"] and not any(r["estimated"]) for r in prior))
        if ("error" not in published) != eligible:
            raise ValueError(f"{stamp} availability mismatch")
        if not eligible:
            continue
        if published["prices_yuan_per_kwh"] != rates[stamp]:
            raise ValueError(f"{stamp} tariff mismatch")
        verify_replay(prior[0], row, rates[stamp], published["replay"])
        totals["eligible_days"] += 1
        for mode in ("baseline", "auto"):
            if mode not in published:
                if mode == "auto" and row["auto"]["model"] == "median4":
                    continue
                raise ValueError(f"{stamp} missing {mode}")
            entry = published[mode]
            daily = row if mode == "baseline" else row["auto"]
            if sum(map(dec, entry["hourly_kwh"])) != dec(daily["forecast_kwh"]):
                raise ValueError(f"{stamp} inconsistent forecast")
            for name, limits in plans["presets"].items():
                p = {**entry["base"], **entry["cases"][name]}
                if name == "idle" and p.get("error") == "idle_exceeds_load":
                    if min(entry["hourly_kwh"][limits["idle_start"]:limits["idle_end"]]) >= limits["idle_kw"]:
                        raise ValueError(f"{stamp} feasible shutdown was excluded")
                    continue
                try:
                    verify_case(p, entry["hourly_kwh"], published["prices_yuan_per_kwh"], limits)
                except ValueError as exc:
                    raise ValueError(f"{stamp} {mode} {name} · {exc}") from exc
                totals["checked_cases"] += 1
        active = published.get("auto", published["baseline"])
        if row["hours"] is None or any(row["estimated"]):
            continue
        totals["review_days"] += 1
        for name in ("10", "reserve"):
            case = {**active["base"], **active["cases"][name]}
            hours = set()
            for h, observed in enumerate(row["hours"]):
                change = dec(case["adjusted_kwh"][h]) - dec(active["hourly_kwh"][h])
                if abs(change)*10 > dec(observed) or dec(observed)+change > dec(case["ceiling_kw"]):
                    hours.add(h)
            if len(hours) != case["review_count"] or hours != set().union(*case["review"].values()):
                raise ValueError(f"{stamp} {name} inconsistent review")
            for metric, delta in (("hours_to_review", len(hours)), ("days_without_flags", int(not hours)),
                                  ("scenario_cents", int(dec(case["saving_yuan"])*100))):
                key = name + "_" + metric
                totals[key] = totals.get(key, 0) + delta
    return totals


def load_calendar(meters, folder=None):
    site = meters["site"]
    months = {r["date_utc"][:7] for r in meters["days"]}
    data = opsd_plans.monthly_plans(site) if folder is None else None
    days = {}
    expected = None
    for month in sorted(months):
        raw = data[month] if data else (folder / f"{site}.{month}.plans.json").read_bytes()
        page = json.loads(raw)
        rows = page.pop("days")
        if (page.pop("month") != month or any(day[:7] != month for day in rows)
                or expected is not None and page != expected):
            raise ValueError(f"Wrong calendar page for {site} {month}")
        expected = page
        days.update(rows)
    return {**expected, "days": days}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-dir", type=Path, help="OPSD page directory from tools.export_opsd_page")
    folder = parser.parse_args().public_dir
    summary = {}
    for site in ("industrial1", "industrial2", "industrial3"):
        raw = (folder / f"{site}.json").read_bytes() if folder else opsd.site_json(site)
        meters = json.loads(raw)
        if meters["site"] != site or meters["days"] != json.loads(opsd.site_json(site))["days"]:
            raise ValueError(f"{site} does not match the pinned meter replay")
        summary[site] = audit(meters, load_calendar(meters, folder))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
