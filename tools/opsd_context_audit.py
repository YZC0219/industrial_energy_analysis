"""Rebuild the optional, audited OPSD channel evidence from the original minute CSV."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import pandas as pd

from domain.energy.meter_attribution import CHANNELS, HEADER, HOUR_WH
from domain.energy.meter_replay import HOURS
from tools.opsd_meter_audit import audit

RAW = Path("experiments/bigdata_benchmark/data/household_data_1min_singleindex.csv")
PUBLISHED_SHA256 = "4f460aa6f43916d602672571926336b08ff6e48a92230bbd922999c844a74d2e"


def channel_days(frame: pd.DataFrame, site: str, name: str) -> pd.DataFrame:
    if name not in CHANNELS[site]:
        raise ValueError("Unknown meter")
    meter = f"DE_KN_{site}_{name}"
    marks = frame.interpolated.str.contains(rf"(?:^|[| ;]){meter}(?:[| ;]|$)", na=False)
    checked = audit(frame[meter], marks)
    good = checked.loc[checked.reconciled]
    out = pd.DataFrame({"site": site, "date_utc": good.date_utc, "channel": name,
                        "estimated_intervals": good.filter(regex=r"^h\d\d_estimated$").sum(axis=1)})
    out[HOUR_WH] = (good[HOURS] * 1000).round().astype("int64")
    return out[HEADER]


def rebuild(source: Path, output: Path) -> None:
    columns = [f"DE_KN_{site}_{name}" for site, names in CHANNELS.items() for name in names]
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != PUBLISHED_SHA256:
            raise ValueError("Expected OPSD Household Data 2020-04-15, 1min singleindex")
        stream.seek(0)
        df = pd.read_csv(stream, usecols=["utc_timestamp", "interpolated", *columns],
                         dtype={"interpolated": "string"})
    df["interpolated"] = df.interpolated.astype("category")
    df.index = pd.to_datetime(df.pop("utc_timestamp"), utc=True)
    days = pd.concat([channel_days(df, site, name)
                      for site, names in CHANNELS.items() for name in names])
    days.sort_values(["site", "date_utc", "channel"], inplace=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    days.to_csv(output, index=False, mode="x", lineterminator="\n")
    print(days.groupby(["site", "channel"]).estimated_intervals.agg(["size", "sum"]))
    print("SHA-256", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=RAW)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rebuild(args.input, args.output)
