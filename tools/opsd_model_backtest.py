"""Export issued forecasts, weekly choices, common-date scores and the evidence for every flag."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from apps.opsd import site_json
from domain.energy.meter_attribution import CHANNELS
from domain.energy.meter_forecast import MODELS


def _write(path: Path, rows: list[dict]):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def _evidence(day, mode, policy):
    detail = policy["attribution"]
    span = detail.get("window", {})
    checks = detail.get("channels", {})
    lead = checks.get("lead") or {}
    return {
        "mode": mode, "model": policy.get("model", "median4"), "status": policy["status"],
        "actual_kwh": day["actual_kwh"], "forecast_kwh": policy["forecast_kwh"],
        "error_kwh": policy["error_kwh"], "limit_kwh": policy["limit_kwh"],
        "reason": detail["reason"], "prior_date": detail.get("prior_date"),
        "last_week_kwh": day["last_week_kwh"], "grid_delta_kwh": detail.get("grid_delta_kwh"),
        "reference_gap_kwh": detail.get("reference_gap_kwh"),
        "from_hour_utc": span.get("start_hour"), "until_hour_utc": span.get("end_hour"),
        "grid_window_kwh": span.get("today_kwh"), "prior_grid_window_kwh": span.get("prior_kwh"),
        "checked": checks.get("checked"), "missing": checks.get("missing"),
        "estimated": checks.get("estimated"), "channel": lead.get("meter"),
        "channel_window_kwh": lead.get("today_kwh"), "prior_channel_window_kwh": lead.get("prior_kwh"),
        "channel_daily_delta_kwh": lead.get("daily_delta_kwh"),
        "matching_hours": lead.get("matching_hours"),
    }


def export(target: Path):
    scores, issues, predictions, flags = [], [], [], []
    for site in CHANNELS:
        data = json.loads(site_json(site))
        if not data["context_available"]:
            raise ValueError("Restore the published OPSD channel file before exporting evidence")
        trial = data["backtest"]
        summary = trial["summary"]
        for name, metrics in summary["metrics"].items():
            scores.append({"site": site, "model": name, "scored_days": summary["scored_days"],
                           **metrics, "selected_days": summary["selection_days"].get(name)})
        for stamp, choice in trial["issues"].items():
            issues.append({"site": site, "as_of": stamp, "model": choice["model"],
                           "ready": choice["ready"], "train_days": choice["train_days"],
                           "window_start": choice["window_start"], "validation_days": choice["validation_days"],
                           **{key + "_mae_kwh": choice["mae_kwh"][key] for key in MODELS}})
        for day in data["days"]:
            auto = day["auto"]
            key = {"site": site, "date_utc": day["date_utc"], "as_of": auto["as_of"]}
            predictions.append({
                **key, "actual_kwh": day["actual_kwh"], "clean": auto["clean"],
                "evaluated": auto["evaluated"], "model": auto["model"],
                **{m + "_kwh": v for m, v in auto["predictions"].items()},
                **{col: auto[col] for col in ("forecast_kwh", "error_kwh", "limit_kwh", "status")},
            })
            for mode, policy in (("auto", auto), ("baseline", day)):
                if policy["attribution"]:
                    flags.append({**key, **_evidence(day, mode, policy)})
    target.mkdir(parents=True, exist_ok=False)
    for name, rows in [("scores", scores), ("issues", issues), ("predictions", predictions), ("flags", flags)]:
        _write(target / (name + ".csv"), rows)
        print(f"{name}.csv  {len(rows)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    export(parser.parse_args().output_dir)
