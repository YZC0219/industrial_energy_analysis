from __future__ import annotations

import csv
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from apps.api.auth import Principal, get_current_principal
from apps.api.dependencies import (
    extract_workshop_code_from_id,
    is_mysql_backend,
    output_dir,
    parse_metric_codes,
    resolve_request_context,
    unwrap_param,
    validate_query_identifier,
)
from governance.semantic.catalog import (
    VALID_DATA_GRAINS,
    UnsupportedFilter,
    catalog as semantic_catalog,
    metric as semantic_metric,
    metric_definition as semantic_metric_definition,
    metric_definitions as semantic_metric_definitions,
    query as semantic_query,
)
from governance.metrics.scope_sql import WORKSHOP_PUSHDOWN_SAFE_QUERIES, validate_flow_direction

router = APIRouter()
definitions_router = APIRouter()


@router.get("/api/v1/semantic/catalog", tags=["语义层"])
def get_semantic_catalog(
    plant_id: str | None = Query(default=None, description="工厂业务主键，如 P01"),
    analysis_period: str | None = Query(default=None, description="分析周期 YYYY-MM-DD/YYYY-MM-DD"),
    baseline_period: str | None = Query(default=None, description="基准周期 YYYY-MM-DD/YYYY-MM-DD"),
    comparison_period: str | None = Query(default=None, description="对比周期 YYYY-MM-DD/YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
):
    plant_id = unwrap_param(plant_id)
    analysis_period = unwrap_param(analysis_period)
    baseline_period = unwrap_param(baseline_period)
    comparison_period = unwrap_param(comparison_period)
    directory = output_dir()
    ctx = resolve_request_context(
        plant_id=plant_id,
        analysis_period=analysis_period,
        baseline_period=baseline_period,
        comparison_period=comparison_period,
        principal=principal,
        directory=directory,
    )
    try:
        return semantic_catalog(context=ctx)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="指标产物缺失或无效") from exc


@router.get("/api/v1/semantic/queries/{query_id}", tags=["语义层"])
def get_semantic_query(
    query_id: str,
    plant_id: str | None = Query(default=None, description="工厂业务主键，如 P01"),
    workshop_id: str | None = Query(default=None, description="车间全局主键，如 P01-W01"),
    workshop_code: str | None = Query(default=None, min_length=1, max_length=16),
    energy_code: str | None = Query(default=None, min_length=1, max_length=8),
    analysis_period: str | None = Query(default=None, description="分析周期 YYYY-MM-DD/YYYY-MM-DD"),
    baseline_period: str | None = Query(default=None, description="基准周期 YYYY-MM-DD/YYYY-MM-DD"),
    comparison_period: str | None = Query(default=None, description="对比周期 YYYY-MM-DD/YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
):
    plant_id = unwrap_param(plant_id)
    workshop_id = unwrap_param(workshop_id)
    workshop_code = unwrap_param(workshop_code)
    energy_code = unwrap_param(energy_code)
    analysis_period = unwrap_param(analysis_period)
    baseline_period = unwrap_param(baseline_period)
    comparison_period = unwrap_param(comparison_period)

    workshop_code = validate_query_identifier(workshop_code, "workshop_code")
    energy_code = validate_query_identifier(energy_code, "energy_code")
    if energy_code is not None and query_id != "Q29":
        raise HTTPException(
            status_code=422,
            detail=f"energy_code 下推仅支持 Q29 查询，不支持 {query_id}",
        )

    directory = output_dir()
    ctx = resolve_request_context(
        plant_id=plant_id,
        workshop_id=workshop_id,
        analysis_period=analysis_period,
        baseline_period=baseline_period,
        comparison_period=comparison_period,
        principal=principal,
        directory=directory,
    )

    effective_ws_code = workshop_code
    if workshop_id is not None:
        derived = extract_workshop_code_from_id(workshop_id, ctx.plant_id if ctx else None)
        if workshop_code is not None and derived != workshop_code:
            raise HTTPException(
                status_code=422,
                detail=f"workshop_code={workshop_code} 与 workshop_id={workshop_id} 不一致",
            )
        effective_ws_code = workshop_code or derived

    if workshop_id is not None or workshop_code is not None:
        if query_id not in WORKSHOP_PUSHDOWN_SAFE_QUERIES:
            try:
                known_ids = {q["id"] for q in semantic_catalog()["queries"]}
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=503, detail="指标产物缺失或无效") from exc
            if query_id not in known_ids:
                raise HTTPException(status_code=404, detail="未知指标查询")
            raise HTTPException(
                status_code=422,
                detail=f"查询 {query_id} 不支持按车间维度 (workshop_id/workshop_code) 筛选",
            )

    live = is_mysql_backend()
    try:
        result = semantic_query(
            query_id,
            directory,
            context=ctx,
            workshop_code=workshop_code if live else effective_ws_code,
            energy_code=energy_code,
        )
    except UnsupportedFilter as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KeyError as exc:
        if exc.args and exc.args[0] == query_id:
            raise HTTPException(status_code=404, detail="未知指标查询") from exc
        raise HTTPException(status_code=503, detail="指标产物字段缺失") from exc
    except (OSError, ValueError, csv.Error) as exc:
        raise HTTPException(status_code=503, detail="指标产物缺失或无效") from exc

    if not live:
        if effective_ws_code is not None:
            col_names = {c["name"] for c in result["definition"].get("columns", [])}
            if "车间编码" not in col_names:
                raise HTTPException(
                    status_code=422,
                    detail=f"CSV 快照模式下查询 {query_id} 不支持按 workshop_id/workshop_code 筛选，请切换 MySQL 实时后端",
                )
            result["rows"] = [r for r in result["rows"] if r.get("车间编码") == effective_ws_code]
        if energy_code is not None:
            result["rows"] = [r for r in result["rows"] if r.get("能源编码") == energy_code]

    return result


