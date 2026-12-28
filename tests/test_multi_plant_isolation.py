"""Mandatory Cross-Plant Data Leakage Prevention Test Matrix (Phase 2 ISO-01 .. ISO-06).

Covers ALL 6 mandatory isolation scenarios from ``docs/phase2-architecture.md`` Section 8.2
in BOTH:
  1. Offline mode (real in-memory SQLite executing real Phase 2 multi-plant views &
     all 29 scoped Q01-Q29 queries + FastAPI TestClient + multi-plant report builder),
  2. Live MySQL mode (``@pytest.mark.db``) against an isolated temporary database
     bootstrapped from ``infrastructure/mysql/create_table.sql`` + the versioned migrations.

Also includes adversarial security & governance checks for:
  - Tenant existence leaks under ``ENERGY_AUTH_MODE=token``
  - Silent sub-plant scope drops
  - Parameterized multi-plant export (``governance.semantic.export.export_all``)
  - Legacy endpoint auth enforcement under ``ENERGY_AUTH_MODE=token``

Run offline suite:
    python -m pytest -v -p no:cacheprovider tests/test_multi_plant_isolation.py

Run live MySQL suite:
    python -m pytest -v -p no:cacheprovider -m db tests/test_multi_plant_isolation.py
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import csv
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Iterable
import uuid

from fastapi.testclient import TestClient
import pymysql
import pytest

from apps.api import dependencies as deps_mod
from apps.api.dependencies import get_assets_repo
from apps.api.repositories.assets_repo import (
    AssetConflictError,
    AssetNotFoundError,
    AssetValidationError,
    AssetsRepository,
    _UNSET,
    max_overlapping_allocation_ratio,
    validate_identifier as repo_validate_identifier,
)
from apps.api.routers import plants as plants_router_mod
from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, Period
from governance.semantic import catalog as catalog_mod
from governance.semantic import export as export_mod
from governance.semantic import mysql_source
from governance.semantic.catalog import (
    UnsupportedFilter,
    catalog,
    metric as semantic_metric,
    scoped_sql,
)
from governance.metrics.scope_sql import (
    bind_scoped_query,
    meter_consumption_sql,
    plant_ranking_sql,
)
from pipelines.warehouse import import_mysql as im
from apps.report import cli as make_report
from apps.api.app import app
from tools.migrate_db import apply_migrations, discover_migrations, split_sql

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "infrastructure" / "mysql"
MIGRATIONS_DIR = SQL_DIR / "migrations"


# =============================================================================
# Offline Real-SQL Multi-Plant SQLite Warehouse (Executes Current Views & Q01-Q29)
# =============================================================================

class _StddevSampWindow:
    """SQLite aggregate + window function matching MySQL STDDEV_SAMP."""

    def __init__(self) -> None:
        self._vals: list[float] = []

    def step(self, value: Any) -> None:
        if value is not None:
            self._vals.append(float(value))

    def inverse(self, value: Any) -> None:
        if value is not None:
            v = float(value)
            try:
                self._vals.remove(v)
            except ValueError:
                pass

    def value(self) -> float | None:
        n = len(self._vals)
        if n < 2:
            return None
        mean = math.fsum(self._vals) / n
        var = math.fsum((x - mean) ** 2 for x in self._vals) / (n - 1)
        return math.sqrt(max(var, 0.0))

    def finalize(self) -> float | None:
        return self.value()


def _register_mysql_udfs(conn: sqlite3.Connection) -> None:
    conn.create_function("SIN", 1, lambda x: math.sin(float(x)) if x is not None else None)
    conn.create_function("COS", 1, lambda x: math.cos(float(x)) if x is not None else None)
    conn.create_function("PI", 0, lambda: math.pi)
    conn.create_function(
        "SQRT", 1, lambda x: math.sqrt(float(x)) if x is not None and float(x) >= 0 else None
    )
    conn.create_function(
        "POW", 2, lambda a, b: math.pow(float(a), float(b)) if a is not None and b is not None else None
    )
    conn.create_function(
        "DAYOFYEAR", 1, lambda s: date.fromisoformat(str(s)).timetuple().tm_yday if s else None
    )
    conn.create_function(
        "MONTH", 1, lambda s: date.fromisoformat(str(s)).month if s else None
    )
    conn.create_function(
        "GREATEST", -1, lambda *xs: None if any(x is None for x in xs) else max(xs)
    )
    conn.create_function(
        "LEAST", -1, lambda *xs: None if any(x is None for x in xs) else min(xs)
    )
    conn.create_function(
        "PERIOD_DIFF",
        2,
        lambda a, b: None
        if a is None or b is None
        else (int(str(a)[:4]) * 12 + int(str(a)[4:6]))
        - (int(str(b)[:4]) * 12 + int(str(b)[4:6])),
    )
    conn.create_window_function("STDDEV_SAMP", 1, _StddevSampWindow)


def _extract_analytical_views() -> dict[str, str]:
    """Apply view replacements in migration order, as on a fresh MySQL installation."""
    statements = (
        stmt
        for migration in discover_migrations(MIGRATIONS_DIR)
        for stmt in split_sql(migration.path.read_text(encoding="utf-8"))
    )
    views: dict[str, str] = {}
    for stmt in statements:
        m = re.fullmatch(
            r"CREATE\s+OR\s+REPLACE\s+VIEW\s+(\w+)\s+AS\s+(.+)",
            stmt.strip(),
            re.S | re.I,
        )
        if m and m.group(1) in {
            "v_energy_enriched",
            "v_daily_workshop",
            "v_monthly_workshop",
            "v_unit_energy_baseline",
            "v_unit_energy_cusum",
        }:
            views[m.group(1)] = m.group(2)
    assert len(views) == 5
    return views


class MultiPlantSQLiteWarehouse:
    """In-memory SQLite mirror of Phase 2 MySQL schema running the migrated views & Q01-Q29 SQL."""

    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        _register_mysql_udfs(self.conn)
        self._init_schema()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
        self.conn.executescript("""
            CREATE TABLE dim_plant (
                plant_id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL,
                plant_code TEXT NOT NULL UNIQUE,
                plant_name TEXT NOT NULL,
                region TEXT,
                industry_type TEXT,
                timezone TEXT DEFAULT 'Asia/Shanghai',
                status TEXT NOT NULL DEFAULT 'active'
            );
            CREATE TABLE dim_workshop (
                workshop_id TEXT PRIMARY KEY,
                plant_id TEXT NOT NULL,
                workshop_code TEXT NOT NULL,
                workshop_name TEXT NOT NULL,
                process_type TEXT NOT NULL,
                is_continuous INTEGER NOT NULL DEFAULT 0,
                output_unit TEXT NOT NULL,
                area_m2 REAL,
                manager TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                UNIQUE (plant_id, workshop_code)
            );
            CREATE TABLE dim_energy_type (
                energy_code TEXT PRIMARY KEY,
                energy_name TEXT NOT NULL,
                unit TEXT NOT NULL,
                std_coal_factor REAL NOT NULL,
                co2_factor REAL NOT NULL,
                reference_price REAL NOT NULL
            );
            CREATE TABLE dim_energy_factor_version (
                id INTEGER PRIMARY KEY,
                plant_id TEXT NOT NULL,
                energy_code TEXT NOT NULL,
                effective_from TEXT NOT NULL,
                effective_to TEXT,
                std_coal_factor REAL NOT NULL,
                co2_factor REAL NOT NULL,
                reference_price REAL NOT NULL,
                UNIQUE (plant_id, energy_code, effective_from)
            );
            CREATE TABLE dim_calendar (
                calendar_date TEXT PRIMARY KEY,
                year INTEGER NOT NULL,
                quarter INTEGER NOT NULL,
                month INTEGER NOT NULL,
                `year_month` TEXT NOT NULL,
                day_of_week INTEGER NOT NULL,
                weekday_name TEXT NOT NULL,
                is_weekend INTEGER NOT NULL,
                holiday_name TEXT,
                is_holiday INTEGER NOT NULL
            );
            CREATE TABLE fact_energy_consumption (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plant_id TEXT NOT NULL,
                record_date TEXT NOT NULL,
                workshop_code TEXT NOT NULL,
                workshop_id TEXT,
                energy_code TEXT NOT NULL,
                consumption REAL NOT NULL,
                unit TEXT NOT NULL,
                unit_price REAL NOT NULL,
                cost REAL NOT NULL,
                record_status TEXT NOT NULL,
                avg_temperature REAL,
                data_source TEXT,
                is_production_day INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                UNIQUE (plant_id, record_date, workshop_code, energy_code)
            );
            CREATE TABLE fact_production (
                plant_id TEXT NOT NULL,
                record_date TEXT NOT NULL,
                workshop_code TEXT NOT NULL,
                workshop_id TEXT,
                output_qty REAL NOT NULL,
                output_unit TEXT NOT NULL,
                PRIMARY KEY (plant_id, record_date, workshop_code)
            );
            CREATE TABLE dim_meter (
                meter_id TEXT PRIMARY KEY,
                plant_id TEXT NOT NULL,
                energy_code TEXT NOT NULL,
                parent_meter_id TEXT,
                meter_code TEXT NOT NULL,
                meter_name TEXT NOT NULL,
                meter_level TEXT NOT NULL,
                raw_unit TEXT NOT NULL,
                canonical_unit TEXT NOT NULL,
                unit_conversion_factor REAL NOT NULL DEFAULT 1.0,
                multiplier REAL NOT NULL DEFAULT 1.0,
                flow_direction TEXT NOT NULL DEFAULT 'consume',
                is_submeter INTEGER NOT NULL DEFAULT 0,
                include_in_plant_total INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'active',
                UNIQUE (plant_id, meter_code),
                CHECK (NOT (is_submeter = 1 AND include_in_plant_total = 1))
            );
            CREATE TABLE fact_meter_reading_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plant_id TEXT NOT NULL,
                meter_id TEXT NOT NULL,
                record_date TEXT NOT NULL,
                energy_code TEXT NOT NULL,
                raw_reading_delta REAL NOT NULL,
                multiplier_applied REAL NOT NULL DEFAULT 1.0,
                canonical_consumption REAL NOT NULL,
                canonical_unit TEXT NOT NULL,
                flow_direction TEXT NOT NULL DEFAULT 'consume',
                peak_kw REAL,
                is_reliable_window INTEGER NOT NULL DEFAULT 1,
                quality_flag TEXT NOT NULL DEFAULT 'ok',
                UNIQUE (plant_id, meter_id, record_date)
            );
        """)
        self.conn.executemany(
            "INSERT INTO dim_energy_type VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("E01", "电力", "kWh", 0.1229, 0.5703, 0.68),
                ("E02", "天然气", "m³", 1.3300, 2.1622, 3.45),
                ("E03", "蒸汽", "t", 95.7000, 260.0000, 220.00),
                ("E04", "工业水", "m³", 0.2429, 0.3440, 4.10),
                ("E05", "压缩空气", "m³", 0.0400, 0.0000, 0.28),
                ("E06", "柴油", "kg", 1.4571, 3.0959, 7.85),
            ],
        )
        for name, body in _extract_analytical_views().items():
            self.conn.execute(f"CREATE VIEW {name} AS {body}")
        self.conn.commit()

    def seed_calendar(self, start: date, end: date) -> None:
        rows = []
        d = start
        while d <= end:
            is_hol = 1 if (d.month == 5 and d.day in (1, 2)) or (d.month == 10 and d.day in (1, 2)) else 0
            hol_name = "劳动节" if d.month == 5 and is_hol else ("国庆节" if d.month == 10 and is_hol else None)
            rows.append((
                d.isoformat(), d.year, (d.month - 1) // 3 + 1, d.month,
                d.strftime("%Y-%m"), d.isoweekday(), f"周{d.isoweekday()}",
                1 if d.isoweekday() >= 6 else 0, hol_name, is_hol,
            ))
            d += timedelta(days=1)
        self.conn.executemany(
            "INSERT OR IGNORE INTO dim_calendar VALUES (?,?,?,?,?,?,?,?,?,?)", rows
        )
        self.conn.commit()

    def seed_plant(
        self,
        plant_id: str,
        plant_name: str,
        *,
        scale: float,
        spike_day: date | None = None,
        cusum_shift_start: date | None = None,
        dates: list[date],
    ) -> None:
        """Seed a plant with W01 ('熔炼车间'), W02 ('轧制车间'), and W07 ('动力站'/公用工程)."""
        self.conn.execute(
            "INSERT OR REPLACE INTO dim_plant VALUES (?, 'G01', ?, ?, '华东', '离散制造', 'Asia/Shanghai', 'active')",
            (plant_id, plant_id, plant_name),
        )
        workshops = [
            (f"{plant_id}-W01", plant_id, "W01", "熔炼车间", "熔炼", 1, "吨", 4200.0, "张工", "active"),
            (f"{plant_id}-W02", plant_id, "W02", "轧制车间", "轧制", 0, "吨", 3600.0, "李工", "active"),
            (f"{plant_id}-W07", plant_id, "W07", "动力站", "公用工程", 1, "吨蒸汽", 1800.0, "孙工", "active"),
        ]
        self.conn.executemany(
            "INSERT OR REPLACE INTO dim_workshop VALUES (?,?,?,?,?,?,?,?,?,?)", workshops
        )

        energy_rows = []
        prod_rows = []
        for idx, d in enumerate(dates):
            d_str = d.isoformat()
            doy = d.timetuple().tm_yday
            temp = 15.0 + 14.0 * math.sin(2.0 * math.pi * (doy - 105) / 365.0)
            seasonal = 1.0 + 0.12 * math.cos(2.0 * math.pi * doy / 365.0)
            is_prod_w02 = 0 if d.isoweekday() == 7 else 1

            # W01 (continuous): identical workshop_code & workshop_name across P01 & P02,
            # but deliberately distinct scale, anomaly spike, and CUSUM drift per plant.
            qty_w01 = round((80.0 + 30.0 * math.sin(idx * 0.37) + (idx % 7) * 4.0), 3)
            e01_w01 = scale * (900.0 + 42.0 * qty_w01) * seasonal
            e02_w01 = scale * (260.0 + 8.0 * qty_w01) * (1.25 - 0.015 * temp)
            e03_w01 = scale * (2.5 + 0.05 * qty_w01) * (1.2 - 0.01 * temp)
            # Monthly surge (>25% MoM) in March 2025 for P01, May 2025 for P02
            if plant_id == "P01" and d.year == 2025 and d.month == 3:
                e01_w01 *= 1.65
            if plant_id == "P02" and d.year == 2025 and d.month == 5:
                e01_w01 *= 1.85
            # Distinct single-day 2-sigma anomaly spike
            if spike_day is not None and d == spike_day:
                e01_w01 *= 3.8
            # Distinct sustained drift for CUSUM
            if cusum_shift_start is not None and d >= cusum_shift_start:
                e01_w01 *= 1.28

            # W02 (intermittent): shutdown standby energy on Sundays
            qty_w02 = round(50.0 + 12.0 * math.cos(idx * 0.29), 3)
            e01_w02 = scale * (350.0 + (22.0 * qty_w02 if is_prod_w02 else 0.0))
            e04_w02 = scale * (120.0 + (4.0 * qty_w02 if is_prod_w02 else 0.0))
            e05_w02 = scale * (900.0 + (10.0 * qty_w02 if is_prod_w02 else 0.0))
            e06_w02 = scale * (40.0 + (1.5 * qty_w02 if is_prod_w02 else 0.0))

            # W07 (utility): excluded from Q02 and intensity metrics
            qty_w07 = round(100.0 + (idx % 5) * 3.0, 3)
            e01_w07 = scale * 600.0
            e02_w07 = scale * 400.0

            specs = [
                ("W01", "E01", e01_w01, "kWh", 0.68, 1),
                ("W01", "E02", e02_w01, "m³", 3.45, 1),
                ("W01", "E03", e03_w01, "t", 220.0, 1),
                ("W02", "E01", e01_w02, "kWh", 0.68, is_prod_w02),
                ("W02", "E04", e04_w02, "m³", 4.10, is_prod_w02),
                ("W02", "E05", e05_w02, "m³", 0.28, is_prod_w02),
                ("W02", "E06", e06_w02, "kg", 7.85, is_prod_w02),
                ("W07", "E01", e01_w07, "kWh", 0.68, 1),
                ("W07", "E02", e02_w07, "m³", 3.45, 1),
            ]
            for ws_code, e_code, cons, unit, price, is_prod in specs:
                cons_r = round(cons, 3)
                cost_r = round(cons_r * price, 2)
                energy_rows.append((
                    plant_id, d_str, ws_code, f"{plant_id}-{ws_code}", e_code,
                    cons_r, unit, price, cost_r,
                    "正常" if is_prod else "停产", round(temp, 2), "test", is_prod,
                    "2025-12-31 00:00:00", 0,
                ))
            for ws_code, qty, out_unit in (
                ("W01", qty_w01, "吨"),
                ("W02", qty_w02, "吨"),
                ("W07", qty_w07, "吨蒸汽"),
            ):
                prod_rows.append((plant_id, d_str, ws_code, f"{plant_id}-{ws_code}", qty, out_unit))

        self.conn.executemany(
            "INSERT INTO fact_energy_consumption "
            "(plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, unit, "
            "unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            energy_rows,
        )
        self.conn.executemany(
            "INSERT INTO fact_production "
            "(plant_id, record_date, workshop_code, workshop_id, output_qty, output_unit) "
            "VALUES (?,?,?,?,?,?)",
            prod_rows,
        )
        self.conn.commit()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cur = self.conn.execute(sql.replace("%s", "?"), params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def analytical_rows(self, entry: dict[str, Any], sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, str]]:
        cur = self.conn.execute(sql.replace("%s", "?"), params)
        headers = [d[0] for d in cur.description]
        expected = [c["name"] for c in entry["columns"]]
        assert headers == expected, f"{entry['id']} header mismatch: {headers} != {expected}"
        return [
            dict(zip(headers, ["" if v is None else str(v) for v in row]))
            for row in cur.fetchall()
        ]


# =============================================================================
# Faithful Self-Contained In-Memory AssetsRepository for Offline API Matrix
# =============================================================================

def _date_overlaps(a_start: date, a_end: date | None, b_start: date, b_end: date | None) -> bool:
    eff_a = a_end or date(9999, 12, 31)
    eff_b = b_end or date(9999, 12, 31)
    return a_start <= eff_b and b_start <= eff_a


class InMemoryIsolationRepo:
    """Self-contained AssetsRepository double matching production SQL invariants."""

    def __init__(self, active_plants: Iterable[str] = ("P01", "P02")) -> None:
        self.groups: dict[str, dict[str, Any]] = {
            "G01": {"group_id": "G01", "group_name": "默认能源集团", "status": "active", "created_at": "2024-01-01T00:00:00"},
        }
        self.plants: dict[str, dict[str, Any]] = {}
        self.workshops: dict[str, dict[str, Any]] = {}
        self.lines: dict[str, dict[str, Any]] = {}
        self.equipment: dict[str, dict[str, Any]] = {}
        self.assignments: list[dict[str, Any]] = []
        self.meters: dict[str, dict[str, Any]] = {}
        self.bindings: list[dict[str, Any]] = []
        self.audit_logs: list[dict[str, Any]] = []
        self._energy_codes = {"E01", "E02", "E03", "E04", "E05", "E06"}
        self._next_assign_id = 1
        self._next_binding_id = 1

        for pid in active_plants:
            self.plants[pid] = {
                "plant_id": pid, "group_id": "G01", "plant_code": pid,
                "plant_name": f"工厂-{pid}", "region": "华东", "industry_type": "离散制造",
                "timezone": "Asia/Shanghai", "status": "active", "created_at": "2024-01-01T00:00:00",
            }
            for wcode, wname, ptype in (("W01", "熔炼车间", "熔炼"), ("W02", "轧制车间", "轧制")):
                wid = f"{pid}-{wcode}"
                self.workshops[wid] = {
                    "workshop_id": wid, "plant_id": pid, "workshop_code": wcode,
                    "workshop_name": wname, "process_type": ptype, "is_continuous": wcode == "W01",
                    "output_unit": "吨", "area_m2": 3000.0, "manager": "工长", "status": "active",
                }

    def _filter_plant(
        self, rows: list[dict[str, Any]], plant_id: str | None, allowed_plant_ids: Iterable[str] | None
    ) -> list[dict[str, Any]]:
        allowed = set(allowed_plant_ids) if allowed_plant_ids is not None else None
        out = []
        for row in rows:
            pid = row["plant_id"]
            if allowed is not None and pid not in allowed:
                continue
            if plant_id is not None and pid != plant_id:
                continue
            out.append(deepcopy(row))
        return out

    def list_active_plant_ids(self) -> list[str]:
        return sorted(p["plant_id"] for p in self.plants.values() if p["status"] == "active")

    def list_groups(self) -> list[dict[str, Any]]:
        return [deepcopy(self.groups[k]) for k in sorted(self.groups)]

    def create_group(self, *, group_id: str, group_name: str, status: str = "active", actor: str = "system") -> dict[str, Any]:
        if group_id in self.groups:
            raise AssetConflictError(f"集团已存在: {group_id}")
        row = {"group_id": group_id, "group_name": group_name, "status": status, "created_at": "2025-01-01T00:00:00"}
        self.groups[group_id] = row
        return deepcopy(row)

    def list_plants(self, group_id: str | None = None, allowed_plant_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        rows = sorted(
            (p for p in self.plants.values() if group_id is None or p["group_id"] == group_id),
            key=lambda r: r["plant_id"],
        )
        return self._filter_plant(rows, None, allowed_plant_ids)

    def get_plant(self, plant_id: str) -> dict[str, Any] | None:
        return deepcopy(self.plants.get(plant_id))

    def create_plant(self, *, plant_id: str, group_id: str = "G01", plant_code: str | None = None, plant_name: str, **kw: Any) -> dict[str, Any]:
        if group_id not in self.groups:
            raise AssetNotFoundError(f"所属集团不存在: {group_id}")
        code = plant_code or plant_id
        if plant_id in self.plants or any(p["plant_code"] == code for p in self.plants.values()):
            raise AssetConflictError(f"工厂已存在: {plant_id}")
        row = {
            "plant_id": plant_id, "group_id": group_id, "plant_code": code, "plant_name": plant_name,
            "region": kw.get("region"), "industry_type": kw.get("industry_type"),
            "timezone": kw.get("timezone", "Asia/Shanghai"), "status": kw.get("status", "active"),
            "created_at": "2025-01-01T00:00:00",
        }
        self.plants[plant_id] = row
        return deepcopy(row)

    def update_plant(self, plant_id: str, *, actor: str = "system", **kw: Any) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"工厂不存在: {plant_id}")
        self.plants[plant_id].update({k: v for k, v in kw.items() if v is not _UNSET})
        return deepcopy(self.plants[plant_id])

    def list_workshops(self, plant_id: str | None = None, allowed_plant_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        rows = sorted(self.workshops.values(), key=lambda r: (r["plant_id"], r["workshop_code"]))
        return self._filter_plant(rows, plant_id, allowed_plant_ids)

    def get_workshop(self, workshop_id: str) -> dict[str, Any] | None:
        return deepcopy(self.workshops.get(workshop_id))

    def create_workshop(self, *, plant_id: str, workshop_code: str, workshop_name: str, process_type: str, **kw: Any) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"所属工厂不存在: {plant_id}")
        wid = kw.get("workshop_id") or f"{plant_id}-{workshop_code}"
        if wid in self.workshops or any(
            w["plant_id"] == plant_id and w["workshop_code"] == workshop_code for w in self.workshops.values()
        ):
            raise AssetConflictError(f"唯一业务编码冲突: {wid}")
        row = {
            "workshop_id": wid, "plant_id": plant_id, "workshop_code": workshop_code,
            "workshop_name": workshop_name, "process_type": process_type,
            "is_continuous": bool(kw.get("is_continuous", False)),
            "output_unit": kw.get("output_unit", "吨"),
            "area_m2": kw.get("area_m2"), "manager": kw.get("manager"),
            "status": kw.get("status", "active"),
        }
        self.workshops[wid] = row
        return deepcopy(row)

    def update_workshop(self, workshop_id: str, *, actor: str = "system", **kw: Any) -> dict[str, Any]:
        if workshop_id not in self.workshops:
            raise AssetNotFoundError(f"车间不存在: {workshop_id}")
        self.workshops[workshop_id].update({k: v for k, v in kw.items() if v is not _UNSET})
        return deepcopy(self.workshops[workshop_id])

    def list_lines(
        self, plant_id: str | None = None, workshop_id: str | None = None, allowed_plant_ids: Iterable[str] | None = None
    ) -> list[dict[str, Any]]:
        rows = sorted(
            (ln for ln in self.lines.values() if workshop_id is None or ln["workshop_id"] == workshop_id),
            key=lambda r: (r["plant_id"], r["workshop_id"], r["line_code"]),
        )
        return self._filter_plant(rows, plant_id, allowed_plant_ids)

    def get_line(self, line_id: str) -> dict[str, Any] | None:
        return deepcopy(self.lines.get(line_id))

    def create_line(self, *, plant_id: str, workshop_id: str, line_code: str, line_name: str, **kw: Any) -> dict[str, Any]:
        ws = self.workshops.get(workshop_id)
        if ws is None:
            raise AssetNotFoundError(f"所属车间不存在: {workshop_id}")
        if ws["plant_id"] != plant_id:
            raise AssetValidationError(f"跨工厂关联被拒绝: 车间 {workshop_id} 属于 {ws['plant_id']}，而非 {plant_id}")
        lid = kw.get("line_id") or f"{workshop_id}-{line_code}"
        if lid in self.lines or any(
            ln["plant_id"] == plant_id and ln["line_code"] == line_code for ln in self.lines.values()
        ):
            raise AssetConflictError(f"产线编码冲突: {lid}")
        row = {
            "line_id": lid, "plant_id": plant_id, "workshop_id": workshop_id,
            "line_code": line_code, "line_name": line_name, "status": kw.get("status", "active"),
            "created_at": "2025-01-01T00:00:00",
        }
        self.lines[lid] = row
        return deepcopy(row)

    def update_line(self, line_id: str, *, actor: str = "system", **kw: Any) -> dict[str, Any]:
        if line_id not in self.lines:
            raise AssetNotFoundError(f"产线不存在: {line_id}")
        row = self.lines[line_id]
        if kw.get("workshop_id") is not None:
            ws = self.workshops.get(kw["workshop_id"])
            if ws is None:
                raise AssetNotFoundError(f"目标车间不存在: {kw['workshop_id']}")
            if ws["plant_id"] != row["plant_id"]:
                raise AssetValidationError("跨工厂关联被拒绝")
        row.update({k: v for k, v in kw.items() if v is not _UNSET})
        return deepcopy(row)

    def _eq_assignment(self, eq_id: str, as_of: date | None) -> dict[str, Any] | None:
        for a in self.assignments:
            if a["equipment_id"] != eq_id:
                continue
            if as_of is not None:
                eff_from = date.fromisoformat(a["effective_from"])
                eff_to = date.fromisoformat(a["effective_to"]) if a["effective_to"] else None
                if eff_from <= as_of and (eff_to is None or eff_to >= as_of):
                    return a
            elif a["is_active"] and a["effective_to"] is None:
                return a
        return None

    def _enrich_eq(self, eq: dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
        a = self._eq_assignment(eq["equipment_id"], as_of)
        out = deepcopy(eq)
        out["workshop_id"] = a["workshop_id"] if a else None
        out["line_id"] = a["line_id"] if a else None
        out["effective_from"] = a["effective_from"] if a else None
        out["effective_to"] = a["effective_to"] if a else None
        return out

    def list_equipment(
        self,
        plant_id: str | None = None,
        workshop_id: str | None = None,
        as_of_date: date | str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        ref = date.fromisoformat(as_of_date) if isinstance(as_of_date, str) else as_of_date
        rows = [self._enrich_eq(e, ref) for e in sorted(self.equipment.values(), key=lambda r: (r["plant_id"], r["equipment_code"]))]
        if workshop_id is not None:
            rows = [r for r in rows if r["workshop_id"] == workshop_id]
        return self._filter_plant(rows, plant_id, allowed_plant_ids)

    def get_equipment(self, equipment_id: str) -> dict[str, Any] | None:
        eq = self.equipment.get(equipment_id)
        return self._enrich_eq(eq) if eq else None

    def create_equipment(
        self,
        *,
        plant_id: str,
        equipment_code: str,
        equipment_name: str,
        workshop_id: str | None = None,
        line_id: str | None = None,
        effective_from: date | str | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"所属工厂不存在: {plant_id}")
        eid = kw.get("equipment_id") or f"{plant_id}-{equipment_code}"
        if eid in self.equipment or any(
            e["plant_id"] == plant_id and e["equipment_code"] == equipment_code for e in self.equipment.values()
        ):
            raise AssetConflictError(f"设备编码冲突: {eid}")
        if workshop_id is not None:
            ws = self.workshops.get(workshop_id)
            if ws is None:
                raise AssetNotFoundError(f"所属车间不存在: {workshop_id}")
            if ws["plant_id"] != plant_id:
                raise AssetValidationError(f"跨工厂归属被拒绝: 车间 {workshop_id} 属于 {ws['plant_id']}，而非 {plant_id}")
        if line_id is not None:
            ln = self.lines.get(line_id)
            if ln is None:
                raise AssetNotFoundError(f"所属产线不存在: {line_id}")
            if ln["plant_id"] != plant_id or ln["workshop_id"] != workshop_id:
                raise AssetValidationError("产线不属于目标工厂/车间")
        row = {
            "equipment_id": eid, "plant_id": plant_id, "equipment_code": equipment_code,
            "equipment_name": equipment_name, "equipment_type": kw.get("equipment_type", "general"),
            "equipment_role": kw.get("equipment_role", "process"),
            "rated_power_kw": kw.get("rated_power_kw"), "specs_json": kw.get("specs_json"),
            "status": kw.get("status", "active"), "created_at": "2025-01-01T00:00:00",
        }
        self.equipment[eid] = row
        if workshop_id is not None:
            eff = effective_from.isoformat() if isinstance(effective_from, date) else (effective_from or date.today().isoformat())
            self.assignments.append({
                "id": self._next_assign_id, "plant_id": plant_id, "equipment_id": eid,
                "workshop_id": workshop_id, "line_id": line_id,
                "effective_from": eff, "effective_to": None, "is_active": True,
                "change_reason": kw.get("change_reason", "initial_registration"),
                "created_at": "2025-01-01T00:00:00",
            })
            self._next_assign_id += 1
        return self._enrich_eq(row)

    def update_equipment(self, equipment_id: str, *, actor: str = "system", **kw: Any) -> dict[str, Any]:
        if equipment_id not in self.equipment:
            raise AssetNotFoundError(f"设备不存在: {equipment_id}")
        self.equipment[equipment_id].update({k: v for k, v in kw.items() if v is not _UNSET})
        return self._enrich_eq(self.equipment[equipment_id])

    def list_equipment_assignments(self, equipment_id: str) -> list[dict[str, Any]]:
        if equipment_id not in self.equipment:
            raise AssetNotFoundError(f"设备不存在: {equipment_id}")
        rows = [deepcopy(a) for a in self.assignments if a["equipment_id"] == equipment_id]
        rows.sort(key=lambda r: (r["effective_from"], r["id"]))
        return rows

    def assign_equipment(
        self,
        *,
        equipment_id: str,
        workshop_id: str,
        effective_from: date | str,
        line_id: str | None = None,
        effective_to: date | str | None = None,
        change_reason: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        eq = self.equipment.get(equipment_id)
        if eq is None:
            raise AssetNotFoundError(f"设备不存在: {equipment_id}")
        ws = self.workshops.get(workshop_id)
        if ws is None:
            raise AssetNotFoundError(f"目标车间不存在: {workshop_id}")
        if ws["plant_id"] != eq["plant_id"]:
            raise AssetValidationError(
                f"跨工厂调拨被拒绝: 设备 {equipment_id} 属于 {eq['plant_id']}，车间 {workshop_id} 属于 {ws['plant_id']}"
            )
        eff_from = date.fromisoformat(effective_from) if isinstance(effective_from, str) else effective_from
        eff_to = date.fromisoformat(effective_to) if isinstance(effective_to, str) else effective_to
        if eff_to is not None and eff_to < eff_from:
            raise AssetValidationError("effective_to 不能早于 effective_from")

        to_close = None
        for row in self.assignments:
            if row["equipment_id"] != equipment_id:
                continue
            r_from = date.fromisoformat(row["effective_from"])
            r_to = date.fromisoformat(row["effective_to"]) if row["effective_to"] else None
            if row["is_active"] and r_to is None and r_from < eff_from and eff_to is None:
                to_close = row
                continue
            if _date_overlaps(r_from, r_to, eff_from, eff_to):
                raise AssetConflictError("归属区间重叠")

        if to_close is not None:
            to_close["effective_to"] = (eff_from - timedelta(days=1)).isoformat()
            to_close["is_active"] = False

        rec = {
            "id": self._next_assign_id, "plant_id": eq["plant_id"], "equipment_id": equipment_id,
            "workshop_id": workshop_id, "line_id": line_id,
            "effective_from": eff_from.isoformat(),
            "effective_to": eff_to.isoformat() if eff_to else None,
            "is_active": eff_to is None, "change_reason": change_reason,
            "created_at": "2025-01-01T00:00:00",
        }
        self._next_assign_id += 1
        self.assignments.append(rec)
        return deepcopy(rec)

    def list_meters(self, plant_id: str | None = None, allowed_plant_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        rows = sorted(self.meters.values(), key=lambda r: (r["plant_id"], r["meter_code"]))
        return self._filter_plant(rows, plant_id, allowed_plant_ids)

    def get_meter(self, meter_id: str) -> dict[str, Any] | None:
        return deepcopy(self.meters.get(meter_id))

    def _check_meter(self, meter_id: str, plant_id: str, parent_meter_id: str | None, is_submeter: bool, include_in_plant_total: bool) -> None:
        if is_submeter and include_in_plant_total:
            raise AssetValidationError("分表禁止设置 include_in_plant_total=1")
        if parent_meter_id is not None:
            if parent_meter_id == meter_id:
                raise AssetValidationError("表计不能以自身为母表")
            visited = {meter_id}
            curr: str | None = parent_meter_id
            depth = 0
            while curr is not None:
                if curr in visited:
                    raise AssetValidationError("表计拓扑检测到环路")
                visited.add(curr)
                p = self.meters.get(curr)
                if p is None:
                    raise AssetNotFoundError(f"上级母表不存在: {curr}")
                if depth == 0 and p["plant_id"] != plant_id:
                    raise AssetValidationError(
                        f"跨工厂母表被拒绝: 表计 {meter_id} 属于 {plant_id}，母表 {curr} 属于 {p['plant_id']}"
                    )
                curr = p["parent_meter_id"]
                depth += 1

    def create_meter(
        self,
        *,
        plant_id: str,
        energy_code: str,
        meter_code: str,
        meter_name: str,
        meter_level: str,
        raw_unit: str,
        canonical_unit: str,
        parent_meter_id: str | None = None,
        is_submeter: bool = False,
        include_in_plant_total: bool | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"所属工厂不存在: {plant_id}")
        if energy_code not in self._energy_codes:
            raise AssetValidationError(f"未知能源编码: {energy_code}")
        mid = kw.get("meter_id") or f"{plant_id}-{meter_code}"
        if mid in self.meters or any(
            m["plant_id"] == plant_id and m["meter_code"] == meter_code for m in self.meters.values()
        ):
            raise AssetConflictError(f"表计编码冲突: {mid}")
        inc = (not bool(is_submeter)) if include_in_plant_total is None else bool(include_in_plant_total)
        self._check_meter(mid, plant_id, parent_meter_id, bool(is_submeter), inc)
        row = {
            "meter_id": mid, "plant_id": plant_id, "energy_code": energy_code,
            "parent_meter_id": parent_meter_id, "meter_code": meter_code, "meter_name": meter_name,
            "meter_level": meter_level, "raw_unit": raw_unit, "canonical_unit": canonical_unit,
            "unit_conversion_factor": float(kw.get("unit_conversion_factor", 1.0)),
            "multiplier": float(kw.get("multiplier", 1.0)),
            "flow_direction": kw.get("flow_direction", "consume"),
            "is_submeter": bool(is_submeter), "include_in_plant_total": inc,
            "status": kw.get("status", "active"), "created_at": "2025-01-01T00:00:00",
        }
        self.meters[mid] = row
        return deepcopy(row)

    def update_meter(self, meter_id: str, *, actor: str = "system", **kw: Any) -> dict[str, Any]:
        if meter_id not in self.meters:
            raise AssetNotFoundError(f"计量表不存在: {meter_id}")
        row = self.meters[meter_id]
        eff_parent = kw["parent_meter_id"] if "parent_meter_id" in kw else row["parent_meter_id"]
        eff_sub = bool(kw["is_submeter"]) if kw.get("is_submeter") is not None else row["is_submeter"]
        eff_inc = bool(kw["include_in_plant_total"]) if kw.get("include_in_plant_total") is not None else row["include_in_plant_total"]
        self._check_meter(meter_id, row["plant_id"], eff_parent, eff_sub, eff_inc)
        row.update({k: v for k, v in kw.items() if v is not _UNSET})
        return deepcopy(row)

    def list_meter_bindings(self, meter_id: str) -> list[dict[str, Any]]:
        if meter_id not in self.meters:
            raise AssetNotFoundError(f"计量表不存在: {meter_id}")
        return [deepcopy(b) for b in self.bindings if b["meter_id"] == meter_id]

    def _lookup_asset_plant(self, asset_type: str, asset_id: str) -> str | None:
        table = {"plant": self.plants, "workshop": self.workshops, "line": self.lines, "equipment": self.equipment}[asset_type]
        item = table.get(asset_id)
        return item["plant_id"] if item else None

    def create_meter_binding(
        self,
        *,
        meter_id: str,
        asset_type: str,
        asset_id: str,
        effective_from: date | str,
        allocation_ratio: float | Decimal = 1.0,
        effective_to: date | str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        meter = self.meters.get(meter_id)
        if meter is None:
            raise AssetNotFoundError(f"计量表不存在: {meter_id}")
        target_plant = self._lookup_asset_plant(asset_type, asset_id)
        if target_plant is None:
            raise AssetNotFoundError(f"绑定目标资产不存在: {asset_type}:{asset_id}")
        if target_plant != meter["plant_id"]:
            raise AssetValidationError(
                f"跨工厂表计绑定被拒绝: 表计 {meter_id} 属于 {meter['plant_id']}，目标 {asset_type}:{asset_id} 属于 {target_plant}"
            )
        eff_from = date.fromisoformat(effective_from) if isinstance(effective_from, str) else effective_from
        eff_to = date.fromisoformat(effective_to) if isinstance(effective_to, str) else effective_to
        ratio = Decimal(str(allocation_ratio))
        intervals = [(eff_from, eff_to, ratio)]
        for b in self.bindings:
            if b["meter_id"] != meter_id:
                continue
            bf = date.fromisoformat(b["effective_from"])
            bt = date.fromisoformat(b["effective_to"]) if b["effective_to"] else None
            if not _date_overlaps(bf, bt, eff_from, eff_to):
                continue
            if b["asset_type"] == asset_type and b["asset_id"] == asset_id:
                raise AssetConflictError("重复绑定")
            intervals.append((bf, bt, Decimal(str(b["allocation_ratio"]))))
        if max_overlapping_allocation_ratio(intervals) > Decimal("1.000000"):
            raise AssetValidationError("分摊比例超过 1.0")
        rec = {
            "id": self._next_binding_id, "plant_id": meter["plant_id"], "meter_id": meter_id,
            "asset_type": asset_type, "asset_id": asset_id, "allocation_ratio": float(ratio),
            "effective_from": eff_from.isoformat(),
            "effective_to": eff_to.isoformat() if eff_to else None,
            "is_active": eff_to is None or eff_to >= date.today(),
            "created_at": "2025-01-01T00:00:00",
        }
        self._next_binding_id += 1
        self.bindings.append(rec)
        return deepcopy(rec)

    def deactivate_meter_binding(
        self, binding_id: int, *, meter_id: str | None = None, effective_to: date | str | None = None, actor: str = "system"
    ) -> dict[str, Any]:
        rec = next((b for b in self.bindings if b["id"] == binding_id), None)
        if rec is None or (meter_id is not None and rec["meter_id"] != meter_id):
            raise AssetNotFoundError(f"表计绑定记录不存在: {binding_id}")
        end = effective_to.isoformat() if isinstance(effective_to, date) else (effective_to or date.today().isoformat())
        rec["is_active"] = False
        rec["effective_to"] = end
        return deepcopy(rec)

    def get_asset_tree(
        self,
        group_id: str | None = None,
        plant_id: str | None = None,
        as_of_date: date | str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        target = date.fromisoformat(as_of_date) if isinstance(as_of_date, str) else (as_of_date or date.today())
        plants = self.list_plants(group_id=group_id, allowed_plant_ids=allowed_plant_ids)
        if plant_id is not None:
            plants = [p for p in plants if p["plant_id"] == plant_id]
        if not plants:
            return {"as_of_date": target.isoformat(), "groups": []}

        group_nodes = []
        for gid in sorted({p["group_id"] for p in plants}):
            g_node = deepcopy(self.groups[gid])
            g_node["plants"] = []
            for p in [x for x in plants if x["group_id"] == gid]:
                pid = p["plant_id"]
                p_node = deepcopy(p)
                p_eq = self.list_equipment(plant_id=pid, as_of_date=target)
                p_ws = self.list_workshops(plant_id=pid)
                p_ln = self.list_lines(plant_id=pid)
                ws_nodes = []
                for w in p_ws:
                    w_node = deepcopy(w)
                    w_node["lines"] = [
                        {**deepcopy(ln), "equipment": [e for e in p_eq if e["line_id"] == ln["line_id"]], "meters": []}
                        for ln in p_ln if ln["workshop_id"] == w["workshop_id"]
                    ]
                    w_node["equipment"] = [e for e in p_eq if e["workshop_id"] == w["workshop_id"] and not e["line_id"]]
                    w_node["meters"] = []
                    ws_nodes.append(w_node)
                p_node["workshops"] = ws_nodes
                p_node["unassigned_equipment"] = [e for e in p_eq if not e["workshop_id"]]
                p_node["meters"] = []
                p_node["unbound_meters"] = []
                g_node["plants"].append(p_node)
            group_nodes.append(g_node)
        return {"as_of_date": target.isoformat(), "groups": group_nodes}

    def resolve_asset_plants(
        self,
        *,
        workshop_id: str | None = None,
        line_id: str | None = None,
        equipment_id: str | None = None,
        meter_id: str | None = None,
    ) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        if workshop_id is not None:
            w = self.workshops.get(workshop_id)
            out["workshop_id"] = w["plant_id"] if w else None
        if line_id is not None:
            ln = self.lines.get(line_id)
            out["line_id"] = ln["plant_id"] if ln else None
        if equipment_id is not None:
            eq = self.equipment.get(equipment_id)
            out["equipment_id"] = eq["plant_id"] if eq else None
        if meter_id is not None:
            m = self.meters.get(meter_id)
            out["meter_id"] = m["plant_id"] if m else None
        return out


# =============================================================================
# Shared Fixtures
# =============================================================================

@pytest.fixture(scope="module")
def two_plant_warehouses():
    """Build 3 SQLite warehouses: P01-only, P02-only, and combined P01+P02 with identical W01."""
    # Span 2024-01-01..2025-12-31 (2 days/week + dense 2025 H1) so ALL 29 queries (incl. Q06/Q08/Q11/Q12/Q15/Q16/Q17/Q22/Q25/Q26/Q27) have rich rows.
    dates: list[date] = []
    d = date(2024, 1, 1)
    while d <= date(2025, 12, 31):
        # Include all of 2024 Q1-Q4 every 2nd day + full 2025-01-01..2025-06-30 + 2025 H2 every 2nd day
        if date(2025, 1, 1) <= d <= date(2025, 6, 30) or d.day in (1, 2, 5, 10, 15, 20, 25):
            dates.append(d)
        d += timedelta(days=1)

    wh_p01 = MultiPlantSQLiteWarehouse()
    wh_p02 = MultiPlantSQLiteWarehouse()
    wh_both = MultiPlantSQLiteWarehouse()
    for wh in (wh_p01, wh_p02, wh_both):
        wh.seed_calendar(date(2024, 1, 1), date(2025, 12, 31))

    p01_kwargs = dict(
        scale=1.0,
        spike_day=date(2025, 2, 14),
        cusum_shift_start=date(2025, 4, 1),
        dates=dates,
    )
    p02_kwargs = dict(
        scale=7.5,
        spike_day=date(2025, 4, 18),
        cusum_shift_start=date(2025, 5, 15),
        dates=dates,
    )

    wh_p01.seed_plant("P01", "华东示范一厂", **p01_kwargs)
    wh_p02.seed_plant("P02", "华南示范二厂", **p02_kwargs)
    wh_both.seed_plant("P01", "华东示范一厂", **p01_kwargs)
    wh_both.seed_plant("P02", "华南示范二厂", **p02_kwargs)

    # Seed identical meter_code='M-001' + submeters in both P01 & P02 in wh_both
    wh_both.conn.executemany(
        "INSERT INTO dim_meter VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("P01-M-001", "P01", "E01", None, "M-001", "总电表", "plant", "kWh", "kWh", 1.0, 40.0, "consume", 0, 1, "active"),
            ("P01-M-SUB1", "P01", "E01", "P01-M-001", "M-SUB1", "熔炼分表", "workshop", "kWh", "kWh", 1.0, 10.0, "consume", 1, 0, "active"),
            ("P02-M-001", "P02", "E01", None, "M-001", "总电表", "plant", "kWh", "kWh", 1.0, 60.0, "consume", 0, 1, "active"),
            ("P02-M-SUB1", "P02", "E01", "P02-M-001", "M-SUB1", "熔炼分表", "workshop", "kWh", "kWh", 1.0, 20.0, "consume", 1, 0, "active"),
        ],
    )
    wh_both.conn.executemany(
        "INSERT INTO fact_meter_reading_daily "
        "(plant_id, meter_id, record_date, energy_code, raw_reading_delta, multiplier_applied, "
        "canonical_consumption, canonical_unit, flow_direction, peak_kw, is_reliable_window, quality_flag) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            # P01 main meter: 1000 reliable + 9999 unreliable (must be excluded)
            ("P01", "P01-M-001", "2025-03-01", "E01", 25.0, 40.0, 1000.0, "kWh", "consume", 120.0, 1, "ok"),
            ("P01", "P01-M-001", "2025-03-02", "E01", 249.975, 40.0, 9999.0, "kWh", "consume", 900.0, 0, "gap"),
            # P01 submeter: 450 reliable (must NOT be summed into P01 plant total!)
            ("P01", "P01-M-SUB1", "2025-03-01", "E01", 45.0, 10.0, 450.0, "kWh", "consume", 50.0, 1, "ok"),
            # P02 main meter: 8000 reliable
            ("P02", "P02-M-001", "2025-03-01", "E01", 133.3333, 60.0, 8000.0, "kWh", "consume", 500.0, 1, "ok"),
            # P02 submeter: 3200 reliable (must NOT be summed into P02 plant total!)
            ("P02", "P02-M-SUB1", "2025-03-01", "E01", 160.0, 20.0, 3200.0, "kWh", "consume", 200.0, 1, "ok"),
        ],
    )
    wh_both.conn.commit()
    try:
        yield wh_p01, wh_p02, wh_both
    finally:
        wh_p01.close()
        wh_p02.close()
        wh_both.close()


def _bind_sqlite_api(monkeypatch, wh: MultiPlantSQLiteWarehouse, repo: InMemoryIsolationRepo):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.delenv("ENERGY_DEFAULT_PLANT_ID", raising=False)
    monkeypatch.setattr(deps_mod, "get_assets_repo", lambda: repo)
    monkeypatch.setattr(mysql_source, "analytical_rows", wh.analytical_rows)
    monkeypatch.setattr(mysql_source, "query_rows", wh.execute)
    monkeypatch.setattr(plants_router_mod, "query_rows", wh.execute)
    app.dependency_overrides[get_assets_repo] = lambda: repo


# =============================================================================
# ISO-01: Two Plants With Identical workshop_code='W01' & workshop_name='熔炼车间'
# =============================================================================

def _assert_dated_factors(cur):
    """Use a known quantity to catch global factors, duplicate matches and price rewrites."""
    cur.execute("""
        UPDATE fact_energy_consumption SET consumption=1000, unit_price=0.75, cost=750
        WHERE workshop_code='W01' AND record_date BETWEEN '2025-01-01' AND '2025-01-07'
    """)
    cur.execute("""
        INSERT INTO dim_energy_factor_version
            (plant_id, energy_code, effective_from, effective_to, std_coal_factor, co2_factor, reference_price)
        VALUES
            ('P02','E01','2025-01-02','2025-01-05',0.111,0.2174,1.15),
            ('P02','E01','2025-01-03','2025-01-04',0.112,0.0000,0.00),
            ('P02','E01','2025-01-07',NULL,        0.113,0.3100,0.76)
    """)
    cur.execute("""
        SELECT plant_id, energy_code, record_date, std_coal_kgce, co2_kg, reference_price, unit_price, cost
        FROM v_energy_enriched
        WHERE workshop_code='W01' AND record_date BETWEEN '2025-01-01' AND '2025-01-07'
          AND energy_code IN ('E01','E02')
        ORDER BY plant_id, energy_code, record_date
    """)
    rows = cur.fetchall()
    assert len(rows) == 2 * 2 * 7
    default = (122.9, 570.3, 0.68)
    first = (111, 217.4, 1.15)
    overlap = (112, 0, 0)
    electricity = [default, first, overlap, overlap, first, default, (113, 310, 0.76)]
    for plant, code, day, *values in rows:
        if code == "E02":
            expected = (1330, 2162.2, 3.45)
        elif plant == "P01":
            expected = default
        else:
            expected = electricity[int(str(day)[-2:]) - 1]
        assert tuple(map(float, values)) == pytest.approx((*expected, 0.75, 750)), (plant, code, day)


def test_plant_energy_factors_use_one_active_version_per_reading():
    # This scenario rewrites readings. Keep the shared cross-plant fixtures immutable.
    dates = [date(2025, 1, day) for day in range(1, 8)]
    with closing(MultiPlantSQLiteWarehouse()) as wh:
        wh.seed_calendar(dates[0], dates[-1])
        for plant_id in ("P01", "P02"):
            wh.seed_plant(plant_id, plant_id, scale=1.0, dates=dates)
        _assert_dated_factors(wh.conn.cursor())


@pytest.mark.db
def test_live_plant_energy_factors_use_one_active_version_per_reading(isolated_multi_plant_mysql):
    conn, _, _ = isolated_multi_plant_mysql
    with conn.cursor() as cur:
        _assert_dated_factors(cur)


def test_iso01_sql_views_baseline_cusum_and_all_29_queries_zero_cross_plant_leakage(two_plant_warehouses):
    """P01 & P02 both have W01 ('熔炼车间'); every migrated view and Q01-Q29 must match single-plant truth."""
    wh_p01, wh_p02, wh_both = two_plant_warehouses

    # 1) Directly verify the current SQL views (v_unit_energy_baseline & v_unit_energy_cusum)
    #    never mix regression coefficients or CUSUM windows between P01 and P02!
    for view_name in ("v_energy_enriched", "v_daily_workshop", "v_monthly_workshop",
                      "v_unit_energy_baseline", "v_unit_energy_cusum"):
        for pid, solo_wh in (("P01", wh_p01), ("P02", wh_p02)):
            solo_rows = solo_wh.execute(f"SELECT * FROM {view_name} WHERE plant_id = %s", (pid,))
            both_rows = wh_both.execute(f"SELECT * FROM {view_name} WHERE plant_id = %s", (pid,))
            assert len(solo_rows) > 0, f"{view_name} empty for {pid}"
            assert len(both_rows) == len(solo_rows), f"{view_name} row count drift for {pid}"
            for r_solo, r_both in zip(solo_rows, both_rows):
                assert r_both.keys() == r_solo.keys()
                for k in r_solo:
                    if isinstance(r_solo[k], float):
                        assert r_both[k] == pytest.approx(r_solo[k], rel=1e-9, abs=1e-9), (
                            f"{view_name}.{k} drifted for {pid}"
                        )
                    else:
                        assert r_both[k] == r_solo[k], f"{view_name}.{k} mismatch for {pid}"

    # 2) Verify ALL 29 canonical queries Q01-Q29 via governance.metrics.scope_sql.bind_scoped_query
    cfg = catalog()
    for pid, solo_wh in (("P01", wh_p01), ("P02", wh_p02)):
        ctx = AnalysisContext(plant_id=pid)
        sql_map = scoped_sql(context=ctx)
        for entry in cfg["queries"]:
            name = entry["artifact"][:-4]
            stmt, params = sql_map[name]
            assert pid not in stmt, f"{entry['id']} interpolated plant_id literal"
            solo_rows = solo_wh.analytical_rows(entry, stmt, params)
            both_rows = wh_both.analytical_rows(entry, stmt, params)
            assert both_rows == solo_rows, f"{entry['id']} leaked cross-plant data for {pid}"

    # Verify P01 vs P02 W01 totals are genuinely distinct (approx 7.5x scale ratio)
    p01_q01 = wh_both.execute(*scoped_sql(context=AnalysisContext(plant_id="P01"))["Q01_能源消费总览"])[0]
    p02_q01 = wh_both.execute(*scoped_sql(context=AnalysisContext(plant_id="P02"))["Q01_能源消费总览"])[0]
    assert p02_q01["综合能耗_tce"] > p01_q01["综合能耗_tce"] * 6.0


def test_iso01_api_endpoints_and_offline_report_zero_cross_plant_leakage(two_plant_warehouses, monkeypatch):
    """Verify /metrics, /anomalies, /report-summary, /semantic/* and offline report isolate P01 vs P02."""
    wh_p01, wh_p02, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    _bind_sqlite_api(monkeypatch, wh_both, repo)

    try:
        with TestClient(app) as client:
            # /api/v1/metrics for identical workshop_code='W01' in P01 vs P02
            m_p01 = client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_code": "W01"})
            m_p02 = client.get("/api/v1/metrics", params={"plant_id": "P02", "workshop_code": "W01"})
            assert m_p01.status_code == 200 and m_p02.status_code == 200
            assert m_p01.json()["context"]["plant_id"] == "P01"
            assert m_p02.json()["context"]["plant_id"] == "P02"
            assert m_p02.json()["tce"] > m_p01.json()["tce"] * 6.0

            # /api/v1/anomalies: P01 spiked on 2025-02-14, P02 spiked on 2025-04-18
            a_p01 = client.get("/api/v1/anomalies", params={"plant_id": "P01"}).json()
            a_p02 = client.get("/api/v1/anomalies", params={"plant_id": "P02"}).json()
            p01_day_dates = {i["event_date"] for i in a_p01["items"] if i["period"] == "day"}
            p02_day_dates = {i["event_date"] for i in a_p02["items"] if i["period"] == "day"}
            assert "2025-02-14" in p01_day_dates and "2025-04-18" not in p01_day_dates
            assert "2025-04-18" in p02_day_dates and "2025-02-14" not in p02_day_dates

            # /api/v1/report-summary
            r_p01 = client.get("/api/v1/report-summary", params={"plant_id": "P01"}).json()
            r_p02 = client.get("/api/v1/report-summary", params={"plant_id": "P02"}).json()
            assert r_p01["context"]["plant_id"] == "P01"
            assert r_p02["context"]["plant_id"] == "P02"
            assert r_p02["totals"]["tce"] > r_p01["totals"]["tce"] * 6.0

            # /api/v1/semantic/queries/Q03 & /api/v1/semantic/metrics/electricity_kwh
            q03_p01 = client.get("/api/v1/semantic/queries/Q03", params={"plant_id": "P01"}).json()
            q03_p02 = client.get("/api/v1/semantic/queries/Q03", params={"plant_id": "P02"}).json()
            assert len(q03_p01["rows"]) == 3 and len(q03_p02["rows"]) == 3
            assert float(q03_p02["rows"][0]["综合能耗_tce"]) > float(q03_p01["rows"][0]["综合能耗_tce"]) * 6.0

            e_p01 = client.get("/api/v1/semantic/metrics/electricity_kwh", params={"plant_id": "P01", "workshop_code": "W01"}).json()
            e_p02 = client.get("/api/v1/semantic/metrics/electricity_kwh", params={"plant_id": "P02", "workshop_code": "W01"}).json()
            assert e_p02["value"] > e_p01["value"] * 6.0

            # Offline multi-plant report assembly & rendering (P01 vs P02)
            rep_p01 = make_report.build(context=AnalysisContext(plant_id="P01"))
            rep_p02 = make_report.build(context=AnalysisContext(plant_id="P02"))
            assert rep_p01["scope"] == {"plant_id": "P01"}
            assert rep_p02["scope"] == {"plant_id": "P02"}
            assert rep_p02["totals"]["tce"] > rep_p01["totals"]["tce"] * 6.0
            assert rep_p02["recent_evidence"] == {"available": False}
            html_p02 = make_report.render(rep_p02)
            assert '"scope":{"plant_id":"P02"}' in html_p02
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_iso01_export_all_with_plant_id_executes_parameterized_sql(two_plant_warehouses, tmp_path):
    """[ADVERSARIAL / BUG CATCHER] export_all(context=AnalysisContext(plant_id='P02')) must bind %s params & persist plant_id."""
    _, _, wh_both = two_plant_warehouses

    class _StrictMySQLCursor:
        def __init__(self) -> None:
            self.description: list[tuple[Any, ...]] = []
            self._rows: list[tuple[Any, ...]] = []

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql: str, params: Any = None) -> None:
            upper = sql.strip().upper()
            if upper.startswith(("SET TRANSACTION", "START TRANSACTION")):
                return
            if "%s" in sql and not params:
                raise pymysql.err.ProgrammingError(
                    1064, "Unbound %s placeholder passed to cursor.execute without params"
                )
            cur = wh_both.conn.execute(sql.replace("%s", "?"), tuple(params or ()))
            self.description = cur.description or []
            self._rows = cur.fetchall()

        def fetchall(self):
            return self._rows

    class _StrictMySQLConn:
        def cursor(self):
            return _StrictMySQLCursor()

        def rollback(self):
            pass

    out_dir = tmp_path / "p02_export"
    ctx_p02 = AnalysisContext(plant_id="P02")
    manifest = export_mod.export_all(_StrictMySQLConn(), out_dir, context=ctx_p02)
    assert manifest.get("plant_id") == "P02" or manifest.get("analysis_context", {}).get("plant_id") == "P02"
    assert (out_dir / "Q01_能源消费总览.csv").is_file()


# =============================================================================
# ISO-02: Identical equipment_code='EQ-001' & meter_code='M-001' Across Plants
# =============================================================================

def test_iso02_identical_equipment_and_meter_codes_across_plants(two_plant_warehouses, monkeypatch):
    """P01 and P02 both register EQ-001 and M-001 with independent CRUD, assignments, bindings & metrics."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    _bind_sqlite_api(monkeypatch, wh_both, repo)

    try:
        with TestClient(app) as client:
            for pid, power in (("P01", 500.0), ("P02", 1200.0)):
                r_eq = client.post("/api/v1/assets/equipment", json={
                    "plant_id": pid, "equipment_code": "EQ-001", "equipment_name": f"{pid}-主电炉",
                    "equipment_type": "furnace", "rated_power_kw": power,
                    "workshop_id": f"{pid}-W01", "effective_from": "2025-01-01",
                })
                assert r_eq.status_code == 201
                assert r_eq.json()["equipment_id"] == f"{pid}-EQ-001"

                r_m = client.post("/api/v1/assets/meters", json={
                    "plant_id": pid, "energy_code": "E01", "meter_code": "M-001",
                    "meter_name": f"{pid}-总电表", "meter_level": "plant",
                    "raw_unit": "kWh", "canonical_unit": "kWh",
                    "multiplier": 40.0 if pid == "P01" else 60.0,
                    "is_submeter": False, "include_in_plant_total": True,
                })
                assert r_m.status_code == 201
                assert r_m.json()["meter_id"] == f"{pid}-M-001"

                r_b = client.post(f"/api/v1/assets/meters/{pid}-M-001/bindings", json={
                    "asset_type": "equipment", "asset_id": f"{pid}-EQ-001",
                    "effective_from": "2025-01-01", "allocation_ratio": 1.0,
                })
                assert r_b.status_code == 201

            # Update P01-EQ-001 must not affect P02-EQ-001
            assert client.patch("/api/v1/assets/equipment/P01-EQ-001", json={"rated_power_kw": 555.0}).status_code == 200
            p01_eq = client.get("/api/v1/assets/equipment", params={"plant_id": "P01"}).json()["items"]
            p02_eq = client.get("/api/v1/assets/equipment", params={"plant_id": "P02"}).json()["items"]
            assert [(e["equipment_id"], e["rated_power_kw"]) for e in p01_eq] == [("P01-EQ-001", 555.0)]
            assert [(e["equipment_id"], e["rated_power_kw"]) for e in p02_eq] == [("P02-EQ-001", 1200.0)]

            # Independent assignment histories
            assert client.post("/api/v1/assets/equipment/P01-EQ-001/assignments", json={
                "workshop_id": "P01-W02", "effective_from": "2025-07-01", "change_reason": "P01调拨",
            }).status_code == 201
            assert len(client.get("/api/v1/assets/equipment/P01-EQ-001/assignments").json()["items"]) == 2
            assert len(client.get("/api/v1/assets/equipment/P02-EQ-001/assignments").json()["items"]) == 1

            # Independent meter metrics for P01-M-001 (1000 kWh) vs P02-M-001 (8000 kWh)
            m1 = client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
                "plant_id": "P01", "meter_id": "P01-M-001",
            }).json()
            m2 = client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
                "plant_id": "P02", "meter_id": "P02-M-001",
            }).json()
            assert m1["value"] == pytest.approx(1000.0) and m1["row_count"] == 1
            assert m2["value"] == pytest.approx(8000.0) and m2["row_count"] == 1
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


# =============================================================================
# ISO-03: Decision 1A — Missing plant_id in Multi-Plant & Single Non-P01 DB
# =============================================================================

def test_iso03_decision_1a_multi_plant_and_single_non_p01_enforcement(two_plant_warehouses, monkeypatch):
    """Multi-plant DB & single non-P01 DB reject missing plant_id with HTTP 422; env default resolves cleanly."""
    _, _, wh_both = two_plant_warehouses
    plant_scoped_endpoints = (
        "/api/v1/metrics",
        "/api/v1/anomalies",
        "/api/v1/report-summary",
        "/api/v1/semantic/catalog",
        "/api/v1/semantic/queries/Q01",
        "/api/v1/semantic/metrics/total_energy_tce",
        "/api/v1/semantic/definitions",
        "/api/v1/semantic/definitions/total_energy_tce",
    )

    try:
        # 1) Multi-plant DB (P01 + P02), no plant_id, no ENERGY_DEFAULT_PLANT_ID -> HTTP 422
        _bind_sqlite_api(monkeypatch, wh_both, InMemoryIsolationRepo(["P01", "P02"]))
        with TestClient(app) as client:
            for path in plant_scoped_endpoints:
                assert client.get(path).status_code == 422, f"Expected 422 on {path} in multi-plant DB"

        # 2) Single non-P01 plant (ONLY P02), no plant_id, no env -> MUST be HTTP 422 (no first-row inference!)
        _bind_sqlite_api(monkeypatch, wh_both, InMemoryIsolationRepo(["P02"]))
        with TestClient(app) as client:
            for path in plant_scoped_endpoints:
                assert client.get(path).status_code == 422, f"Expected 422 on {path} when sole plant is P02"

            # 3) Explicit ENERGY_DEFAULT_PLANT_ID=P02 -> resolves cleanly to P02
            monkeypatch.setenv("ENERGY_DEFAULT_PLANT_ID", "P02")
            r_metrics = client.get("/api/v1/metrics")
            assert r_metrics.status_code == 200
            assert r_metrics.json()["context"]["plant_id"] == "P02"
            r_q01 = client.get("/api/v1/semantic/queries/Q01")
            assert r_q01.status_code == 200
            monkeypatch.delenv("ENERGY_DEFAULT_PLANT_ID", raising=False)

        # 4) Single stable P01 plant -> defaults cleanly to P01
        _bind_sqlite_api(monkeypatch, wh_both, InMemoryIsolationRepo(["P01"]))
        with TestClient(app) as client:
            r_p01 = client.get("/api/v1/metrics")
            assert r_p01.status_code == 200
            assert r_p01.json()["context"]["plant_id"] == "P01"
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


# =============================================================================
# ISO-04: SQLi / Invalid / Nonexistent / Unauthorized plant_id & Existence Leaks
# =============================================================================

@pytest.mark.parametrize("bad_plant_id", [
    "P01' OR '1'='1",
    "P01; DROP TABLE dim_plant",
    "../P01",
    "",
    "   ",
    "-P01",
])
def test_iso04_sqli_and_invalid_plant_id_rejected_422(two_plant_warehouses, monkeypatch, bad_plant_id):
    _, _, wh_both = two_plant_warehouses
    _bind_sqlite_api(monkeypatch, wh_both, InMemoryIsolationRepo(["P01", "P02"]))
    try:
        with TestClient(app) as client:
            for path in (
                "/api/v1/metrics",
                "/api/v1/anomalies",
                "/api/v1/report-summary",
                "/api/v1/semantic/queries/Q01",
                "/api/v1/semantic/metrics/total_energy_tce",
                "/api/v1/assets/tree",
                "/api/v1/assets/workshops",
            ):
                resp = client.get(path, params={"plant_id": bad_plant_id})
                assert resp.status_code == 422, f"{path} accepted invalid plant_id={bad_plant_id!r}"
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_iso04_auth_rbac_401_403_404_and_plant_level_no_existence_leak(two_plant_warehouses, monkeypatch):
    """Verify 401/403/404 boundaries and zero plant existence leak under ENERGY_AUTH_MODE=token."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    _bind_sqlite_api(monkeypatch, wh_both, repo)
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "tok-admin": {"subject": "grp", "role": "group_admin", "allowed_plant_ids": None},
        "tok-p01-admin": {"subject": "p1adm", "role": "plant_admin", "allowed_plant_ids": ["P01"]},
        "tok-p01-viewer": {"subject": "p1view", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
    }))
    hdr_grp = {"Authorization": "Bearer tok-admin"}
    hdr_p01_view = {"Authorization": "Bearer tok-p01-viewer"}

    try:
        with TestClient(app) as client:
            # Missing / bad token -> 401
            assert client.get("/api/v1/metrics", params={"plant_id": "P01"}).status_code == 401
            assert client.get("/api/v1/metrics", params={"plant_id": "P01"}, headers={"Authorization": "Bearer bogus"}).status_code == 401
            assert client.get("/api/v1/assets/plants", headers={"X-API-Token": "bogus"}).status_code == 401

            # Authorized nonexistent plant P99 -> 404
            assert client.get("/api/v1/metrics", params={"plant_id": "P99"}, headers=hdr_grp).status_code == 404
            assert client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P99"}, headers=hdr_grp).status_code == 404

            # Unauthorized P02 (exists) vs P99 (missing) under P01-only token -> IDENTICAL 403
            for path in (
                "/api/v1/metrics",
                "/api/v1/anomalies",
                "/api/v1/report-summary",
                "/api/v1/semantic/queries/Q01",
                "/api/v1/semantic/metrics/total_energy_tce",
                "/api/v1/assets/tree",
                "/api/v1/assets/workshops",
            ):
                r_p02 = client.get(path, params={"plant_id": "P02"}, headers=hdr_p01_view)
                r_p99 = client.get(path, params={"plant_id": "P99"}, headers=hdr_p01_view)
                assert r_p02.status_code == 403 and r_p99.status_code == 403, path
                assert r_p02.json()["detail"] == r_p99.json()["detail"] == "无权访问目标工厂数据"

            # plant_viewer write attempts -> 403
            assert client.post("/api/v1/assets/workshops", headers=hdr_p01_view, json={
                "plant_id": "P01", "workshop_code": "W09", "workshop_name": "非法写", "process_type": "熔炼",
            }).status_code == 403
            assert client.patch("/api/v1/assets/plants/P01", headers=hdr_p01_view, json={"plant_name": "非法改"}).status_code == 403
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_iso04_child_asset_endpoints_no_existence_leak_under_token_auth(two_plant_warehouses, monkeypatch):
    """[ADVERSARIAL / BUG CATCHER] Child-asset endpoints must NOT distinguish foreign existing ID (403) vs nonexistent ID (404/200)."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    repo.create_equipment(plant_id="P02", equipment_code="EQ-001", equipment_name="P02炉", workshop_id="P02-W01", effective_from="2025-01-01")
    repo.create_meter(plant_id="P02", energy_code="E01", meter_code="M-001", meter_name="P02表", meter_level="plant", raw_unit="kWh", canonical_unit="kWh")
    _bind_sqlite_api(monkeypatch, wh_both, repo)
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "tok-p01-admin": {"subject": "p1adm", "role": "plant_admin", "allowed_plant_ids": ["P01"]},
        "tok-p01-viewer": {"subject": "p1view", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
    }))
    hdr_adm = {"Authorization": "Bearer tok-p01-admin"}
    hdr_view = {"Authorization": "Bearer tok-p01-viewer"}

    try:
        with TestClient(app) as client:
            # 1) GET /equipment/{id}/assignments: existing P02-EQ-001 vs nonexistent P02-EQ-999
            r_eq_exist = client.get("/api/v1/assets/equipment/P02-EQ-001/assignments", headers=hdr_view)
            r_eq_miss = client.get("/api/v1/assets/equipment/P02-EQ-999/assignments", headers=hdr_view)
            assert r_eq_exist.status_code == r_eq_miss.status_code == 403
            assert r_eq_exist.json()["detail"] == r_eq_miss.json()["detail"]

            # 2) PATCH /workshops/{id}: existing P02-W01 vs nonexistent P02-W99
            r_ws_exist = client.patch("/api/v1/assets/workshops/P02-W01", json={"manager": "x"}, headers=hdr_adm)
            r_ws_miss = client.patch("/api/v1/assets/workshops/P02-W99", json={"manager": "x"}, headers=hdr_adm)
            assert r_ws_exist.status_code == r_ws_miss.status_code == 403
            assert r_ws_exist.json()["detail"] == r_ws_miss.json()["detail"]

            # 3) GET /meters/{id}/bindings: existing P02-M-001 vs nonexistent P02-M-999
            r_m_exist = client.get("/api/v1/assets/meters/P02-M-001/bindings", headers=hdr_view)
            r_m_miss = client.get("/api/v1/assets/meters/P02-M-999/bindings", headers=hdr_view)
            assert r_m_exist.status_code == r_m_miss.status_code == 403

            # 4) GET /lines?workshop_id=... & GET /equipment?workshop_id=...: P02-W01 vs P02-W99
            r_ln_exist = client.get("/api/v1/assets/lines", params={"workshop_id": "P02-W01"}, headers=hdr_view)
            r_ln_miss = client.get("/api/v1/assets/lines", params={"workshop_id": "P02-W99"}, headers=hdr_view)
            assert r_ln_exist.status_code == r_ln_miss.status_code
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_iso04_cross_plant_asset_scope_detail_no_existence_leak(two_plant_warehouses, monkeypatch):
    """[ADVERSARIAL / BUG CATCHER] Cross-plant workshop_id error detail must NOT leak foreign plant_id or existence."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    _bind_sqlite_api(monkeypatch, wh_both, repo)
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "tok-p01-viewer": {"subject": "p1view", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
    }))
    hdr = {"Authorization": "Bearer tok-p01-viewer"}

    try:
        with TestClient(app) as client:
            r_exist = client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_id": "P02-W01"}, headers=hdr)
            r_miss = client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_id": "P02-W99"}, headers=hdr)
            assert r_exist.status_code == 422 and r_miss.status_code == 422
            assert "P02" not in r_exist.json()["detail"]
            assert r_exist.json()["detail"] == r_miss.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_iso04_legacy_endpoints_enforce_token_auth(two_plant_warehouses, monkeypatch, tmp_path):
    """[ADVERSARIAL / BUG CATCHER] Diagnostics, documents, and pipeline routes must enforce ENERGY_AUTH_MODE=token."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01"])
    _bind_sqlite_api(monkeypatch, wh_both, repo)
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_DB", str(tmp_path / "feedback.sqlite3"))
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "tok-admin": {"subject": "grp", "role": "group_admin", "allowed_plant_ids": None},
    }))
    hdr_grp = {"Authorization": "Bearer tok-admin"}

    try:
        with TestClient(app) as client:
            # Unauthenticated calls must ALL return 401 under ENERGY_AUTH_MODE=token
            assert client.post("/api/v1/diagnostics/ask", json={"question": "总能耗"}).status_code == 401
            assert client.get("/api/v1/pipeline").status_code == 401
            assert client.get("/api/v1/documents/1").status_code == 401
            assert client.post("/api/v1/documents", params={"filename": "a.json"}, content=b"{}").status_code == 401
            # Authenticated group_admin calling GET /api/v1/diagnostics must NOT fail with 401!
            r_diag = client.get("/api/v1/diagnostics", headers=hdr_grp)
            assert r_diag.status_code != 401
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


# =============================================================================
# ISO-05: Cross-Plant Query & Binding Rejection
# =============================================================================

def test_iso05_cross_plant_queries_assignments_bindings_and_parent_meter_rejected(two_plant_warehouses, monkeypatch):
    """All cross-plant query scopes, bindings, reassignments, and parent-meter links return HTTP 422."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    repo.create_equipment(plant_id="P01", equipment_code="EQ-001", equipment_name="P01炉", workshop_id="P01-W01", effective_from="2025-01-01")
    repo.create_equipment(plant_id="P02", equipment_code="EQ-001", equipment_name="P02炉", workshop_id="P02-W01", effective_from="2025-01-01")
    repo.create_meter(plant_id="P01", energy_code="E01", meter_code="M-001", meter_name="P01总表", meter_level="plant", raw_unit="kWh", canonical_unit="kWh")
    repo.create_meter(plant_id="P02", energy_code="E01", meter_code="M-001", meter_name="P02总表", meter_level="plant", raw_unit="kWh", canonical_unit="kWh")
    _bind_sqlite_api(monkeypatch, wh_both, repo)

    try:
        with TestClient(app) as client:
            # 1) Cross-plant query scope: plant_id=P01 + P02 workshop/equipment/meter -> 422
            assert client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422
            assert client.get("/api/v1/anomalies", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422
            assert client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422
            assert client.get("/api/v1/semantic/metrics/total_energy_tce", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422
            assert client.get("/api/v1/semantic/metrics/total_energy_tce", params={"plant_id": "P01", "equipment_id": "P02-EQ-001"}).status_code == 422
            assert client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={"plant_id": "P01", "meter_id": "P02-M-001"}).status_code == 422

            # 2) Binding P01 meter to P02 equipment -> 422
            assert client.post("/api/v1/assets/meters/P01-M-001/bindings", json={
                "asset_type": "equipment", "asset_id": "P02-EQ-001", "effective_from": "2025-01-01",
            }).status_code == 422
            assert client.get("/api/v1/assets/meters/P01-M-001/bindings").json()["total"] == 0

            # 3) Reassigning P01 equipment to P02 workshop -> 422
            assert client.post("/api/v1/assets/equipment/P01-EQ-001/assignments", json={
                "workshop_id": "P02-W01", "effective_from": "2025-07-01",
            }).status_code == 422
            assert len(client.get("/api/v1/assets/equipment/P01-EQ-001/assignments").json()["items"]) == 1

            # 4) Setting P01 meter's parent_meter_id to P02 meter (PATCH & POST) -> 422
            assert client.patch("/api/v1/assets/meters/P01-M-001", json={"parent_meter_id": "P02-M-001"}).status_code == 422
            assert client.post("/api/v1/assets/meters", json={
                "plant_id": "P01", "energy_code": "E01", "meter_code": "M-SUB-BAD",
                "meter_name": "跨厂分表", "meter_level": "workshop",
                "raw_unit": "kWh", "canonical_unit": "kWh",
                "parent_meter_id": "P02-M-001", "is_submeter": True, "include_in_plant_total": False,
            }).status_code == 422

            # 5) Creating P01 line under P02 workshop -> 422
            assert client.post("/api/v1/assets/lines", json={
                "plant_id": "P01", "workshop_id": "P02-W01", "line_code": "L01", "line_name": "跨厂产线",
            }).status_code == 422
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_iso05_unsupported_sub_plant_scope_not_silently_dropped(two_plant_warehouses, monkeypatch):
    """[ADVERSARIAL / BUG CATCHER] Passing equipment_id/line_id/workshop_id to queries/metrics that cannot filter by it must return 422, never silent whole-plant totals."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    repo.create_equipment(plant_id="P01", equipment_code="EQ-001", equipment_name="P01炉", workshop_id="P01-W01", effective_from="2025-01-01")
    _bind_sqlite_api(monkeypatch, wh_both, repo)

    try:
        with TestClient(app) as client:
            # 1) workshop-grain total_energy_tce cannot drill down to equipment_id -> must NOT return whole-plant total!
            r_eq = client.get("/api/v1/semantic/metrics/total_energy_tce", params={
                "plant_id": "P01", "equipment_id": "P01-EQ-001",
            })
            assert r_eq.status_code == 422

            # 2) meter_consumption_canonical with workshop_id in MySQL mode must reject (consistent with CSV mode)
            r_m_ws = client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
                "plant_id": "P01", "workshop_id": "P01-W01",
            })
            assert r_m_ws.status_code == 422

            # 3) Factory-level Q01 with workshop_id must reject instead of silently returning whole-plant Q01
            r_q01_ws = client.get("/api/v1/semantic/queries/Q01", params={
                "plant_id": "P01", "workshop_id": "P01-W01",
            })
            assert r_q01_ws.status_code == 422
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


# =============================================================================
# ISO-06: Same-Period Cross-Plant Ranking, Mid-Period SCD-2 Transfer & Submeters
# =============================================================================

def test_iso06_same_period_ranking_recomputation_and_auth_filtering(two_plant_warehouses, monkeypatch):
    """Same-period /api/v1/plants/ranking matches manual fact-table recomputation and enforces token plant filter."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    _bind_sqlite_api(monkeypatch, wh_both, repo)
    period_str = "2025-01-01/2025-06-30"

    # Manual ground-truth recomputation directly from fact_energy_consumption
    expected: dict[str, dict[str, float]] = {}
    for pid in ("P01", "P02"):
        row = wh_both.execute(
            "SELECT ROUND(SUM(std_coal_kgce) / 1000.0, 4) AS tce, "
            "       ROUND(SUM(cost), 2) AS cost_yuan, "
            "       ROUND(SUM(co2_kg) / 1000.0, 3) AS co2_t "
            "FROM v_energy_enriched "
            "WHERE plant_id = %s AND record_date BETWEEN %s AND %s",
            (pid, "2025-01-01", "2025-06-30"),
        )[0]
        expected[pid] = {k: float(row[k]) for k in ("tce", "cost_yuan", "co2_t")}

    try:
        with TestClient(app) as client:
            r_all = client.get("/api/v1/plants/ranking", params={"analysis_period": period_str, "metric": "tce"})
            assert r_all.status_code == 200
            items = r_all.json()["items"]
            assert [it["plant_id"] for it in items] == ["P02", "P01"]
            assert [it["rank"] for it in items] == [1, 2]
            for it in items:
                pid = it["plant_id"]
                assert it["tce"] == pytest.approx(expected[pid]["tce"], abs=1e-3)
                assert it["cost_yuan"] == pytest.approx(expected[pid]["cost_yuan"], abs=0.02)
                assert it["co2_t"] == pytest.approx(expected[pid]["co2_t"], abs=1e-2)
            assert sum(it["tce_share_pct"] for it in items) == pytest.approx(100.0, abs=0.02)

            # Auth-filtered ranking: P01-only token NEVER sees P02, and P01 share becomes 100%
            monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
            monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
                "tok-p01": {"subject": "p1", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
            }))
            r_p01 = client.get(
                "/api/v1/plants/ranking",
                params={"analysis_period": period_str},
                headers={"Authorization": "Bearer tok-p01"},
            )
            assert r_p01.status_code == 200
            p01_items = r_p01.json()["items"]
            assert [it["plant_id"] for it in p01_items] == ["P01"]
            assert p01_items[0]["tce"] == pytest.approx(expected["P01"]["tce"], abs=1e-3)
            assert p01_items[0]["tce_share_pct"] == pytest.approx(100.0)
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_iso06_mid_period_scd2_transfer_and_submeter_anti_double_count(two_plant_warehouses, monkeypatch):
    """Mid-period transfer on 2025-07-01 preserves exact as_of_date tree + submeters never double-count plant totals."""
    _, _, wh_both = two_plant_warehouses
    repo = InMemoryIsolationRepo(["P01", "P02"])
    _bind_sqlite_api(monkeypatch, wh_both, repo)

    try:
        with TestClient(app) as client:
            # 1) Register equipment in P01-W01 effective 2025-01-01, then transfer to P01-W02 on 2025-07-01
            assert client.post("/api/v1/assets/equipment", json={
                "plant_id": "P01", "equipment_code": "EQ-MOVE", "equipment_name": "调拨电炉",
                "workshop_id": "P01-W01", "effective_from": "2025-01-01",
            }).status_code == 201
            assert client.post("/api/v1/assets/equipment/P01-EQ-MOVE/assignments", json={
                "workshop_id": "P01-W02", "effective_from": "2025-07-01", "change_reason": "年中产能重组",
            }).status_code == 201

            # Exact boundary checks: 2025-06-30 -> P01-W01; 2025-07-01 -> P01-W02
            tree_before = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-06-30"}).json()
            ws_before = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_before["groups"][0]["plants"][0]["workshops"]}
            assert ws_before["P01-W01"] == ["P01-EQ-MOVE"] and ws_before["P01-W02"] == []

            tree_after = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-07-01"}).json()
            ws_after = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_after["groups"][0]["plants"][0]["workshops"]}
            assert ws_after["P01-W01"] == [] and ws_after["P01-W02"] == ["P01-EQ-MOVE"]

            # Overlapping interval rejected -> 409
            assert client.post("/api/v1/assets/equipment/P01-EQ-MOVE/assignments", json={
                "workshop_id": "P01-W01", "effective_from": "2025-06-15", "effective_to": "2025-07-15",
            }).status_code == 409

            # 2) Submeter anti-double-count enforcement (API CRUD + meter_consumption_canonical)
            assert client.post("/api/v1/assets/meters", json={
                "plant_id": "P01", "energy_code": "E01", "meter_code": "M-BAD-SUB",
                "meter_name": "非法计入总计分表", "meter_level": "workshop",
                "raw_unit": "kWh", "canonical_unit": "kWh",
                "is_submeter": True, "include_in_plant_total": True,
            }).status_code == 422

            # Plant-total meter metric for P01 MUST equal 1000.0 kWh (excludes 9999 unreliable & 450 submeter & 8000 P02)
            p01_total = client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
                "plant_id": "P01", "energy_code": "E01", "flow_direction": "consume",
            }).json()
            assert p01_total["value"] == pytest.approx(1000.0)
            assert p01_total["row_count"] == 1

            # Plant-total meter metric for P02 MUST equal 8000.0 kWh (excludes 3200 submeter & P01)
            p02_total = client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
                "plant_id": "P02", "energy_code": "E01", "flow_direction": "consume",
            }).json()
            assert p02_total["value"] == pytest.approx(8000.0)
            assert p02_total["row_count"] == 1
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


# =============================================================================
# Live Isolated MySQL Integration Matrix (@pytest.mark.db) — ISO-01 .. ISO-06
# =============================================================================

def _connect_mysql(db_params: dict[str, Any], database: str | None = None, dict_rows: bool = False):
    opts: dict[str, Any] = {
        "host": db_params["host"],
        "port": db_params["port"],
        "user": db_params["user"],
        "password": db_params["password"],
        "charset": "utf8mb4",
        "autocommit": False,
    }
    if database is not None:
        opts["database"] = database
    if dict_rows:
        opts["cursorclass"] = pymysql.cursors.DictCursor
    return pymysql.connect(**opts)


@pytest.fixture
def isolated_multi_plant_mysql(db_params, monkeypatch):
    """Bootstrap an isolated temporary MySQL DB (NEVER touches industrial_energy), apply migrations, and seed P01+P02."""
    db_name = f"energy_iso_test_{uuid.uuid4().hex[:8]}"
    admin_conn = _connect_mysql(db_params)
    try:
        with admin_conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4")
        admin_conn.commit()

        # Rewrite create_table.sql DB name to db_name so live industrial_energy is NEVER touched.
        create_sql = (SQL_DIR / "create_table.sql").read_text(encoding="utf-8")
        create_sql = create_sql.replace(
            "CREATE DATABASE IF NOT EXISTS industrial_energy",
            f"CREATE DATABASE IF NOT EXISTS `{db_name}`",
        ).replace("USE industrial_energy;", f"USE `{db_name}`;")

        with tempfile.TemporaryDirectory() as td:
            tmp_sql = Path(td) / "create_table.sql"
            tmp_sql.write_text(create_sql, encoding="utf-8")
            im.run_script(admin_conn, str(tmp_sql), use_db=None)

        apply_migrations(admin_conn, db_name)

        # Configure live FastAPI + mysql_source + AssetsRepository to point strictly at db_name.
        monkeypatch.setenv("MYSQL_HOST", str(db_params["host"]))
        monkeypatch.setenv("MYSQL_PORT", str(db_params["port"]))
        monkeypatch.setenv("MYSQL_USER", str(db_params["user"]))
        monkeypatch.setenv("MYSQL_PWD", str(db_params["password"]))
        monkeypatch.setenv("MYSQL_DB", db_name)
        monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
        monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
        monkeypatch.delenv("ENERGY_DEFAULT_PLANT_ID", raising=False)

        live_repo = AssetsRepository(
            connect_fn=lambda: _connect_mysql(db_params, database=db_name, dict_rows=True)
        )
        monkeypatch.setattr(deps_mod, "get_assets_repo", lambda: live_repo)
        app.dependency_overrides[get_assets_repo] = lambda: live_repo

        # Seed calendar (2024-01-01..2025-12-31), P02 plant + workshops (same W01/W02/W07 codes!),
        # and distinct multi-plant facts so views, regression, CUSUM, Q01-Q29 and ranking all run live.
        conn = _connect_mysql(db_params, database=db_name)
        try:
            with conn.cursor() as cur:
                d = date(2024, 1, 1)
                cal_rows = []
                while d <= date(2025, 12, 31):
                    is_hol = 1 if (d.month == 5 and d.day == 1) or (d.month == 10 and d.day == 1) else 0
                    hol_name = "劳动节" if d.month == 5 and is_hol else ("国庆节" if d.month == 10 and is_hol else None)
                    cal_rows.append((
                        d, d.year, (d.month - 1) // 3 + 1, d.month, d.strftime("%Y-%m"),
                        d.isoweekday(), f"周{d.isoweekday()}", 1 if d.isoweekday() >= 6 else 0, hol_name, is_hol,
                    ))
                    d += timedelta(days=1)
                cur.executemany(
                    "INSERT IGNORE INTO dim_calendar VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", cal_rows
                )
            conn.commit()

            live_repo.create_plant(plant_id="P02", group_id="G01", plant_name="华南二期工厂", region="华南")
            live_repo.create_workshop(plant_id="P02", workshop_code="W01", workshop_name="熔炼车间", process_type="熔炼", is_continuous=True, output_unit="吨")
            live_repo.create_workshop(plant_id="P02", workshop_code="W02", workshop_name="轧制车间", process_type="轧制", is_continuous=False, output_unit="吨")
            live_repo.create_workshop(plant_id="P02", workshop_code="W07", workshop_name="动力站", process_type="公用工程", is_continuous=True, output_unit="吨蒸汽")

            sample_dates: list[date] = []
            d = date(2024, 1, 1)
            while d <= date(2025, 12, 31):
                if date(2025, 1, 1) <= d <= date(2025, 6, 30) or d.day in (1, 10, 20):
                    sample_dates.append(d)
                d += timedelta(days=1)

            with conn.cursor() as cur:
                for pid, scale in (("P01", 1.0), ("P02", 6.0)):
                    e_rows = []
                    p_rows = []
                    for idx, day in enumerate(sample_dates):
                        qty = round(90.0 + 25.0 * math.sin(idx * 0.4), 3)
                        kwh = round(scale * (1000.0 + 40.0 * qty) * (3.5 if (pid == "P01" and day == date(2025, 2, 14)) else (3.5 if (pid == "P02" and day == date(2025, 4, 18)) else 1.0)), 3)
                        gas = round(scale * (200.0 + 6.0 * qty), 3)
                        e_rows.append((pid, day, "W01", f"{pid}-W01", "E01", kwh, "kWh", 0.68, round(kwh * 0.68, 2), "正常", 18.0, "test", 1, "2025-12-31 00:00:00", 0))
                        e_rows.append((pid, day, "W01", f"{pid}-W01", "E02", gas, "m³", 3.45, round(gas * 3.45, 2), "正常", 18.0, "test", 1, "2025-12-31 00:00:00", 0))
                        e_rows.append((pid, day, "W07", f"{pid}-W07", "E01", round(scale * 500.0, 3), "kWh", 0.68, round(scale * 340.0, 2), "正常", 18.0, "test", 1, "2025-12-31 00:00:00", 0))
                        p_rows.append((pid, day, "W01", f"{pid}-W01", qty, "吨"))
                        p_rows.append((pid, day, "W07", f"{pid}-W07", 100.0, "吨蒸汽"))
                    cur.executemany(
                        "INSERT INTO fact_energy_consumption "
                        "(plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, unit, "
                        "unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        e_rows,
                    )
                    cur.executemany(
                        "INSERT INTO fact_production "
                        "(plant_id, record_date, workshop_code, workshop_id, output_qty, output_unit) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        p_rows,
                    )
            conn.commit()
            yield conn, db_name, live_repo
        finally:
            conn.close()
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)
        with admin_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{db_name}`")
        admin_conn.commit()
        admin_conn.close()


@pytest.mark.db
def test_live_mysql_full_iso01_to_iso06_isolation_matrix(isolated_multi_plant_mysql, monkeypatch):
    """End-to-end live MySQL verification of ISO-01 through ISO-06 (real InnoDB FKs, CHECKs, views, API)."""
    conn, _db_name, _repo = isolated_multi_plant_mysql

    with TestClient(app) as client:
        # ISO-01: Identical W01 ('熔炼车间') across P01 & P02 — zero cross-plant leakage in metrics, anomalies, Q01-Q29
        m1 = client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_code": "W01"}).json()
        m2 = client.get("/api/v1/metrics", params={"plant_id": "P02", "workshop_code": "W01"}).json()
        assert m2["tce"] == pytest.approx(m1["tce"] * 6.0, rel=0.05)

        a1 = client.get("/api/v1/anomalies", params={"plant_id": "P01"}).json()
        a2 = client.get("/api/v1/anomalies", params={"plant_id": "P02"}).json()
        assert "2025-02-14" in {i["event_date"] for i in a1["items"]}
        assert "2025-04-18" not in {i["event_date"] for i in a1["items"]}
        assert "2025-04-18" in {i["event_date"] for i in a2["items"]}
        assert "2025-02-14" not in {i["event_date"] for i in a2["items"]}

        # ISO-02: Identical EQ-001 & M-001 in P01 and P02
        for pid in ("P01", "P02"):
            assert client.post("/api/v1/assets/equipment", json={
                "plant_id": pid, "equipment_code": "EQ-001", "equipment_name": f"{pid}-炉",
                "workshop_id": f"{pid}-W01", "effective_from": "2025-01-01",
            }).status_code == 201
            assert client.post("/api/v1/assets/meters", json={
                "plant_id": pid, "energy_code": "E01", "meter_code": "M-001",
                "meter_name": f"{pid}-总表", "meter_level": "plant",
                "raw_unit": "kWh", "canonical_unit": "kWh",
                "is_submeter": False, "include_in_plant_total": True,
            }).status_code == 201
            assert client.post("/api/v1/assets/meters", json={
                "plant_id": pid, "energy_code": "E01", "meter_code": "M-SUB1",
                "meter_name": f"{pid}-分表", "meter_level": "workshop",
                "raw_unit": "kWh", "canonical_unit": "kWh",
                "parent_meter_id": f"{pid}-M-001", "is_submeter": True, "include_in_plant_total": False,
            }).status_code == 201

        # Seed live meter readings & verify submeter anti-double-count + DB CHECK constraint
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO fact_meter_reading_daily "
                "(plant_id, meter_id, record_date, energy_code, raw_reading_delta, multiplier_applied, "
                "canonical_consumption, canonical_unit, flow_direction, is_reliable_window) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [
                    ("P01", "P01-M-001", "2025-03-01", "E01", 1000, 1, 1000, "kWh", "consume", 1),
                    ("P01", "P01-M-SUB1", "2025-03-01", "E01", 400, 1, 400, "kWh", "consume", 1),
                    ("P02", "P02-M-001", "2025-03-01", "E01", 6000, 1, 6000, "kWh", "consume", 1),
                    ("P02", "P02-M-SUB1", "2025-03-01", "E01", 2500, 1, 2500, "kWh", "consume", 1),
                ],
            )
            # Raw SQL CHECK constraint chk_meter_submeter_total must reject is_submeter=1 & include_in_plant_total=1
            with pytest.raises(pymysql.MySQLError):
                cur.execute(
                    "INSERT INTO dim_meter "
                    "(meter_id, plant_id, energy_code, meter_code, meter_name, meter_level, "
                    "raw_unit, canonical_unit, is_submeter, include_in_plant_total) "
                    "VALUES ('P01-BAD-CHK', 'P01', 'E01', 'BAD-CHK', '非法分表', 'workshop', 'kWh', 'kWh', 1, 1)"
                )
        conn.commit()

        assert client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
            "plant_id": "P01", "energy_code": "E01", "flow_direction": "consume",
        }).json()["value"] == pytest.approx(1000.0)
        assert client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
            "plant_id": "P02", "energy_code": "E01", "flow_direction": "consume",
        }).json()["value"] == pytest.approx(6000.0)

        # ISO-03: Multi-plant DB without plant_id -> 422
        assert client.get("/api/v1/metrics").status_code == 422
        assert client.get("/api/v1/semantic/queries/Q01").status_code == 422

        # ISO-04: SQLi -> 422; nonexistent P99 -> 404; unauthorized P02/P99 -> identical 403
        assert client.get("/api/v1/metrics", params={"plant_id": "P01' OR '1'='1"}).status_code == 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P99"}).status_code == 404

        # ISO-05: Cross-plant queries, bindings, assignments, parent_meter_id -> 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422
        assert client.post("/api/v1/assets/meters/P01-M-001/bindings", json={
            "asset_type": "equipment", "asset_id": "P02-EQ-001", "effective_from": "2025-01-01",
        }).status_code == 422
        assert client.post("/api/v1/assets/equipment/P01-EQ-001/assignments", json={
            "workshop_id": "P02-W01", "effective_from": "2025-07-01",
        }).status_code == 422
        assert client.patch("/api/v1/assets/meters/P01-M-001", json={"parent_meter_id": "P02-M-001"}).status_code == 422

        # ISO-06: Same-period ranking + mid-period equipment transfer on 2025-07-01
        r_rank = client.get("/api/v1/plants/ranking", params={"analysis_period": "2025-01-01/2025-06-30"}).json()
        assert [it["plant_id"] for it in r_rank["items"]] == ["P02", "P01"]
        assert client.post("/api/v1/assets/equipment/P01-EQ-001/assignments", json={
            "workshop_id": "P01-W02", "effective_from": "2025-07-01", "change_reason": "live_transfer",
        }).status_code == 201
        tree_pre = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-06-30"}).json()
        ws_pre = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_pre["groups"][0]["plants"][0]["workshops"]}
        assert "P01-EQ-001" in ws_pre["P01-W01"] and "P01-EQ-001" not in ws_pre["P01-W02"]
        tree_post = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-07-01"}).json()
        ws_post = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_post["groups"][0]["plants"][0]["workshops"]}
        assert "P01-EQ-001" not in ws_post["P01-W01"] and "P01-EQ-001" in ws_post["P01-W02"]

        # Token auth isolation check on live ranking
        monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
        monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
            "tok-p01": {"subject": "p1", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
        }))
        hdr = {"Authorization": "Bearer tok-p01"}
        assert [it["plant_id"] for it in client.get("/api/v1/plants/ranking", headers=hdr).json()["items"]] == ["P01"]
        r_p02 = client.get("/api/v1/metrics", params={"plant_id": "P02"}, headers=hdr)
        r_p99 = client.get("/api/v1/metrics", params={"plant_id": "P99"}, headers=hdr)
        assert r_p02.status_code == 403 and r_p99.status_code == 403
        assert r_p02.json()["detail"] == r_p99.json()["detail"]
