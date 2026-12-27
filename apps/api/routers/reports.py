from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from apps.api.dependencies import business_date, generated_at, number, output_dir, read_csv

router = APIRouter()


@router.get("/api/v1/report-summary", tags=["报告"])
def report_summary() -> dict[str, Any]:
    totals_rows = read_csv("Q01_能源消费总览.csv")
    totals_ex_rows = read_csv("Q02_剔除公用工程后的能耗总览.csv")
    if not totals_rows or not totals_ex_rows:
        raise HTTPException(status_code=503, detail="总览查询结果为空")
    totals, totals_ex = totals_rows[0], totals_ex_rows[0]
    workshops = read_csv("Q03_各车间综合能耗排名.csv")
    daily = read_csv("Q28_各车间日度能耗与产量.csv")
    dates = [business_date(row, "日期") for row in daily]
    return {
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
        "anomaly_count": len(read_csv("Q16_单耗异常日检测_2sigma.csv")),
        "monthly_spike_count": len(read_csv("Q22_能耗突增预警_环比超25pct.csv")),
        "data_range": {"from": min(dates) if dates else None,
                       "to": max(dates) if dates else None},
        "generated_at": generated_at([
            "Q01_能源消费总览.csv", "Q02_剔除公用工程后的能耗总览.csv",
            "Q03_各车间综合能耗排名.csv", "Q16_单耗异常日检测_2sigma.csv",
            "Q22_能耗突增预警_环比超25pct.csv", "Q28_各车间日度能耗与产量.csv",
        ]),
    }


# The page follows the landing page and data explorer in the legacy route order.
page_router = APIRouter()


def report_html_path() -> Path | None:
    """Resolve the active report HTML, honoring an explicit override in demo mode."""
    primary = output_dir() / "report.html"
    if primary.is_file():
        return primary
    override = os.environ.get("ENERGY_REPORT_HTML", "").strip()
    if override:
        candidate = Path(override)
        if candidate.is_file():
            return candidate
    return None


@page_router.get("/report", include_in_schema=False)
def report_page():
    """Serve the built report so 操作台 can same-origin embed /diagnostics."""
    from fastapi.responses import FileResponse
    path = report_html_path()
    if path is None:
        raise HTTPException(status_code=503, detail="报告尚未生成：请先运行 python src/make_report.py")
    return FileResponse(path, headers={"Cache-Control": "no-store"})
