"""Meter-scoped task routes available only on the local decision platform."""
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import Field, StrictBool, field_validator, model_validator

from apps import opsd_portfolio, opsd_portfolio_plan, opsd_priorities, opsd_tasks as service, portfolio_ledger, portfolio_replans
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
    return principal.subject if auth_mode() in {"token", "jwt"} else None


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


class PortfolioOptionOverride(Input):
    upfront_yuan: Amount | None = None
    per_run_yuan: Amount | None = None
    staff: int | None = Field(None, ge=0, le=1000, strict=True)
    lead_days: int | None = Field(None, ge=0, le=3650, strict=True)
    confirm_idle: StrictBool | None = None

    @field_validator("upfront_yuan", "per_run_yuan")
    @classmethod
    def whole_cents(cls, value):
        if value is not None:
            scaled(value, 100, 10**9)
        return value


class CustomPortfolioProject(Input):
    id: Name
    site: Name
    group: Name | None = None
    title: Text
    title_en: Text | None = None
    upfront_yuan: Amount
    net_yuan: float = Field(ge=-1e9, le=1e9, strict=True, allow_inf_nan=False)
    saving_yuan: float | None = Field(None, ge=-1e9, le=1e9, strict=True, allow_inf_nan=False)
    staff: int = Field(0, ge=0, le=10000, strict=True)
    lead_days: int = Field(0, ge=0, le=3650, strict=True)
    risk_hours: int = Field(0, ge=0, le=10000, strict=True)
    payback_runs: int | None = Field(None, ge=0, le=10000, strict=True)
    requires_idle_confirm: StrictBool = False
    confirm_idle: StrictBool = False

    @field_validator("upfront_yuan", "net_yuan", "saving_yuan")
    @classmethod
    def whole_cents(cls, value):
        if value is not None:
            scaled(abs(value), 100, 10**12)
        return value


PresetKey = Literal["5", "10", "20", "reserve", "idle"]


class PortfolioOptimizeQuery(Input):
    source: Literal["opsd", "custom"] = "opsd"
    date_utc: Day = date(2016, 11, 29)
    mode: Literal["auto", "baseline"] = "auto"
    sites: list[Site] | None = Field(None, min_length=1, max_length=3)
    runs: int = Field(12, ge=1, le=10000, strict=True)
    budget_yuan: Amount = 15.0
    schedule_mode: Literal["parallel", "staggered"] = "parallel"
    staff_limit: int = Field(2, ge=0, le=10000, strict=True)
    max_lead_days: int = Field(14, ge=0, le=3650, strict=True)
    max_payback_runs: int | None = Field(6, ge=0, le=10000, strict=True)
    max_review_hours: int = Field(24, ge=0, le=REVIEW_HOURS, strict=True)
    max_risk_hours: int | None = Field(None, ge=0, le=10000, strict=True)
    max_total_risk_hours: int | None = Field(24, ge=0, le=100000, strict=True)
    max_projects: int | None = Field(3, ge=1, le=100, strict=True)
    risk_penalty_yuan: Amount = 0.0
    confirm_idle: StrictBool = False
    option_overrides: dict[PresetKey, PortfolioOptionOverride] | None = None
    projects: list[CustomPortfolioProject] | None = Field(None, min_length=1, max_length=100)

    @field_validator("budget_yuan", "risk_penalty_yuan")
    @classmethod
    def whole_cents(cls, value):
        scaled(value, 100, 10**12)
        return value


@router.get("/portfolio/summary")
def portfolio(principal: Reader, start: Day | None = None, end: Day | None = None):
    """Signed actuals in the selected observation dates and all-time single-day plan estimates."""
    return opsd_portfolio.summary(start, end)


@router.get("/portfolio/optimize/defaults", tags=["OPSD"])
def portfolio_optimize_defaults(principal: Reader):
    """Illustrative default policies for German 3-site optimization and a 100k CNY enterprise example."""
    return {
        "version": opsd_portfolio_plan.VERSION,
        "opsd_policy": opsd_portfolio_plan.DEFAULT_OPSD_POLICY,
        "example_option_params": opsd_portfolio_plan.EXAMPLE_OPTION_PARAMS,
        "enterprise_demo": opsd_portfolio_plan.ENTERPRISE_DEMO,
        "device_control": False,
        "is_estimate": True,
    }


