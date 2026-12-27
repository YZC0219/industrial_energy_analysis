"""Ingest 4 project-aligned real industrial datasets into the Phase 2 multi-plant MySQL warehouse.

Coexists cleanly alongside the synthetic reference plant P01 without modifying P01 facts:
  1. REAL_FACTORY_25 — Flynn et al. 2026 (CC BY 4.0): 2025 discrete manufacturing plant
                       (43 Modbus devices across Press/Mixing/Automation/Utilities + main & submeters)
  2. REAL_STEEL_KR   — UCI DAEWOO Steel Industry (CC BY 4.0): 2018 steel plant (35,040 15m rows)
                       + Open-Meteo Gwangyang real daily temperature + OWID Korea carbon factor
  3. REAL_OPSD_DE    — OPSD Germany Konstanz 3 industrial facilities (CC BY 4.0): 2016-2017 cross-year
                       1m meters + submeters/PV + DE-AT-LU day-ahead prices + Open-Meteo Konstanz temp
  4. REAL_HYBRID_24  — Zenodo 15462750 (CC BY 4.0): 2024 leap-year industrial steam demand (E03, t)
                       + real 2024 German hourly spot electricity prices

Honesty policy: None of these open industrial datasets publish proprietary daily product output;
fact_production is NEVER fabricated for real plants. All currency/unit conversions are explicit.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pymysql

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from domain.energy.meter_attribution import CHANNELS
from domain.energy.meter_replay import METERS
from pipelines.ingestion.factory_windows import FLYNN_WORKSHOP_MAP, factory_days
from tools.migrate_db import apply_migrations
from tools.opsd_meter_audit import complete_meter_days

DEFAULT_REAL_ROOT = Path(os.getenv("ENERGY_REAL_ROOT") or BASE_DIR / "data/real")
DEFAULT_OPSD_ROOT = Path(os.getenv("ENERGY_OPSD_ROOT") or BASE_DIR / "experiments/bigdata_benchmark/data")

WEEKDAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
EUR_TO_CNY_REF = 7.80  # Illustrative fixed reference FX rate for cross-plant CNY comparison
KRW_IND_TARIFF_CNY_REF = 0.65  # Illustrative Korea industrial electricity reference tariff (CNY/kWh)
UK_IND_TARIFF_CNY_REF = 1.15   # Reference tariff used for the Irish manufacturing dataset (CNY/kWh)
STEAM_KWH_PER_TON_REF = 700.0  # Physical latent+sensible thermal energy (~0.70 MWh_th per ton steam)

def ensure_calendar_range(conn, start: date, end: date) -> int:
    rows = []
    cur_d = start
    while cur_d <= end:
        dow = cur_d.isoweekday()
        rows.append((
            cur_d.isoformat(),
            cur_d.year,
            (cur_d.month - 1) // 3 + 1,
            cur_d.month,
            f"{cur_d.year:04d}-{cur_d.month:02d}",
            dow,
            WEEKDAY_NAMES[dow - 1],
            1 if dow >= 6 else 0,
            None,
            0,
        ))
        cur_d += timedelta(days=1)
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT IGNORE INTO dim_calendar
               (calendar_date, year, quarter, month, `year_month`, day_of_week,
                weekday_name, is_weekend, holiday_name, is_holiday)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            rows,
        )
    conn.commit()
    return len(rows)


def load_weather_map(path: Path) -> dict[str, float]:
    if not path.is_file():
        return {}
    out: dict[str, float] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("record_date") and row.get("avg_temperature"):
                out[row["record_date"]] = float(row["avg_temperature"])
    return out


def load_carbon_factors(path: Path) -> dict[str, dict[str, float]]:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("factors_by_iso_year", {})


def upsert_group_and_plant(conn, plant_id: str, name: str, region: str, industry: str, tz: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT IGNORE INTO dim_group (group_id, group_name, status) VALUES ('G_REAL', '公开工业数据样本', 'active')"
        )
        cur.execute(
            """INSERT INTO dim_plant (plant_id, group_id, plant_code, plant_name, region, industry_type, timezone, status)
               VALUES (%s, 'G_REAL', %s, %s, %s, %s, %s, 'active')
               ON DUPLICATE KEY UPDATE plant_name=VALUES(plant_name), region=VALUES(region), industry_type=VALUES(industry_type)""",
            (plant_id, plant_id, name, region, industry, tz),
        )
    conn.commit()


def upsert_carbon_factor(conn, plant_id: str, energy_code: str, eff_from: str, eff_to: str | None,
                         std_coal: float, co2: float, ref_price: float, source_standard: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO dim_energy_factor_version
               (plant_id, energy_code, effective_from, effective_to, std_coal_factor, co2_factor, reference_price, source_standard)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE effective_to=VALUES(effective_to),
                std_coal_factor=VALUES(std_coal_factor), co2_factor=VALUES(co2_factor),
                reference_price=VALUES(reference_price), source_standard=VALUES(source_standard)""",
            (plant_id, energy_code, eff_from, eff_to, std_coal, co2, ref_price, source_standard),
        )
    conn.commit()


