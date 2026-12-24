from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from apps.api.dependencies import generated_at, read_csv
from governance.consumers import daily_totals

router = APIRouter()


@router.get("/api/v1/metrics", tags=["指标"])
def metrics(
    date_from: date | None = Query(default=None, description="包含的起始业务日期"),
    date_to: date | None = Query(default=None, description="包含的结束业务日期"),
    workshop_code: str | None = Query(default=None, min_length=1, max_length=16),
) -> dict[str, Any]:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from 不能晚于 date_to")
    rows = read_csv("Q28_各车间日度能耗与产量.csv")
    try:
        totals = daily_totals(rows, date_from, date_to, workshop_code)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=503, detail="车间日指标产物缺失或无效") from exc
    selected = totals["rows"]
    dates = {row["日期"] for row in selected if row.get("日期")}
    return {
        "filters": {"date_from": date_from, "date_to": date_to,
                    "workshop_code": workshop_code},
        "record_days": len(dates),
        "workshop_days": len(selected),
        "workshops": len({row.get("车间编码") for row in selected if row.get("车间编码")}),
        "tce": round(totals["total_energy_tce"], 4),
        "cost_yuan": round(totals["total_cost_yuan"], 2),
        "co2_t": round(totals["total_carbon_tco2"], 3),
        "data_as_of": max(dates) if dates else None,
        "generated_at": generated_at(["Q28_各车间日度能耗与产量.csv"]),
    }
