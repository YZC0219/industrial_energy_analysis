"""Audit OPSD cumulative import meters in UTC. Run python -m tools.opsd_meter_audit --help."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from domain.energy.meter_replay import METERS


def audit(readings: pd.Series, interpolated: pd.Series | None = None,
          *, include_peak: bool = False) -> pd.DataFrame:
    """A day covers [00:00, next midnight], including both meter endpoints."""
    idx = readings.index
    if not isinstance(idx, pd.DatetimeIndex) or idx.tz is None:
        raise ValueError("Timezone-aware timestamps required")
    idx = idx.tz_convert("UTC")
    if not idx.is_unique or not idx.is_monotonic_increasing or not idx.equals(idx.floor("min")):
        raise ValueError("Expected unique, ordered timestamps on minute boundaries")
    values = pd.to_numeric(readings, errors="coerce").astype(float)
    values.index = idx
    values = values.where(np.isfinite(values) & (values >= 0)).dropna()
    if len(values) < 2:
        raise ValueError("Not enough readings")
    start = values.index[0].floor("D")
    end = values.index[-1].ceil("D")
    grid = values.reindex(pd.date_range(start, end, freq="min"))
    # Integer Wh avoids floating point noise at the 50 kWh spike threshold.
    wh = (grid * 1000).round()
    delta = wh.diff().iloc[1:].to_numpy().reshape(-1, 1440)
    missing = np.isnan(delta).sum(axis=1)
    resets = (delta < 0).sum(axis=1)
    spikes = (delta > 50000).sum(axis=1)
    valid = (missing + resets + spikes) == 0
    hourly = delta.reshape(-1, 24, 60).sum(axis=2)
    daily = np.diff(wh.to_numpy()[::1440])
    valid &= hourly.sum(axis=1) == daily
    result = pd.DataFrame({
        "date_utc": grid.index[:-1:1440].strftime("%Y-%m-%d"),
        "missing_intervals": missing, "counter_drops": resets, "spikes": spikes,
        "reconciled": valid, "daily_kwh": np.where(valid, daily / 1000, np.nan),
    })
    for hour in range(24):
        result[f"h{hour:02}_kwh"] = np.where(valid, hourly[:, hour] / 1000, np.nan)
    if include_peak:
        result["peak_kw"] = np.where(valid, delta.max(axis=1) * 60 / 1000, np.nan)
    if interpolated is not None:
        if not interpolated.index.equals(readings.index):
            raise ValueError("Interpolation labels must match the reading timeline")
        marks = interpolated.reindex(grid.index, fill_value=False).to_numpy(dtype=bool)
        # Both counters of a one-minute difference can carry an upstream estimate.
        affected = (marks[1:] | marks[:-1]).reshape(-1, 24, 60).sum(axis=2)
        for hour in range(24):
            result[f"h{hour:02}_estimated"] = affected[:, hour]
    result.insert(0, "meter", readings.name)
    return result


def complete_meter_days(path: Path, meters, *, chunksize: int = 1440 * 90):
    """Yield reconciled UTC days and their one-minute peaks, retaining the shared midnight."""
    columns = list(meters)
    tail = None
    for part in pd.read_csv(path, usecols=["utc_timestamp", *columns], chunksize=chunksize):
        part.index = pd.to_datetime(part.pop("utc_timestamp"), utc=True, errors="raise")
        if tail is not None:
            part = pd.concat([tail, part])
        if not part.index.is_monotonic_increasing or not part.index.is_unique:
            raise ValueError("Expected ordered, unique OPSD minute timestamps")
        boundary = part.index[-1].normalize()
        # Include the endpoint in the preceding day and as the next day's starting counter.
        tail = part.loc[boundary:]
        window = part.loc[:boundary]
        if len(window) < 2:
            continue
        for column in columns:
            readings = window[column]
            if readings.where(np.isfinite(readings) & (readings >= 0)).count() < 2:
                continue
            checked = audit(readings, include_peak=True)
            for row in checked.loc[checked.reconciled].itertuples(index=False):
                yield column, row.date_utc, row.daily_kwh, row.peak_kw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("experiments/bigdata_benchmark/data/household_data_1min_singleindex.csv"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fields = ["utc_timestamp", *METERS, "interpolated"]
    data = pd.read_csv(args.input, usecols=lambda key: key in fields,
                       dtype={"interpolated": "string"})
    data.index = pd.to_datetime(data.pop("utc_timestamp"), utc=True)

    def markers(meter):
        if "interpolated" not in data:
            return None
        return data.interpolated.str.contains(rf"(?:^|[| ]){meter}(?:[| ]|$)", na=False)

    results = pd.concat([audit(data[meter], markers(meter)) for meter in METERS],
                        ignore_index=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.output, index=False, mode="x", lineterminator="\n")
    print(results.groupby("meter").reconciled.agg(["sum", "size"]))


if __name__ == "__main__":
    main()
