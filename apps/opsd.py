"""Validated public grid-import replay. No connection to a plant database or ledger."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path

import pandas as pd

from domain.energy.meter_replay import FLAGS, HOURS, METERS, hour_change, replay, summarize

SNAPSHOT = Path(__file__).resolve().parents[1] / "examples/opsd/grid_import_utc.csv"
# Pin the derived demo separately from a site's CSV/MySQL data.
SHA256 = "8d58ee7d95a8a74ef6cb33d6130f220557b7ffe57199727945f89304b1bb4156"
ESTIMATED = [f"h{h:02}_estimated" for h in range(24)]


@lru_cache(maxsize=1)
def _build(raw: bytes) -> dict[str, bytes]:
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Unrecognized OPSD snapshot")
    audit = pd.read_csv(io.BytesIO(raw))
    days = replay(audit)
    summary = summarize(days).set_index("meter")
    days["date_utc"] = days.date_utc.dt.strftime("%Y-%m-%d")
    days["forecast_as_of"] = days.forecast_as_of.dt.strftime("%Y-%m-%d")
    result = {}
    for number, meter in enumerate(METERS, start=1):
        site = f"industrial{number}"
        detail = days.loc[days.meter == meter].drop(columns="meter")
        readings = audit.loc[audit.meter == meter].set_index("date_utc").loc[detail.date_utc]
        rows = json.loads(detail.to_json(orient="records", double_precision=10))
        for row, (_, item) in zip(rows, readings.iterrows(), strict=True):
            row["hours"] = [float(item[col]) for col in HOURS] if item.reconciled else None
            row["estimated"] = [int(item[col]) for col in ESTIMATED]
            row["quality"] = {col: int(item[col]) for col in FLAGS}
        for i, row in enumerate(rows):
            row["week_change"] = hour_change(row, rows[i-7] if i >= 7 else None)
        metrics = summary.loc[meter].to_dict()
        for key in metrics:
            if key.endswith("_days"):
                metrics[key] = int(metrics[key])
        result[site] = json.dumps({
            "site": site, "meter": meter, "unit": "kWh", "time_zone": "UTC",
            "source": "OPSD Household Data 2020-04-15", "summary": metrics, "days": rows,
        }, separators=(",", ":"), allow_nan=False).encode()
    return result


def site_json(site: str) -> bytes:
    # Re-read on each request so removal or replacement cannot serve a stale cache.
    return _build(SNAPSHOT.read_bytes())[site]
