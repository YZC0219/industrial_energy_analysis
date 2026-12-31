"""Scope 2 electricity carbon accounting, marginal grid intensity, and abatement cost (MAC).

Separates two distinct accounting conventions transparently:
1. Location-based Scope 2 (flat regional average factor): pure energy-conserving load shifts
   yield exactly 0.0 tCO2 delta; only direct kWh reductions yield location-based abatement.
2. Time-varying marginal grid estimate: maps peak/flat/valley TOU price tiers to conservative
   marginal intensity multipliers (1.12x / 1.00x / 0.88x) to estimate marginal CO2 avoidance
   from shifting demand away from peaker-plant hours.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

DEFAULT_REGION = "CN_NATIONAL"
DEFAULT_CARBON_PRICE_YUAN_PER_TCO2 = 90.0

# Reference electricity grid emission factors (kgCO2 / kWh).
CARBON_FACTORS: dict[str, dict[str, Any]] = {
    "CN_NATIONAL": {
        "region": "CN_NATIONAL",
        "name_zh": "中国全国电网平均因子",
        "name_en": "China National Grid Average",
        "factor_kg_per_kwh": 0.5703,
        "reference": "MEE National Grid Baseline (reference)",
    },
    "CN_EAST": {
        "region": "CN_EAST",
        "name_zh": "华东区域电网",
        "name_en": "East China Regional Grid",
        "factor_kg_per_kwh": 0.5580,
        "reference": "Regional Grid Reference Factor",
    },
    "CN_NORTH": {
        "region": "CN_NORTH",
        "name_zh": "华北区域电网",
        "name_en": "North China Regional Grid",
        "factor_kg_per_kwh": 0.6650,
        "reference": "Regional Grid Reference Factor",
    },
    "CN_SOUTH": {
        "region": "CN_SOUTH",
        "name_zh": "南方区域电网",
        "name_en": "South China Regional Grid",
        "factor_kg_per_kwh": 0.4510,
        "reference": "Regional Grid Reference Factor",
    },
    "CN_CENTRAL": {
        "region": "CN_CENTRAL",
        "name_zh": "华中区域电网",
        "name_en": "Central China Regional Grid",
        "factor_kg_per_kwh": 0.4920,
        "reference": "Regional Grid Reference Factor",
    },
    "CN_NORTHWEST": {
        "region": "CN_NORTHWEST",
        "name_zh": "西北区域电网",
        "name_en": "Northwest China Regional Grid",
        "factor_kg_per_kwh": 0.6180,
        "reference": "Regional Grid Reference Factor",
    },
    "CN_NORTHEAST": {
        "region": "CN_NORTHEAST",
        "name_zh": "东北区域电网",
        "name_en": "Northeast China Regional Grid",
        "factor_kg_per_kwh": 0.6420,
        "reference": "Regional Grid Reference Factor",
    },
    "DE_GRID": {
        "region": "DE_GRID",
        "name_zh": "德国电网参考因子",
        "name_en": "Germany Grid Reference",
        "factor_kg_per_kwh": 0.3800,
        "reference": "UBA Germany Electricity Mix (reference)",
    },
    "EU_AVG": {
        "region": "EU_AVG",
        "name_zh": "欧盟电网平均因子",
        "name_en": "EU-27 Grid Average",
        "factor_kg_per_kwh": 0.2510,
        "reference": "EEA EU-27 Grid Intensity (reference)",
    },
}

_PEAK_MARGINAL_MULTIPLIER = 1.12
_FLAT_MARGINAL_MULTIPLIER = 1.00
_VALLEY_MARGINAL_MULTIPLIER = 0.88


def list_carbon_factors() -> list[dict[str, Any]]:
    """Return all supported regional grid emission factors."""
    return [dict(item) for item in CARBON_FACTORS.values()]


def _validate_finite_non_negative(value: float, field: str, upper: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    val = float(value)
    if not math.isfinite(val) or val < 0.0 or val > upper:
        raise ValueError(f"{field} must be within [0, {upper}]")
    return val


def resolve_carbon_factor(
    region: str = DEFAULT_REGION,
    custom_factor_kg_per_kwh: float | None = None,
) -> dict[str, Any]:
    """Resolve regional emission factor or validate a caller-supplied custom override."""
    if custom_factor_kg_per_kwh is not None:
        factor = _validate_finite_non_negative(
            custom_factor_kg_per_kwh, "custom_factor_kg_per_kwh", 2.5
        )
        return {
            "region": "CUSTOM",
            "name_zh": "自定义电网排放因子",
            "name_en": "Custom Grid Emission Factor",
            "factor_kg_per_kwh": round(factor, 4),
            "reference": "Caller-supplied custom override",
        }
    key = (region or DEFAULT_REGION).strip().upper()
    if key not in CARBON_FACTORS:
        supported = ", ".join(sorted(CARBON_FACTORS))
        raise ValueError(f"Unsupported carbon region '{region}'. Supported: {supported}")
    return dict(CARBON_FACTORS[key])


def hourly_marginal_factors(
    base_factor_kg_per_kwh: float,
    prices_24h: Sequence[float],
) -> list[float]:
    """Derive 24h conservative marginal grid intensity factors aligned with TOU tiers.

    When all 24 tariffs are identical (flat pricing), marginal factors equal the flat base
    factor so no spurious marginal carbon delta is fabricated.
    """
    base = _validate_finite_non_negative(base_factor_kg_per_kwh, "base_factor_kg_per_kwh", 2.5)
    if len(prices_24h) != 24:
        raise ValueError("Expected 24 hourly tariff values")
    clean_prices = [_validate_finite_non_negative(p, "price", 100.0) for p in prices_24h]
    lo = min(clean_prices)
    hi = max(clean_prices)
    if hi - lo <= 1e-9:
        return [round(base, 6)] * 24
    span = hi - lo
    low_cut = lo + span / 3.0
    high_cut = lo + 2.0 * span / 3.0
    factors: list[float] = []
    for price in clean_prices:
        if price >= high_cut - 1e-9:
            mult = _PEAK_MARGINAL_MULTIPLIER
        elif price <= low_cut + 1e-9:
            mult = _VALLEY_MARGINAL_MULTIPLIER
        else:
            mult = _FLAT_MARGINAL_MULTIPLIER
        factors.append(round(base * mult, 6))
    return factors


def compute_scope2_emissions(
    hourly_kwh: Sequence[float],
    prices_24h: Sequence[float],
    *,
    region: str = DEFAULT_REGION,
    custom_factor_kg_per_kwh: float | None = None,
    carbon_price_yuan_per_tco2: float = DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
) -> dict[str, Any]:
    """Compute Scope 2 location-based and marginal emissions for a 24h load profile."""
    if len(hourly_kwh) != 24:
        raise ValueError("Expected 24 hourly kWh values")
    clean_kwh = [_validate_finite_non_negative(v, "hourly_kwh", 1e9) for v in hourly_kwh]
    c_price = _validate_finite_non_negative(
        carbon_price_yuan_per_tco2, "carbon_price_yuan_per_tco2", 10_000.0
    )
    meta = resolve_carbon_factor(region, custom_factor_kg_per_kwh)
    factor = float(meta["factor_kg_per_kwh"])
    marginal = hourly_marginal_factors(factor, prices_24h)

    total_kwh = sum(clean_kwh)
    location_kg = total_kwh * factor
    marginal_kg = sum(k * f for k, f in zip(clean_kwh, marginal, strict=True))
    location_tco2 = location_kg / 1000.0
    marginal_tco2 = marginal_kg / 1000.0

    return {
        **meta,
        "carbon_price_yuan_per_tco2": round(c_price, 2),
        "total_kwh": round(total_kwh, 3),
        "location_based_co2_kg": round(location_kg, 3),
        "location_based_tco2": round(location_tco2, 6),
        "marginal_co2_kg": round(marginal_kg, 3),
        "marginal_tco2": round(marginal_tco2, 6),
        "carbon_cost_yuan": round(location_tco2 * c_price, 2),
        "hourly_marginal_factors_kg_per_kwh": marginal,
    }


def compute_shift_carbon_delta(
    base_kwh_24h: Sequence[float],
    adjusted_kwh_24h: Sequence[float],
    prices_24h: Sequence[float],
    *,
    region: str = DEFAULT_REGION,
    custom_factor_kg_per_kwh: float | None = None,
    carbon_price_yuan_per_tco2: float = DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
    runs_per_year: int = 260,
) -> dict[str, Any]:
    """Compare baseline vs adjusted 24h load profiles under location-based and marginal rules.

    Positive ``*_reduction_*`` means emissions decreased relative to baseline.
    """
    if len(base_kwh_24h) != 24 or len(adjusted_kwh_24h) != 24:
        raise ValueError("Expected 24 hourly kWh values for baseline and adjusted profiles")
    if isinstance(runs_per_year, bool) or not isinstance(runs_per_year, int) or not 1 <= runs_per_year <= 366:
        raise ValueError("runs_per_year must be an integer between 1 and 366")

    before = compute_scope2_emissions(
        base_kwh_24h,
        prices_24h,
        region=region,
        custom_factor_kg_per_kwh=custom_factor_kg_per_kwh,
        carbon_price_yuan_per_tco2=carbon_price_yuan_per_tco2,
    )
    after = compute_scope2_emissions(
        adjusted_kwh_24h,
        prices_24h,
        region=region,
        custom_factor_kg_per_kwh=custom_factor_kg_per_kwh,
        carbon_price_yuan_per_tco2=carbon_price_yuan_per_tco2,
    )

    c_price = float(before["carbon_price_yuan_per_tco2"])
    loc_delta_kg = before["location_based_co2_kg"] - after["location_based_co2_kg"]
    # Snap tiny floating-point dust on exact energy-conserving shifts to exact zero.
    if abs(before["total_kwh"] - after["total_kwh"]) < 1e-6:
        loc_delta_kg = 0.0
    marg_delta_kg = before["marginal_co2_kg"] - after["marginal_co2_kg"]

    loc_delta_tco2 = loc_delta_kg / 1000.0
    marg_delta_tco2 = marg_delta_kg / 1000.0
    annual_loc_tco2 = loc_delta_tco2 * runs_per_year
    annual_marg_tco2 = marg_delta_tco2 * runs_per_year

    return {
        "region": before["region"],
        "factor_kg_per_kwh": before["factor_kg_per_kwh"],
        "carbon_price_yuan_per_tco2": c_price,
        "runs_per_year": runs_per_year,
        "location_based_reduction_kg": round(loc_delta_kg, 3),
        "location_based_reduction_tco2": round(loc_delta_tco2, 6),
        "annual_location_based_reduction_tco2": round(annual_loc_tco2, 4),
        "location_based_carbon_value_yuan_per_year": round(annual_loc_tco2 * c_price, 2),
        "marginal_grid_reduction_kg": round(marg_delta_kg, 3),
        "marginal_grid_reduction_tco2": round(marg_delta_tco2, 6),
        "annual_marginal_grid_reduction_tco2": round(annual_marg_tco2, 4),
        "marginal_carbon_value_yuan_per_year": round(annual_marg_tco2 * c_price, 2),
        "is_energy_conserving": abs(before["total_kwh"] - after["total_kwh"]) < 1e-6,
    }


def compute_marginal_abatement_cost(
    upfront_yuan: float,
    annual_net_saving_yuan: float,
    annual_co2_reduction_tco2: float,
) -> float | None:
    """Compute 1-year Marginal Abatement Cost (¥/tCO2). Negative MAC = profitable abatement."""
    if annual_co2_reduction_tco2 <= 1e-9:
        return None
    return round((upfront_yuan - annual_net_saving_yuan) / annual_co2_reduction_tco2, 2)
