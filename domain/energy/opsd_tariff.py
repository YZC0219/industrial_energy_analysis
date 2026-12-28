"""OPSD reference price scenario, shared by the hourly planner and the daily ledger."""
from __future__ import annotations

import csv
from datetime import date
import io
import math

EUR_TO_CNY_REF = 7.80
ADDER_EUR_KWH = 0.10
FLOOR_EUR_KWH = 0.02
PRICE_COLUMN = "AT_price_day_ahead"
HEADER = ["date_utc", *(f"h{h:02}_cny_kwh" for h in range(24))]


def reference_rates(spot_eur_mwh):
    """Apply the conversion to individual quotes or daily means, preserving missing values."""
    return ((spot_eur_mwh / 1000.0 + ADDER_EUR_KWH).clip(lower=FLOOR_EUR_KWH)
            * EUR_TO_CNY_REF).round(4)


def read_tariffs(raw: bytes) -> dict[str, list[float | None]]:
    """UTC midnight to midnight. Blank quotes stay unknown, including DST gaps."""
    rows = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    if next(rows, []) != HEADER:
        raise ValueError("Unexpected OPSD reference tariff header")
    data = {}
    for row in rows:
        if len(row) != len(HEADER) or date.fromisoformat(row[0]).isoformat() != row[0] or row[0] in data:
            raise ValueError("Expected one 24-hour tariff per UTC date")
        rates = [float(v) if v != "" else None for v in row[1:]]
        if any(v is not None and (not math.isfinite(v) or v < 0 or v > 1000) for v in rates):
            raise ValueError("Invalid hourly reference price")
        data[row[0]] = rates
    return data
