"""Independently reconcile exported historical periods with the three UTC source tables."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1] / "examples/opsd"
LENGTHS = (7, 14, 28)


def _rows(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def _clean_days():
    machines = defaultdict(dict)
    for row in _rows("context_hourly_wh.csv"):
        if row["site"] == "industrial3" and int(row["estimated_intervals"]) == 0:
            machines[row["date_utc"]][row["channel"]] = sum(int(row[f"h{i:02d}_wh"]) for i in range(24))
    weather = {r["date_utc"]: float(r["mean_temp_c"]) for r in _rows("konstanz_weather_utc.csv")}
    channels = [f"machine_{n}" for n in range(1, 6)]
    records = defaultdict(dict)
    for row in _rows("grid_import_utc.csv"):
        if row["reconciled"] != "True" or any(int(row[f"h{i:02d}_estimated"]) for i in range(24)):
            continue
        stamp = row["date_utc"]
        site = row["meter"].split("_")[2]
        if stamp not in weather:
            continue
        load = 0
        if site == "industrial3":
            if not all(k in machines[stamp] for k in channels):
                continue
            load = sum(machines[stamp][k] for k in channels) / 1000
        records[site][date.fromisoformat(stamp)] = (float(row["daily_kwh"]), weather[stamp], load)
    return records


def _design(days, data):
    # Fit weekday intercepts directly, independently of the production within-group solver.
    samples = []
    for d in days:
        kwh, temp, machine = data[d]
        samples.append([*(int(i == d.weekday()) for i in range(7)), machine,
                        max(0, 18-temp), max(0, temp-18), kwh])
    return np.asarray(samples)


def _check(value, expected, label, tolerance=1e-6):
    if value is None or not abs(value-expected) <= tolerance:
        raise ValueError(f"{label}: got {value}, expected {expected}")


def audit(folder: Path):
    report = {}
    for site, data in sorted(_clean_days().items()):
        doc = json.loads((folder / f"{site}.reviews.json").read_bytes())
        basis = "machine_proxy" if site == "industrial3" else "unavailable"
        if (doc["site"], doc["baseline_days"], doc["production_basis"]) != (site, 28, basis):
            raise ValueError(f"Invalid site or reference metadata: {site}")
        archive = doc["days"]
        counts, reasons = Counter(), Counter()
        for start in data:
            past = [start - timedelta(days=i) for i in range(29, 1, -1)]
            if not all(d in data for d in past):
                continue
            full = _design(past, data)
            for n in LENGTHS:
                observed = [start + timedelta(days=i) for i in range(n)]
                if not all(d in data for d in observed):
                    break
                base = archive[start.isoformat()]
                actual = base["periods"][str(n)]
                label = f"{site} {start} {n}d"
                if (base["start"],base["end"],actual["end"]) != (
                        past[0].isoformat(),past[-1].isoformat(),observed[-1].isoformat()):
                    raise ValueError(f"Misaligned dates: {label}")
                counts["windows"] += 1
                future = _design(observed, data)
                _check(actual["reference_kwh"], full[:, -1].mean()*n, label, n*0.00000051)
                _check(actual["observed_kwh"], future[:, -1].sum(), label)
                _check(actual["mean_temp_c"], sum(data[d][1] for d in observed)/n, label, 0.005001)
                if actual["issues"]:
                    if actual["adjusted_difference_kwh"] is not None:
                        raise ValueError(f"Blocked comparison contains an adjusted value: {label}")
                    reasons.update(actual["issues"])
                    continue
                for col in (1, 2):
                    low, high = min(data[d][col] for d in past), max(data[d][col] for d in past)
                    if any(not low <= data[d][col] <= high for d in observed):
                        raise ValueError(f"Extrapolation: {label}")
                # A public result must pass the chronological test on the last seven baseline days.
                train, holdout = full[:-7], full[-7:]
                beta = np.linalg.lstsq(train[:,:-1], train[:,-1], rcond=None)[0]
                errors = np.abs(holdout[:,-1] - holdout[:,:-1] @ beta)
                wape = 100 * errors.sum() / holdout[:,-1].sum()
                _check(base["holdout_wape_pct"], wape, label)
                _check(base["holdout_mae_kwh"], errors.mean(), label)
                _check(actual["mean_gap_kwh"], abs(actual["adjusted_difference_kwh"])/n, label)
                within_error = 0 < base["holdout_mae_kwh"] and actual["mean_gap_kwh"] <= base["holdout_mae_kwh"]
                if actual["within_error"] != within_error:
                    raise ValueError(f"Incorrect error comparison: {label}")
                if wape > 20.000001:
                    raise ValueError(f"Unreliable fit: {label}")
                beta = np.linalg.lstsq(full[:,:-1], full[:,-1], rcond=None)[0]
                expected = (future[:,:-1] @ beta - future[:,-1]).sum()
                _check(actual["adjusted_difference_kwh"], expected, label, n*0.00000151)
                corrected = expected + future[:, -1].sum()
                _check(actual["corrected_baseline_kwh"], corrected, label, n*0.00000151)
                activity = (full[:, 7].mean()*n - future[:, 7].sum()) * beta[7]
                if site == "industrial3":
                    _check(actual["production_effect_kwh"], activity, label, n*0.00000051)
                elif actual.get("production_effect_kwh") is not None:
                    raise ValueError(f"Unknown production influence: {label}")
                weather = full[:, -1].mean()*n - activity - corrected
                _check(actual["weather_effect_kwh"], weather, label, n*0.00000051)
                counts["adjusted"] += 1
        if sum(len(v["periods"]) for v in archive.values()) != counts["windows"]:
            raise ValueError(f"Unexpected window in {site}")
        report[site] = {**counts, "issues":dict(reasons)}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-dir", type=Path, required=True)
    print(json.dumps(audit(parser.parse_args().public_dir), indent=2))
