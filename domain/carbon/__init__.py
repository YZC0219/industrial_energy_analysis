"""Carbon accounting and regional grid Scope 2 emission factor helpers."""
from domain.carbon.emissions import (
    CARBON_FACTORS,
    DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
    DEFAULT_REGION,
    compute_marginal_abatement_cost,
    compute_scope2_emissions,
    compute_shift_carbon_delta,
    hourly_marginal_factors,
    list_carbon_factors,
    resolve_carbon_factor,
)

__all__ = [
    "CARBON_FACTORS",
    "DEFAULT_CARBON_PRICE_YUAN_PER_TCO2",
    "DEFAULT_REGION",
    "compute_marginal_abatement_cost",
    "compute_scope2_emissions",
    "compute_shift_carbon_delta",
    "hourly_marginal_factors",
    "list_carbon_factors",
    "resolve_carbon_factor",
]
