"""Day-ahead what-if. Only explicit hourly kW inputs can enter the tariff optimizer."""
from __future__ import annotations

import csv
import io
import math
from datetime import date
from statistics import median

FIELDS = ("车间编码", "排程日", "产量单位", "小时", "电价_元每kWh", "原计划产量", "小时产能",
          "前7日基础负荷_kW", "前14日基础负荷_kW", "前21日基础负荷_kW", "前28日基础负荷_kW")


def template(code: str, day: date, unit: str, *, demo: bool) -> str:
    """Production downloads contain no sample measurements."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(FIELDS)
    for h in range(24):
        price = 0.35 if h < 7 else 1.1 if h in range(10, 14) else 1.4 if h in range(18, 21) else 0.7
        values = [price, 5, 15, 98, 99, 101, 102] if demo else [""] * 7
        writer.writerow([code, day.isoformat(), unit, h, *values])
    return out.getvalue()


def _number(raw):
    try:
        value = float(raw)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("小时数据必须为有效数字") from None
    if not math.isfinite(value) or value < 0 or value > 1e9 or isinstance(raw, bool):
        raise ValueError("小时数据超出支持范围")
    return value


def solve(code: str, day: date, unit: str, data: dict) -> dict:
    try:
        from intelligence.optimization.tou import optimize
    except ImportError as exc:
        raise RuntimeError("排程需要安装项目的 extensions 依赖") from exc

    sheet = csv.reader(io.StringIO(data["csv"].lstrip("\ufeff")), strict=True)
    if tuple(next(sheet, ())) != FIELDS:
        raise ValueError("小时输入表头必须与模板一致")
    prices, planned, capacity, base = [], [], [], []
    for hour, row in enumerate(sheet):
        if len(row) != len(FIELDS) or row[:4] != [code, day.isoformat(), unit, str(hour)]:
            raise ValueError("逐行核对车间编码、排程日、产量单位及 0 到 23 的小时顺序")
        price, units, limit, *history = map(_number, row[4:])
        prices.append(price)
        planned.append(units)
        capacity.append(limit)
        base.append(median(history))
    if len(prices) != 24 or not any(planned):
        raise ValueError("排程要求完整 24 小时且计划总产量为正")
    factor, ceiling = _number(data["kwh_per_unit"]), _number(data["site_limit_kw"])
    if factor <= 0 or ceiling <= 0:
        raise ValueError("单位电耗及功率上限必须为正")
    try:
        result = optimize(prices, planned, capacity, base, factor, ceiling, operating_days=1)
    except ValueError as exc:
        raise ValueError("原计划超出产能或功率上限，或未找到可行方案") from exc

    baseline = [b + q * factor for b, q in zip(base, planned)]
    saving = round(result["daily_saving_yuan"], 2)
    # At a flat price an LP may arbitrarily move production. Prefer the original plan.
    proposed = result["optimized_units"] if saving > 0 else planned
    load = result["optimized_kw"] if saving > 0 else baseline
    if (not math.isclose(sum(planned), sum(proposed), rel_tol=1e-8, abs_tol=1e-6)
            or any(q < -1e-6 or q > cap + 1e-6 for q, cap in zip(proposed, capacity))
            or max(load) > ceiling + 1e-6 or saving < 0):
        raise ValueError("排程未通过产量及功率复核")
    return {
        "day": day.isoformat(), "source": data["source"], "unit": unit,
        "baseline_cost_yuan": round(result["baseline_cost_yuan"], 2),
        "optimized_cost_yuan": round(result["optimized_cost_yuan"], 2),
        "scenario_difference_yuan": saving, "production": sum(planned),
        "baseline_kw": baseline, "proposed_kw": load, "base_kw": base,
        "baseline_units": planned, "proposed_units": proposed, "prices": prices,
        "assumptions": result["assumptions"] + "。仅移动生产时段，电量不变。测算差额不作为节能实绩。",
    }
