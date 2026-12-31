"""Monte Carlo uncertainty & stress-test analysis for cross-plant energy portfolios.

Pure-Python implementation using stdlib ``random.Random(seed)``, ``math``, and
``statistics`` for fast, 100% deterministic reproducibility given a fixed ``seed``.

Formula for each project *i* in simulation *s*:
    base_gross_saving_i = saving_yuan_i if saving_yuan_i is not None
                          else max(0.0, net_yuan_i + upfront_yuan_i)
    implied_cost_i      = base_gross_saving_i - net_yuan_i
    simulated_net_{i,s} = base_gross_saving_i * tariff_factor_{site,s}
                          * forecast_factor_{i,s} - implied_cost_i

where:
    tariff_factor_{site,s} = max(0.0, 1.0 + tariff_volatility * z_tariff_{site,s})
    z_tariff_{site,s}      = sqrt(rho) * z_market_s + sqrt(1 - rho) * z_site_{site,s}
    forecast_factor_{i,s}  = max(0.0, 1.0 + forecast_bias + forecast_error_std * z_forecast_{i,s})
"""
from __future__ import annotations

import math
import random
from collections.abc import Sequence

DEFAULT_STRESS_SHOCKS: tuple[float, ...] = (-0.25, -0.15, -0.05, 0.0, 0.05, 0.15, 0.25)
DEFAULT_FORECAST_STRESS_SHOCKS: tuple[float, ...] = (-0.15, 0.0, 0.15)
HISTOGRAM_BINS = 12


def _finite_float(value, name: str, *, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"invalid_{name}")
    fval = float(value)
    if not math.isfinite(fval) or fval < lo or fval > hi:
        raise ValueError(f"invalid_{name}")
    return fval


