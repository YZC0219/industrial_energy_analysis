"""Phase 2 Cross-Plant Energy, Cost, and Carbon Ranking API."""
from __future__ import annotations

import math
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
import pymysql

from apps.api.auth import Principal, get_current_principal, resolve_principal
from apps.api.dependencies import (
    is_mysql_backend,
    number,
    output_dir,
    parse_period_param,
    read_csv,
    unwrap_param,
)
from domain.assets.models import DEFAULT_PLANT_ID
from domain.energy.analysis_context import DEFAULT_CONTEXT, UnsupportedScope
from governance.semantic.catalog import snapshot_context
from governance.semantic.mysql_source import query_rows
from governance.metrics.scope_sql import plant_ranking_sql

router = APIRouter(prefix="/api/v1/plants", tags=["工厂对比"])

RankingMetric = Literal["tce", "cost_yuan", "co2_t"]
_VALID_METRICS = frozenset({"tce", "cost_yuan", "co2_t"})
_SHARE_KEY = {
    "tce": "tce_share_pct",
    "cost_yuan": "cost_share_pct",
    "co2_t": "co2_share_pct",
}


def _safe_float(value: Any, digits: int) -> float:
    num = float(value) if value is not None else 0.0
    if not math.isfinite(num):
        raise HTTPException(status_code=503, detail="工厂对比指标包含无效数值")
    return round(num, digits)


