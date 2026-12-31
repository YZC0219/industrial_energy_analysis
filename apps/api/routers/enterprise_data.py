"""Enterprise telemetry ingestion, quality scorecard, and quarantine inspection routes."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field, StrictBool, StringConstraints, model_validator

from apps import enterprise_analytics
from apps.api.auth import (
    Principal,
    auth_mode,
    authorize_plant,
    get_current_principal,
    require_writer,
)
from apps.api.routers.decisions import DecisionRoute, Input
from domain.carbon.emissions import (
    DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
    DEFAULT_REGION,
    list_carbon_factors,
)
from intelligence.optimization.grid_shift import WINDOWS
from pipelines.ingestion.enterprise_ingest import EnterpriseDataStore, csv_template

PlantId = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"),
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class PortfolioCandidatesRequest(Input):
    region: ShortText = DEFAULT_REGION
    custom_factor_kg_per_kwh: float | None = Field(
        default=None, ge=0.0, le=2.5, strict=True, allow_inf_nan=False
    )
    carbon_price_yuan_per_tco2: float = Field(
        default=DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
        ge=0.0,
        le=10_000.0,
        strict=True,
        allow_inf_nan=False,
    )
    block_hours: int = Field(default=6, strict=True)
    runs_per_year: int = Field(default=260, ge=1, le=366, strict=True)
    upfront_scale: float = Field(default=1.0, gt=0.0, le=10.0, strict=True, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_block_hours(self) -> PortfolioCandidatesRequest:
        if self.block_hours not in WINDOWS:
            raise ValueError(f"block_hours must be one of {WINDOWS}")
        return self


class IngestRequest(Input):
    plant_id: PlantId
    plant_name: ShortText | None = None
    industry: ShortText | None = None
    timezone: ShortText = "UTC"
    source_name: ShortText = "api_upload"
    mode: Literal["incremental", "backfill"] = "incremental"
    dry_run: StrictBool = False
    allow_update: StrictBool = False
    csv: str | None = Field(default=None, min_length=1, max_length=5_000_000)
    records: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=100_000)

    @model_validator(mode="after")
    def require_csv_or_records(self) -> IngestRequest:
        if (self.csv is None) == (self.records is None):
            raise ValueError("Provide exactly one of 'csv' or 'records'")
        return self


def _reader(principal: Principal = Depends(get_current_principal)) -> Principal:
    return principal


def _writer(principal: Principal = Depends(_reader)) -> Principal:
    require_writer(principal)
    return principal


def _subject(principal: Principal) -> str | None:
    return principal.subject if auth_mode() in {"token", "jwt"} else None


def _store() -> EnterpriseDataStore:
    return EnterpriseDataStore()


Reader = Annotated[Principal, Depends(_reader)]
Writer = Annotated[Principal, Depends(_writer)]

router = APIRouter(
    prefix="/api/v2/decisions/data",
    route_class=DecisionRoute,
    tags=["Enterprise Data"],
)


@router.get("/plants")
def list_plants(principal: Reader):
    """List registered enterprise plants visible to the caller."""
    items = [
        item
        for item in _store().list_plants()
        if principal.allows_plant(item["plant_id"])
    ]
    return {
        "items": items,
        "can_write": principal.can_write,
        "subject": _subject(principal),
    }


@router.get("/template.csv")
def download_template(principal: Reader, sample: bool = False):
    """Download a UTF-8 CSV template (optionally with 24-hour multi-meter sample rows)."""
    filename = "enterprise-telemetry-sample.csv" if sample else "enterprise-telemetry-template.csv"
    content = csv_template(sample=sample).encode("utf-8-sig")
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/ingest")
def ingest_telemetry(body: IngestRequest, principal: Writer):
    """Ingest CSV or JSON telemetry with incremental watermark & quarantine enforcement."""
    authorize_plant(principal, body.plant_id)
    store = _store()
    common_kwargs = dict(
        plant_name=body.plant_name,
        industry=body.industry,
        timezone_name=body.timezone,
        actor=principal.subject,
        source_name=body.source_name,
        mode=body.mode,
        dry_run=body.dry_run,
        allow_update=body.allow_update,
    )
    if body.csv is not None:
        return store.ingest_csv(body.plant_id, body.csv, **common_kwargs)
    assert body.records is not None
    return store.ingest_records(body.plant_id, body.records, **common_kwargs)


@router.get("/quality/{plant_id}")
def get_quality_report(plant_id: PlantId, principal: Reader):
    """Return the 5-dimension data quality report, gap windows, recent batches, and quarantine sample."""
    authorize_plant(principal, plant_id)
    return _store().quality_report(plant_id)


@router.get("/quarantine/{plant_id}")
def get_quarantine(
    plant_id: PlantId,
    principal: Reader,
    limit: int = Query(50, ge=1, le=500),
):
    """Inspect quarantined telemetry rows for a plant."""
    authorize_plant(principal, plant_id)
    items = _store().list_quarantine(plant_id, limit=limit)
    return {"plant_id": plant_id, "items": items}


@router.get("/carbon-factors")
def get_carbon_factors(principal: Reader):
    """Return supported regional grid Scope 2 emission factors."""
    return {
        "default_region": DEFAULT_REGION,
        "default_carbon_price_yuan_per_tco2": DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
        "items": list_carbon_factors(),
    }


@router.get("/analytics/{plant_id}")
def get_plant_analytics(
    plant_id: PlantId,
    principal: Reader,
    region: str = Query(DEFAULT_REGION, min_length=1, max_length=64),
    custom_factor_kg_per_kwh: float | None = Query(None, ge=0.0, le=2.5),
    carbon_price_yuan_per_tco2: float = Query(DEFAULT_CARBON_PRICE_YUAN_PER_TCO2, ge=0.0, le=10_000.0),
    block_hours: int = Query(6, ge=3, le=24),
    runs_per_year: int = Query(260, ge=1, le=366),
    meter_id: str | None = Query(None, min_length=1, max_length=64),
    date_utc: str | None = Query(None, min_length=10, max_length=10),
):
    """Compute 24h load profile, TOU tiers, Scope 2 carbon, and peak-shift scenarios from ingested telemetry."""
    authorize_plant(principal, plant_id)
    return enterprise_analytics.analyze_enterprise_plant(
        plant_id,
        region=region,
        custom_factor_kg_per_kwh=custom_factor_kg_per_kwh,
        carbon_price_yuan_per_tco2=carbon_price_yuan_per_tco2,
        block_hours=block_hours,
        runs_per_year=runs_per_year,
        meter_id=meter_id,
        date_utc=date_utc,
        store=_store(),
    )


@router.post("/portfolio-candidates/{plant_id}")
def export_portfolio_candidates(
    plant_id: PlantId,
    body: PortfolioCandidatesRequest,
    principal: Reader,
):
    """Export quantified enterprise shift & efficiency opportunities as CustomProject[] for MILP & Uncertainty."""
    authorize_plant(principal, plant_id)
    return enterprise_analytics.build_portfolio_candidates(
        plant_id,
        region=body.region,
        custom_factor_kg_per_kwh=body.custom_factor_kg_per_kwh,
        carbon_price_yuan_per_tco2=body.carbon_price_yuan_per_tco2,
        block_hours=body.block_hours,
        runs_per_year=body.runs_per_year,
        upfront_scale=body.upfront_scale,
        store=_store(),
    )