def _complete_intervals(frame, timestamps, slots, required):
    """Keep complete local days only. A repeated slot cannot hide a missing one."""
    minute = 1440 // slots
    stamp = timestamps.dt
    frame = frame.assign(record_date=stamp.strftime("%Y-%m-%d"))
    valid = (stamp.minute % minute == 0) & (stamp.second == 0) & (stamp.microsecond == 0)
    valid &= ~timestamps.duplicated(keep=False) & np.isfinite(frame[required]).all(axis=1)
    by_day = valid.groupby(frame["record_date"])
    keep = by_day.transform("all") & (by_day.transform("size") == slots)
    if not keep.any():
        raise ValueError(f"No days with {slots} valid samples")
    return frame.loc[keep].copy()


def _opsd_prices(path: Path) -> dict[str, float]:
    """Match the published daily mean and rounding. A missing quote is not a default tariff."""
    raw = pd.read_csv(path, usecols=["utc_timestamp", "AT_price_day_ahead"])
    ts = pd.to_datetime(raw["utc_timestamp"], utc=True, errors="raise")
    if ts.duplicated().any():
        raise ValueError("Duplicate OPSD price timestamp")
    price = pd.to_numeric(raw["AT_price_day_ahead"], errors="coerce")
    daily = price.where(np.isfinite(price)).groupby(ts.dt.strftime("%Y-%m-%d")).mean().dropna()
    daily = daily.loc["2016-01-01":"2017-03-31"]
    return ((daily / 1000.0 + 0.10).clip(lower=0.02) * EUR_TO_CNY_REF).round(4).to_dict()


def _steam_days(csv_path: Path):
    """Use the original 2024 hourly tariff where available, including leap day."""
    df = pd.read_csv(csv_path)
    dates = pd.to_datetime(df["date"], errors="raise")
    df = df.loc[dates.dt.year == 2024].copy()
    demand = pd.to_numeric(df["Steam demand (kg/h)"], errors="coerce")
    df["steam_t"] = demand.where(demand >= 0) / 1000.0
    df["tariff"] = (pd.to_numeric(df["Spot price DE (EUR/kWh)"], errors="coerce")
                    + pd.to_numeric(df["Grid tariff DE (EUR/kWh)"], errors="coerce"))
    df = _complete_intervals(df, dates.loc[df.index], 24, ["steam_t", "tariff"])
    df["hour_cost_cny"] = df["steam_t"] * STEAM_KWH_PER_TON_REF * df["tariff"].clip(lower=0.01) * EUR_TO_CNY_REF
    return (df.groupby("record_date", as_index=False)
            .agg(steam_t=("steam_t", "sum"), cost_cny=("hour_cost_cny", "sum"), peak_t_h=("steam_t", "max"))
            .sort_values("record_date"))



