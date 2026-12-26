"""Shared request-time data access and validation for analytics routes."""
from __future__ import annotations

import csv
import math
import os
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from domain.energy.analysis_context import DEFAULT_CONTEXT
from governance.consumers import read_artifact
from governance.catalog import snapshot_context
from governance.mysql_source import enabled as mysql_enabled

ROOT = Path(__file__).resolve().parents[2]


def output_dir() -> Path:
    """Resolve per-request to support isolated deployments and test fixtures."""
    return Path(os.getenv("ENERGY_OUTPUT_DIR", ROOT / "output")).resolve()


def source_context(directory):
    return DEFAULT_CONTEXT if mysql_enabled() else snapshot_context(directory)


def read_csv(filename: str) -> list[dict[str, str]]:
    try:
        directory = output_dir()
        return read_artifact(filename, directory, context=source_context(directory))
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"分析产物缺失：{filename}。请先运行数据仓库分析任务。",
        ) from exc
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=503, detail=f"分析产物字段缺失或无效：{filename}") from exc
    except (OSError, csv.Error, UnicodeError) as exc:
        raise HTTPException(status_code=503, detail=f"无法读取分析产物：{filename}") from exc


def number(row: dict[str, str], key: str) -> float:
    try:
        value = float(row[key])
        if not math.isfinite(value):
            raise ValueError("non-finite number")
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"产物字段 {key} 缺失或无效") from exc
    return value


def business_date(row: dict[str, str], key: str, *, monthly: bool = False) -> str:
    value = row.get(key, "")
    candidate = f"{value}-01" if monthly else value
    try:
        parsed = date.fromisoformat(candidate)
        if parsed.isoformat() != candidate:
            raise ValueError("non-canonical date")
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"产物字段 {key} 缺失或无效") from exc
    return candidate


def generated_at(filenames: list[str]) -> str | None:
    from governance.mysql_source import enabled
    if enabled():
        return None
    paths = [output_dir() / filename for filename in filenames]
    if not all(path.is_file() for path in paths):
        return None
    timestamp = max(path.stat().st_mtime for path in paths)
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
