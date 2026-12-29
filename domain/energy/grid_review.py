"""Compare two complete UTC days on one meter. Forecasts are never observations."""
from __future__ import annotations

import csv
from datetime import date, timedelta
from decimal import Decimal
import io
import re

from domain.energy.grid_cost import PRICE_SCALE, cost_cents, scaled
from domain.energy.load_profile import KWH_SCALE, micro_kwh

HEADER = ["site", "meter", "date_utc", "hour_utc", "import_kwh", "price_yuan_per_kwh", "quality"]


def meter_id(site: str) -> str:
    return f"DE_KN_{site}_grid_import"


def template(site: str) -> str:
    """A blank template cannot accidentally be accepted as evidence."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(HEADER)
    for h in range(24):
        writer.writerow([site, meter_id(site), "", h, "", "", ""])
    return out.getvalue()


def _number(text: str, places: int, maximum: int) -> float:
    if not re.fullmatch(rf"[0-9]{{1,10}}(?:\.[0-9]{{1,{places}}})?", text):
        raise ValueError("invalid_measurement")
    value = Decimal(text)
    if value > maximum:
        raise ValueError("invalid_measurement")
    return float(value)


def measured_day(site: str, evidence: dict, today: date) -> dict:
    """Require 24 distinct measured intervals, a source reference and actual tariff inputs."""
    return measured_rows(site, csv_rows(evidence["csv"], HEADER), evidence["source"], today)


def csv_rows(raw: str, header: list[str]) -> list[list[str]]:
    try:
        rows = list(csv.reader(io.StringIO(raw.lstrip("\ufeff")), strict=True))
    except csv.Error as exc:
        raise ValueError("invalid_csv") from exc
    if len(rows) < 2 or rows[0] != header or any(len(r) != len(header) for r in rows):
        raise ValueError("invalid_csv")
    return rows[1:]


def measured_rows(site: str, rows: list[list[str]], source: str, today: date) -> dict:
    if len(rows) != 24:
        raise ValueError("invalid_csv")
    stamp = rows[0][2]
    try:
        day = date.fromisoformat(stamp)
    except ValueError as exc:
        raise ValueError("invalid_meter_date") from exc
    if stamp != day.isoformat() or day >= today:
        raise ValueError("invalid_meter_date")
    readings = {}
    for pid, meter, when, hour, load, price, quality in rows:
        if pid != site or meter != meter_id(site):
            raise ValueError("wrong_meter")
        if when != stamp or not re.fullmatch(r"[0-9]{1,2}", hour):
            raise ValueError("mixed_intervals")
        if quality != "measured":
            raise ValueError("unmeasured")
        index = int(hour)
        if index not in range(24) or index in readings:
            raise ValueError("mixed_intervals")
        readings[index] = (_number(load, 6, 10**9), _number(price, 4, 1000))
    return {
        "kind": "field", "site": site, "meter": meter_id(site), "date_utc": stamp,
        "source": source, "hourly_kwh": [readings[h][0] for h in range(24)],
        "prices_yuan_per_kwh": [readings[h][1] for h in range(24)],
    }


def historical_day(site: str, row: dict, prices: list[float]) -> dict | None:
    if (len(row.get("hours") or []) != 24 or len(row.get("estimated") or []) != 24
            or any(x != 0 for x in row["estimated"])):
        return None
    return {
        "kind": "replay", "site": site, "meter": meter_id(site), "date_utc": row["date_utc"],
        "source": "OPSD Household Data 2020-04-15", "hourly_kwh": row["hours"],
        "prices_yuan_per_kwh": prices,
    }


def _bill(day):
    hours = [micro_kwh(x) for x in day["hourly_kwh"]]
    rates = [scaled(p, PRICE_SCALE, 1000) for p in day["prices_yuan_per_kwh"]]
    if len(hours) != 24 or len(rates) != 24:
        raise ValueError("mixed_intervals")
    cents = cost_cents(hours, rates)
    return hours, rates, cents, {
        "date_utc": day["date_utc"], "kwh": sum(hours) / KWH_SCALE,
        "peak_kw": max(hours) / KWH_SCALE, "cost_yuan": cents / 100,
    }


def compare(before: dict, after: dict, implemented_on: date) -> dict:
    """Hold after-period prices fixed to separate load changes from tariff changes."""
    if any(before[k] != after[k] for k in ("kind", "site", "meter")):
        raise ValueError("wrong_meter")
    first = date.fromisoformat(before["date_utc"])
    last = date.fromisoformat(after["date_utc"])
    if not first < implemented_on < last:
        raise ValueError("changeover_in_window")
    if first.weekday() != last.weekday():
        raise ValueError("wrong_weekday")
    h0, _, c0, old = _bill(before)
    h1, rates, c1, new = _bill(after)
    repriced = cost_cents(h0, rates)
    return {
        "kind": before["kind"], "before": old, "after": new,
        "difference_kwh": (sum(h0) - sum(h1)) / KWH_SCALE,
        "bill_difference_yuan": (c0 - c1) / 100,
        "repriced_before_yuan": repriced / 100,
        "price_effect_yuan": (c0 - repriced) / 100,
        "constant_price_difference_yuan": (repriced - c1) / 100,
        "actual_saved_kwh": None, "actual_saving_yuan": None,
    }


def replay_pair(history: dict, site: str, stamp: str, prices: list[float]) -> tuple[dict, dict] | None:
    target = date.fromisoformat(stamp)
    prior = (target - timedelta(days=7)).isoformat()
    before = historical_day(site, history[prior], prices) if prior in history else None
    after = historical_day(site, history[stamp], prices)
    return (before, after) if before and after else None


def replay_summary(pair):
    """Small read-only comparison shared by Pages and the local scenario endpoint."""
    if pair is None:
        return None
    result = compare(*pair, date.fromisoformat(pair[1]["date_utc"]) - timedelta(days=1))
    return {"prior": pair[0]["date_utc"], "before_kwh": result["before"]["kwh"],
            "after_kwh": result["after"]["kwh"], "difference_kwh": result["difference_kwh"],
            "difference_yuan": result["constant_price_difference_yuan"]}
