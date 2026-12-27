"""Shared request-time data access, context resolution, and validation for analytics routes."""
from __future__ import annotations

import csv
import math
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from fastapi.params import Param
import pymysql

from apps.api.auth import (
    GENERIC_INVALID_SCOPE_DETAIL,
    Principal,
    authorize_plant,
    resolve_principal,
)
from apps.api.repositories.assets_repo import AssetsRepository
from domain.assets.context_resolver import (
    CrossPlantScopeError,
    PlantNotFoundError,
    PlantScopeError,
    PlantSelectionRequired,
    resolve_plant_context,
    validate_scope_consistency,
)
from domain.assets.models import DEFAULT_PLANT_ID, validate_identifier
from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, Period, UnsupportedScope
from governance.semantic.catalog import snapshot_context
from governance.semantic.consumers import read_artifact
from governance.semantic.mysql_source import enabled as mysql_enabled
from governance.metrics.period_sql import has_custom_periods

ROOT = Path(__file__).resolve().parents[2]
_UNSET_CONTEXT = object()


def output_dir() -> Path:
    """Resolve per-request to support isolated deployments and test fixtures."""
    return Path(os.getenv("ENERGY_OUTPUT_DIR", ROOT / "output")).resolve()


def authorize_snapshot(principal: Principal, directory: Path, *, expected: str | None = None) -> None:
    """Scope file-backed reports and citations independently of the live MySQL selection."""
    if principal.allowed_plant_ids is None and expected is None:
        return
    try:
        context = snapshot_context(directory)
    except (UnsupportedScope, ValueError, OSError) as exc:
        raise HTTPException(503, "分析快照清单缺失或无效") from exc
    plant = (context.plant_id if context else None) or DEFAULT_PLANT_ID
    authorize_plant(principal, plant)
    if expected and plant != expected:
        raise HTTPException(422, "当前证据快照与所选工厂不一致")


def get_assets_repo() -> AssetsRepository:
    """Provider for the asset repository (overrideable in tests via FastAPI DI or monkeypatch)."""
    return AssetsRepository()


def unwrap_param(value: Any) -> Any:
    """Unwrap FastAPI Param defaults when a route handler is called directly as a Python function."""
    if isinstance(value, Param):
        return value.default
    return value


def validate_query_identifier(value: str | None, field_name: str) -> str | None:
    """Strictly validate an optional business identifier query parameter (HTTP 422 on invalid)."""
    if value is None:
        return None
    try:
        return validate_identifier(value, field_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"非法参数 {field_name}: {exc}") from exc


def parse_period_param(value: str | None, field_name: str) -> Period | None:
    """Parse an optional ``YYYY-MM-DD/YYYY-MM-DD`` period string (HTTP 422 on invalid)."""
    if value is None:
        return None
    try:
        return Period.parse(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"无效周期参数 {field_name}: {exc}") from exc


def parse_metric_codes(raw: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...] | None:
    """Parse and validate optional metric_codes filter (comma-separated string or sequence)."""
    if raw is None:
        return None
    if isinstance(raw, str):
        parts = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(raw, (list, tuple)):
        parts = [str(item).strip() for item in raw if str(item).strip()]
    else:
        raise HTTPException(status_code=422, detail="metric_codes 格式无效")
    if not parts:
        raise HTTPException(status_code=422, detail="metric_codes 不能为空")
    validated: list[str] = []
    seen: set[str] = set()
    for code in parts:
        try:
            clean = validate_identifier(code, "metric_codes")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"非法指标编码 {code!r}: {exc}") from exc
        if clean in seen:
            raise HTTPException(status_code=422, detail=f"metric_codes 包含重复编码: {clean}")
        seen.add(clean)
        validated.append(clean)
    return tuple(validated)


