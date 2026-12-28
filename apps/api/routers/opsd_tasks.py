"""Meter-scoped task routes available only on the local decision platform."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import Field, StrictBool

from apps import opsd_tasks as service
from apps.api.auth import (
    Principal, auth_mode, authorize_plant, get_current_principal, require_writer, workspace_plant,
)
from apps.api.routers.decisions import (
    Day, DecisionRoute, Input, Name, ShiftScenario, Site, Text, Token,
)
from domain.energy.grid_review import template


class MeterEvidence(Input):
    source: Text
    csv: str = Field(min_length=1, max_length=32768)


class MeterAssignment(Input):
    scenario: ShiftScenario
    plan_token: Token
    kind: Literal["field", "replay"]
    owner: Name
    actor: Name
    due_date: Day
    action: Text
    reason: Text
    baseline: MeterEvidence | None = None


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
router = APIRouter(prefix="/api/v2/decisions/opsd/{site}", route_class=DecisionRoute,
                   tags=["OPSD tasks"])


@router.get("/measurement.csv")
def measurement(site: Site, principal: Reader):
    """Blank hourly CSV for a single UTC day on the current meter."""
    return Response(template(site).encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{site}-measurement.csv"'})


@router.get("/tasks")
def list_tasks(site: Site, principal: Reader):
    return {"items": service.ledger(site).list(summarize=service.summary),
            "can_write": principal.can_write, "subject": _subject(principal),
            "today_utc": service.today().isoformat()}


@router.post("/tasks", status_code=201)
def assign_task(site: Site, body: MeterAssignment, principal: Writer):
    return service.assign(site, body.model_dump(mode="json"), _subject(principal) or body.actor)


@router.get("/tasks/{task_id}")
def task_detail(site: Site, task_id: str, principal: Reader):
    return service.detail(service.ledger(site).get(task_id))


@router.post("/tasks/{task_id}/review")
def preview_review(site: Site, task_id: str, body: MeterReview, principal: Reader):
    """Calculate a comparison without recording an outcome or a savings claim."""
    after = body.after.model_dump() if body.after else None
    return service.preview(service.ledger(site).get(task_id), body.revision, after)


@router.post("/tasks/{task_id}/events")
def save_event(site: Site, task_id: str, body: MeterEvent, principal: Writer):
    return service.record(site, task_id, body.model_dump(mode="json", exclude_none=True),
                          _subject(principal) or body.actor)