class PortfolioCsvImportQuery(Input):
    csv: str = Field(min_length=1, max_length=131072)
    budget_yuan: Amount = 100000.0
    schedule_mode: Literal["parallel", "staggered"] = "parallel"
    staff_limit: int = Field(8, ge=0, le=10000, strict=True)
    max_lead_days: int = Field(45, ge=0, le=3650, strict=True)
    max_risk_hours: int = Field(24, ge=0, le=10000, strict=True)
    max_total_risk_hours: int | None = Field(45, ge=0, le=100000, strict=True)
    max_projects: int | None = Field(5, ge=1, le=100, strict=True)
    max_payback_runs: int | None = Field(18, ge=0, le=10000, strict=True)
    risk_penalty_yuan: Amount = 0.0

    @field_validator("budget_yuan", "risk_penalty_yuan")
    @classmethod
    def whole_cents(cls, value):
        scaled(value, 100, 10**12)
        return value


@router.get("/portfolio/template.csv", tags=["OPSD"])
def portfolio_template_csv(principal: Reader, sample: bool = False):
    """Download UTF-8 CSV template for batch importing multi-plant candidate projects."""
    content = opsd_portfolio_plan.projects_csv_template(sample=sample)
    name = "EnergyTrace-portfolio-sample.csv" if sample else "EnergyTrace-portfolio-template.csv"
    return Response(content.encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/portfolio/import-csv", tags=["OPSD"])
def portfolio_import_csv(body: PortfolioCsvImportQuery, principal: Reader):
    """Parse a UTF-8 CSV of cross-plant projects and solve the exact optimal portfolio."""
    projects = opsd_portfolio_plan.parse_projects_csv(body.csv)
    payload = {**body.model_dump(mode="json", exclude={"csv"}), "projects": projects}
    result = opsd_portfolio_plan.optimize_custom(payload)
    return {**result, "projects": projects}


class PortfolioProposalCreate(Input):
    title: Name
    actor: Name
    rationale: Text
    request: PortfolioOptimizeQuery
    portfolio_token: Token


class PortfolioProposalEvent(Input):
    operation: Literal["approve", "reject", "withdraw"]
    revision: int = Field(ge=1, strict=True)
    actor: Name
    note: Text


class PortfolioProposalDispatch(Input):
    revision: int = Field(ge=1, strict=True)
    actor: Name
    owner: Name
    kind: Literal["replay"] = "replay"
    window_days: Literal[1, 7, 14, 28] = 7
    due_date: Day | None = None
    note: Text = "按已批准跨厂投资组合一键下发各厂历史对比演练任务"


@router.get("/portfolio/proposals", tags=["OPSD"])
def list_portfolio_proposals(principal: Reader):
    """List saved cross-plant investment portfolio approval proposals."""
    return {
        "items": portfolio_ledger.store().list(),
        "can_write": principal.can_write,
        "subject": _subject(principal),
    }


@router.post("/portfolio/proposals", status_code=201, tags=["OPSD"])
def create_portfolio_proposal(body: PortfolioProposalCreate, principal: Writer):
    """Verify SHA-256 portfolio_token on server and submit an immutable portfolio for approval."""
    payload = body.model_dump(mode="json")
    return portfolio_ledger.submit_proposal(payload, _subject(principal) or body.actor)


@router.get("/portfolio/proposals/{proposal_id}", tags=["OPSD"])
def get_portfolio_proposal(proposal_id: str, principal: Reader):
    """Retrieve a saved portfolio approval proposal and its full audit history."""
    return portfolio_ledger.store().get(proposal_id)


@router.post("/portfolio/proposals/{proposal_id}/events", tags=["OPSD"])
def record_portfolio_proposal_event(proposal_id: str, body: PortfolioProposalEvent, principal: Writer):
    """Approve, reject or withdraw a portfolio proposal with optimistic concurrency."""
    return portfolio_ledger.store().transition(
        proposal_id,
        operation=body.operation,
        revision=body.revision,
        actor=_subject(principal) or body.actor,
        note=body.note,
    )


@router.post("/portfolio/proposals/{proposal_id}/dispatch", tags=["OPSD"])
def dispatch_portfolio_proposal(proposal_id: str, body: PortfolioProposalDispatch, principal: Writer):
    """Atomically dispatch an approved OPSD portfolio proposal into per-site remediation tasks."""
    return portfolio_ledger.dispatch_proposal(
        proposal_id,
        body.model_dump(mode="json"),
        _subject(principal) or body.actor,
    )


@router.get("/portfolio/proposals/{proposal_id}/execution", tags=["OPSD"])
def portfolio_proposal_execution(proposal_id: str, principal: Reader):
    """Track live remediation execution and strictly separated expected/replay/verified outcomes."""
    return portfolio_ledger.execution_status(proposal_id)


PositiveDay = Annotated[int, Field(ge=1, le=3650, strict=True)]


class ReplanReference(Input):
    field_task_id: str | None = Field(None, pattern="^[a-f0-9]{32}$")
    reported_net_yuan: float | None = Field(None, ge=-1e9, le=1e9, strict=True, allow_inf_nan=False)
    source: Text | None = None

    @model_validator(mode="after")
    def one_basis(self):
        if self.field_task_id is not None:
            if self.reported_net_yuan is not None or self.source is not None:
                raise ValueError("ambiguous_reference")
        elif self.reported_net_yuan is None or self.source is None:
            raise ValueError("need_report_source")
        else:
            scaled(abs(self.reported_net_yuan), 100, 10**9)
        return self


class ReplanConditions(Input):
    as_of_day: PositiveDay
    staff_limit: int = Field(ge=0, le=10000, strict=True)
    restore_day: PositiveDay | None = None
    ready_days: dict[Name, PositiveDay] = Field(default_factory=dict, max_length=100)
    remaining_days: dict[Name, PositiveDay] = Field(default_factory=dict, max_length=100)
    references: dict[Name, ReplanReference] = Field(default_factory=dict, max_length=100)


class ReplanPreview(Input):
    revision: int = Field(ge=1, strict=True)
    conditions: ReplanConditions

    def request(self):
        data = self.model_dump(mode="json", exclude_none=True)
        data["conditions"].setdefault("restore_day", None)
        return data


class ReplanApply(ReplanPreview):
    preview_token: Token
    actor: Name
    note: Text


@router.get("/portfolio/proposals/{proposal_id}/replan", tags=["OPSD"])
def replan_context(proposal_id: str, principal: Reader):
    """Read the original approval, effective plan, task states and eligible reference observations."""
    return {**portfolio_replans.context(proposal_id), "subject": _subject(principal), "can_write": principal.can_write}


@router.post("/portfolio/proposals/{proposal_id}/replan/preview", tags=["OPSD"])
def preview_replan(proposal_id: str, body: ReplanPreview, principal: Reader):
    """Compare schedules without changing the proposal or any tasks."""
    return portfolio_replans.preview(proposal_id, body.request())


@router.post("/portfolio/proposals/{proposal_id}/replan", tags=["OPSD"])
def apply_replan(proposal_id: str, body: ReplanApply, principal: Writer):
    """Record a reviewed schedule and its affected, not-yet-started tasks together."""
    return portfolio_replans.apply(proposal_id, body.request(), _subject(principal) or body.actor)


@router.post("/portfolio/optimize", tags=["OPSD"])
def portfolio_optimize(body: PortfolioOptimizeQuery, principal: Reader):
    """Select the exact optimal cross-plant portfolio under budget, staff, lead-time and risk limits."""
    payload = body.model_dump(mode="json")
    if body.source == "custom":
        if not body.projects:
            raise ValueError("missing_projects")
        if payload.get("max_risk_hours") is None:
            payload["max_risk_hours"] = payload["max_review_hours"]
        return opsd_portfolio_plan.optimize_custom(payload)
    if body.projects is not None:
        raise ValueError("unexpected_projects")
    if body.sites is not None and len(set(body.sites)) != len(body.sites):
        raise ValueError("duplicate_site")
    return opsd_portfolio_plan.optimize_opsd(payload)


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
