"""Opt-in decision APIs. The original apps.api.app:app contract is unchanged."""
from __future__ import annotations

import csv
import sqlite3
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from apps import decisions
from apps.api.auth import Principal, authorize_plant, get_current_principal, require_writer, workspace_plant
from domain.assets.models import DEFAULT_PLANT_ID
from domain.energy.decision_analysis import EvidenceGap
from domain.energy.remediation import Conflict
from intelligence.optimization.decision_plan import template
from intelligence.optimization.grid_shift import WINDOWS, Limits


class DecisionRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def respond(request: Request):
            if request.method == "POST":
                origin = request.headers.get("origin")
                if origin and origin != str(request.base_url).rstrip("/"):
                    raise HTTPException(403, "请在当前工作台提交操作")
                if request.headers.get("content-type", "").partition(";")[0].strip() != "application/json":
                    raise HTTPException(415, "请提交 JSON")
            try:
                response = await handler(request)
            except (Conflict, EvidenceGap) as exc:
                raise HTTPException(409, str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(503, "分析数据字段不完整，请检查输入快照") from exc
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except csv.Error as exc:
                raise HTTPException(422, "小时输入表格格式有误") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except (OSError, sqlite3.Error, RuntimeError) as exc:
                raise HTTPException(503, "请检查本地任务库、数据源或排程扩展依赖") from exc
            response.headers["Cache-Control"] = "no-store"
            return response
        return respond


router = APIRouter(prefix="/api/v2/decisions", route_class=DecisionRoute)
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
Token = Annotated[str, StringConstraints(pattern="^[0-9a-f]{64}$")]


def _iso(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期应为 YYYY-MM-DD")
    return value


Day = Annotated[date, BeforeValidator(_iso)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Hourly(Input):
    source: Text
    csv: str = Field(min_length=1, max_length=32768)
    kwh_per_unit: float = Field(gt=0, le=1e9, strict=True)
    site_limit_kw: float = Field(gt=0, le=1e9, strict=True)


class Simulation(Input):
    token: Token
    plan: Hourly


class Assignment(Input):
    token: Token
    actor: Name
    owner: Name
    reason: Text
    action: Text
    due_date: Day
    plan: Hourly | None = None
    plan_token: Token | None = None


class Event(Input):
    operation: Literal["start", "implement", "review", "cancel"]
    revision: int = Field(ge=1, strict=True)
    actor: Name
    note: Text
    implemented_on: Day | None = None
    review_token: Token | None = None


def _decision_reader(principal: Principal = Depends(get_current_principal)) -> Principal:
    # The existing ledger belongs to P01. Public meters have no remediation ledger.
    authorize_plant(principal, DEFAULT_PLANT_ID)
    return principal


def _decision_writer(principal: Principal = Depends(_decision_reader)) -> Principal:
    require_writer(principal)
    return principal


Reader = Annotated[Principal, Depends(_decision_reader)]
Writer = Annotated[Principal, Depends(_decision_writer)]


@router.get("/incidents")
def incidents(principal: Reader):
    return decisions.queue(principal=principal)


@router.get("/incidents/{incident_id}")
def assessment(incident_id: str, principal: Reader):
    return decisions.assessment(incident_id, principal=principal)


@router.get("/incidents/{incident_id}/hourly.csv")
def hourly_template(incident_id: str, token: Token, principal: Reader):
    snapshot = decisions.checked(incident_id, token, principal=principal)
    content = template(*decisions.plan_keys(snapshot), demo=snapshot["demo"])
    return Response(content.encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="hourly.csv"'})


@router.post("/incidents/{incident_id}/simulation")
def simulate(incident_id: str, body: Simulation, principal: Reader):
    return decisions.scenario(decisions.checked(incident_id, body.token, principal=principal), body.plan.model_dump())


@router.post("/incidents/{incident_id}/tasks", status_code=201)
def assign(incident_id: str, body: Assignment, principal: Writer):
    return decisions.assign(incident_id, body.model_dump(mode="json"), principal=principal)


@router.get("/tasks")
def tasks(principal: Reader):
    return {"items": decisions.ledger().list()}


@router.get("/tasks/{task_id}")
def task(task_id: str, principal: Reader):
    return decisions.ledger().get(task_id)


@router.get("/tasks/{task_id}/review")
def review(task_id: str, principal: Reader):
    return decisions.preview(decisions.ledger().get(task_id), principal=principal)


@router.post("/tasks/{task_id}/events")
def record(task_id: str, body: Event, principal: Writer):
    return decisions.record(task_id, body.model_dump(mode="json"), principal=principal)


Site = Literal["industrial1", "industrial2", "industrial3"]
Rate = Annotated[float, Field(ge=0, le=1000, strict=True, allow_inf_nan=False)]


class ShiftScenario(Input):
    date_utc: Day
    mode: Literal["auto", "baseline"] = "auto"
    flex_pct: int = Field(10, ge=0, le=100, strict=True)
    reserve: bool = Field(False, strict=True)
    block_hours: int = Field(6, strict=True, json_schema_extra={"enum": list(WINDOWS)})
    limit_kw: float | None = Field(None, gt=0, le=1e9, strict=True)
    idle_kw: float = Field(0, ge=0, le=1e9, strict=True)
    idle_start: int = Field(18, ge=0, lt=24, strict=True)
    idle_end: int = Field(21, gt=0, le=24, strict=True)
    prices_yuan_per_kwh: list[Rate] | None = Field(None, min_length=24, max_length=24)


@router.get("/opsd/{site}", tags=["OPSD"])
def public_electricity(site: Site,
                       principal: Principal = Depends(get_current_principal)):
    """Historical UTC grid imports, hourly readings, forecasts and candidate anomalies."""
    from apps.opsd import site_json
    authorize_plant(principal, workspace_plant(principal, "OPSD_DE"))

    try:
        return Response(content=site_json(site), media_type="application/json")
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(503, "公开电表快照缺失或校验失败，请检查 examples/opsd 数据文件") from exc


@router.post("/opsd/{site}/plan", tags=["OPSD"])
def electricity_plan(site: Site, body: ShiftScenario, principal: Principal = Depends(get_current_principal)):
    """Simulate a UTC day using a frozen forecast and 24 CNY/kWh prices. No writes."""
    from apps.opsd_plans import plan
    from domain.energy.load_profile import PlanGap

    authorize_plant(principal, workspace_plant(principal, "OPSD_DE"))
    options = body.model_dump(exclude={"date_utc", "mode", "prices_yuan_per_kwh"})
    try:
        return plan(site, body.date_utc.isoformat(), body.mode, Limits(**options), body.prices_yuan_per_kwh)
    except PlanGap as exc:
        raise HTTPException(409, str(exc)) from exc
