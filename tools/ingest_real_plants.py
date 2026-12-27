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
import math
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

from tools.migrate_db import apply_migrations

DEFAULT_REAL_ROOT = Path(os.getenv("ENERGY_REAL_ROOT") or BASE_DIR / "data/real")
DEFAULT_OPSD_ROOT = Path(os.getenv("ENERGY_OPSD_ROOT") or BASE_DIR / "experiments/bigdata_benchmark/data")

WEEKDAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
EUR_TO_CNY_REF = 7.80  # Illustrative fixed reference FX rate for cross-plant CNY comparison
KRW_IND_TARIFF_CNY_REF = 0.65  # Illustrative Korea industrial electricity reference tariff (CNY/kWh)
UK_IND_TARIFF_CNY_REF = 1.15   # Illustrative UK/IE industrial electricity reference tariff (CNY/kWh)
STEAM_KWH_PER_TON_REF = 700.0  # Physical latent+sensible thermal energy (~0.70 MWh_th per ton steam)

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
            "INSERT IGNORE INTO dim_group (group_id, group_name, status) VALUES ('G_REAL', '真实工业数据基准集团', 'active')"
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
            "DELETE FROM dim_energy_factor_version WHERE plant_id=%s AND energy_code=%s AND effective_from=%s",
            (plant_id, energy_code, eff_from),
        )
        cur.execute(
            """INSERT INTO dim_energy_factor_version
               (plant_id, energy_code, effective_from, effective_to, std_coal_factor, co2_factor, reference_price, source_standard)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (plant_id, energy_code, eff_from, eff_to, std_coal, co2, ref_price, source_standard),
        )
    conn.commit()


def ingest_real_steel_kr(conn, real_root: Path, carbon_factors: dict) -> dict[str, Any]:
    """Ingest UCI DAEWOO Steel Industry 2018 (35,040 15-min rows -> 365 daily rows + main meter)."""
    plant_id = "REAL_STEEL_KR"
    ws_code = "KR_STL"
    ws_id = f"{plant_id}-{ws_code}"
    csv_path = real_root / "uci_steel_energy" / "Steel_industry_data.csv"
    weather = load_weather_map(real_root / "context" / "weather_gwangyang_kr_2018.csv")

    df = pd.read_csv(csv_path, encoding="utf-8-sig")
    dt = pd.to_datetime(df["date"], format="%d/%m/%Y %H:%M")
    df["record_date"] = dt.dt.strftime("%Y-%m-%d")
    df["usage"] = pd.to_numeric(df["Usage_kWh"], errors="coerce").fillna(0.0).clip(lower=0.0)
    df["co2"] = pd.to_numeric(df["CO2(tCO2)"], errors="coerce").fillna(0.0).clip(lower=0.0)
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
            rows_cnt=("usage", "count"),
            record_status=("Load_Type", dom_status),
            weekend_flag=("WeekStatus", lambda s: 1 if (s == "Weekend").all() else 0),
        )
        .sort_values("record_date")
    )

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
            cost = round(cons * KRW_IND_TARIFF_CNY_REF, 2)
            temp = weather.get(r.record_date)
            is_prod = 0 if (r.weekend_flag == 1 and r.record_status == "低负荷") else 1
            fact_rows.append((
                plant_id, r.record_date, ws_code, ws_id, "E01", cons, "kWh",
                KRW_IND_TARIFF_CNY_REF, cost, r.record_status, temp, "uci_steel_15m", is_prod, now_str, 0
            ))
            meter_rows.append((
                plant_id, meter_id, r.record_date, "E01", cons, 1.0, cons, "kWh", "consume",
                round(float(r.peak_kw), 3), 1 if int(r.rows_cnt) >= 92 else 0,
                "ok" if int(r.rows_cnt) >= 92 else "partial_intervals", now_str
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

    ensure_calendar_range(conn, date(2025, 1, 1), date(2025, 12, 31))
    upsert_group_and_plant(conn, plant_id, "爱尔兰制造厂 (Flynn 2026)", "爱尔兰", "离散制造", "UTC")
    uk_co2 = carbon_factors.get("GBR", {}).get("2025") or carbon_factors.get("GBR", {}).get("2024", 0.2140)
    upsert_carbon_factor(conn, plant_id, "E01", "2025-01-01", "2025-12-31", 0.1229, uk_co2, UK_IND_TARIFF_CNY_REF, "OWID/Ember GBR 2024-2025")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    workshops_seeded = {}
    asset_to_ws = {}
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

        # Register main grid import meter first so submeters can reference it cleanly
        main_meter_id = f"{plant_id}-M-mi_a"
        for a in dim_asset.itertuples(index=False):
            aid = str(a.asset_id)
            atype = str(a.asset_type)
            is_sub = bool(a.is_submeter)
            ws_code = FLYNN_WORKSHOP_MAP[atype][0]
            ws_id = workshops_seeded[ws_code]
            asset_to_ws[aid] = (ws_code, ws_id, is_sub, atype)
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
        sub_ids = {aid for aid, (_, _, is_sub, _) in asset_to_ws.items() if is_sub}
        sub_daily = meter_daily[meter_daily["asset_id"].isin(sub_ids) & (meter_daily["usable_windows"] > 0)].copy()
        sub_daily["ws_code"] = sub_daily["asset_id"].map(lambda x: asset_to_ws[x][0])
        ws_daily = sub_daily.groupby(["record_date", "ws_code"], as_index=False)["kwh"].sum()

        f_rows = []
        for r in ws_daily.itertuples(index=False):
            cons = round(float(r.kwh), 3)
            if cons <= 0:
                continue
            ws_id = workshops_seeded[r.ws_code]
            dow = date.fromisoformat(r.record_date).isoweekday()
            is_prod = 1 if (r.ws_code == "F25_UTL" or dow <= 5) else 0
            status = "停产" if not is_prod else "正常"
            f_rows.append((
                plant_id, r.record_date, r.ws_code, ws_id, "E01", cons, "kWh",
                UK_IND_TARIFF_CNY_REF, round(cons * UK_IND_TARIFF_CNY_REF, 2),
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

    # 1. Load daily mean DE-AT-LU day-ahead electricity price (EUR/MWh -> CNY/kWh via fixed ref FX)
    p_df = pd.read_csv(price_csv, usecols=["utc_timestamp", "AT_price_day_ahead"])
    p_df = p_df.dropna(subset=["AT_price_day_ahead"])
    p_df["record_date"] = p_df["utc_timestamp"].str.slice(0, 10)
    p_df = p_df[(p_df["record_date"] >= "2015-10-01") & (p_df["record_date"] <= "2017-05-31")]
    daily_eur_mwh = p_df.groupby("record_date")["AT_price_day_ahead"].mean().to_dict()

    # 2. Stream-read 1-minute cumulative kWh meters for industrial1/2/3 + industrial3 submeters in chunks
    main_cols = [
        "DE_KN_industrial1_grid_import",
        "DE_KN_industrial2_grid_import",
        "DE_KN_industrial3_grid_import",
    ]
    sub_cols = [
        "DE_KN_industrial1_pv_1",
        "DE_KN_industrial2_pv",
        "DE_KN_industrial3_compressor",
        "DE_KN_industrial3_cooling_aggregate",
        "DE_KN_industrial3_cooling_pumps",
        "DE_KN_industrial3_machine_1",
        "DE_KN_industrial3_machine_2",
        "DE_KN_industrial3_machine_3",
        "DE_KN_industrial3_machine_4",
        "DE_KN_industrial3_machine_5",
        "DE_KN_industrial3_ventilation",
        "DE_KN_industrial3_pv_roof",
    ]
    usecols = ["utc_timestamp", *main_cols, *sub_cols]

    # Cumulative energy meters: daily consumption = sum of clean positive 1-min diffs (<= 50 kWh/min cap)
    daily_sum: dict[tuple[str, str], float] = {}
    daily_peak_kw: dict[tuple[str, str], float] = {}
    prev_val: dict[str, float | None] = {c: None for c in main_cols + sub_cols}

    for chunk in pd.read_csv(opsd_csv, usecols=usecols, chunksize=250_000):
        dates = chunk["utc_timestamp"].str.slice(0, 10)
        mask_range = (dates >= "2016-01-01") & (dates <= "2017-03-31")
        if not mask_range.any():
            # Keep last non-null value for continuity across boundaries
            for col in main_cols + sub_cols:
                valid = chunk[col].dropna()
                if len(valid):
                    prev_val[col] = float(valid.iloc[-1])
            continue

        sub_chunk = chunk.loc[mask_range].copy()
        sub_dates = dates.loc[mask_range]
        for col in main_cols + sub_cols:
            s = pd.to_numeric(sub_chunk[col], errors="coerce")
            valid_mask = s.notna()
            if not valid_mask.any():
                continue
            vals = s.to_numpy(dtype=float)
            d_arr = sub_dates.to_numpy()
            # Prepend previous non-null value for first diff
            pv = prev_val[col]
            valid_idx = np.flatnonzero(valid_mask.to_numpy())
            v_clean = vals[valid_idx]
            d_clean = d_arr[valid_idx]
            diffs = np.empty_like(v_clean)
            diffs[0] = (v_clean[0] - pv) if pv is not None else np.nan
            if len(v_clean) > 1:
                diffs[1:] = np.diff(v_clean)
            prev_val[col] = float(v_clean[-1])

            # Filter physically plausible non-negative 1-min increments (reject counter resets & extreme spikes > 25 kWh/min)
            ok = np.isfinite(diffs) & (diffs >= 0.0) & (diffs <= 25.0)
            if not ok.any():
                continue
            df_d = pd.DataFrame({"d": d_clean[ok], "kwh": diffs[ok]})
            agg = df_d.groupby("d")["kwh"].agg(["sum", "max"])
            for day_str, row in agg.iterrows():
                key = (col, day_str)
                daily_sum[key] = daily_sum.get(key, 0.0) + float(row["sum"])
                pk = float(row["max"]) * 60.0
                if pk > daily_peak_kw.get(key, 0.0):
                    daily_peak_kw[key] = pk

    ensure_calendar_range(conn, date(2016, 1, 1), date(2017, 3, 31))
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

        # Register 3 main facility meters + 12 submeters/PV meters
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
            cur.execute(
                """INSERT IGNORE INTO rel_meter_asset (plant_id, meter_id, asset_type, asset_id, allocation_ratio, effective_from, effective_to, is_active)
                   VALUES (%s,%s,'workshop',%s,1.0,'2016-01-01',NULL,1)""",
                (plant_id, m_id, f"{plant_id}-{ws_code}"),
            )

        for col in sub_cols:
            short = col.replace("DE_KN_", "")
            if short.startswith("industrial1"):
                ws_code = "DE_IND1"
            elif short.startswith("industrial2"):
                ws_code = "DE_IND2"
            else:
                ws_code = "DE_IND3"
            is_pv = "_pv" in col
            flow = "generate" if is_pv else "consume"
            eq_id = f"{plant_id}-{short}"
            m_id = f"{plant_id}-M-{short}"
            col_to_meter[col] = (m_id, flow)
            role = "aux" if any(k in col for k in ("compressor", "cooling", "ventilation", "pv")) else "process"
            cur.execute(
                """INSERT IGNORE INTO dim_equipment (equipment_id, plant_id, equipment_code, equipment_name, equipment_type, equipment_role, status)
                   VALUES (%s,%s,%s,%s,%s,%s,'active')""",
                (eq_id, plant_id, short, short, "PV_Array" if is_pv else "Industrial_Machine", role),
            )
            cur.execute(
                """INSERT IGNORE INTO rel_equipment_assignment (plant_id, equipment_id, workshop_id, effective_from, effective_to, is_active, change_reason)
                   VALUES (%s,%s,%s,'2016-01-01',NULL,1,'OPSD 德国厂房实测分表')""",
                (plant_id, eq_id, f"{plant_id}-{ws_code}"),
            )
            cur.execute(
                """INSERT IGNORE INTO dim_meter
                   (meter_id, plant_id, energy_code, parent_meter_id, meter_code, meter_name, meter_level,
                    raw_unit, canonical_unit, unit_conversion_factor, multiplier, flow_direction,
                    is_submeter, include_in_plant_total, status)
                   VALUES (%s,%s,'E01',%s,%s,%s,'equipment','kWh','kWh',1.0,1.0,%s,1,0,'active')""",
                (m_id, plant_id, f"{plant_id}-M-{ws_code}", f"M-{short}", f"{short} 分表", flow),
            )
            cur.execute(
                """INSERT IGNORE INTO rel_meter_asset (plant_id, meter_id, asset_type, asset_id, allocation_ratio, effective_from, effective_to, is_active)
                   VALUES (%s,%s,'equipment',%s,1.0,'2016-01-01',NULL,1)""",
                (plant_id, m_id, eq_id),
            )

        # Write workshop ledger facts from 3 facility grid_import meters + real DE-AT-LU prices + Konstanz temp
        f_rows = []
        for ws_code, _, _, is_cont, col in ws_defs:
            ws_id = f"{plant_id}-{ws_code}"
            for (c, day_str), cons_raw in sorted(daily_sum.items()):
                if c != col or cons_raw <= 0:
                    continue
                cons = round(cons_raw, 3)
                # Real DE-AT-LU wholesale spot EUR/MWh + ~0.10 EUR/kWh German industrial grid/levy reference -> CNY/kWh
                eur_mwh = daily_eur_mwh.get(day_str, 30.0)
                eur_kwh = max(0.02, eur_mwh / 1000.0 + 0.10)
                price_cny = round(eur_kwh * EUR_TO_CNY_REF, 4)
                dow = date.fromisoformat(day_str).isoweekday()
                is_prod = 1 if (is_cont or dow <= 5) else 0
                f_rows.append((
                    plant_id, day_str, ws_code, ws_id, "E01", cons, "kWh",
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

        # Write meter-level daily readings for all 15 OPSD meters
        m_rows = []
        for (col, day_str), cons_raw in sorted(daily_sum.items()):
            if cons_raw < 0:
                continue
            m_id, flow = col_to_meter[col]
            cons = round(cons_raw, 4)
            pk = round(daily_peak_kw.get((col, day_str), 0.0), 3)
            m_rows.append((
                plant_id, m_id, day_str, "E01", cons, 1.0, cons, "kWh", flow, pk, 1, "ok", now_str
            ))
        cur.executemany(
            """INSERT INTO fact_meter_reading_daily
               (plant_id, meter_id, record_date, energy_code, raw_reading_delta, multiplier_applied,
                canonical_consumption, canonical_unit, flow_direction, peak_kw, is_reliable_window, quality_flag, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE canonical_consumption=VALUES(canonical_consumption), peak_kw=VALUES(peak_kw)""",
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
        "price_days_matched": sum(1 for r in f_rows if r[1] in daily_eur_mwh),
        "weather_days_matched": sum(1 for r in f_rows if r[1] in weather),
        "has_production": False,
    }


def ingest_real_hybrid_24(conn, real_root: Path, carbon_factors: dict) -> dict[str, Any]:
    """Ingest Zenodo 15462750 (2024 leap-year hourly industrial steam demand E03 + DE spot tariffs)."""
    plant_id = "REAL_HYBRID_24"
    ws_code = "HYB_STM"
    ws_id = f"{plant_id}-{ws_code}"
    csv_path = real_root / "hybrid_steam_electric_2024" / "data.csv"

    df = pd.read_csv(csv_path)
    df["record_date"] = df["date"].astype(str).str.slice(0, 10)
    df = df[(df["record_date"] >= "2024-01-01") & (df["record_date"] <= "2024-12-31")].copy()
    df["steam_t"] = pd.to_numeric(df["Steam demand (kg/h)"], errors="coerce").fillna(0.0).clip(lower=0.0) / 1000.0
    df["de_eur_kwh"] = (
        pd.to_numeric(df["Spot price DE (EUR/kWh)"], errors="coerce").fillna(0.08)
        + pd.to_numeric(df["Grid tariff DE (EUR/kWh)"], errors="coerce").fillna(0.04)
    ).clip(lower=0.01)
    # Daily steam consumption (t) & equivalent steam cost via real hourly German electric-boiler tariff
    df["hour_cost_cny"] = df["steam_t"] * STEAM_KWH_PER_TON_REF * df["de_eur_kwh"] * EUR_TO_CNY_REF

    daily = (
        df.groupby("record_date", as_index=False)
        .agg(steam_t=("steam_t", "sum"), cost_cny=("hour_cost_cny", "sum"), peak_t_h=("steam_t", "max"))
        .sort_values("record_date")
    )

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
            if st <= 0:
                continue
            cost = round(float(r.cost_cny), 2)
            up = round(cost / st, 4)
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
               ON DUPLICATE KEY UPDATE canonical_consumption=VALUES(canonical_consumption), peak_kw=VALUES(peak_kw)""",
            m_rows,
        )
    conn.commit()
    return {
        "plant_id": plant_id,
        "source_doi": "https://doi.org/10.5281/zenodo.15462750",
        "period": "2024-01-01/2024-12-31",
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