def ingest_real_steel_kr(conn, real_root: Path, carbon_factors: dict) -> dict[str, Any]:
    """Ingest UCI DAEWOO Steel Industry 2018 (35,040 15-min rows -> 365 daily rows + main meter)."""
    plant_id = "REAL_STEEL_KR"
    ws_code = "KR_STL"
    ws_id = f"{plant_id}-{ws_code}"
    csv_path = real_root / "uci_steel_energy" / "Steel_industry_data.csv"
    weather = load_weather_map(real_root / "context" / "weather_gwangyang_kr_2018.csv")

    df = pd.read_csv(csv_path, encoding="utf-8-sig")
    dt = pd.to_datetime(df["date"], format="%d/%m/%Y %H:%M")
    usage = pd.to_numeric(df["Usage_kWh"], errors="coerce")
    df["usage"] = usage.where(usage >= 0)
    df["co2"] = pd.to_numeric(df["CO2(tCO2)"], errors="coerce")
    df = _complete_intervals(df, dt, 96, ["usage"])
    df["kw"] = df["usage"] * 4.0  # 15-min kWh * 4 = average kW over 15 min

    def dom_status(s: pd.Series) -> str:
        mode = s.mode()
        val = mode.iloc[0] if len(mode) else "Medium_Load"
        return {"Maximum_Load": "高负荷", "Medium_Load": "正常", "Light_Load": "低负荷"}.get(val, "正常")

    daily = (
        df.groupby("record_date", as_index=False)
        .agg(
            consumption=("usage", "sum"),
            measured_co2_t=("co2", "sum"),
            peak_kw=("kw", "max"),
            record_status=("Load_Type", dom_status),
            weekend_flag=("WeekStatus", lambda s: 1 if (s == "Weekend").all() else 0),
        )
        .sort_values("record_date")
    )

    daily["cost"] = (daily["consumption"] * KRW_IND_TARIFF_CNY_REF).round(2)
    ensure_calendar_range(conn, date(2018, 1, 1), date(2018, 12, 31))
    upsert_group_and_plant(conn, plant_id, "韩国光阳钢铁实测厂 (UCI DAEWOO)", "韩国光阳", "钢铁冶炼", "Asia/Seoul")
    kr_co2 = carbon_factors.get("KOR", {}).get("2018", 0.5067)
    upsert_carbon_factor(conn, plant_id, "E01", "2018-01-01", "2018-12-31", 0.1229, kr_co2, KRW_IND_TARIFF_CNY_REF, "OWID/Ember KOR 2018")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO dim_workshop (workshop_id, plant_id, workshop_code, workshop_name, process_type, is_continuous, output_unit, area_m2, manager, status)
               VALUES (%s,%s,%s,'炼钢主产线','熔炼',1,'吨',8500.0,'UCI-Steel','active')
               ON DUPLICATE KEY UPDATE workshop_name=VALUES(workshop_name)""",
            (ws_id, plant_id, ws_code),
        )
        eq_id = f"{plant_id}-MAIN-FURNACE"
        meter_id = f"{plant_id}-M-MAIN"
        cur.execute(
            """INSERT IGNORE INTO dim_equipment (equipment_id, plant_id, equipment_code, equipment_name, equipment_type, equipment_role, status)
               VALUES (%s,%s,'MAIN-FURNACE','炼钢主用电系统','Steel_Main_Feeder','process','active')""",
            (eq_id, plant_id),
        )
        cur.execute(
            """INSERT IGNORE INTO rel_equipment_assignment (plant_id, equipment_id, workshop_id, effective_from, effective_to, is_active, change_reason)
               VALUES (%s,%s,%s,'2018-01-01',NULL,1,'UCI 2018 初始挂接')""",
            (plant_id, eq_id, ws_id),
        )
        cur.execute(
            """INSERT IGNORE INTO dim_meter
               (meter_id, plant_id, energy_code, parent_meter_id, meter_code, meter_name, meter_level,
                raw_unit, canonical_unit, unit_conversion_factor, multiplier, flow_direction,
                is_submeter, include_in_plant_total, status)
               VALUES (%s,%s,'E01',NULL,'M-MAIN','钢铁厂总进线电表','plant','kWh','kWh',1.0,1.0,'consume',0,1,'active')""",
            (meter_id, plant_id),
        )
        cur.execute(
            """INSERT IGNORE INTO rel_meter_asset (plant_id, meter_id, asset_type, asset_id, allocation_ratio, effective_from, effective_to, is_active)
               VALUES (%s,%s,'workshop',%s,1.0,'2018-01-01',NULL,1)""",
            (plant_id, meter_id, ws_id),
        )

        fact_rows = []
        meter_rows = []
        for r in daily.itertuples(index=False):
            cons = round(float(r.consumption), 3)
            cost = float(r.cost)
            temp = weather.get(r.record_date)
            is_prod = 0 if (r.weekend_flag == 1 and r.record_status == "低负荷") else 1
            fact_rows.append((
                plant_id, r.record_date, ws_code, ws_id, "E01", cons, "kWh",
                KRW_IND_TARIFF_CNY_REF, cost, r.record_status, temp, "uci_steel_15m", is_prod, now_str, 0
            ))
            meter_rows.append((
                plant_id, meter_id, r.record_date, "E01", cons, 1.0, cons, "kWh", "consume",
                round(float(r.peak_kw), 3), 1, "ok", now_str
            ))

        cur.executemany(
            """INSERT INTO fact_energy_consumption
               (plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, unit,
                unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE consumption=VALUES(consumption), cost=VALUES(cost),
                avg_temperature=VALUES(avg_temperature), record_status=VALUES(record_status), updated_at=VALUES(updated_at)""",
            fact_rows,
        )
        cur.executemany(
            """INSERT INTO fact_meter_reading_daily
               (plant_id, meter_id, record_date, energy_code, raw_reading_delta, multiplier_applied,
                canonical_consumption, canonical_unit, flow_direction, peak_kw, is_reliable_window, quality_flag, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE canonical_consumption=VALUES(canonical_consumption), peak_kw=VALUES(peak_kw), updated_at=VALUES(updated_at)""",
            meter_rows,
        )
    conn.commit()
    return {
        "plant_id": plant_id,
        "source_doi": "https://doi.org/10.24432/C52G8C",
        "period": "2018-01-01/2018-12-31",
        "days": len(daily),
        "raw_15m_rows": len(df),
        "total_kwh": round(float(daily["consumption"].sum()), 2),
        "measured_co2_t": round(float(daily["measured_co2_t"].sum()), 2),
        "weather_days_matched": sum(1 for r in daily["record_date"] if r in weather),
        "carbon_factor_kg_per_kwh": kr_co2,
        "has_production": False,
    }


def ingest_real_factory_25(conn, real_root: Path, carbon_factors: dict) -> dict[str, Any]:
    """Ingest Flynn et al. 2026 (79.46 MB 15m parquet -> 43 real Modbus devices + 4 workshops + meter facts)."""
    plant_id = "REAL_FACTORY_25"
    dim_asset, meter_daily, workshop_days = factory_days(real_root)

    ensure_calendar_range(conn, date(2025, 1, 1), date(2025, 12, 31))
    upsert_group_and_plant(conn, plant_id, "爱尔兰制造厂 (Flynn 2026)", "爱尔兰", "离散制造", "UTC")
    uk_co2 = carbon_factors.get("GBR", {}).get("2025") or carbon_factors.get("GBR", {}).get("2024", 0.2140)
    upsert_carbon_factor(conn, plant_id, "E01", "2025-01-01", "2025-12-31", 0.1229, uk_co2, UK_IND_TARIFF_CNY_REF, "OWID/Ember GBR 2024-2025")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    workshops_seeded = {}
    asset_meta = {}
    with conn.cursor() as cur:
        for ws_code, ws_name, proc, is_cont, unit in set(FLYNN_WORKSHOP_MAP.values()):
            ws_id = f"{plant_id}-{ws_code}"
            workshops_seeded[ws_code] = ws_id
            cur.execute(
                """INSERT INTO dim_workshop (workshop_id, plant_id, workshop_code, workshop_name, process_type, is_continuous, output_unit, area_m2, manager, status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,3500.0,'Flynn-2026','active')
                   ON DUPLICATE KEY UPDATE workshop_name=VALUES(workshop_name)""",
                (ws_id, plant_id, ws_code, ws_name, proc, is_cont, unit),
            )

        # Use the stable main meter ID for the parent link on each submeter.
        main_meter_id = f"{plant_id}-M-mi_a"
        for a in dim_asset.itertuples(index=False):
            aid = str(a.asset_id)
            atype = str(a.asset_type)
            is_sub = bool(a.is_submeter)
            ws_code = FLYNN_WORKSHOP_MAP[atype][0]
            ws_id = workshops_seeded[ws_code]
            start_d = pd.to_datetime(a.stream_start_utc).strftime("%Y-%m-%d")
            eq_id = f"{plant_id}-{aid}"
            meter_id = f"{plant_id}-M-{aid}"
            asset_meta[aid] = (eq_id, meter_id, is_sub, atype, start_d)
            role = "aux" if ws_code == "F25_UTL" else "process"
            specs = json.dumps({
                "manufacturer": str(a.em_manufacturer),
                "model": str(a.em_model),
                "protocol": str(a.em_communication_protocol),
                "pathway": str(a.em_acquisition_pathway),
            }, ensure_ascii=False)
            cur.execute(
                """INSERT IGNORE INTO dim_equipment
                   (equipment_id, plant_id, equipment_code, equipment_name, equipment_type, equipment_role, specs_json, status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,'active')""",
                (eq_id, plant_id, aid, f"{atype} ({aid})", atype, role, specs),
            )
            cur.execute(
                """INSERT IGNORE INTO rel_equipment_assignment
                   (plant_id, equipment_id, workshop_id, effective_from, effective_to, is_active, change_reason)
                   VALUES (%s,%s,%s,%s,NULL,1,'Flynn 2026 初始设备表计上线')""",
                (plant_id, eq_id, ws_id, start_d),
            )

        # Insert top-level meters first (mi_a, mi_b), then submeters referencing mi_a
        for pass_sub in (False, True):
            for aid, (eq_id, meter_id, is_sub, atype, start_d) in asset_meta.items():
                if is_sub != pass_sub:
                    continue
                is_pv = atype == "Electrical_PVGeneration"
                flow = "generate" if is_pv else "consume"
                include_total = 1 if (not is_sub and not is_pv) else 0
                parent_m = main_meter_id if (is_sub and aid != "mi_a") else None
                level = "plant" if not is_sub else "equipment"
                cur.execute(
                    """INSERT IGNORE INTO dim_meter
                       (meter_id, plant_id, energy_code, parent_meter_id, meter_code, meter_name, meter_level,
                        raw_unit, canonical_unit, unit_conversion_factor, multiplier, flow_direction,
                        is_submeter, include_in_plant_total, status)
                       VALUES (%s,%s,'E01',%s,%s,%s,%s,'kWh','kWh',1.0,1.0,%s,%s,%s,'active')""",
                    (meter_id, plant_id, parent_m, f"M-{aid}", f"{atype} 电表 ({aid})", level, flow, 1 if is_sub else 0, include_total),
                )
                cur.execute(
                    """INSERT IGNORE INTO rel_meter_asset
                       (plant_id, meter_id, asset_type, asset_id, allocation_ratio, effective_from, effective_to, is_active)
                       VALUES (%s,%s,'equipment',%s,1.0,%s,NULL,1)""",
                    (plant_id, meter_id, eq_id, start_d),
                )

        # Write meter-level daily facts (all 43 assets)
        m_rows = []
        for r in meter_daily.itertuples(index=False):
            aid = str(r.asset_id)
            if aid not in asset_meta:
                continue
            _, meter_id, _, atype, _ = asset_meta[aid]
            flow = "generate" if atype == "Electrical_PVGeneration" else "consume"
            kwh = round(float(r.kwh), 4)
            reliable = 1 if (int(r.usable_windows) > 0 and int(r.flagged_windows) == 0) else 0
            qflag = "ok" if reliable else ("quality_flagged" if int(r.flagged_windows) > 0 else "low_coverage")
            pk = None if pd.isna(r.peak_kw) else round(float(r.peak_kw), 3)
            m_rows.append((
                plant_id, meter_id, r.record_date, "E01", kwh, 1.0, kwh, "kWh", flow, pk, reliable, qflag, now_str
            ))
        cur.executemany(
            """INSERT INTO fact_meter_reading_daily
               (plant_id, meter_id, record_date, energy_code, raw_reading_delta, multiplier_applied,
                canonical_consumption, canonical_unit, flow_direction, peak_kw, is_reliable_window, quality_flag, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE canonical_consumption=VALUES(canonical_consumption),
                peak_kw=VALUES(peak_kw), is_reliable_window=VALUES(is_reliable_window), quality_flag=VALUES(quality_flag)""",
            m_rows,
        )

        # Aggregate ONLY submeters (is_submeter=True) into workshop ledger fact_energy_consumption
        # (never double-counting mi_a plant main meter with submeters!)
        sub_ids = {aid for aid, (_, _, is_sub, _, _) in asset_meta.items() if is_sub}
        ws_daily = workshop_days[workshop_days["usable_windows"] > 0]

        f_rows = []
        for r in ws_daily.itertuples(index=False):
            cons = round(float(r.kwh), 3)
            ws_id = workshops_seeded[r.ws_code]
            dow = date.fromisoformat(r.record_date).isoweekday()
            is_prod = 1 if (r.ws_code == "F25_UTL" or dow <= 5) else 0
            status = "停产" if not is_prod else "正常"
            f_rows.append((
                plant_id, r.record_date, r.ws_code, ws_id, "E01", cons, "kWh",
                UK_IND_TARIFF_CNY_REF, round(float(r.kwh) * UK_IND_TARIFF_CNY_REF, 2),
                status, None, "flynn_2026_15m", is_prod, now_str, 0
            ))
        cur.executemany(
            """INSERT INTO fact_energy_consumption
               (plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, unit,
                unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE consumption=VALUES(consumption), cost=VALUES(cost), updated_at=VALUES(updated_at)""",
            f_rows,
        )
    conn.commit()
    return {
        "plant_id": plant_id,
        "source_doi": "https://doi.org/10.5281/zenodo.19180972",
        "period": "2025-01-01/2025-12-31",
        "workshops": len(workshops_seeded),
        "equipments_and_meters": len(asset_meta),
        "submeters": len(sub_ids),
        "excluded_workshop_days": len(workshop_days) - len(ws_daily),
        "main_or_pv_meters": len(asset_meta) - len(sub_ids),
        "meter_daily_rows": len(m_rows),
        "workshop_ledger_rows": len(f_rows),
        "submeter_total_kwh": round(float(ws_daily["kwh"].sum()), 2),
        "carbon_factor_kg_per_kwh": uk_co2,
        "has_production": False,
    }


def ingest_real_opsd_de(conn, real_root: Path, opsd_root: Path, carbon_factors: dict) -> dict[str, Any]:
    """Ingest OPSD Germany 3 industrial facilities (2016-2017 cross-year) + submeters + Konstanz weather + DE-AT-LU prices."""
    plant_id = "REAL_OPSD_DE"
    opsd_csv = opsd_root / "household_data_1min_singleindex.csv"
    price_csv = opsd_root / "time_series_60min_singleindex.csv"
    weather = load_weather_map(real_root / "context" / "weather_konstanz_de_2015_2017.csv")

    # The report, replay and warehouse must use the same UTC endpoints and rejection rules.
    price_by_day = _opsd_prices(price_csv)
    sub_cols = [f"DE_KN_{site}_{name}" for site, channels in CHANNELS.items() for name in channels]
    readings = list(complete_meter_days(opsd_csv, [*METERS, *sub_cols]))
    if not any(meter in METERS for meter, *_ in readings):
        raise ValueError("No reconciled OPSD grid meter days")
    dates = [day for _, day, _, _ in readings]
    first_day = date.fromisoformat(min(dates))
    ensure_calendar_range(conn, first_day, date.fromisoformat(max(dates)))
    # Preserve the original open-ended assignments. Add a disjoint earlier interval
    # for meter history that predates the reference price window.
    existing_start = date(2016, 1, 1)
    intervals = [(existing_start, None)]
    if first_day < existing_start:
        intervals.insert(0, (first_day, existing_start - timedelta(days=1)))
    upsert_group_and_plant(conn, plant_id, "德国康斯坦茨工业园区 (OPSD)", "德国康斯坦茨", "精密制造", "Europe/Berlin")
    de_co2_16 = carbon_factors.get("DEU", {}).get("2016", 0.4830)
    de_co2_17 = carbon_factors.get("DEU", {}).get("2017", 0.4520)
    upsert_carbon_factor(conn, plant_id, "E01", "2016-01-01", "2016-12-31", 0.1229, de_co2_16, 1.05, "OWID/Ember DEU 2016")
    upsert_carbon_factor(conn, plant_id, "E01", "2017-01-01", "2017-12-31", 0.1229, de_co2_17, 1.05, "OWID/Ember DEU 2017")

    ws_defs = [
        ("DE_IND1", "工业1号厂房", "机械加工", 0, "DE_KN_industrial1_grid_import"),
        ("DE_IND2", "工业2号厂房", "装配制造", 0, "DE_KN_industrial2_grid_import"),
        ("DE_IND3", "工业3号厂房", "重型加工", 1, "DE_KN_industrial3_grid_import"),
    ]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with conn.cursor() as cur:
        for ws_code, ws_name, proc, is_cont, _ in ws_defs:
            cur.execute(
                """INSERT INTO dim_workshop (workshop_id, plant_id, workshop_code, workshop_name, process_type, is_continuous, output_unit, area_m2, manager, status)
                   VALUES (%s,%s,%s,%s,%s,%s,'件',5000.0,'OPSD-DE','active')
                   ON DUPLICATE KEY UPDATE workshop_name=VALUES(workshop_name)""",
                (f"{plant_id}-{ws_code}", plant_id, ws_code, ws_name, proc, is_cont),
            )

        # Only the three grid meters contribute to the site total.
        col_to_meter = {}
        for ws_code, ws_name, _, _, col in ws_defs:
            m_id = f"{plant_id}-M-{ws_code}"
            col_to_meter[col] = (m_id, "consume")
            cur.execute(
                """INSERT IGNORE INTO dim_meter
                   (meter_id, plant_id, energy_code, parent_meter_id, meter_code, meter_name, meter_level,
                    raw_unit, canonical_unit, unit_conversion_factor, multiplier, flow_direction,
                    is_submeter, include_in_plant_total, status)
                   VALUES (%s,%s,'E01',NULL,%s,%s,'workshop','kWh','kWh',1.0,1.0,'consume',0,1,'active')""",
                (m_id, plant_id, f"M-{ws_code}", f"{ws_name}进线总表"),
            )
            cur.executemany(
                """INSERT IGNORE INTO rel_meter_asset (plant_id, meter_id, asset_type, asset_id, allocation_ratio, effective_from, effective_to, is_active)
                   VALUES (%s,%s,'workshop',%s,1.0,%s,%s,1)""",
                [(plant_id, m_id, f"{plant_id}-{ws_code}", start, end) for start, end in intervals],
            )

        site_codes = {col.split("_")[2]: code for code, _, _, _, col in ws_defs}
        for col in sub_cols:
            short = col.replace("DE_KN_", "")
            ws_code = site_codes[short.split("_", 1)[0]]
            is_pv = "_pv" in col
            flow = "generate" if is_pv or col.endswith("_storage_decharge") else "consume"
            eq_id = f"{plant_id}-{short}"
            m_id = f"{plant_id}-M-{short}"
            col_to_meter[col] = (m_id, flow)
            role = "process" if "_machine_" in col else "aux"
            kind = "PV_Array" if is_pv else ("Battery" if "_storage_" in col else "Industrial_Machine")
            cur.execute(
                """INSERT IGNORE INTO dim_equipment (equipment_id, plant_id, equipment_code, equipment_name, equipment_type, equipment_role, status)
                   VALUES (%s,%s,%s,%s,%s,%s,'active')""",
                (eq_id, plant_id, short, short, kind, role),
            )
            cur.executemany(
                """INSERT IGNORE INTO rel_equipment_assignment (plant_id, equipment_id, workshop_id, effective_from, effective_to, is_active, change_reason)
                   VALUES (%s,%s,%s,%s,%s,1,'OPSD 德国厂房实测分表')""",
                [(plant_id, eq_id, f"{plant_id}-{ws_code}", start, end) for start, end in intervals],
            )
            cur.execute(
                """INSERT IGNORE INTO dim_meter
                   (meter_id, plant_id, energy_code, parent_meter_id, meter_code, meter_name, meter_level,
                    raw_unit, canonical_unit, unit_conversion_factor, multiplier, flow_direction,
                    is_submeter, include_in_plant_total, status)
                   VALUES (%s,%s,'E01',%s,%s,%s,'equipment','kWh','kWh',1.0,1.0,%s,1,0,'active')""",
                (m_id, plant_id, f"{plant_id}-M-{ws_code}", f"M-{short}", f"{short} 分表", flow),
            )
            cur.executemany(
                """INSERT IGNORE INTO rel_meter_asset (plant_id, meter_id, asset_type, asset_id, allocation_ratio, effective_from, effective_to, is_active)
                   VALUES (%s,%s,'equipment',%s,1.0,%s,%s,1)""",
                [(plant_id, m_id, eq_id, start, end) for start, end in intervals],
            )

        # The ledger requires non-null prices. All valid consumption stays in meter readings,
        # including zero-use days and observations outside the published tariff window.
        f_rows = []
        m_rows = []
        grid = {col: (code, is_cont) for code, _, _, is_cont, col in ws_defs}
        grid_days = 0
        for col, day_str, cons, peak in readings:
            m_id, flow = col_to_meter[col]
            m_rows.append((
                plant_id, m_id, day_str, "E01", cons, 1.0, cons, "kWh", flow, peak, 1, "ok", now_str
            ))
            if col not in grid:
                continue
            grid_days += 1
            price_cny = price_by_day.get(day_str)
            if price_cny is None:
                continue
            ws_code, is_cont = grid[col]
            dow = date.fromisoformat(day_str).isoweekday()
            is_prod = 1 if (is_cont or dow <= 5) else 0
            f_rows.append((
                plant_id, day_str, ws_code, f"{plant_id}-{ws_code}", "E01", cons, "kWh",
                price_cny, round(cons * price_cny, 2), "正常" if is_prod else "停产",
                weather.get(day_str), "opsd_1m_real", is_prod, now_str, 0
            ))
        cur.executemany(
            """INSERT INTO fact_energy_consumption
               (plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, unit,
                unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE consumption=VALUES(consumption), unit_price=VALUES(unit_price),
                cost=VALUES(cost), avg_temperature=VALUES(avg_temperature)""",
            f_rows,
        )

        cur.executemany(
            """INSERT INTO fact_meter_reading_daily
               (plant_id, meter_id, record_date, energy_code, raw_reading_delta, multiplier_applied,
                canonical_consumption, canonical_unit, flow_direction, peak_kw, is_reliable_window, quality_flag, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE raw_reading_delta=VALUES(raw_reading_delta),
                canonical_consumption=VALUES(canonical_consumption), peak_kw=VALUES(peak_kw),
                is_reliable_window=VALUES(is_reliable_window), quality_flag=VALUES(quality_flag)""",
            m_rows,
        )
    conn.commit()
    return {
        "plant_id": plant_id,
        "source_doi": "https://doi.org/10.25832/household_data/2020-04-15",
        "period": "2016-01-01/2017-03-31",
        "workshops": 3,
        "meters": len(col_to_meter),
        "workshop_ledger_rows": len(f_rows),
        "meter_daily_rows": len(m_rows),
        "total_grid_import_kwh": round(sum(r[5] for r in f_rows), 2),
        "price_days_matched": len(f_rows),
        "meter_period": f"{min(dates)}/{max(dates)}",
        "grid_meter_days": grid_days,
        "unpriced_grid_days": grid_days - len(f_rows),
        "all_grid_import_kwh": round(sum(kwh for col, _, kwh, _ in readings if col in grid), 2),
        "weather_days_matched": sum(1 for r in f_rows if r[1] in weather),
        "has_production": False,
    }


def ingest_real_hybrid_24(conn, real_root: Path, carbon_factors: dict) -> dict[str, Any]:
    """Ingest Zenodo 15462750 (2024 leap-year hourly industrial steam demand E03 + DE spot tariffs)."""
    plant_id = "REAL_HYBRID_24"
    ws_code = "HYB_STM"
    ws_id = f"{plant_id}-{ws_code}"
    csv_path = real_root / "hybrid_steam_electric_2024" / "data.csv"

    daily = _steam_days(csv_path)
    ensure_calendar_range(conn, date(2024, 1, 1), date(2024, 12, 31))
    upsert_group_and_plant(conn, plant_id, "欧洲蒸汽系统研究输入 (Zenodo 15462750)", "欧洲", "热电联产蒸汽", "Europe/Berlin")
    de_co2_24 = carbon_factors.get("DEU", {}).get("2024", 0.3440)
    upsert_carbon_factor(conn, plant_id, "E03", "2024-01-01", "2024-12-31", 95.7000, round(STEAM_KWH_PER_TON_REF * de_co2_24, 4), 220.0, "Zenodo 15462750 + OWID DEU 2024")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO dim_workshop (workshop_id, plant_id, workshop_code, workshop_name, process_type, is_continuous, output_unit, area_m2, manager, status)
               VALUES (%s,%s,%s,'工艺蒸汽车间','热处理',1,'吨蒸汽',3200.0,'Zenodo-15462750','active')
               ON DUPLICATE KEY UPDATE workshop_name=VALUES(workshop_name)""",
            (ws_id, plant_id, ws_code),
        )
        m_id = f"{plant_id}-M-STEAM"
        cur.execute(
            """INSERT IGNORE INTO dim_meter
               (meter_id, plant_id, energy_code, parent_meter_id, meter_code, meter_name, meter_level,
                raw_unit, canonical_unit, unit_conversion_factor, multiplier, flow_direction,
                is_submeter, include_in_plant_total, status)
               VALUES (%s,%s,'E03',NULL,'M-STEAM','工艺蒸汽流量总表','plant','kg','t',0.001,1.0,'consume',0,1,'active')""",
            (m_id, plant_id),
        )
        cur.execute(
            """INSERT IGNORE INTO rel_meter_asset (plant_id, meter_id, asset_type, asset_id, allocation_ratio, effective_from, effective_to, is_active)
               VALUES (%s,%s,'workshop',%s,1.0,'2024-01-01',NULL,1)""",
            (plant_id, m_id, ws_id),
        )
        f_rows = []
        m_rows = []
        for r in daily.itertuples(index=False):
            st = round(float(r.steam_t), 3)
            cost = round(float(r.cost_cny), 2)
            up = round(cost / st, 4) if st else 0.0
            f_rows.append((
                plant_id, r.record_date, ws_code, ws_id, "E03", st, "t",
                up, cost, "正常", None, "zenodo_15462750", 1, now_str, 0
            ))
            m_rows.append((
                plant_id, m_id, r.record_date, "E03", round(st * 1000.0, 2), 1.0, st, "t", "consume",
                round(float(r.peak_t_h) * STEAM_KWH_PER_TON_REF, 3), 1, "ok", now_str
            ))
        cur.executemany(
            """INSERT INTO fact_energy_consumption
               (plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, unit,
                unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE consumption=VALUES(consumption), unit_price=VALUES(unit_price), cost=VALUES(cost)""",
            f_rows,
        )
        cur.executemany(
            """INSERT INTO fact_meter_reading_daily
               (plant_id, meter_id, record_date, energy_code, raw_reading_delta, multiplier_applied,
                canonical_consumption, canonical_unit, flow_direction, peak_kw, is_reliable_window, quality_flag, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE raw_reading_delta=VALUES(raw_reading_delta),
                canonical_consumption=VALUES(canonical_consumption), peak_kw=VALUES(peak_kw),
                is_reliable_window=VALUES(is_reliable_window), quality_flag=VALUES(quality_flag)""",
            m_rows,
        )
    conn.commit()
    return {
        "plant_id": plant_id,
        "source_doi": "https://doi.org/10.5281/zenodo.15462750",
        "period": f"{daily.record_date.min()}/{daily.record_date.max()}",
        "days": len(f_rows),
        "leap_day_present": any(r[1] == "2024-02-29" for r in f_rows),
        "total_steam_t": round(float(daily["steam_t"].sum()), 2),
        "total_cost_cny_ref": round(float(daily["cost_cny"].sum()), 2),
        "has_production": False,
    }


def ingest_all(conn, db: str, real_root: Path = DEFAULT_REAL_ROOT, opsd_root: Path = DEFAULT_OPSD_ROOT) -> dict[str, Any]:
    apply_migrations(conn, db)
    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
    carbon = load_carbon_factors(real_root / "context" / "grid_carbon_factors.json")
    results = {
        "REAL_STEEL_KR": ingest_real_steel_kr(conn, real_root, carbon),
        "REAL_FACTORY_25": ingest_real_factory_25(conn, real_root, carbon),
        "REAL_OPSD_DE": ingest_real_opsd_de(conn, real_root, opsd_root, carbon),
        "REAL_HYBRID_24": ingest_real_hybrid_24(conn, real_root, carbon),
    }
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.getenv("MYSQL_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MYSQL_PORT", "3307")))
    parser.add_argument("--user", default=os.getenv("MYSQL_USER", "root"))
    parser.add_argument("--password", default=os.getenv("MYSQL_PWD", ""))
    parser.add_argument("--db", default=os.getenv("MYSQL_DB", "industrial_energy"))
    parser.add_argument("--real-root", type=Path, default=DEFAULT_REAL_ROOT)
    parser.add_argument("--opsd-root", type=Path, default=DEFAULT_OPSD_ROOT)
    args = parser.parse_args()

    conn = pymysql.connect(
        host=args.host, port=args.port, user=args.user, password=args.password,
        database=args.db, charset="utf8mb4", autocommit=False,
    )
    try:
        summary = ingest_all(conn, args.db, args.real_root, args.opsd_root)
    finally:
        conn.close()
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