def _build_requested_periods(
    analysis_period: str | None,
    baseline_period: str | None,
    comparison_period: str | None,
) -> tuple[Period | None, Period, Period] | None:
    """Parse optional period strings and validate ordering/coverage invariants."""
    baseline = parse_period_param(baseline_period, "baseline_period")
    comparison = parse_period_param(comparison_period, "comparison_period")
    analysis = parse_period_param(analysis_period, "analysis_period")

    if baseline is None and comparison is None and analysis is None:
        return None

    # Match domain.energy.analysis_context.context_from_args semantics.
    if all(
        period is None or period == getattr(DEFAULT_CONTEXT, key)
        for key, period in (
            ("baseline_period", baseline),
            ("comparison_period", comparison),
            ("analysis_period", analysis),
        )
    ):
        return (
            DEFAULT_CONTEXT.baseline_period,
            DEFAULT_CONTEXT.comparison_period,
            DEFAULT_CONTEXT.analysis_period,
        )

    if baseline is not None and comparison is None:
        raise HTTPException(
            status_code=422,
            detail="指定 baseline_period 时必须同时指定 comparison_period",
        )

    eff_comparison = comparison or analysis
    assert eff_comparison is not None
    eff_analysis = analysis or Period((baseline or eff_comparison).start, eff_comparison.end)
    try:
        AnalysisContext(
            baseline_period=baseline,
            comparison_period=eff_comparison,
            analysis_period=eff_analysis,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return baseline, eff_comparison, eff_analysis


def extract_workshop_code_from_id(workshop_id: str | None, plant_id: str | None) -> str | None:
    """Extract plant-local workshop_code from global workshop_id like ``P01-W01``."""
    if workshop_id is None:
        return None
    if plant_id and workshop_id.startswith(f"{plant_id}-"):
        return workshop_id[len(plant_id) + 1:]
    if "-" in workshop_id:
        return workshop_id.split("-", 1)[1]
    return workshop_id


def is_mysql_backend() -> bool:
    """Check ``ENERGY_DATA_BACKEND`` and map invalid values to HTTP 503."""
    try:
        return mysql_enabled()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def source_context(directory):
    return DEFAULT_CONTEXT if mysql_enabled() else snapshot_context(directory)


def resolve_request_context(
    *,
    plant_id: str | None = None,
    group_id: str | None = None,
    workshop_id: str | None = None,
    line_id: str | None = None,
    equipment_id: str | None = None,
    meter_id: str | None = None,
    analysis_period: str | None = None,
    baseline_period: str | None = None,
    comparison_period: str | None = None,
    metric_codes: str | list[str] | tuple[str, ...] | None = None,
    principal: Principal | None = None,
    directory: Path | None = None,
    repo: AssetsRepository | None = None,
) -> AnalysisContext | None:
    """Resolve unified ``AnalysisContext`` across MySQL (Decision 1A) and CSV modes.

    Security invariant (auth-before-existence):
    When ``principal.allowed_plant_ids`` is restricted and ``plant_id`` is explicitly
    supplied, ``authorize_plant`` is checked BEFORE querying DB existence or snapshot
    metadata, so unauthorized plant probes always return HTTP 403 without leaking
    whether the plant exists.
    """
    active_principal = resolve_principal(principal)

    # 1. Strict identifier and period syntax validation (SQLi / malformed -> HTTP 422).
    valid_plant_id = validate_query_identifier(plant_id, "plant_id")
    valid_group_id = validate_query_identifier(group_id, "group_id")
    valid_workshop_id = validate_query_identifier(workshop_id, "workshop_id")
    valid_line_id = validate_query_identifier(line_id, "line_id")
    valid_equipment_id = validate_query_identifier(equipment_id, "equipment_id")
    valid_meter_id = validate_query_identifier(meter_id, "meter_id")
    requested_periods = _build_requested_periods(
        analysis_period, baseline_period, comparison_period
    )
    parsed_metric_codes = parse_metric_codes(metric_codes)

    # 2. Auth-before-existence check for explicitly requested plant_id.
    if valid_plant_id is not None:
        authorize_plant(active_principal, valid_plant_id)

    live_mysql = is_mysql_backend()

    if live_mysql:
        assets_repo = repo or get_assets_repo()
        dim_plant_missing = False
        try:
            active_plants = assets_repo.list_active_plant_ids()
        except pymysql.err.ProgrammingError as exc:
            errno = exc.args[0] if exc.args else None
            if errno == 1146:
                # Graceful fallback ONLY when dim_plant has not been migrated yet.
                dim_plant_missing = True
                active_plants = [DEFAULT_PLANT_ID]
            else:
                raise HTTPException(status_code=503, detail="无法查询工厂主数据") from exc
        except (pymysql.MySQLError, OSError) as exc:
            raise HTTPException(status_code=503, detail="MySQL 数据源暂不可用") from exc

        try:
            resolved_plant_id = resolve_plant_context(
                requested_plant_id=valid_plant_id,
                active_plant_ids=active_plants,
                env_default_plant_id=os.getenv("ENERGY_DEFAULT_PLANT_ID"),
            )
        except PlantNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (PlantSelectionRequired, PlantScopeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        # Enforce authorization on the resolved plant as well (covers default P01 / env default).
        authorize_plant(active_principal, resolved_plant_id)

        # Verify child asset ownership matches resolved_plant_id (no cross-plant leakage).
        if any(
            v is not None
            for v in (valid_workshop_id, valid_line_id, valid_equipment_id, valid_meter_id)
        ):
            if dim_plant_missing:
                raise HTTPException(
                    status_code=422,
                    detail="资产主数据表尚未迁移，无法按子资产作用域筛选",
                )
            try:
                asset_plants = assets_repo.resolve_asset_plants(
                    workshop_id=valid_workshop_id,
                    line_id=valid_line_id,
                    equipment_id=valid_equipment_id,
                    meter_id=valid_meter_id,
                )
            except pymysql.err.ProgrammingError as exc:
                errno = exc.args[0] if exc.args else None
                if errno == 1146:
                    raise HTTPException(
                        status_code=422,
                        detail="资产主数据表尚未迁移，无法按子资产作用域筛选",
                    ) from exc
                raise HTTPException(status_code=503, detail="无法校验资产归属") from exc
            except (pymysql.MySQLError, OSError) as exc:
                raise HTTPException(status_code=503, detail="MySQL 数据源暂不可用") from exc

            for owner_plant in asset_plants.values():
                if owner_plant is None:
                    raise HTTPException(
                        status_code=422,
                        detail=GENERIC_INVALID_SCOPE_DETAIL,
                    )
            try:
                validate_scope_consistency(
                    resolved_plant_id,
                    workshop_plant=asset_plants.get("workshop_id"),
                    line_plant=asset_plants.get("line_id"),
                    equipment_plant=asset_plants.get("equipment_id"),
                    meter_plant=asset_plants.get("meter_id"),
                )
            except (CrossPlantScopeError, PlantScopeError) as exc:
                raise HTTPException(
                    status_code=422,
                    detail=GENERIC_INVALID_SCOPE_DETAIL,
                ) from exc

        base_p, comp_p, anal_p = (
            requested_periods
            if requested_periods is not None
            else (
                DEFAULT_CONTEXT.baseline_period,
                DEFAULT_CONTEXT.comparison_period,
                DEFAULT_CONTEXT.analysis_period,
            )
        )
        effective_plant = None if dim_plant_missing else resolved_plant_id
        try:
            return AnalysisContext(
                baseline_period=base_p,
                comparison_period=comp_p,
                analysis_period=anal_p,
                plant_id=effective_plant,
                group_id=valid_group_id,
                workshop_id=valid_workshop_id,
                line_id=valid_line_id,
                equipment_id=valid_equipment_id,
                meter_id=valid_meter_id,
                metric_codes=parsed_metric_codes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # 3. CSV snapshot mode.
    target_dir = directory if directory is not None else output_dir()
    try:
        snap_ctx = snapshot_context(target_dir)
    except (UnsupportedScope, ValueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="分析快照清单缺失或无效") from exc

    snapshot_plant = (
        snap_ctx.plant_id
        if snap_ctx is not None and snap_ctx.plant_id is not None
        else DEFAULT_PLANT_ID
    )
    snapshot_periods = (snap_ctx or DEFAULT_CONTEXT).periods()

    if valid_plant_id is not None:
        if valid_plant_id != snapshot_plant:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"CSV 快照属于工厂 {snapshot_plant}，与请求的 plant_id={valid_plant_id} 不一致；"
                    "请重新导出目标工厂快照或切换 MySQL 实时后端"
                ),
            )
    else:
        authorize_plant(active_principal, snapshot_plant)
        # If manifest explicitly belongs to a non-P01 plant, require explicit plant_id or env default.
        if snap_ctx is not None and snap_ctx.plant_id not in (None, DEFAULT_PLANT_ID):
            env_default = os.getenv("ENERGY_DEFAULT_PLANT_ID")
            if env_default != snapshot_plant:
                raise HTTPException(
                    status_code=422,
                    detail=f"CSV 快照属于工厂 {snapshot_plant}，请显式传入 plant_id={snapshot_plant}",
                )

    if requested_periods is not None:
        req_ctx = AnalysisContext(
            baseline_period=requested_periods[0],
            comparison_period=requested_periods[1],
            analysis_period=requested_periods[2],
        )
        if req_ctx.periods() != snapshot_periods:
            raise HTTPException(
                status_code=422,
                detail="CSV 快照与请求的分析周期、基准期或对比期不一致；请重新导出快照或切换 MySQL 实时后端",
            )

    if valid_line_id is not None or valid_equipment_id is not None:
        raise HTTPException(
            status_code=422,
            detail="CSV 快照模式不支持按 line_id/equipment_id 下钻，请切换 MySQL 实时后端",
        )

    if valid_workshop_id is not None:
        if snap_ctx is not None and snap_ctx.workshop_id is not None:
            if valid_workshop_id != snap_ctx.workshop_id:
                raise HTTPException(
                    status_code=422,
                    detail=GENERIC_INVALID_SCOPE_DETAIL,
                )
        elif "-" in valid_workshop_id and (
            not valid_workshop_id.startswith(f"{snapshot_plant}-")
            or len(valid_workshop_id) == len(snapshot_plant) + 1
        ):
            raise HTTPException(
                status_code=422,
                detail=GENERIC_INVALID_SCOPE_DETAIL,
            )

    if valid_meter_id is not None:
        if snap_ctx is not None and snap_ctx.meter_id is not None:
            if valid_meter_id != snap_ctx.meter_id:
                raise HTTPException(
                    status_code=422,
                    detail=GENERIC_INVALID_SCOPE_DETAIL,
                )
        elif "-" in valid_meter_id and (
            not valid_meter_id.startswith(f"{snapshot_plant}-")
            or len(valid_meter_id) == len(snapshot_plant) + 1
        ):
            raise HTTPException(
                status_code=422,
                detail=GENERIC_INVALID_SCOPE_DETAIL,
            )

    if valid_group_id is not None and snap_ctx is not None and snap_ctx.group_id is not None:
        if valid_group_id != snap_ctx.group_id:
            raise HTTPException(
                status_code=422,
                detail=f"CSV 快照属于集团 {snap_ctx.group_id}，不支持 {valid_group_id}",
            )

    has_any_new_param = any(
        v is not None
        for v in (
            valid_plant_id,
            valid_group_id,
            valid_workshop_id,
            valid_line_id,
            valid_equipment_id,
            valid_meter_id,
            requested_periods,
            parsed_metric_codes,
        )
    )
    if not has_any_new_param:
        # 100% identical to Phase 1 source_context(directory).
        return snap_ctx

    base_ctx = snap_ctx or DEFAULT_CONTEXT
    resolved_csv_plant = valid_plant_id or (snap_ctx.plant_id if snap_ctx is not None else None)
    return base_ctx.with_scope(
        plant_id=resolved_csv_plant,
        group_id=valid_group_id or base_ctx.group_id,
        workshop_id=valid_workshop_id or base_ctx.workshop_id,
        meter_id=valid_meter_id or base_ctx.meter_id,
        metric_codes=parsed_metric_codes or base_ctx.metric_codes,
    )


def read_csv(
    filename: str,
    *,
    context: Any = _UNSET_CONTEXT,
    workshop_code: str | None = None,
    energy_code: str | None = None,
) -> list[dict[str, str]]:
    try:
        directory = output_dir()
        live = mysql_enabled()
        if context is _UNSET_CONTEXT:
            effective_context = source_context(directory)
        else:
            effective_context = context
            # Preserve permissive subset CSV reading for legacy snapshots without a manifest
            # when the caller only explicitly confirmed plant_id='P01' and default periods.
            if (
                not live
                and effective_context is not None
                and not (directory / "semantic_manifest.json").is_file()
                and not has_custom_periods(effective_context)
                and effective_context.plant_id in (None, DEFAULT_PLANT_ID)
            ):
                effective_context = None
        return read_artifact(
            filename,
            directory,
            context=effective_context,
            workshop_code=workshop_code,
            energy_code=energy_code,
        )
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
    from governance.semantic.mysql_source import enabled
    if enabled():
        return None
    paths = [output_dir() / filename for filename in filenames]
    if not all(path.is_file() for path in paths):
        return None
    timestamp = max(path.stat().st_mtime for path in paths)
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
