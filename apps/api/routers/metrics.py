from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from apps.api.auth import Principal, get_current_principal
from apps.api.dependencies import (
    extract_workshop_code_from_id,
    generated_at,
    is_mysql_backend,
    read_csv,
    resolve_request_context,
    unwrap_param,
    validate_query_identifier,
)
from domain.energy.analysis_context import AnalysisContext, Period
from governance.semantic.consumers import daily_totals
from governance.metrics.period_sql import has_custom_periods

router = APIRouter()


@router.get("/api/v1/metrics", tags=["指标"])
def metrics(
    date_from: date | None = Query(default=None, description="包含的起始业务日期"),
    date_to: date | None = Query(default=None, description="包含的结束业务日期"),
    workshop_code: str | None = Query(default=None, min_length=1, max_length=16),
    plant_id: str | None = Query(default=None, description="工厂业务主键，如 P01"),
    workshop_id: str | None = Query(default=None, description="车间全局主键，如 P01-W01"),
    analysis_period: str | None = Query(default=None, description="分析周期 YYYY-MM-DD/YYYY-MM-DD"),
    baseline_period: str | None = Query(default=None, description="基准周期 YYYY-MM-DD/YYYY-MM-DD"),
    comparison_period: str | None = Query(default=None, description="对比周期 YYYY-MM-DD/YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
) -> dict[str, Any]:
    date_from = unwrap_param(date_from)
    date_to = unwrap_param(date_to)
    workshop_code = unwrap_param(workshop_code)
    plant_id = unwrap_param(plant_id)
    workshop_id = unwrap_param(workshop_id)
    analysis_period = unwrap_param(analysis_period)
    baseline_period = unwrap_param(baseline_period)
    comparison_period = unwrap_param(comparison_period)

    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from 不能晚于 date_to")
    workshop_code = validate_query_identifier(workshop_code, "workshop_code")

    ctx = resolve_request_context(
        plant_id=plant_id,
        workshop_id=workshop_id,
        analysis_period=analysis_period,
        baseline_period=baseline_period,
        comparison_period=comparison_period,
        principal=principal,
    )

    effective_ws_code = workshop_code
    if workshop_id is not None:
        derived = extract_workshop_code_from_id(workshop_id, ctx.plant_id if ctx else None)
        if workshop_code is not None and derived != workshop_code:
            raise HTTPException(
                status_code=422,
                detail=f"workshop_code={workshop_code} 与 workshop_id={workshop_id} 不一致",
            )
        if not is_mysql_backend():
            effective_ws_code = workshop_code or derived

    if is_mysql_backend() and ctx is not None:
        base_period = ctx.analysis_period
        eff_start = max(base_period.start, date_from) if date_from else base_period.start
        eff_end = min(base_period.end, date_to) if date_to else base_period.end
        if eff_start > eff_end:
            rows: list[dict[str, str]] = []
        else:
            q28_ctx = AnalysisContext(
                baseline_period=None,
                comparison_period=Period(eff_start, eff_end),
                analysis_period=Period(eff_start, eff_end),
                plant_id=ctx.plant_id,
                workshop_id=ctx.workshop_id,
            )
            rows = read_csv(
                "Q28_各车间日度能耗与产量.csv",
                context=q28_ctx,
                workshop_code=workshop_code,
            )
    else:
        rows = read_csv("Q28_各车间日度能耗与产量.csv", context=ctx)

    try:
        totals = daily_totals(rows, date_from, date_to, effective_ws_code)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=503, detail="车间日指标产物缺失或无效") from exc
    selected = totals["rows"]
    dates = {row["日期"] for row in selected if row.get("日期")}
    payload: dict[str, Any] = {
        "filters": {
            "date_from": date_from,
            "date_to": date_to,
            "workshop_code": workshop_code,
        },
        "record_days": len(dates),
        "workshop_days": len(selected),
        "workshops": len({row.get("车间编码") for row in selected if row.get("车间编码")}),
        "tce": round(totals["total_energy_tce"], 4),
        "cost_yuan": round(totals["total_cost_yuan"], 2),
        "co2_t": round(totals["total_carbon_tco2"], 3),
        "data_as_of": max(dates) if dates else None,
        "generated_at": generated_at(["Q28_各车间日度能耗与产量.csv"]),
    }
    if ctx is not None and (
        ctx.plant_id is not None
        or ctx.workshop_id is not None
        or has_custom_periods(ctx)
    ):
        payload["context"] = {
            "plant_id": ctx.plant_id,
            "workshop_id": ctx.workshop_id,
            "analysis_period": str(ctx.analysis_period),
        }
        if has_custom_periods(ctx):
            payload["analysis_context"] = ctx.periods()
    return payload
