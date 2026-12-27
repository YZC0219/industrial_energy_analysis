"""Reconcile the Irish manufacturing snapshot and SQL importer with source quality windows."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np
import pandas as pd


FLYNN_WORKSHOP_MAP = {
    "Press_Main": ("F25_PRS", "冲压主压机车间", "冲压", 0, "件"),
    "Press_Drive": ("F25_PRS", "冲压主压机车间", "冲压", 0, "件"),
    "Press_Heating": ("F25_PRS", "冲压主压机车间", "冲压", 0, "件"),
    "Press_IntegratedAutomationCell": ("F25_PRS", "冲压主压机车间", "冲压", 0, "件"),
    "ProcessMixing": ("F25_MIX", "工艺混料车间", "混料", 0, "批次"),
    "Automation_Robot": ("F25_AUT", "自动化机械臂车间", "装配", 0, "件"),
    "Automation_Handling": ("F25_AUT", "自动化机械臂车间", "装配", 0, "件"),
    "CompressedAir": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
    "HVAC_AHU": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
    "HVAC_HeatPump": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
    "HVAC_AirExtraction": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
    "Utilities": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
    "Electrical_Distribution": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
    "Electrical_GridImport": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
    "Electrical_PVGeneration": ("F25_UTL", "公用动力站", "公用工程", 1, "m³"),
}


def factory_days(real_root: Path):
    """Return meter and workshop days, including explicit coverage for rejected days."""
    ar = real_root / "asset_energy"
    dim_asset = pd.read_parquet(ar / "dim" / "dim_asset.parquet")
    obs_win = pd.read_parquet(ar / "dim" / "dim_observation_window.parquet")
    qual = pd.read_parquet(ar / "fact" / "fact_data_quality_event.parquet")
    fact15 = pd.read_parquet(
        ar / "fact" / "fact_energy_15m.parquet",
        columns=["asset_id", "signal_id", "observation_window_id", "time", "value_float"],
    )

    # Keep only ALL-phase energy (signal_id=4) and ALL-phase demand_kw (signal_id=8)
    fact15 = fact15[fact15["signal_id"].isin([4, 8])].copy()
    fact15 = fact15.merge(obs_win[["observation_window_id", "is_reliable_window"]], on="observation_window_id", how="left")
    fact15["time"] = pd.to_datetime(fact15["time"], utc=True)
    fact15 = fact15.loc[fact15["time"].dt.year == 2025].copy()

    # Mark quality-flagged observations conservatively per analyze_asset_energy.py
    fact15["flagged"] = False
    for q in qual.itertuples(index=False):
        q_start = pd.to_datetime(q.issue_start, utc=True)
        q_end = pd.to_datetime(q.issue_end if pd.notna(q.issue_end) else q.asset_stream_end, utc=True)
        mask = (fact15["asset_id"] == q.asset_id) & (fact15["time"] >= q_start) & (fact15["time"] < q_end)
        fact15.loc[mask, "flagged"] = True

    fact15["record_date"] = fact15["time"].dt.strftime("%Y-%m-%d")
    fact15["usable"] = (
        (fact15["is_reliable_window"] == 1)
        & (~fact15["flagged"])
        & np.isfinite(fact15["value_float"])
        & (fact15["value_float"] >= 0.0)
    )

    e_df = fact15[fact15["signal_id"] == 4].copy()
    e_df["usable_kwh"] = np.where(e_df["usable"], e_df["value_float"], 0.0)
    meter_daily = (
        e_df.groupby(["asset_id", "record_date"], as_index=False)
        .agg(
            kwh=("usable_kwh", "sum"),
            total_windows=("value_float", "count"),
            usable_windows=("usable", "sum"),
            flagged_windows=("flagged", "sum"),
        )
    )

    p_df = fact15[(fact15["signal_id"] == 8) & fact15["usable"]]
    if len(p_df):
        peak_daily = p_df.groupby(["asset_id", "record_date"], as_index=False)["value_float"].max().rename(columns={"value_float": "peak_kw"})
        meter_daily = meter_daily.merge(peak_daily, on=["asset_id", "record_date"], how="left")
    else:
        meter_daily["peak_kw"] = np.nan

    # The industrial main meter and PV are independent series, never additional workshop loads.
    sub = dim_asset.loc[dim_asset["is_submeter"] == 1].set_index("asset_id")
    codes = sub["asset_type"].map(lambda kind: FLYNN_WORKSHOP_MAP[kind][0])
    energy = meter_daily.join(codes.rename("ws_code"), on="asset_id").dropna(subset=["ws_code"])
    days = (energy.groupby(["record_date", "ws_code"], as_index=False)
            .agg(kwh=("kwh", "sum"), total_windows=("total_windows", "sum"),
                 usable_windows=("usable_windows", "sum"), flagged_windows=("flagged_windows", "sum")))
    return dim_asset, meter_daily, days


def annotate_snapshot(snapshot: Path, days: pd.DataFrame, output: Path):
    """Append quality counts only when the source dates, workshop codes and kWh match."""
    coverage = {(row.record_date, row.ws_code): row for row in days.itertuples(index=False)}
    with snapshot.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        key = row["日期"], row["车间编码"]
        data = coverage.pop(key, None)
        if data is None or not np.isclose(float(row["用电量_kWh"]), data.kwh, rtol=0, atol=.0005001):
            raise ValueError(f"Snapshot and raw readings disagree at {key!r}")
        row.update(总窗口数=data.total_windows, 有效窗口数=data.usable_windows, 质检标记窗口数=data.flagged_windows)
    if coverage or not rows:
        raise ValueError("Snapshot and raw readings cover different workshop days")
    with output.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real-root", required=True, type=Path)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    annotate_snapshot(args.snapshot, factory_days(args.real_root)[2], args.output)
