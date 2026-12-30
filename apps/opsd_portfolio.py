"""Authorized meter rollup. Keep assigned day plans separate from measured observation days."""
from __future__ import annotations

from decimal import Decimal

from apps import opsd_tasks

SITES = ("industrial1", "industrial2", "industrial3")
MEASURES = ("actual_saving_yuan", "actual_saved_kwh", "bill_difference_yuan",
            "price_effect_yuan", "production_effect_yuan", "weather_effect_yuan")


def _sum(rows, key):
    values = [Decimal(str(r[key])) for r in rows if r.get(key) is not None]
    return float(sum(values)) if values else None


def _bucket(days):
    return {
        "meter_days": len(days),
        "tasks": len({d["task_id"] for d in days}),
        **{key: _sum(days, key) for key in MEASURES},
    }


def _row(site, plans, days, counts):
    return {
        "site": site, **counts,
        "field_tasks": len(plans),
        "expected_saving_yuan": _sum(plans, "saving_yuan"),
        "expected_saved_kwh": _sum(plans, "saved_kwh"),
        "multi_day": _bucket([d for d in days if d["window_days"] > 1]),
        "single_day": _bucket([d for d in days if d["window_days"] == 1]),
        "confirmed": _bucket(days),
    }


def _observations(task_id, site, review):
    if "daily" in review:
        for r in review["daily"]:
            yield {
                "task_id": task_id, "site": site, "window_days": review["window_days"],
                "date_utc": r["date_utc"], "actual_saving_yuan": r["adjusted_difference_yuan"],
                "actual_saved_kwh": r["adjusted_difference_kwh"],
                **{k: r[k] for k in MEASURES[2:]},
            }
    else:
        yield {
            "task_id": task_id, "site": site, "window_days": 1, "date_utc": review["after"]["date_utc"],
            **{k: review.get(k) for k in MEASURES},
        }


def verified_field_observations(task_id: str, site: str, status: str, data: dict, event: dict) -> list[dict] | None:
    """Return verified daily observations for a reviewed field task, [] if uncredited, or None if not reviewed field."""
    if data.get("kind") != "field" or status != "reviewed":
        return None
    review = event.get("review") or {}
    if (event.get("comparable") is not True or review.get("kind") != "field"
            or review.get("issues") or review.get("actual_saving_yuan") is None):
        return []
    rows = list(_observations(task_id, site, review))
    if (len(rows) != data.get("window_days", 1)
            or any(_sum(rows, k) != review[k] for k in MEASURES[:2])):
        raise RuntimeError("inconsistent_review")
    return rows


def summary(start=None, end=None):
    """Filter actuals by inclusive UTC date. A partial week contributes only selected days."""
    if start and end and start > end:
        raise ValueError("invalid_period")
    lo, hi = start.isoformat() if start else None, end.isoformat() if end else None
    stores = [opsd_tasks.ledger(site) for site in SITES]
    scopes = {store.scope: site for store, site in zip(stores, SITES, strict=True)}
    plans = {s: [] for s in SITES}
    counts = {s: dict(rehearsals=0, cancelled=0, pending=0, uncredited=0) for s in SITES}
    days, seen = [], set()
    for site, task_id, status, data, event in stores[0].portfolio_rows(scopes):
        if status == "cancelled":
            counts[site]["cancelled"] += 1
            continue
        if data["kind"] != "field":
            counts[site]["rehearsals"] += 1
            continue
        plan = data["snapshot"]["plan"]
        if plan["site"] != site:
            raise RuntimeError("scope_mismatch")
        plans[site].append(plan)
        if status != "reviewed":
            counts[site]["pending"] += 1
            continue
        rows = verified_field_observations(task_id, site, status, data, event)
        if not rows:
            counts[site]["uncredited"] += 1
            continue
        for row in rows:
            stamp = row["date_utc"]
            if (site, stamp) in seen:
                raise RuntimeError("duplicate_claim")
            seen.add((site, stamp))
            if (not lo or stamp >= lo) and (not hi or stamp <= hi):
                days.append(row)
    days.sort(key=lambda d: (d["date_utc"], d["site"]), reverse=True)
    totals = {k: sum(c[k] for c in counts.values()) for k in counts[SITES[0]]}
    return {
        "start_utc": lo, "end_utc": hi, "currency": "CNY",
        "items": [_row(s, plans[s], [d for d in days if d["site"] == s], counts[s]) for s in SITES],
        "totals": _row("all", [p for group in plans.values() for p in group], days, totals),
        "days": days,
    }