@router.get("/api/v1/semantic/metrics/{metric_id}", tags=["语义层"])
def get_semantic_metric(
    metric_id: str,
    date_from: date | None = None,
    date_to: date | None = None,
    workshop_code: str | None = None,
    plant_id: str | None = Query(default=None, description="工厂业务主键，如 P01"),
    workshop_id: str | None = Query(default=None, description="车间全局主键，如 P01-W01"),
    line_id: str | None = Query(default=None, description="产线全局主键"),
    equipment_id: str | None = Query(default=None, description="设备全局主键"),
    meter_id: str | None = Query(default=None, description="计量表主键"),
    energy_code: str | None = Query(default=None, description="能源品种编码，如 E01"),
    flow_direction: str | None = Query(default=None, description="计量方向: consume/generate/export/net"),
    analysis_period: str | None = Query(default=None, description="分析周期 YYYY-MM-DD/YYYY-MM-DD"),
    baseline_period: str | None = Query(default=None, description="基准周期 YYYY-MM-DD/YYYY-MM-DD"),
    comparison_period: str | None = Query(default=None, description="对比周期 YYYY-MM-DD/YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
):
    date_from = unwrap_param(date_from)
    date_to = unwrap_param(date_to)
    workshop_code = unwrap_param(workshop_code)
    plant_id = unwrap_param(plant_id)
    workshop_id = unwrap_param(workshop_id)
    line_id = unwrap_param(line_id)
    equipment_id = unwrap_param(equipment_id)
    meter_id = unwrap_param(meter_id)
    energy_code = unwrap_param(energy_code)
    flow_direction = unwrap_param(flow_direction)
    analysis_period = unwrap_param(analysis_period)
    baseline_period = unwrap_param(baseline_period)
    comparison_period = unwrap_param(comparison_period)

    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="起始日期晚于结束日期")
    workshop_code = validate_query_identifier(workshop_code, "workshop_code")
    energy_code = validate_query_identifier(energy_code, "energy_code")
    if flow_direction is not None:
        try:
            validate_flow_direction(flow_direction)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    directory = output_dir()
    ctx = resolve_request_context(
        plant_id=plant_id,
        workshop_id=workshop_id,
        line_id=line_id,
        equipment_id=equipment_id,
        meter_id=meter_id,
        analysis_period=analysis_period,
        baseline_period=baseline_period,
        comparison_period=comparison_period,
        principal=principal,
        directory=directory,
    )

    if line_id is not None or equipment_id is not None:
        raise HTTPException(
            status_code=422,
            detail="当前语义指标粒度不支持按 line_id/equipment_id 下钻",
        )

    effective_ws_code = workshop_code
    if workshop_id is not None:
        derived = extract_workshop_code_from_id(workshop_id, ctx.plant_id if ctx else None)
        if workshop_code is not None and derived != workshop_code:
            raise HTTPException(
                status_code=422,
                detail=f"workshop_code={workshop_code} 与 workshop_id={workshop_id} 不一致",
            )
        effective_ws_code = workshop_code or derived

    try:
        return semantic_metric(
            metric_id,
            directory,
            date_from,
            date_to,
            effective_ws_code,
            context=ctx,
            energy_code=energy_code,
            meter_id=meter_id,
            flow_direction=flow_direction,
        )
    except UnsupportedFilter as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KeyError as exc:
        if exc.args and exc.args[0] == metric_id:
            raise HTTPException(status_code=404, detail="未知指标") from exc
        raise HTTPException(status_code=503, detail="指标产物字段缺失") from exc
    except (OSError, ValueError, csv.Error) as exc:
        raise HTTPException(status_code=503, detail="指标产物缺失或无效") from exc


