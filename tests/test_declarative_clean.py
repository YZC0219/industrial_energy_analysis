# -*- coding: utf-8 -*-
"""声明式 DuckDB 清洗必须与 pipelines/cleaning/clean_data.py 的三份产物一致。"""

import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DUCKDB_VENDOR = ROOT / "dependencies" / "duckdbpkg"
if DUCKDB_VENDOR.exists():
    sys.path.insert(0, str(DUCKDB_VENDOR))

duckdb = pytest.importorskip("duckdb")

SQL_PATH = ROOT / "infrastructure" / "mysql" / "declarative" / "energy_clean_duckdb.sql"

ENERGY_KEYS = ["record_date", "workshop_code", "energy_code"]
ENERGY_NUM = ["consumption", "unit_price", "cost", "avg_temperature"]
ENERGY_TEXT = [
    "unit", "record_status", "data_source", "is_production_day", "updated_at", "is_deleted",
]


def _read(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def _assert_same(left: pd.DataFrame, right: pd.DataFrame, keys: list[str], numeric: list[str]) -> None:
    assert len(left) == len(right), f"行数 {len(left)} != {len(right)}"
    assert list(left.columns) == list(right.columns)
    merged = left.merge(right, on=keys, how="outer", suffixes=("_py", "_sql"), indicator=True)
    missing = merged[merged["_merge"] != "both"]
    assert missing.empty, missing[keys + ["_merge"]].head(8).to_string(index=False)
    for col in numeric:
        a = pd.to_numeric(merged[f"{col}_py"], errors="coerce")
        b = pd.to_numeric(merged[f"{col}_sql"], errors="coerce")
        both_empty = a.isna() & b.isna()
        gap = (a - b).abs()
        bad = merged.loc[~both_empty & (gap.fillna(1) > 1e-8), keys]
        assert bad.empty, f"{col} 不一致，最大差 {gap.max()}\n{bad.head(8).to_string(index=False)}"
    text_cols = [c for c in left.columns if c not in keys and c not in numeric]
    for col in text_cols:
        a = merged[f"{col}_py"].fillna("")
        b = merged[f"{col}_sql"].fillna("")
        bad = merged.loc[a != b, keys]
        assert bad.empty, f"{col} 不一致\n{merged.loc[a != b, keys + [f'{col}_py', f'{col}_sql']].head(8).to_string(index=False)}"


def test_duckdb_clean_matches_python(tmp_path, monkeypatch, clean_artifacts):
    # DuckDB reads and writes relative paths. Run the original SQL in its own workspace.
    shutil.copytree(clean_artifacts.parent / "data", tmp_path / "data")
    sql_out = tmp_path / "output" / "declarative"
    sql_out.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    with duckdb.connect() as connection:
        connection.execute(SQL_PATH.read_text(encoding="utf-8"))

    py_energy = _read(clean_artifacts / "clean_energy.csv")
    sql_energy = _read(sql_out / "clean_energy.csv")
    _assert_same(py_energy, sql_energy, ENERGY_KEYS, ENERGY_NUM)
    for col in ENERGY_TEXT:
        assert col in sql_energy.columns

    _assert_same(
        _read(clean_artifacts / "clean_production.csv"),
        _read(sql_out / "clean_production.csv"),
        ["record_date", "workshop_code"],
        ["output_qty"],
    )
    _assert_same(
        _read(clean_artifacts / "dim_calendar.csv"),
        _read(sql_out / "dim_calendar.csv"),
        ["calendar_date"],
        ["year", "quarter", "month", "day_of_week", "is_weekend", "is_holiday"],
    )