def _strict_int(value, name: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if type(value) is not int:
        raise ValueError(f"invalid_{name}")
    if lo is not None and value < lo:
        raise ValueError(f"invalid_{name}")
    if hi is not None and value > hi:
        raise ValueError(f"invalid_{name}")
    return value


def _validate_items(items: list[dict]) -> list[dict]:
    if not isinstance(items, list) or not (1 <= len(items) <= 200):
        raise ValueError("invalid_items")
    parsed: list[dict] = []
    seen_ids: set[str] = set()
    for raw in items:
        if not isinstance(raw, dict):
            raise ValueError("invalid_item")
        item_id = str(raw.get("id", "")).strip()
        site = str(raw.get("site", "")).strip()
        title = str(raw.get("title") or item_id).strip()
        if not item_id or not site or not title:
            raise ValueError("invalid_item")
        if item_id in seen_ids:
            raise ValueError("duplicate_item_id")
        seen_ids.add(item_id)

        upfront = _finite_float(raw.get("upfront_yuan"), "upfront_yuan", lo=0.0, hi=1e12)
        net = _finite_float(raw.get("net_yuan"), "net_yuan", lo=-1e12, hi=1e12)
        saving_raw = raw.get("saving_yuan")
        saving = None if saving_raw is None else _finite_float(saving_raw, "saving_yuan", lo=-1e12, hi=1e12)

        base_gross_saving = saving if saving is not None else max(0.0, net + upfront)
        implied_cost = base_gross_saving - net
        parsed.append({
            "id": item_id,
            "site": site,
            "title": title,
            "upfront_yuan": upfront,
            "net_yuan": net,
            "saving_yuan": saving,
            "base_gross_saving": base_gross_saving,
            "implied_cost": implied_cost,
        })
    return parsed


def _percentile(sorted_vals: list[float], q: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _mean_and_std(values: list[float]) -> tuple[float, float]:
    n = len(values)
    mean = math.fsum(values) / n
    var = math.fsum((v - mean) ** 2 for v in values) / n
    return mean, math.sqrt(max(0.0, var))


def _build_histogram(values: list[float], bins: int = HISTOGRAM_BINS) -> list[dict]:
    n = len(values)
    lo = min(values)
    hi = max(values)
    if math.isclose(lo, hi, rel_tol=0.0, abs_tol=1e-9):
        center = lo
        half_span = 0.5
        lo = center - half_span
        hi = center + half_span
    width = (hi - lo) / bins
    counts = [0] * bins
    for val in values:
        idx = int((val - lo) / width)
        if idx < 0:
            idx = 0
        elif idx >= bins:
            idx = bins - 1
        counts[idx] += 1
    out = []
    for idx in range(bins):
        b_low = lo + idx * width
        b_high = hi if idx == bins - 1 else lo + (idx + 1) * width
        out.append({
            "bin_low": round(b_low, 2),
            "bin_high": round(b_high, 2),
            "count": counts[idx],
            "share": round(counts[idx] / n, 4),
        })
    return out


def _risk_grade(prob_positive: float, downside_risk: float, deterministic_net: float) -> str:
    if abs(deterministic_net) > 1e-9:
        downside_ratio = downside_risk / abs(deterministic_net)
    else:
        downside_ratio = 0.0 if downside_risk <= 1e-9 else 1.0
    if prob_positive >= 0.85 and downside_ratio <= 0.30:
        return "low"
    if prob_positive >= 0.60 and downside_ratio <= 0.65:
        return "medium"
    return "high"


def analyze_portfolio_uncertainty(
    items: list[dict],
    *,
    tariff_volatility: float = 0.15,
    forecast_error_std: float = 0.10,
    forecast_bias: float = 0.0,
    tariff_correlation: float = 0.65,
    simulations: int = 2000,
    seed: int = 42,
    stress_shocks: Sequence[float] = DEFAULT_STRESS_SHOCKS,
) -> dict:
    """Run Monte Carlo uncertainty simulation and deterministic stress tests on a portfolio."""
    parsed = _validate_items(items)
    vol = _finite_float(tariff_volatility, "tariff_volatility", lo=0.0, hi=1.0)
    err_std = _finite_float(forecast_error_std, "forecast_error_std", lo=0.0, hi=1.0)
    bias = _finite_float(forecast_bias, "forecast_bias", lo=-0.5, hi=0.5)
    corr = _finite_float(tariff_correlation, "tariff_correlation", lo=0.0, hi=1.0)
    n_sims = _strict_int(simulations, "simulations", lo=100, hi=10000)
    rng_seed = _strict_int(seed, "seed")

    if not isinstance(stress_shocks, Sequence) or isinstance(stress_shocks, (str, bytes)) or not stress_shocks:
        raise ValueError("invalid_stress_shocks")
    shocks = tuple(_finite_float(s, "stress_shock", lo=-1.0, hi=2.0) for s in stress_shocks)

    deterministic_net = math.fsum(p["net_yuan"] for p in parsed)
    total_upfront = math.fsum(p["upfront_yuan"] for p in parsed)
    total_gross_saving = math.fsum(p["base_gross_saving"] for p in parsed)

    sites = list(dict.fromkeys(p["site"] for p in parsed))
    n_items = len(parsed)
    rng = random.Random(rng_seed)

    sqrt_corr = math.sqrt(corr)
    sqrt_one_minus_corr = math.sqrt(max(0.0, 1.0 - corr))

    portfolio_nets: list[float] = [0.0] * n_sims
    project_nets: list[list[float]] = [[0.0] * n_sims for _ in range(n_items)]

    for sim_idx in range(n_sims):
        z_market = rng.gauss(0.0, 1.0)
        site_tariff_factors: dict[str, float] = {}
        for site in sites:
            z_site = rng.gauss(0.0, 1.0)
            z_tariff = sqrt_corr * z_market + sqrt_one_minus_corr * z_site
            tf = 1.0 + vol * z_tariff
            site_tariff_factors[site] = tf if tf > 0.0 else 0.0

        port_total = 0.0
        for item_idx, item in enumerate(parsed):
            z_fc = rng.gauss(0.0, 1.0)
            ff = 1.0 + bias + err_std * z_fc
            if ff < 0.0:
                ff = 0.0
            sim_net = item["base_gross_saving"] * site_tariff_factors[item["site"]] * ff - item["implied_cost"]
            project_nets[item_idx][sim_idx] = sim_net
            port_total += sim_net
        portfolio_nets[sim_idx] = port_total

    sorted_port = sorted(portfolio_nets)
    port_mean, port_std = _mean_and_std(portfolio_nets)
    port_var = port_std ** 2
    p05 = _percentile(sorted_port, 0.05)
    p10 = _percentile(sorted_port, 0.10)
    p50 = _percentile(sorted_port, 0.50)
    p90 = _percentile(sorted_port, 0.90)
    p95 = _percentile(sorted_port, 0.95)

    tail_n = max(1, int(math.floor(0.10 * n_sims)))
    cvar90 = math.fsum(sorted_port[:tail_n]) / tail_n

    prob_positive = sum(1 for v in portfolio_nets if v > 0.0) / n_sims
    prob_beat_det = sum(1 for v in portfolio_nets if v >= deterministic_net - 1e-9) / n_sims
    downside_risk = max(0.0, deterministic_net - p10)
    grade = _risk_grade(prob_positive, downside_risk, deterministic_net)

    break_even_tariff_shock: float | None = None
    if total_gross_saving > 1e-9:
        raw_be = -deterministic_net / total_gross_saving
        # Tariff factor is clamped at >= 0.0 (shock >= -100%), so shocks < -1.0 are physically unreachable.
        if math.isfinite(raw_be) and raw_be >= -1.0:
            break_even_tariff_shock = round(raw_be, 6)
    break_even_tariff_shock_pct = (
        round(break_even_tariff_shock * 100.0, 2)
        if break_even_tariff_shock is not None
        else None
    )

    stress_scenarios: list[dict] = []
    for t_shock in shocks:
        tf = max(0.0, 1.0 + t_shock)
        for f_shock in DEFAULT_FORECAST_STRESS_SHOCKS:
            ff = max(0.0, 1.0 + f_shock)
            sc_net = math.fsum(
                item["base_gross_saving"] * tf * ff - item["implied_cost"]
                for item in parsed
            )
            sc_net_r = round(sc_net, 2)
            roi_pct = round(100.0 * sc_net / total_upfront, 2) if total_upfront > 0.0 else None
            stress_scenarios.append({
                "tariff_shock": t_shock,
                "forecast_shock": f_shock,
                "net_yuan": sc_net_r,
                "roi_pct": roi_pct,
            })

    contributions: list[dict] = []
    for item_idx, item in enumerate(parsed):
        vals = project_nets[item_idx]
        sorted_vals = sorted(vals)
        i_mean, i_std = _mean_and_std(vals)
        i_p10 = _percentile(sorted_vals, 0.10)
        i_p50 = _percentile(sorted_vals, 0.50)
        i_p90 = _percentile(sorted_vals, 0.90)
        i_prob_pos = sum(1 for v in vals if v > 0.0) / n_sims
        if port_var > 1e-18:
            cov = math.fsum((vals[s] - i_mean) * (portfolio_nets[s] - port_mean) for s in range(n_sims)) / n_sims
            var_share_pct = round(100.0 * cov / port_var, 2)
        else:
            var_share_pct = 0.0
        contributions.append({
            "id": item["id"],
            "site": item["site"],
            "title": item["title"],
            "upfront_yuan": round(item["upfront_yuan"], 2),
            "deterministic_net_yuan": round(item["net_yuan"], 2),
            "base_gross_saving_yuan": round(item["base_gross_saving"], 2),
            "mean_net_yuan": round(i_mean, 2),
            "std_net_yuan": round(i_std, 2),
            "p10_net_yuan": round(i_p10, 2),
            "p50_net_yuan": round(i_p50, 2),
            "p90_net_yuan": round(i_p90, 2),
            "prob_positive_net": round(i_prob_pos, 4),
            "variance_share_pct": var_share_pct,
        })
    contributions.sort(key=lambda r: (-r["variance_share_pct"], -r["std_net_yuan"], r["id"]))

    histogram = _build_histogram(portfolio_nets, bins=HISTOGRAM_BINS)

    return {
        "deterministic_net_yuan": round(deterministic_net, 2),
        "total_upfront_yuan": round(total_upfront, 2),
        "total_gross_saving_yuan": round(total_gross_saving, 2),
        "mean_net_yuan": round(port_mean, 2),
        "std_net_yuan": round(port_std, 2),
        "p05_net_yuan": round(p05, 2),
        "p10_net_yuan": round(p10, 2),
        "p50_net_yuan": round(p50, 2),
        "p90_net_yuan": round(p90, 2),
        "p95_net_yuan": round(p95, 2),
        "cvar90_net_yuan": round(cvar90, 2),
        "prob_positive_net": round(prob_positive, 4),
        "prob_beat_deterministic": round(prob_beat_det, 4),
        "downside_risk_yuan": round(downside_risk, 2),
        "risk_grade": grade,
        "break_even_tariff_shock": break_even_tariff_shock,
        "break_even_tariff_shock_pct": break_even_tariff_shock_pct,
        "stress_scenarios": stress_scenarios,
        "project_contributions": contributions,
        "histogram": histogram,
        "is_simulation": True,
        "is_actual": False,
        "device_control": False,
        "seed": rng_seed,
        "simulations": n_sims,
        "assumptions": {
            "tariff_volatility": vol,
            "forecast_error_std": err_std,
            "forecast_bias": bias,
            "tariff_correlation": corr,
            "stress_shocks": list(shocks),
            "forecast_stress_shocks": list(DEFAULT_FORECAST_STRESS_SHOCKS),
            "formula": "simulated_net = base_gross_saving * max(0, tariff_factor) * max(0, forecast_factor) - implied_cost",
        },
        "note": (
            "本结果为基于假设电价波动率、负荷预测误差与跨厂相关系数的蒙特卡洛随机模拟与压力测试，"
            "用于评估投资组合收益区间与下行风险，不代表已核验的实测节能收益。"
        ),
        "note_en": (
            "Monte Carlo uncertainty simulation and deterministic stress test under assumed tariff "
            "volatility, forecast error, and cross-plant correlation. Results are simulated estimates, "
            "not verified measured savings."
        ),
    }
