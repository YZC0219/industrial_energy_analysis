from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from apps.api.auth import Principal, get_current_principal
from apps.api.dependencies import (
    business_date,
    extract_workshop_code_from_id,
    generated_at,
    is_mysql_backend,
    number,
    read_csv,
    resolve_request_context,
    unwrap_param,
    validate_query_identifier,
)
from governance.metrics.period_sql import has_custom_periods

router = APIRouter()


@router.get("/api/v1/anomalies", tags=["异常"])
def anomalies(
    date_from: date | None = Query(default=None, description="包含的起始日期；月度告警按月首日筛选"),
    date_to: date | None = Query(default=None, description="包含的结束日期；月度告警按月首日筛选"),
    workshop_code: str | None = Query(default=None, min_length=1, max_length=16),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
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
    limit = unwrap_param(limit)
    offset = unwrap_param(offset)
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

    live = is_mysql_backend()
    code_by_name = {
        row.get("车间编码", ""): row.get("车间", "")
        for row in read_csv("Q03_各车间综合能耗排名.csv", context=ctx)
    }
    workshop_codes = {name: code for code, name in code_by_name.items() if code and name}
    items: list[dict[str, Any]] = []
    for row in read_csv(
        "Q16_单耗异常日检测_2sigma.csv",
        context=ctx,
        workshop_code=workshop_code if live else None,
    ):
        code = row.get("车间编码") or workshop_codes.get(row.get("车间", ""))
        items.append({
            "event_date": business_date(row, "日期"), "period": "day", "workshop_code": code,
            "workshop": row.get("车间"), "alert_type": "unit_energy_2sigma",
            "metric": "单位产品能耗", "value": number(row, "单位产品能耗_kgce"),
            "expected": number(row, "车间均值"), "z_score": number(row, "Z值"),
            "evidence_source": "Q16_单耗异常日检测_2sigma.csv",
        })
    for row in read_csv(
        "Q22_能耗突增预警_环比超25pct.csv",
        context=ctx,
        workshop_code=workshop_code if live else None,
    ):
        event_date = business_date(row, "年月", monthly=True)
        items.append({
            "event_date": event_date, "period": "month",
            "workshop_code": row.get("车间编码") or workshop_codes.get(row.get("车间", "")),
            "workshop": row.get("车间"), "alert_type": "monthly_energy_mom",
            "metric": "月度能耗环比", "value": number(row, "环比_pct"),
            "expected": 25.0, "z_score": None,
            "evidence_source": "Q22_能耗突增预警_环比超25pct.csv",
        })
    selected = []
    for item in items:
        event_date = item["event_date"] or ""
        if date_from and event_date < date_from.isoformat():
            continue
        if date_to and event_date > date_to.isoformat():
            continue
        if effective_ws_code and item["workshop_code"] != effective_ws_code:
            continue
        selected.append(item)
    selected.sort(key=lambda item: (item["event_date"] or "", item["alert_type"],
                                    item["workshop"] or ""), reverse=True)
    payload: dict[str, Any] = {
        "total": len(selected),
        "offset": offset,
        "limit": limit,
        "items": selected[offset:offset + limit],
        "generated_at": generated_at([
            "Q03_各车间综合能耗排名.csv", "Q16_单耗异常日检测_2sigma.csv",
            "Q22_能耗突增预警_环比超25pct.csv",
        ]),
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
