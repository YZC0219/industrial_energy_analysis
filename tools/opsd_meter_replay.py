"""Weekly replay of audited OPSD imports. All days are UTC, all energy is kWh."""
import argparse
from pathlib import Path

import pandas as pd

from domain.energy.meter_replay import HOURS, METERS, replay, summarize

__all__ = ["HOURS", "METERS", "replay", "summarize"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    days = replay(pd.read_csv(args.input))
    summary = summarize(days)
    alerts = days[days.status.isin(["high", "low"])].sort_values(
        "error_kwh", key=lambda s: s.abs(), ascending=False)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    for name, report in [("daily", days), ("alerts", alerts), ("summary", summary)]:
        report.to_csv(args.output_dir / f"{name}.csv", index=False, encoding="utf-8-sig")
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
