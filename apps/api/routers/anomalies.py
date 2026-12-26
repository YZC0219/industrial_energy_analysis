from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from apps.api.dependencies import business_date, generated_at, number, read_csv

router = APIRouter()


@router.get("/api/v1/anomalies", tags=["异常"])
def anomalies(
    date_from: date | None = Query(default=None, description="包含的起始日期；月度告警按月首日筛选"),
    date_to: date | None = Query(default=None, description="包含的结束日期；月度告警按月首日筛选"),
    workshop_code: str | None = Query(default=None, min_length=1, max_length=16),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from 不能晚于 date_to")
    code_by_name = {
        row.get("车间编码", ""): row.get("车间", "")
        for row in read_csv("Q03_各车间综合能耗排名.csv")
    }
    workshop_codes = {name: code for code, name in code_by_name.items() if code and name}
    items: list[dict[str, Any]] = []
    for row in read_csv("Q16_单耗异常日检测_2sigma.csv"):
        code = row.get("车间编码") or workshop_codes.get(row.get("车间", ""))
        items.append({
            "event_date": business_date(row, "日期"), "period": "day", "workshop_code": code,
            "workshop": row.get("车间"), "alert_type": "unit_energy_2sigma",
            "metric": "单位产品能耗", "value": number(row, "单位产品能耗_kgce"),
            "expected": number(row, "车间均值"), "z_score": number(row, "Z值"),
            "evidence_source": "Q16_单耗异常日检测_2sigma.csv",
        })
    for row in read_csv("Q22_能耗突增预警_环比超25pct.csv"):
        event_date = business_date(row, "年月", monthly=True)
        items.append({
            "event_date": event_date, "period": "month",
            "workshop_code": workshop_codes.get(row.get("车间", "")),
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
        if workshop_code and item["workshop_code"] != workshop_code:
            continue
        selected.append(item)
    selected.sort(key=lambda item: (item["event_date"] or "", item["alert_type"],
                                    item["workshop"] or ""), reverse=True)
    return {"total": len(selected), "offset": offset, "limit": limit,
            "items": selected[offset:offset + limit],
            "generated_at": generated_at([
                "Q03_各车间综合能耗排名.csv", "Q16_单耗异常日检测_2sigma.csv",
                "Q22_能耗突增预警_环比超25pct.csv",
            ])}
