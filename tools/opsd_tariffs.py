"""Derive a small UTC hourly reference tariff from the existing OPSD Time series download."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import pandas as pd

from domain.energy.opsd_tariff import HEADER, PRICE_COLUMN, reference_rates

SOURCE_SHA256 = "6a7f2bc571314cbf9c321cc03437691cd4be95c3a6f075e60ff99e8035c704c8"
METERS = Path(__file__).resolve().parents[1] / "examples/opsd/grid_import_utc.csv"


def hourly_table(quotes: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    stamps = pd.DatetimeIndex(pd.to_datetime(quotes["utc_timestamp"], utc=True, errors="raise"))
    if stamps.hasnans or not stamps.is_unique or not stamps.equals(stamps.floor("h")):
        raise ValueError("Expected unique UTC timestamps on the hour")
    prices = pd.to_numeric(quotes[PRICE_COLUMN], errors="raise")
    if prices.isin([float("inf"), float("-inf")]).any():
        raise ValueError("Invalid day-ahead quote")
    rates = pd.Series(reference_rates(prices).to_numpy(), index=stamps)
    days = pd.date_range(start, end, freq="D", tz="UTC")
    hours = pd.date_range(days[0], periods=len(days) * 24, freq="h")
    result = pd.DataFrame(rates.reindex(hours).to_numpy().reshape(-1, 24), columns=HEADER[1:])
    result.insert(0, HEADER[0], days.strftime("%Y-%m-%d"))
    return result


def export(source: Path, target: Path) -> None:
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SOURCE_SHA256:
            raise ValueError("Expected OPSD Time series 2020-10-06, 60-minute single index")
        stream.seek(0)
        quotes = pd.read_csv(stream, usecols=["utc_timestamp", PRICE_COLUMN])
    dates = pd.read_csv(METERS, usecols=["date_utc"])["date_utc"]
    table = hourly_table(quotes, dates.min(), dates.max())
    target.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(target, index=False, mode="x", float_format="%.4f", lineterminator="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    export(args.input, args.output)