def _rank_items(items: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
    total_tce = math.fsum(item["tce"] for item in items)
    total_cost = math.fsum(item["cost_yuan"] for item in items)
    total_co2 = math.fsum(item["co2_t"] for item in items)

    for item in items:
        item["tce_share_pct"] = round(100.0 * item["tce"] / total_tce, 2) if total_tce > 0 else 0.0
        item["cost_share_pct"] = round(100.0 * item["cost_yuan"] / total_cost, 2) if total_cost > 0 else 0.0
        item["co2_share_pct"] = round(100.0 * item["co2_t"] / total_co2, 2) if total_co2 > 0 else 0.0

    # Compute standard competition rank for the selected metric (DESC, plant_id ASC).
    ordered = sorted(items, key=lambda row: (-row[metric], row["plant_id"]))
    share_field = _SHARE_KEY[metric]
    prev_val: float | None = None
    prev_rank = 0
    for idx, item in enumerate(ordered, start=1):
        val = item[metric]
        rank = prev_rank if (prev_val is not None and val == prev_val) else idx
        item["rank"] = rank
        item["metric_value"] = val
        item["share_pct"] = item[share_field]
        prev_val = val
        prev_rank = rank
    return ordered


@router.get("/ranking")
def get_plant_ranking(
    analysis_period: str | None = Query(
        default=None,
        description="分析周期 YYYY-MM-DD/YYYY-MM-DD",
    ),
    metric: RankingMetric = Query(
        default="tce",
        description="排序指标: tce / cost_yuan / co2_t",
    ),
    exclude_utility: bool = Query(
        default=False,
        description="是否剔除公用工程车间",
    ),
    principal: Principal = Depends(get_current_principal),
) -> dict[str, Any]:
    analysis_period = unwrap_param(analysis_period)
    metric = unwrap_param(metric)
    exclude_utility = bool(unwrap_param(exclude_utility))
    active_principal = resolve_principal(principal)

    if metric not in _VALID_METRICS:
        raise HTTPException(status_code=422, detail=f"不支持的排序指标: {metric!r}")

    parsed_period = parse_period_param(analysis_period, "analysis_period")

    if is_mysql_backend():
        period = parsed_period or DEFAULT_CONTEXT.analysis_period
        sql, params = plant_ranking_sql(
            period,
            allowed_plant_ids=active_principal.allowed_plant_ids,
            exclude_utility=exclude_utility,
        )
        try:
            raw_rows = query_rows(sql, params)
        except (OSError, pymysql.MySQLError) as exc:
            raise HTTPException(status_code=503, detail="MySQL 跨厂对比查询不可用") from exc

        items: list[dict[str, Any]] = []
        for row in raw_rows:
            items.append({
                "plant_id": str(row["plant_id"]),
                "plant_code": str(row.get("plant_code") or row["plant_id"]),
                "plant_name": str(row.get("plant_name") or row["plant_id"]),
                "region": row.get("region"),
                "industry_type": row.get("industry_type"),
                "active_days": int(row.get("active_days") or 0),
                "workshop_count": int(row.get("workshop_count") or 0),
                "tce": _safe_float(row.get("tce"), 4),
                "cost_yuan": _safe_float(row.get("cost_yuan"), 2),
                "co2_t": _safe_float(row.get("co2_t"), 3),
                "energy_rank": int(row.get("energy_rank") or 0),
            })

        ranked = _rank_items(items, metric)
        return {
            "period": str(period),
            "metric": metric,
            "exclude_utility": exclude_utility,
            "total": len(ranked),
            "items": ranked,
            "source": "mysql",
        }

    # CSV snapshot mode: single-plant view filtered by principal authorization.
    directory = output_dir()
    try:
        snap_ctx = snapshot_context(directory)
    except (UnsupportedScope, ValueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="分析快照清单缺失或无效") from exc

    snapshot_period = (snap_ctx or DEFAULT_CONTEXT).analysis_period
    if parsed_period is not None and parsed_period != snapshot_period:
        raise HTTPException(
            status_code=422,
            detail="CSV 快照与请求的分析周期不一致，请重新导出快照或切换 MySQL 实时后端",
        )
    period = parsed_period or snapshot_period
    snapshot_plant = (
        snap_ctx.plant_id
        if snap_ctx is not None and snap_ctx.plant_id is not None
        else DEFAULT_PLANT_ID
    )

    if not active_principal.allows_plant(snapshot_plant):
        return {
            "period": str(period),
            "metric": metric,
            "exclude_utility": exclude_utility,
            "total": 0,
            "items": [],
            "source": "csv",
        }

    totals_rows = read_csv("Q01_能源消费总览.csv", context=snap_ctx)
    totals_ex_rows = read_csv("Q02_剔除公用工程后的能耗总览.csv", context=snap_ctx)
    if not totals_rows or not totals_ex_rows:
        raise HTTPException(status_code=503, detail="总览查询结果为空")
    q01, q02 = totals_rows[0], totals_ex_rows[0]

    active_days = int(number(q01, "统计天数"))
    workshop_count = int(number(q01, "车间数"))
    if exclude_utility:
        tce = round(number(q02, "综合能耗_tce"), 4)
        cost_yuan = round(number(q02, "能源费用_元"), 2)
        co2_t = round(number(q02, "碳排放_tCO2"), 3)
        try:
            q03_rows = read_csv("Q03_各车间综合能耗排名.csv", context=snap_ctx)
            if q03_rows and "工序" in q03_rows[0]:
                non_util = [r for r in q03_rows if r.get("工序") != "公用工程"]
                workshop_count = len(non_util)
        except HTTPException:
            # Q03 is optional for minimal Q01+Q02 CSV fixtures.
            pass
    else:
        tce = round(number(q01, "综合能耗_tce"), 4)
        cost_yuan = round(number(q01, "能源费用_元"), 2)
        co2_t = round(number(q01, "碳排放_tCO2"), 3)

    single = {
        "plant_id": snapshot_plant,
        "plant_code": snapshot_plant,
        "plant_name": snapshot_plant,
        "region": None,
        "industry_type": None,
        "active_days": active_days,
        "workshop_count": workshop_count,
        "tce": tce,
        "cost_yuan": cost_yuan,
        "co2_t": co2_t,
        "energy_rank": 1,
    }
    ranked = _rank_items([single], metric)
    return {
        "period": str(period),
        "metric": metric,
        "exclude_utility": exclude_utility,
        "total": len(ranked),
        "items": ranked,
        "source": "csv",
    }
