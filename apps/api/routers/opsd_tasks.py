"""Meter-scoped task routes available only on the local decision platform."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import Field, StrictBool, field_validator

from apps import opsd_portfolio, opsd_priorities, opsd_tasks as service
from apps.api.auth import (
    Principal, auth_mode, authorize_plant, get_current_principal, require_writer, workspace_plant,
)
from apps.api.routers.decisions import (
    Day, DecisionRoute, Input, Name, ShiftScenario, Site, Text, Token,
)
from domain.energy.grid_cost import scaled
from domain.energy.grid_readings import WINDOWS, template
from intelligence.optimization.plan_priority import REVIEW_HOURS


class DriverEvidence(Input):
    source: Text
    csv: str = Field(min_length=1, max_length=32768)


class MeterEvidence(Input):
    source: Text
    csv: str = Field(min_length=1, max_length=524288)
    drivers: DriverEvidence | None = None


Option = Literal["5", "10", "20", "reserve", "idle", "custom", "buffered"]
Amount = Annotated[float, Field(ge=0, le=1e9, strict=True, allow_inf_nan=False)]


class OptionCost(Input):
    upfront_yuan: Amount | None = None
    per_run_yuan: Amount | None = None
    confirm_idle: StrictBool = False

    @field_validator("upfront_yuan", "per_run_yuan")
    @classmethod
    def whole_cents(cls, value):
        if value is not None:
            scaled(value, 100, 10**9)
        return value


class PriorityTerms(Input):
    runs: int = Field(ge=1, le=10000, strict=True)
    max_payback_runs: int = Field(ge=0, le=10000, strict=True)
    runs_per_month: int | None = Field(None, ge=1, le=31, strict=True)
    max_review_hours: int = Field(ge=0, le=REVIEW_HOURS, strict=True)
    costs: dict[Option, OptionCost] | Literal["example"]


class PriorityQuery(Input):
    scenario: ShiftScenario
    custom: StrictBool = False
    terms: PriorityTerms | None = None


class PrioritySelection(Input):
    request: PriorityQuery
    priority_token: Token
    key: Option


class MeterAssignment(Input):
    scenario: ShiftScenario
    plan_token: Token
    priority: PrioritySelection | None = None
    kind: Literal["field", "replay"]
    owner: Name
    actor: Name
    due_date: Day
    action: Text
    reason: Text
    baseline: MeterEvidence | None = None
    window_days: int = Field(1, strict=True, json_schema_extra={"enum": [1, *WINDOWS]})

    @field_validator("window_days")
    @classmethod
    def supported_window(cls, value):
        if value not in (1, *WINDOWS):
            raise ValueError("window_length")
        return value


class MeterReview(Input):
    revision: int = Field(ge=1, strict=True)
    after: MeterEvidence | None = None


class MeterEvent(MeterReview):
    operation: Literal["start", "log", "implement", "review", "cancel"]
    actor: Name
    note: Text
    implemented_on: Day | None = None
    execution_ref: Text | None = None
    review_token: Token | None = None
    comparable: StrictBool | None = None


def _reader(principal: Principal = Depends(get_current_principal)) -> Principal:
    authorize_plant(principal, workspace_plant(principal, "OPSD_DE"))
    return principal


def _writer(principal: Principal = Depends(_reader)) -> Principal:
    require_writer(principal)
    return principal


def _subject(principal):
    return principal.subject if auth_mode() == "token" else None


Reader = Annotated[Principal, Depends(_reader)]
Writer = Annotated[Principal, Depends(_writer)]
router = APIRouter(prefix="/api/v2/decisions/opsd", route_class=DecisionRoute,
                   tags=["OPSD tasks"])


@router.post("/{site}/priorities", tags=["OPSD"])
def priorities(site: Site, body: PriorityQuery, principal: Reader):
    """Compare alternatives on frozen inputs. Missing terms request the labelled example."""
    return opsd_priorities.compare(site, body.model_dump(mode="json"))


@router.get("/{site}/measurement.csv")
def measurement(site: Site, principal: Reader, days: int = 1, start: Day | None = None):
    """Blank hourly template for one or more UTC days."""
    return Response(template(site, days, start).encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{site}-measurement.csv"'})


@router.get("/{site}/drivers.csv")
def drivers(site: Site, principal: Reader, days: int = 28, start: Day | None = None):
    """One row per UTC day, for production and temperature recorded at the site."""
    return Response(template(site, days, start, drivers=True).encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{site}-drivers.csv"'})


@router.get("/portfolio/summary")
def portfolio(principal: Reader, start: Day | None = None, end: Day | None = None):
    """Signed actuals in the selected observation dates and all-time single-day plan estimates."""
    return opsd_portfolio.summary(start, end)


@router.get("/{site}/tasks")
def list_tasks(site: Site, principal: Reader):
    return {"items": service.ledger(site).list(summarize=service.summary),
            "can_write": principal.can_write, "subject": _subject(principal),
            "today_utc": service.today().isoformat()}


@router.post("/{site}/tasks", status_code=201)
def assign_task(site: Site, body: MeterAssignment, principal: Writer):
    return service.assign(site, body.model_dump(mode="json"), _subject(principal) or body.actor)


@router.get("/{site}/tasks/{task_id}")
def task_detail(site: Site, task_id: str, principal: Reader):
    return service.detail(service.ledger(site).get(task_id))


@router.post("/{site}/tasks/{task_id}/review")
def preview_review(site: Site, task_id: str, body: MeterReview, principal: Reader):
    """Calculate a comparison without recording an outcome or a savings claim."""
    after = body.after.model_dump() if body.after else None
    return service.preview(service.ledger(site).get(task_id), body.revision, after)


@router.post("/{site}/tasks/{task_id}/events")
def save_event(site: Site, task_id: str, body: MeterEvent, principal: Writer):
    return service.record(site, task_id, body.model_dump(mode="json", exclude_none=True),
                          _subject(principal) or body.actor)