@definitions_router.get("/api/v1/semantic/definitions", tags=["语义层"])
def get_semantic_definitions(
    data_grain: str | None = Query(default=None, description="按数据粒度筛选"),
    metric_codes: str | None = Query(default=None, description="逗号分隔的指标编码列表"),
    plant_id: str | None = Query(default=None, description="工厂业务主键，如 P01"),
    analysis_period: str | None = Query(default=None, description="分析周期 YYYY-MM-DD/YYYY-MM-DD"),
    baseline_period: str | None = Query(default=None, description="基准周期 YYYY-MM-DD/YYYY-MM-DD"),
    comparison_period: str | None = Query(default=None, description="对比周期 YYYY-MM-DD/YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Return pure MetricDefinition registry entries (strictly separated from results)."""
    data_grain = unwrap_param(data_grain)
    metric_codes = unwrap_param(metric_codes)
    plant_id = unwrap_param(plant_id)
    analysis_period = unwrap_param(analysis_period)
    baseline_period = unwrap_param(baseline_period)
    comparison_period = unwrap_param(comparison_period)

    if data_grain is not None and data_grain not in VALID_DATA_GRAINS:
        raise HTTPException(
            status_code=422,
            detail=f"无效的 data_grain={data_grain!r}，支持 {sorted(VALID_DATA_GRAINS)}",
        )
    parsed_codes = parse_metric_codes(metric_codes)

    directory = output_dir()
    ctx = resolve_request_context(
        plant_id=plant_id,
        analysis_period=analysis_period,
        baseline_period=baseline_period,
        comparison_period=comparison_period,
        metric_codes=parsed_codes,
        principal=principal,
        directory=directory,
    )
    try:
        defs = semantic_metric_definitions(context=ctx)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="指标注册表加载失败") from exc

    if data_grain is not None:
        defs = [d for d in defs if d.get("data_grain") == data_grain]
    if parsed_codes is not None:
        wanted = set(parsed_codes)
        defs = [d for d in defs if d.get("metric_code") in wanted]
    return {
        "metric_registry_version": "3.0.0",
        "total": len(defs),
        "definitions": defs,
    }


@definitions_router.get("/api/v1/semantic/definitions/{metric_code}", tags=["语义层"])
def get_semantic_definition(
    metric_code: str,
    plant_id: str | None = Query(default=None, description="工厂业务主键，如 P01"),
    analysis_period: str | None = Query(default=None, description="分析周期 YYYY-MM-DD/YYYY-MM-DD"),
    baseline_period: str | None = Query(default=None, description="基准周期 YYYY-MM-DD/YYYY-MM-DD"),
    comparison_period: str | None = Query(default=None, description="对比周期 YYYY-MM-DD/YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Return a single pure MetricDefinition by ``metric_code``."""
    plant_id = unwrap_param(plant_id)
    analysis_period = unwrap_param(analysis_period)
    baseline_period = unwrap_param(baseline_period)
    comparison_period = unwrap_param(comparison_period)
    directory = output_dir()
    ctx = resolve_request_context(
        plant_id=plant_id,
        analysis_period=analysis_period,
        baseline_period=baseline_period,
        comparison_period=comparison_period,
        principal=principal,
        directory=directory,
    )
    try:
        return semantic_metric_definition(metric_code, context=ctx)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="未知指标定义") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="指标注册表加载失败") from exc
