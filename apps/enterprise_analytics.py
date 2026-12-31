"""Enterprise telemetry analytics, Scope 2 carbon accounting, 24h peak-shift & portfolio bridge.

Closes the loop from ``EnterpriseDataStore`` ingested telemetry -> 24h diurnal profile,
TOU tier breakdown, anomaly hours, Scope 2 carbon accounting, exact peak-shift simulation
(``intelligence.optimization.grid_shift``), and ready-to-optimize ``CustomProject`` candidates
for Cross-Plant Portfolio MILP & Monte Carlo Uncertainty stress testing.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
import math
import statistics
from typing import Any

from domain.carbon.emissions import (
    DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
    DEFAULT_REGION,
    compute_marginal_abatement_cost,
    compute_scope2_emissions,
    compute_shift_carbon_delta,
    list_carbon_factors,
    resolve_carbon_factor,
)
from domain.energy.load_profile import PlanGap, micro_kwh
from intelligence.optimization.grid_shift import Limits, WINDOWS, schedule as shift_schedule
from pipelines.ingestion.enterprise_ingest import EnterpriseDataStore, _validate_plant_id

# Fallback China 3-tier industrial TOU tariff (¥/kWh) used ONLY when telemetry rows omit tariffs.
DEFAULT_TOU_TARIFF_24H: tuple[float, ...] = tuple(
    1.18 if (8 <= h < 12 or 14 <= h < 18)
    else 0.78 if (12 <= h < 14 or 18 <= h < 22)
    else 0.38
    for h in range(24)
)

DEFAULT_RUNS_PER_YEAR = 260


def _parse_optional_date(date_utc: str | None) -> str | None:
    if date_utc is None:
        return None
    cleaned = date_utc.strip()
    if not cleaned:
        return None
    if date.fromisoformat(cleaned).isoformat() != cleaned:
        raise ValueError("date_utc must follow YYYY-MM-DD format")
    return cleaned


def _classify_tou_tiers(prices_24h: list[float]) -> list[str]:
    lo = min(prices_24h)
    hi = max(prices_24h)
    if hi - lo <= 1e-9:
        return ["flat"] * 24
    span = hi - lo
    low_cut = lo + span / 3.0
    high_cut = lo + 2.0 * span / 3.0
    tiers: list[str] = []
    for price in prices_24h:
        if price >= high_cut - 1e-9:
            tiers.append("peak")
        elif price <= low_cut + 1e-9:
            tiers.append("valley")
        else:
            tiers.append("flat")
    return tiers


def _load_plant_rows(
    store: EnterpriseDataStore,
    plant_id: str,
    *,
    meter_id: str | None = None,
    date_utc: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    clean_pid = _validate_plant_id(plant_id)
    clean_date = _parse_optional_date(date_utc)
    if not store.db_path.is_file():
        raise LookupError(f"Plant '{clean_pid}' not found")

    with store.connection() as db:
        plant_row = db.execute(
            "SELECT * FROM enterprise_plants WHERE plant_id = ?",
            (clean_pid,),
        ).fetchone()
        if plant_row is None:
            raise LookupError(f"Plant '{clean_pid}' not found")

        clauses = ["plant_id = ?"]
        params: list[Any] = [clean_pid]
        if meter_id and meter_id.strip():
            clauses.append("meter_id = ?")
            params.append(meter_id.strip())
        if clean_date is not None:
            clauses.append("timestamp_utc >= ? AND timestamp_utc < ?")
            next_day = date.fromisoformat(clean_date).toordinal() + 1
            params.append(f"{clean_date}T00:00:00Z")
            params.append(f"{date.fromordinal(next_day).isoformat()}T00:00:00Z")

        rows = db.execute(
            f"""
            SELECT meter_id, timestamp_utc, kwh, kw, tariff_yuan_per_kwh, temperature_c
            FROM meter_telemetry
            WHERE {' AND '.join(clauses)}
            ORDER BY timestamp_utc ASC, meter_id ASC
            """,
            params,
        ).fetchall()

    if not rows:
        raise ValueError(f"No clean telemetry rows found for plant '{clean_pid}'")
    return dict(plant_row), [dict(r) for r in rows]


def _build_profile_and_breakdowns(
    rows: list[dict[str, Any]],
    factor_kg_per_kwh: float,
) -> dict[str, Any]:
    ts_kwh: dict[str, float] = defaultdict(float)
    ts_kw: dict[str, float] = defaultdict(float)
    ts_tariffs: dict[str, list[float]] = defaultdict(list)
    ts_temps: dict[str, list[float]] = defaultdict(list)
    meter_acc: dict[str, dict[str, Any]] = {}

    ingested_tariff_count = 0
    for row in rows:
        ts = str(row["timestamp_utc"])
        kwh = float(row["kwh"])
        kw = float(row["kw"]) if row["kw"] is not None else kwh
        tariff = float(row["tariff_yuan_per_kwh"]) if row["tariff_yuan_per_kwh"] is not None else None
        temp = float(row["temperature_c"]) if row["temperature_c"] is not None else None
        hour = int(ts[11:13])

        ts_kwh[ts] += kwh
        ts_kw[ts] += kw
        if tariff is not None:
            ingested_tariff_count += 1
            ts_tariffs[ts].append(tariff)
        if temp is not None:
            ts_temps[ts].append(temp)

        eff_tariff = tariff if tariff is not None else DEFAULT_TOU_TARIFF_24H[hour]
        mid = str(row["meter_id"])
        acc = meter_acc.setdefault(
            mid,
            {
                "meter_id": mid,
                "row_count": 0,
                "total_kwh": 0.0,
                "peak_kw": 0.0,
                "total_cost_yuan": 0.0,
                "hourly_kwh": defaultdict(list),
            },
        )
        acc["row_count"] += 1
        acc["total_kwh"] += kwh
        acc["peak_kw"] = max(acc["peak_kw"], kw)
        acc["total_cost_yuan"] += kwh * eff_tariff
        acc["hourly_kwh"][hour].append(kwh)

    if ingested_tariff_count == len(rows):
        tariff_source = "ingested"
    elif ingested_tariff_count == 0:
        tariff_source = "default_tou_fallback"
    else:
        tariff_source = "mixed"

    # Representative 24-hour diurnal profile (averaged across observed UTC days per hour).
    hour_kwh_buckets: dict[int, list[float]] = defaultdict(list)
    hour_kw_buckets: dict[int, list[float]] = defaultdict(list)
    hour_tariff_buckets: dict[int, list[float]] = defaultdict(list)
    hour_temp_buckets: dict[int, list[float]] = defaultdict(list)
    observed_days: set[str] = set()

    for ts, total_kwh in ts_kwh.items():
        observed_days.add(ts[:10])
        hour = int(ts[11:13])
        hour_kwh_buckets[hour].append(total_kwh)
        hour_kw_buckets[hour].append(ts_kw[ts])
        if ts_tariffs[ts]:
            hour_tariff_buckets[hour].append(statistics.fmean(ts_tariffs[ts]))
        if ts_temps[ts]:
            hour_temp_buckets[hour].append(statistics.fmean(ts_temps[ts]))

    hourly_kwh_24h: list[float] = []
    hourly_kw_24h: list[float] = []
    hourly_tariff_24h: list[float] = []
    hourly_temp_24h: list[float | None] = []
    observed_hours_count = 0

    for h in range(24):
        if hour_kwh_buckets[h]:
            observed_hours_count += 1
            hourly_kwh_24h.append(round(statistics.fmean(hour_kwh_buckets[h]), 3))
            hourly_kw_24h.append(round(statistics.fmean(hour_kw_buckets[h]), 3))
        else:
            hourly_kwh_24h.append(0.0)
            hourly_kw_24h.append(0.0)

        if hour_tariff_buckets[h]:
            hourly_tariff_24h.append(round(statistics.fmean(hour_tariff_buckets[h]), 4))
        else:
            hourly_tariff_24h.append(DEFAULT_TOU_TARIFF_24H[h])

        if hour_temp_buckets[h]:
            hourly_temp_24h.append(round(statistics.fmean(hour_temp_buckets[h]), 2))
        else:
            hourly_temp_24h.append(None)

    tiers_24h = _classify_tou_tiers(hourly_tariff_24h)
    daily_total_kwh = sum(hourly_kwh_24h)
    daily_total_cost = sum(k * p for k, p in zip(hourly_kwh_24h, hourly_tariff_24h, strict=True))

    tou_breakdown: dict[str, dict[str, Any]] = {}
    for tier_name in ("peak", "flat", "valley"):
        hours = [h for h, t in enumerate(tiers_24h) if t == tier_name]
        t_kwh = sum(hourly_kwh_24h[h] for h in hours)
        t_cost = sum(hourly_kwh_24h[h] * hourly_tariff_24h[h] for h in hours)
        avg_price = (
            statistics.fmean(hourly_tariff_24h[h] for h in hours) if hours else 0.0
        )
        tou_breakdown[tier_name] = {
            "hours": hours,
            "hour_count": len(hours),
            "kwh": round(t_kwh, 3),
            "kwh_share_pct": round((t_kwh / daily_total_kwh * 100.0) if daily_total_kwh > 0 else 0.0, 2),
            "cost_yuan": round(t_cost, 2),
            "cost_share_pct": round((t_cost / daily_total_cost * 100.0) if daily_total_cost > 0 else 0.0, 2),
            "avg_tariff_yuan_per_kwh": round(avg_price, 4),
        }

    # Anomaly hours across raw timestamp totals (> mean + 2*stdev when n >= 8).
    ts_series = sorted(ts_kwh.items())
    anomaly_hours: list[dict[str, Any]] = []
    if len(ts_series) >= 8:
        vals = [v for _, v in ts_series]
        mean_v = statistics.fmean(vals)
        stdev_v = statistics.pstdev(vals)
        if stdev_v > 1e-9:
            threshold = mean_v + 2.0 * stdev_v
            for ts, val in ts_series:
                if val > threshold:
                    hour = int(ts[11:13])
                    eff_price = statistics.fmean(ts_tariffs[ts]) if ts_tariffs[ts] else DEFAULT_TOU_TARIFF_24H[hour]
                    anomaly_hours.append({
                        "timestamp_utc": ts,
                        "total_kwh": round(val, 3),
                        "baseline_mean_kwh": round(mean_v, 3),
                        "z_score": round((val - mean_v) / stdev_v, 2),
                        "tariff_yuan_per_kwh": round(eff_price, 4),
                    })
            anomaly_hours.sort(key=lambda item: item["z_score"], reverse=True)
            anomaly_hours = anomaly_hours[:10]

    raw_total_kwh = sum(ts_kwh.values())
    raw_total_cost = sum(
        val * (statistics.fmean(ts_tariffs[ts]) if ts_tariffs[ts] else DEFAULT_TOU_TARIFF_24H[int(ts[11:13])])
        for ts, val in ts_kwh.items()
    )
    meter_breakdown: list[dict[str, Any]] = []
    for item in sorted(meter_acc.values(), key=lambda x: x["total_kwh"], reverse=True):
        m_kwh = float(item["total_kwh"])
        meter_breakdown.append({
            "meter_id": item["meter_id"],
            "row_count": item["row_count"],
            "total_kwh": round(m_kwh, 3),
            "share_pct": round((m_kwh / raw_total_kwh * 100.0) if raw_total_kwh > 0 else 0.0, 2),
            "peak_kw": round(float(item["peak_kw"]), 3),
            "total_cost_yuan": round(float(item["total_cost_yuan"]), 2),
            "co2_tco2": round(m_kwh * factor_kg_per_kwh / 1000.0, 4),
        })

    hourly_profile = [
        {
            "hour": h,
            "kwh": hourly_kwh_24h[h],
            "kw": hourly_kw_24h[h],
            "tariff_yuan_per_kwh": hourly_tariff_24h[h],
            "tier": tiers_24h[h],
            "temperature_c": hourly_temp_24h[h],
            "cost_yuan": round(hourly_kwh_24h[h] * hourly_tariff_24h[h], 2),
        }
        for h in range(24)
    ]

    return {
        "observed_days_count": len(observed_days),
        "observed_hours_count": observed_hours_count,
        "profile_complete_24h": observed_hours_count == 24,
        "date_range_utc": {
            "start": min(ts_kwh),
            "end": max(ts_kwh),
        },
        "tariff_source": tariff_source,
        "raw_total_kwh": round(raw_total_kwh, 3),
        "raw_total_cost_yuan": round(raw_total_cost, 2),
        "daily_avg_kwh": round(daily_total_kwh, 3),
        "daily_avg_cost_yuan": round(daily_total_cost, 2),
        "peak_kw": round(max(hourly_kw_24h), 3),
        "avg_load_kw": round(daily_total_kwh / 24.0, 3),
        "load_factor_pct": round(
            ((daily_total_kwh / 24.0) / max(hourly_kw_24h) * 100.0)
            if max(hourly_kw_24h) > 0
            else 0.0,
            2,
        ),
        "hourly_kwh_24h": hourly_kwh_24h,
        "hourly_tariff_24h": hourly_tariff_24h,
        "hourly_profile": hourly_profile,
        "tou_breakdown": tou_breakdown,
        "meter_breakdown": meter_breakdown,
        "anomaly_hours": anomaly_hours,
    }


def _find_peak_window_3h(hourly_kwh_24h: list[float], prices_24h: list[float]) -> tuple[int, int, float]:
    """Identify the 3-hour window with highest tariff * load to evaluate discretionary peak curtailment."""
    best_start = 14
    best_score = -1.0
    for start in range(0, 22):
        window_loads = hourly_kwh_24h[start : start + 3]
        if min(window_loads) <= 0:
            continue
        score = sum(hourly_kwh_24h[h] * prices_24h[h] for h in range(start, start + 3))
        if score > best_score:
            best_score = score
            best_start = start
    min_window_load = min(hourly_kwh_24h[best_start : best_start + 3])
    idle_kw = round(min_window_load * 0.10, 3) if min_window_load > 0 else 0.0
    return best_start, best_start + 3, idle_kw


def _run_shift_scenarios(
    hourly_kwh_24h: list[float],
    prices_24h: list[float],
    *,
    region: str,
    custom_factor_kg_per_kwh: float | None,
    carbon_price_yuan_per_tco2: float,
    block_hours: int = 6,
    runs_per_year: int = DEFAULT_RUNS_PER_YEAR,
) -> list[dict[str, Any]]:
    if block_hours not in WINDOWS:
        raise ValueError(f"block_hours must be one of {WINDOWS}")

    forecast_micro = [micro_kwh(v) for v in hourly_kwh_24h]
    peak_start, peak_end, idle_kw = _find_peak_window_3h(hourly_kwh_24h, prices_24h)

    specs: list[tuple[str, str, str, Limits, bool]] = [
        (
            "shift_5pct",
            f"5% 负荷移峰（{block_hours}h 窗口）",
            f"5% Load Shift ({block_hours}h window)",
            Limits(flex_pct=5, block_hours=block_hours),
            False,
        ),
        (
            "shift_10pct",
            f"10% 负荷移峰（{block_hours}h 窗口）",
            f"10% Load Shift ({block_hours}h window)",
            Limits(flex_pct=10, block_hours=block_hours),
            False,
        ),
        (
            "shift_20pct",
            f"20% 负荷移峰（{block_hours}h 窗口）",
            f"20% Load Shift ({block_hours}h window)",
            Limits(flex_pct=20, block_hours=block_hours),
            False,
        ),
        (
            "shift_10pct_24h",
            "10% 跨时段移峰（24h 全天窗口）",
            "10% Full-Day Arbitrage Shift (24h window)",
            Limits(flex_pct=10, block_hours=24),
            False,
        ),
    ]
    if idle_kw > 0.0:
        specs.append(
            (
                "peak_curtail_10pct",
                f"尖峰 {peak_start:02d}:00-{peak_end:02d}:00 压降 {idle_kw:.1f} kW（需停机确认）",
                f"Peak {peak_start:02d}:00-{peak_end:02d}:00 Curtail {idle_kw:.1f} kW (Idle Confirm)",
                Limits(
                    flex_pct=10,
                    block_hours=block_hours,
                    idle_kw=idle_kw,
                    idle_start=peak_start,
                    idle_end=peak_end,
                ),
                True,
            )
        )

    scenarios: list[dict[str, Any]] = []
    for key, label_zh, label_en, lim, req_idle in specs:
        try:
            plan = shift_schedule(forecast_micro, prices_24h, lim)
        except (PlanGap, ValueError):
            continue
        raw_adjusted = [float(v) for v in plan["adjusted_kwh"]]
        adjusted = [round(v, 3) for v in raw_adjusted]
        peak_before = float(plan["peak_before_kw"])
        peak_after = float(plan["peak_after_kw"])
        peak_drop = max(0.0, peak_before - peak_after)
        daily_saving = float(plan["saving_yuan"])
        annual_saving = round(daily_saving * runs_per_year, 2)

        carbon = compute_shift_carbon_delta(
            hourly_kwh_24h,
            raw_adjusted,
            prices_24h,
            region=region,
            custom_factor_kg_per_kwh=custom_factor_kg_per_kwh,
            carbon_price_yuan_per_tco2=carbon_price_yuan_per_tco2,
            runs_per_year=runs_per_year,
        )
        scenarios.append({
            "key": key,
            "label_zh": label_zh,
            "label_en": label_en,
            "flex_pct": lim.flex_pct,
            "block_hours": lim.block_hours,
            "idle_kw": round(lim.idle_kw, 3),
            "requires_idle_confirm": req_idle,
            "before_yuan": round(float(plan["before_yuan"]), 2),
            "after_yuan": round(float(plan["after_yuan"]), 2),
            "daily_saving_yuan": round(daily_saving, 2),
            "annual_saving_yuan": annual_saving,
            "shift_saving_yuan": round(float(plan["shift_saving_yuan"]), 2),
            "idle_saving_yuan": round(float(plan["idle_saving_yuan"]), 2),
            "shifted_kwh": round(float(plan["shifted_kwh"]), 3),
            "saved_kwh": round(float(plan["saved_kwh"]), 3),
            "peak_before_kw": round(peak_before, 3),
            "peak_after_kw": round(peak_after, 3),
            "peak_reduction_kw": round(peak_drop, 3),
            "peak_reduction_pct": round((peak_drop / peak_before * 100.0) if peak_before > 0 else 0.0, 2),
            "adjusted_kwh_24h": adjusted,
            "carbon": carbon,
        })
    return scenarios


def analyze_enterprise_plant(
    plant_id: str,
    *,
    region: str = DEFAULT_REGION,
    custom_factor_kg_per_kwh: float | None = None,
    carbon_price_yuan_per_tco2: float = DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
    block_hours: int = 6,
    runs_per_year: int = DEFAULT_RUNS_PER_YEAR,
    meter_id: str | None = None,
    date_utc: str | None = None,
    store: EnterpriseDataStore | None = None,
) -> dict[str, Any]:
    """Produce a full 24h load, TOU, Scope 2 carbon, and peak-shift decision report for an ingested plant."""
    data_store = store or EnterpriseDataStore()
    factor_meta = resolve_carbon_factor(region, custom_factor_kg_per_kwh)
    plant, rows = _load_plant_rows(data_store, plant_id, meter_id=meter_id, date_utc=date_utc)

    profile = _build_profile_and_breakdowns(rows, float(factor_meta["factor_kg_per_kwh"]))
    carbon_daily = compute_scope2_emissions(
        profile["hourly_kwh_24h"],
        profile["hourly_tariff_24h"],
        region=region,
        custom_factor_kg_per_kwh=custom_factor_kg_per_kwh,
        carbon_price_yuan_per_tco2=carbon_price_yuan_per_tco2,
    )
    scenarios = _run_shift_scenarios(
        profile["hourly_kwh_24h"],
        profile["hourly_tariff_24h"],
        region=region,
        custom_factor_kg_per_kwh=custom_factor_kg_per_kwh,
        carbon_price_yuan_per_tco2=carbon_price_yuan_per_tco2,
        block_hours=block_hours,
        runs_per_year=runs_per_year,
    )
    non_idle = [s for s in scenarios if not s["requires_idle_confirm"]]
    best_shift = max(non_idle, key=lambda s: s["daily_saving_yuan"], default=None)

    return {
        "version": "enterprise-analytics-v1",
        "device_control": False,
        "is_estimate": True,
        "plant": plant,
        "filters": {
            "meter_id": meter_id.strip() if meter_id and meter_id.strip() else None,
            "date_utc": _parse_optional_date(date_utc),
            "block_hours": block_hours,
            "runs_per_year": runs_per_year,
        },
        "summary": {
            "clean_rows_analyzed": len(rows),
            "active_meters": len(profile["meter_breakdown"]),
            "observed_days_count": profile["observed_days_count"],
            "observed_hours_count": profile["observed_hours_count"],
            "profile_complete_24h": profile["profile_complete_24h"],
            "date_range_utc": profile["date_range_utc"],
            "tariff_source": profile["tariff_source"],
            "raw_total_kwh": profile["raw_total_kwh"],
            "raw_total_cost_yuan": profile["raw_total_cost_yuan"],
            "daily_avg_kwh": profile["daily_avg_kwh"],
            "daily_avg_cost_yuan": profile["daily_avg_cost_yuan"],
            "annual_est_kwh": round(profile["daily_avg_kwh"] * runs_per_year, 2),
            "annual_est_cost_yuan": round(profile["daily_avg_cost_yuan"] * runs_per_year, 2),
            "peak_kw": profile["peak_kw"],
            "avg_load_kw": profile["avg_load_kw"],
            "load_factor_pct": profile["load_factor_pct"],
            "best_shift_key": best_shift["key"] if best_shift else None,
            "best_shift_daily_saving_yuan": best_shift["daily_saving_yuan"] if best_shift else 0.0,
            "best_shift_annual_saving_yuan": best_shift["annual_saving_yuan"] if best_shift else 0.0,
        },
        "carbon": {
            **carbon_daily,
            "annual_location_based_tco2": round(carbon_daily["location_based_tco2"] * runs_per_year, 3),
            "annual_carbon_cost_yuan": round(carbon_daily["carbon_cost_yuan"] * runs_per_year, 2),
            "accounting_note_zh": (
                "位置法 Scope 2 仅在总用电量下降时计入直接减排；纯能量守恒移峰的位置法减排严格为 0，"
                "峰谷边际碳减排按参考边际系数单独列示，不混入直接减排。"
            ),
            "accounting_note_en": (
                "Location-based Scope 2 credits direct kWh reductions only; energy-conserving load shifts "
                "report 0 location-based reduction while peak-to-valley marginal CO2 avoidance is listed separately."
            ),
        },
        "hourly_profile": profile["hourly_profile"],
        "tou_breakdown": profile["tou_breakdown"],
        "meter_breakdown": profile["meter_breakdown"],
        "anomaly_hours": profile["anomaly_hours"],
        "shift_scenarios": scenarios,
        "available_carbon_regions": list_carbon_factors(),
    }


def build_portfolio_candidates(
    plant_id: str,
    *,
    region: str = DEFAULT_REGION,
    custom_factor_kg_per_kwh: float | None = None,
    carbon_price_yuan_per_tco2: float = DEFAULT_CARBON_PRICE_YUAN_PER_TCO2,
    block_hours: int = 6,
    runs_per_year: int = DEFAULT_RUNS_PER_YEAR,
    upfront_scale: float = 1.0,
    store: EnterpriseDataStore | None = None,
) -> dict[str, Any]:
    """Synthesize CustomProject[] candidates from an enterprise plant's real analytics for MILP & Uncertainty."""
    if isinstance(upfront_scale, bool) or not isinstance(upfront_scale, (int, float)):
        raise ValueError("upfront_scale must be a positive finite number")
    scale = float(upfront_scale)
    if not math.isfinite(scale) or scale <= 0.0 or scale > 10.0:
        raise ValueError("upfront_scale must be within (0, 10]")

    analytics = analyze_enterprise_plant(
        plant_id,
        region=region,
        custom_factor_kg_per_kwh=custom_factor_kg_per_kwh,
        carbon_price_yuan_per_tco2=carbon_price_yuan_per_tco2,
        block_hours=block_hours,
        runs_per_year=runs_per_year,
        store=store,
    )
    pid = analytics["plant"]["plant_id"]
    pname = analytics["plant"]["plant_name"]
    c_factor = float(analytics["carbon"]["factor_kg_per_kwh"])
    c_price = float(analytics["carbon"]["carbon_price_yuan_per_tco2"])

    projects: list[dict[str, Any]] = []
    carbon_details: list[dict[str, Any]] = []

    # 1. Mutually exclusive shift candidates from real grid_shift optimization.
    shift_assumptions = {
        "shift_5pct": {"upfront_ratio": 0.22, "min_upfront": 1500.0, "staff": 1, "lead_days": 5, "risk_hours": 4},
        "shift_10pct": {"upfront_ratio": 0.30, "min_upfront": 2500.0, "staff": 1, "lead_days": 10, "risk_hours": 8},
        "shift_20pct": {"upfront_ratio": 0.42, "min_upfront": 4500.0, "staff": 2, "lead_days": 18, "risk_hours": 16},
        "shift_10pct_24h": {"upfront_ratio": 0.36, "min_upfront": 3500.0, "staff": 2, "lead_days": 14, "risk_hours": 12},
        "peak_curtail_10pct": {"upfront_ratio": 0.28, "min_upfront": 3000.0, "staff": 2, "lead_days": 12, "risk_hours": 20},
    }
    for scen in analytics["shift_scenarios"]:
        annual_gross = float(scen["annual_saving_yuan"])
        if annual_gross <= 0.0:
            continue
        meta = shift_assumptions[scen["key"]]
        upfront = round(max(meta["min_upfront"], annual_gross * meta["upfront_ratio"]) * scale, 2)
        annual_carbon_loc = float(scen["carbon"]["annual_location_based_reduction_tco2"])
        annual_carbon_marg = float(scen["carbon"]["annual_marginal_grid_reduction_tco2"])
        # Direct location-based carbon value only adds when kWh actually drops.
        carbon_bonus_yuan = round(annual_carbon_loc * c_price, 2)
        gross_with_carbon = round(annual_gross + carbon_bonus_yuan, 2)
        net_yuan = round(gross_with_carbon - upfront, 2)
        monthly_saving = round(gross_with_carbon / 12.0, 2)
        payback_runs = (
            max(1, int(math.ceil(upfront / monthly_saving))) if monthly_saving > 0 else 999
        )
        proj_id = f"{pid}-{scen['key']}"
        group = f"{pid}:curtail" if scen["requires_idle_confirm"] else f"{pid}:shift"
        projects.append({
            "id": proj_id,
            "site": pid,
            "group": group,
            "title": f"{pname} · {scen['label_zh']}",
            "title_en": f"{pid} · {scen['label_en']}",
            "upfront_yuan": upfront,
            "net_yuan": net_yuan,
            "saving_yuan": monthly_saving,
            "staff": meta["staff"],
            "lead_days": meta["lead_days"],
            "risk_hours": meta["risk_hours"],
            "payback_runs": payback_runs,
            "requires_idle_confirm": bool(scen["requires_idle_confirm"]),
            "confirm_idle": False,
        })
        carbon_details.append({
            "project_id": proj_id,
            "annual_location_based_tco2": annual_carbon_loc,
            "annual_marginal_grid_tco2": annual_carbon_marg,
            "mac_yuan_per_tco2": compute_marginal_abatement_cost(
                upfront, gross_with_carbon, annual_carbon_loc
            ),
        })

    # 2. Meter-level direct efficiency candidates (e.g., 6% VFD/baseload trim on top heavy meters).
    days_obs = max(1, int(analytics["summary"]["observed_days_count"]))
    for idx, meter in enumerate(analytics["meter_breakdown"][:3]):
        daily_meter_kwh = float(meter["total_kwh"]) / days_obs
        daily_meter_cost = float(meter["total_cost_yuan"]) / days_obs
        if daily_meter_cost <= 0.0:
            continue
        efficiency_pct = 0.06 if idx == 0 else 0.05
        annual_saved_kwh = daily_meter_kwh * efficiency_pct * runs_per_year
        annual_saved_yuan = round(daily_meter_cost * efficiency_pct * runs_per_year, 2)
        annual_loc_tco2 = round(annual_saved_kwh * c_factor / 1000.0, 4)
        carbon_bonus_yuan = round(annual_loc_tco2 * c_price, 2)
        gross_with_carbon = round(annual_saved_yuan + carbon_bonus_yuan, 2)
        upfront = round(max(4000.0, gross_with_carbon * 0.45) * scale, 2)
        net_yuan = round(gross_with_carbon - upfront, 2)
        monthly_saving = round(gross_with_carbon / 12.0, 2)
        payback_runs = max(1, int(math.ceil(upfront / monthly_saving))) if monthly_saving > 0 else 999

        mid = meter["meter_id"]
        proj_id = f"{pid}-eff-{mid}"
        projects.append({
            "id": proj_id,
            "site": pid,
            "group": f"{pid}:meter:{mid}",
            "title": f"{pname} {mid} 变频/基荷提效 ({int(efficiency_pct * 100)}% 节电)",
            "title_en": f"{pid} {mid} VFD & Baseload Efficiency ({int(efficiency_pct * 100)}% kWh)",
            "upfront_yuan": upfront,
            "net_yuan": net_yuan,
            "saving_yuan": monthly_saving,
            "staff": 2 if idx == 0 else 1,
            "lead_days": 20 if idx == 0 else 14,
            "risk_hours": 6 + idx * 2,
            "payback_runs": payback_runs,
            "requires_idle_confirm": False,
            "confirm_idle": False,
        })
        carbon_details.append({
            "project_id": proj_id,
            "annual_location_based_tco2": annual_loc_tco2,
            "annual_marginal_grid_tco2": annual_loc_tco2,
            "mac_yuan_per_tco2": compute_marginal_abatement_cost(
                upfront, gross_with_carbon, annual_loc_tco2
            ),
        })

    if not projects:
        raise ValueError(f"No positive-saving portfolio candidates could be derived for plant '{pid}'")

    # Choose a realistic constrained budget (~65% of max non-mutually-exclusive upfront total)
    # so the 0-1 MILP optimizer & budget frontier demonstrate genuine trade-offs.
    group_max_upfront: dict[str, float] = {}
    for p in projects:
        if p["requires_idle_confirm"]:
            continue
        grp = str(p["group"])
        group_max_upfront[grp] = max(group_max_upfront.get(grp, 0.0), float(p["upfront_yuan"]))
    full_upfront = sum(group_max_upfront.values()) or max(float(p["upfront_yuan"]) for p in projects)
    recommended_budget = round(max(5000.0, full_upfront * 0.72), 2)

    policy = {
        "budget_yuan": recommended_budget,
        "staff_limit": 4,
        "schedule_mode": "parallel",
        "max_lead_days": 30,
        "max_risk_hours": 24,
        "max_total_risk_hours": 36,
        "max_projects": 4,
        "max_payback_runs": 18,
        "risk_penalty_yuan": 0.0,
    }

    uncertainty_items = [
        {
            "id": p["id"],
            "site": p["site"],
            "title": p["title"],
            "upfront_yuan": p["upfront_yuan"],
            "net_yuan": p["net_yuan"],
            "saving_yuan": round(p["upfront_yuan"] + p["net_yuan"], 2),
        }
        for p in projects
        if not p["requires_idle_confirm"]
    ]

    return {
        "version": "enterprise-portfolio-bridge-v1",
        "device_control": False,
        "is_estimate": True,
        "plant_id": pid,
        "plant_name": pname,
        "region": analytics["carbon"]["region"],
        "factor_kg_per_kwh": c_factor,
        "carbon_price_yuan_per_tco2": c_price,
        "runs_per_year": runs_per_year,
        "policy": policy,
        "projects": projects,
        "uncertainty_items": uncertainty_items,
        "carbon_details": carbon_details,
        "total_potential_location_tco2_per_year": round(
            sum(c["annual_location_based_tco2"] for c in carbon_details), 4
        ),
    }
