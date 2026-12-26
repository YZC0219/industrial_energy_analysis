from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from apps.api.auth import (
    Principal,
    authorize_plant,
    get_current_principal,
    resolve_principal,
)
from apps.api.dependencies import (
    business_date,
    generated_at,
    number,
    output_dir,
    read_csv,
    resolve_request_context,
    unwrap_param,
)
from domain.assets.models import DEFAULT_PLANT_ID
from domain.energy.analysis_context import UnsupportedScope
from governance.catalog import snapshot_context
from governance.period_sql import has_custom_periods

router = APIRouter()


@router.get("/api/v1/report-summary", tags=["报告"])
def report_summary(
    plant_id: str | None = Query(default=None, description="工厂业务主键，如 P01"),
    analysis_period: str | None = Query(default=None, description="分析周期 YYYY-MM-DD/YYYY-MM-DD"),
    baseline_period: str | None = Query(default=None, description="基准周期 YYYY-MM-DD/YYYY-MM-DD"),
    comparison_period: str | None = Query(default=None, description="对比周期 YYYY-MM-DD/YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
) -> dict[str, Any]:
    plant_id = unwrap_param(plant_id)
    analysis_period = unwrap_param(analysis_period)
    baseline_period = unwrap_param(baseline_period)
    comparison_period = unwrap_param(comparison_period)

    ctx = resolve_request_context(
        plant_id=plant_id,
        analysis_period=analysis_period,
        baseline_period=baseline_period,
        comparison_period=comparison_period,
        principal=principal,
    )

    totals_rows = read_csv("Q01_能源消费总览.csv", context=ctx)
    totals_ex_rows = read_csv("Q02_剔除公用工程后的能耗总览.csv", context=ctx)
    if not totals_rows or not totals_ex_rows:
        raise HTTPException(status_code=503, detail="总览查询结果为空")
    totals, totals_ex = totals_rows[0], totals_ex_rows[0]
    workshops = read_csv("Q03_各车间综合能耗排名.csv", context=ctx)
    daily = read_csv("Q28_各车间日度能耗与产量.csv", context=ctx)
    dates = [business_date(row, "日期") for row in daily]
    payload: dict[str, Any] = {
        "totals": {
            "days": int(number(totals, "统计天数")),
            "workshops": int(number(totals, "车间数")),
            "energy_types": int(number(totals, "能源品种数")),
            "tce": number(totals, "综合能耗_tce"),
            "tce_excluding_utility": number(totals_ex, "综合能耗_tce"),
            "cost_yuan": number(totals, "能源费用_元"),
            "co2_t": number(totals, "碳排放_tCO2"),
        },
        "top_workshops": [{
            "workshop_code": row.get("车间编码"), "workshop": row.get("车间"),
            "tce": number(row, "综合能耗_tce"),
            "cost_yuan": number(row, "能源费用_元"),
            "co2_t": number(row, "碳排放_tCO2"),
        } for row in workshops[:5]],
        "anomaly_count": len(read_csv("Q16_单耗异常日检测_2sigma.csv", context=ctx)),
        "monthly_spike_count": len(read_csv("Q22_能耗突增预警_环比超25pct.csv", context=ctx)),
        "data_range": {"from": min(dates) if dates else None,
                       "to": max(dates) if dates else None},
        "generated_at": generated_at([
            "Q01_能源消费总览.csv", "Q02_剔除公用工程后的能耗总览.csv",
            "Q03_各车间综合能耗排名.csv", "Q16_单耗异常日检测_2sigma.csv",
            "Q22_能耗突增预警_环比超25pct.csv", "Q28_各车间日度能耗与产量.csv",
        ]),
    }
    if ctx is not None and (ctx.plant_id is not None or has_custom_periods(ctx)):
        payload["context"] = {
            "plant_id": ctx.plant_id,
            "analysis_period": str(ctx.analysis_period),
        }
        if has_custom_periods(ctx):
            payload["analysis_context"] = ctx.periods()
    return payload


# The page follows the landing page and data explorer in the legacy route order.
page_router = APIRouter()


@page_router.get("/report", include_in_schema=False)
def report_page(principal: Principal = Depends(get_current_principal)):
    """Serve the built report so 操作台 can same-origin embed /diagnostics."""
    from fastapi.responses import FileResponse
    active_principal = resolve_principal(principal)
    target_dir = output_dir()
    if active_principal.allowed_plant_ids is not None:
        try:
            snap_ctx = snapshot_context(target_dir)
        except (UnsupportedScope, ValueError, OSError) as exc:
            raise HTTPException(status_code=503, detail="分析快照清单缺失或无效") from exc
        snapshot_plant = (
            snap_ctx.plant_id
            if snap_ctx is not None and snap_ctx.plant_id is not None
            else DEFAULT_PLANT_ID
        )
        authorize_plant(active_principal, snapshot_plant)
    path = target_dir / "report.html"
    if not path.is_file():
        raise HTTPException(status_code=503, detail="报告尚未生成：请先运行 python src/make_report.py")
    return FileResponse(path, headers={"Cache-Control": "no-store"})
