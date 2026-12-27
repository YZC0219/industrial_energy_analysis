"""Validated public grid-import replay. No connection to a plant database or ledger."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path

import pandas as pd

from domain.energy.meter_attribution import attribute, read_channels
from domain.energy.meter_forecast import backtest
from domain.energy.meter_replay import FLAGS, HOURS, METERS, hour_change, replay, summarize

SNAPSHOT = Path(__file__).resolve().parents[1] / "examples/opsd/grid_import_utc.csv"
# Pin the derived demo separately from a site's CSV/MySQL data.
SHA256 = "8d58ee7d95a8a74ef6cb33d6130f220557b7ffe57199727945f89304b1bb4156"
CONTEXT = SNAPSHOT.with_name("context_hourly_wh.csv")
CONTEXT_SHA256 = "1fc3090ce5d6deeb13da28af190349d099575f88ffcb1e16932432b1912a125a"
ESTIMATED = [f"h{h:02}_estimated" for h in range(24)]


@lru_cache(maxsize=1)
def _build(raw: bytes, auxiliary: bytes | None) -> dict[str, bytes]:
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Unrecognized OPSD snapshot")
    context = (read_channels(auxiliary)
               if auxiliary and hashlib.sha256(auxiliary).hexdigest() == CONTEXT_SHA256 else None)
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
        analysis = backtest(rows)
        for i, (row, auto) in enumerate(zip(rows, analysis.pop("days"), strict=True)):
            previous = rows[i-7] if i >= 7 else None
            row["week_change"] = hour_change(row, previous)
            for policy in (row, auto):
                policy["attribution"] = attribute(
                    site, row, previous, policy, context, estimated_history=not auto["clean"])
            row["auto"] = auto
        metrics = summary.loc[meter].to_dict()
        for key in metrics:
            if key.endswith("_days"):
                metrics[key] = int(metrics[key])
        result[site] = json.dumps({
            "site": site, "meter": meter, "unit": "kWh", "time_zone": "UTC",
            "backtest": analysis, "context_available": context is not None,
            "source": "OPSD Household Data 2020-04-15", "summary": metrics, "days": rows,
        }, separators=(",", ":"), allow_nan=False).encode()
    return result


def sites_json() -> dict[str, bytes]:
    # Re-read on each request so removal or replacement cannot serve a stale cache.
    raw = SNAPSHOT.read_bytes()
    try:
        auxiliary = CONTEXT.read_bytes()
    except OSError:
        auxiliary = None
    return _build(raw, auxiliary).copy()


def site_json(site: str) -> bytes:
    return sites_json()[site]
