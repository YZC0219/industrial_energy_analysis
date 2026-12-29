"""Read-only, same-origin plant workspace shared by both API entry points."""
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from apps import opsd, opsd_periods, opsd_plans, opsd_priorities
from apps.api.auth import Principal, authorize_plant, get_current_principal, workspace_plant
from apps.api.dependencies import ROOT
from apps.report.industrial import SOURCES, report

router = APIRouter(include_in_schema=False)
SHELL = ROOT / "apps/web/opsd_replay"
SHARED = ROOT / "apps/web/decision_ui"
TYPES = {
    "boot.js": "text/javascript", "locale.js": "text/javascript", "mark.svg": "image/svg+xml",
    "priority.js": "text/javascript", "priority_view.js": "text/javascript", "priority.css": "text/css",
    "shift.js": "text/javascript", "shift_view.js": "text/javascript", "period_view.js": "text/javascript", "shift.css": "text/css",
    "workspace.css": "text/css", "electricity.css": "text/css", "curves.js": "text/javascript",
    "electricity.js": "text/javascript", "model_review.js": "text/javascript", "evidence.js": "text/javascript",
}
NO_STORE = {"Cache-Control": "no-store"}


@router.get("/opsd")
def opsd_redirect(request: Request):
    return RedirectResponse("/opsd/" + ("?" + request.url.query if request.url.query else ""))


@router.get("/opsd/")
def opsd_page(request: Request):
    page = (SHELL / "index.html").read_text(encoding="utf-8")
    # Standalone apps.api.app has no decisions router. Only show reachable destinations.
    platform = request.scope.get("app_root_path") is not None
    if platform:
        page = page.replace("data-plant-workspace", "data-plant-workspace data-live-plans", 1)
    return HTMLResponse(page.replace("__WORKSPACE__", "/decisions" if platform else "/")
                        .replace("__APPS__", "/applications" if platform else "/"), headers=NO_STORE)


@router.get("/opsd/{asset}")
def opsd_asset(asset: str, request: Request):
    site, _, extension = asset.partition(".")
    plans = re.fullmatch(r"([0-9]{4}-[0-9]{2})\.(plans|priorities)\.json", extension)
    if site in ("industrial1", "industrial2", "industrial3") and (extension in ("json", "reviews.json") or plans):
        principal = get_current_principal(request)
        authorize_plant(principal, workspace_plant(principal, "OPSD_DE"))
        try:
            if extension == "reviews.json":
                raw = opsd_periods.public_json(site)
            elif plans and plans[2] == "priorities":
                raw = opsd_priorities.public_month(site, plans[1])
            else:
                raw = opsd_plans.monthly_plans(site).get(plans[1]) if plans else opsd.site_json(site)
            if raw is None:
                raise HTTPException(404, "无此月份的试算方案")
            return Response(raw, media_type="application/json", headers=NO_STORE)
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(503, "电表快照缺失或校验失败") from exc
    if asset not in TYPES:
        raise HTTPException(404, "资源不存在")
    directory = SHELL if asset == "boot.js" else SHARED
    return FileResponse(directory / asset, media_type=TYPES[asset], headers={"Cache-Control": "no-cache"})


@router.get("/real-report/{plant_id}")
def real_report_page(plant_id: str, forecast: Literal["baseline", "auto"] = "baseline",
                     principal: Principal = Depends(get_current_principal)):
    authorize_plant(principal, workspace_plant(principal, plant_id))
    if plant_id not in SOURCES:
        raise HTTPException(404, "工业报告不存在")
    try:
        return HTMLResponse(report(plant_id, forecast), headers=NO_STORE)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(503, "工业数据缺失或校验失败") from exc
