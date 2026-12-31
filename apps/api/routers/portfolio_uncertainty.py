"""FastAPI router for cross-plant portfolio uncertainty & stress-test analysis."""
from __future__ import annotations

import math

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field

from apps import portfolio_uncertainty as service
from apps.api.routers.decisions import DecisionRoute, Input, Name, Text
from apps.api.routers.opsd_tasks import Reader


class UncertaintyItem(Input):
    id: Name
    site: Name
    title: Text | None = None
    upfront_yuan: float = Field(ge=0.0, le=1e12, strict=True, allow_inf_nan=False)
    net_yuan: float = Field(ge=-1e12, le=1e12, strict=True, allow_inf_nan=False)
    saving_yuan: float | None = Field(None, ge=-1e12, le=1e12, strict=True, allow_inf_nan=False)


class UncertaintyParams(Input):
    tariff_volatility: float = Field(0.15, ge=0.0, le=1.0, strict=True, allow_inf_nan=False)
    forecast_error_std: float = Field(0.10, ge=0.0, le=1.0, strict=True, allow_inf_nan=False)
    forecast_bias: float = Field(0.0, ge=-0.5, le=0.5, strict=True, allow_inf_nan=False)
    tariff_correlation: float = Field(0.65, ge=0.0, le=1.0, strict=True, allow_inf_nan=False)
    simulations: int = Field(2000, ge=100, le=10000, strict=True)
    seed: int = Field(42, strict=True)


class UncertaintyAnalyzeRequest(UncertaintyParams):
    items: list[UncertaintyItem] = Field(min_length=1, max_length=200)


router = APIRouter(
    prefix="/api/v2/decisions/opsd/portfolio/uncertainty",
    route_class=DecisionRoute,
    tags=["OPSD Uncertainty"],
)


@router.get("/demo")
def uncertainty_demo(
    principal: Reader,
    tariff_volatility: float = Query(0.15, ge=0.0, le=1.0, allow_inf_nan=False),
    forecast_error_std: float = Query(0.10, ge=0.0, le=1.0, allow_inf_nan=False),
    forecast_bias: float = Query(0.0, ge=-0.5, le=0.5, allow_inf_nan=False),
    tariff_correlation: float = Query(0.65, ge=0.0, le=1.0, allow_inf_nan=False),
    simulations: int = Query(2000, ge=100, le=10000),
    seed: int = Query(42),
):
    """Run Monte Carlo uncertainty analysis on the default OPSD optimal portfolio."""
    for name, value in (
        ("tariff_volatility", tariff_volatility),
        ("forecast_error_std", forecast_error_std),
        ("forecast_bias", forecast_bias),
        ("tariff_correlation", tariff_correlation),
    ):
        if not math.isfinite(value):
            raise HTTPException(status_code=422, detail=f"invalid_{name}")
    return service.analyze_demo({
        "tariff_volatility": tariff_volatility,
        "forecast_error_std": forecast_error_std,
        "forecast_bias": forecast_bias,
        "tariff_correlation": tariff_correlation,
        "simulations": simulations,
        "seed": seed,
    })


@router.post("/analyze")
def uncertainty_analyze(body: UncertaintyAnalyzeRequest, principal: Reader):
    """Run Monte Carlo uncertainty analysis on caller-supplied portfolio items."""
    payload = body.model_dump(mode="json")
    items = payload.pop("items")
    return service.analyze_items(items, payload)


@router.post("/proposals/{proposal_id}")
def uncertainty_proposal(proposal_id: str, body: UncertaintyParams, principal: Reader):
    """Run Monte Carlo uncertainty analysis on a saved portfolio proposal."""
    return service.analyze_proposal(proposal_id, body.model_dump(mode="json"))
