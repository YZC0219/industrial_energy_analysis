"""Complete UTC windows of interval energy and independently recorded operating conditions."""
from __future__ import annotations

from collections import defaultdict
import csv
from datetime import date, timedelta
import io
import re

from domain.energy import grid_adjustment, grid_review

WINDOWS = (7, 14, 28)
BASELINES = (28, 56, 84)
DRIVER_HEADER = ["site", "meter", "date_utc", "production", "unit", "mean_temp_c", "quality"]


def template(site, days, start, *, drivers=False):
    if days not in (*WINDOWS, 56, 84) and not (days == 1 and not drivers):
        raise ValueError("window_length")
    if start and (date.max - start).days < days - 1:
        raise ValueError("invalid_meter_date")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(DRIVER_HEADER if drivers else grid_review.HEADER)
    for index in range(days):
        stamp = (start + timedelta(days=index)).isoformat() if start else ""
        prefix = [site, grid_review.meter_id(site), stamp]
        if drivers:
            writer.writerow([*prefix, "", "", "", ""])
        else:
            for hour in range(24):
                writer.writerow([*prefix, hour, "", "", ""])
    return out.getvalue()


def _daily_inputs(site, raw):
    inputs = {}
    unit = None
    for pid, meter, stamp, output, label, temp, quality in grid_review.csv_rows(raw, DRIVER_HEADER):
        if (pid, meter) != (site, grid_review.meter_id(site)):
            raise ValueError("wrong_meter")
        if stamp in inputs or quality != "measured":
            raise ValueError("bad_driver_days")
        if not re.fullmatch(r"[\w%·/.-]{1,24}", label) or unit not in (None, label):
            raise ValueError("production_unit")
        unit = label
        if not re.fullmatch(r"-?\d{1,2}(?:\.\d{1,3})?", temp) or not -90 <= float(temp) <= 60:
            raise ValueError("bad_temperature")
        inputs[stamp] = {"production": grid_review._number(output, 6, 10**9), "temp_c": float(temp)}
    return unit, inputs


def window(days, basis, unit, driver_source):
    return {"start_utc": days[0]["date_utc"], "date_utc": days[-1]["date_utc"], "days": days,
            "kind": days[0]["kind"], "site": days[0]["site"], "meter": days[0]["meter"],
            "source": days[0]["source"], "production_basis": basis, "unit": unit,
            "driver_source": driver_source}


def measured_window(site, evidence, today, *, period=None):
    if not evidence.get("drivers"):
        raise ValueError("need_drivers")
    unit, drivers = _daily_inputs(site, evidence["drivers"]["csv"])
    days = defaultdict(list)
    for row in grid_review.csv_rows(evidence["csv"], grid_review.HEADER):
        days[row[2]].append(row)
    if period is None and len(days) not in BASELINES:
        raise ValueError("baseline_length")
    if period is not None and (period not in WINDOWS or len(days) != period):
        raise ValueError("window_length")
    if days.keys() != drivers.keys():
        raise ValueError("bad_driver_days")
    result = []
    for stamp in sorted(days):
        day = grid_review.measured_rows(site, days[stamp], evidence["source"], today)
        if result and (date.fromisoformat(stamp) - date.fromisoformat(result[-1]["date_utc"])).days != 1:
            raise ValueError("window_gap")
        result.append({**day, **drivers[stamp]})
    return window(result, "reported", unit, evidence["drivers"]["source"])


def freeze(baseline):
    return {**baseline, "model": grid_adjustment.fit(baseline["days"])}
