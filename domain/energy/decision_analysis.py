"""Decision evidence at a single workshop. No database, clock or HTTP access."""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from math import fsum, isfinite
from statistics import median

from domain.energy.analysis_context import Period
from governance.metrics.analysis_formulas import intensity_difference, month_change

DAY = timedelta(days=1)
WINDOW = 28


class EvidenceGap(ValueError):
    """A comparison cannot be supported by the supplied observations."""


def event_period(event: dict) -> Period:
    day = date.fromisoformat(event["event_date"])
    if day.year in (1, 9999):
        raise EvidenceGap("预警日期超出可比较范围")
    if event["period"] == "day":
        return Period(day, day)
    if event["period"] != "month" or day.day != 1:
        raise EvidenceGap("预警周期无效")
    return Period(day, day.replace(day=calendar.monthrange(day.year, day.month)[1]))


def trailing(end: date, days: int = WINDOW) -> Period:
    return Period(end - (days - 1) * DAY, end)


def _measure(raw, field):
    try:
        value = float(raw)
    except (ValueError, TypeError, OverflowError):
        raise EvidenceGap(f"{field}缺失或无效") from None
    if not isfinite(value) or value < 0 or isinstance(raw, bool):
        raise EvidenceGap(f"{field}无效")
    return value


@dataclass(frozen=True)
class Series:
    code: str
    days: dict[date, dict]
    units: dict[str, str]

    def observations(self, period: Period) -> list[dict]:
        points = []
        for i in range((period.end - period.start).days + 1):
            day = period.start + i * DAY
            row = self.days.get(day)
            if not row or row.get("车间编码") != self.code:
                raise EvidenceGap(f"{self.code} 缺少 {day} 的日记录")
            points.append({
                "day": day.isoformat(), "code": self.code,
                "energy_tce": _measure(row.get("综合能耗_tce"), "能耗"),
                "cost_yuan": _measure(row.get("能源费用_元"), "费用"),
                "quantity": None if row.get("产量") in (None, "") else _measure(row["产量"], "产量"),
                "production_day": {"1": True, "0": False}.get(row.get("是否生产日")),
                "unit": self.units.get(day.isoformat()[:7]),
                "process": row.get("工序"),
            })
        return points


def total(points: list[dict]) -> dict:
    """Intensity is a ratio of totals. Missing production is never a zero."""
    if not points or any(p["quantity"] is None for p in points):
        raise EvidenceGap("产量缺失，不能计算单耗")
    codes = {p["code"] for p in points}
    if len(codes) != 1 or not all(codes):
        raise EvidenceGap("车间编码缺失或不一致")
    units = {p["unit"] for p in points}
    processes = {p["process"] for p in points}
    if len(units) != 1 or not all(units):
        raise EvidenceGap("Q07 产量单位缺失或不一致，无法比较")
    if len(processes) != 1 or not all(processes) or "公用工程" in processes:
        raise EvidenceGap("工序缺失、发生变化或属于公用工程，无法比较单耗")
    quantity = fsum(p["quantity"] for p in points)
    if quantity <= 0:
        raise EvidenceGap("周期产量为零，无法比较单耗")
    energy = fsum(p["energy_tce"] for p in points)
    shutdown = None if any(p["production_day"] is None for p in points) else sum(
        p["production_day"] is False for p in points
    )
    return {
        "start": points[0]["day"], "end": points[-1]["day"], "days": len(points),
        "code": points[0]["code"], "unit": points[0]["unit"], "process": points[0]["process"],
        "energy_tce": energy, "cost_yuan": round(fsum(p["cost_yuan"] for p in points), 2),
        "quantity": quantity, "intensity_kgce": energy * 1000 / quantity,
        "shutdown_days": shutdown,
    }


def adjusted_difference(before, after):
    if before["code"] != after["code"]:
        raise EvidenceGap("不能跨车间比较单耗")
    if before["unit"] != after["unit"] or before["process"] != after["process"]:
        raise EvidenceGap("两期工序或产量单位不一致")
    if before["energy_tce"] <= 0:
        raise EvidenceGap("基期能耗为零，请先核对计量")
    return intensity_difference(after["quantity"], before["intensity_kgce"], after["intensity_kgce"])


def explain(event: dict, series: Series) -> dict:
    """Q22 uses adjacent calendar months. Q16 uses an extra 28-day reference, not a new Z score."""
    if event["workshop_code"] != series.code:
        raise EvidenceGap("预警和日记录车间编码不一致")
    current = event_period(event)
    end = current.start - DAY
    monthly = event["period"] == "month"
    reference = Period(end.replace(day=1), end) if monthly else trailing(end)
    prior, recent = series.observations(reference), series.observations(current)
    before, after = total(prior), total(recent)
    # The source rows are rounded at different stages in v_daily_workshop and Q28.
    if monthly:
        change = month_change([{"ym": p["start"][:7], "tce": p["energy_tce"]} for p in (before, after)])[1]
        if change is None or abs(change - event["value"]) > 0.006:
            raise EvidenceGap("Q22 环比与 Q28 汇总不一致，请刷新分析批次")
        for label, stats in (("上月能耗_tce", before), ("当月能耗_tce", after)):
            # Q22 rounds a month's total to 3 places; Q28 rounds each day to 6.
            tolerance = 0.0005 + stats["days"] * 0.0000005
            if abs(_measure(event.get(label), label) - stats["energy_tce"]) > tolerance:
                raise EvidenceGap("Q22 月能耗与 Q28 明细不一致，请核对批次")
    else:
        tolerance = 0.000051 + after["quantity"] * 0.00005 / 1000
        if abs(after["energy_tce"] - after["quantity"] * event["value"] / 1000) > tolerance:
            raise EvidenceGap("Q16 单耗与 Q28 明细不一致，请核对计量和产量")
    # For a single day compare against a typical day, not a whole month's total.
    reference_days = 1 if monthly else before["days"]
    delta = after["energy_tce"] - before["energy_tce"] / reference_days
    efficiency = -adjusted_difference(before, after)
    volume = delta - efficiency
    if efficiency <= 0:
        advice = "按本期产量折算后单耗没有上升。先核对生产计划和开工天数，避免把增产当成浪费。"
    elif volume > efficiency:
        advice = "产量变化解释了较多增量。先核对排产和停产日，再查同类工况下的单耗。"
    else:
        advice = "单耗变化贡献较大。先查计量完整性、产品结构和班次，再核对设备运行记录。"
    if not monthly and recent[0]["production_day"] is False:
        advice = "预警日标为停产日。优先核对当日产量和待机用能，不能直接推断设备故障。"
    return {
        "before": before, "after": after, "reference_days": reference_days,
        "delta_tce": delta, "quantity_effect_tce": volume, "intensity_effect_tce": efficiency,
        "advice": advice, "trend": prior + recent,
    }


def outlook(series: Series, cutoff: date) -> dict:
    """Seven calendar days from four previous same weekdays. Backtest one held-out week."""
    history = series.observations(trailing(cutoff, WINDOW + 7))

    def forecast(end):
        result = []
        for offset in range(7):
            point = {"day": (date.fromisoformat(history[end - 1]["day"]) + (offset + 1) * DAY).isoformat()}
            for key in ("energy_tce", "cost_yuan"):
                point[key] = median(history[end + offset - lag][key] for lag in (7, 14, 21, 28))
            result.append(point)
        return result

    predicted = forecast(WINDOW)
    errors = {key: fsum(abs(p[key] - actual[key]) for p, actual in zip(predicted, history[-7:])) / 7
              for key in ("energy_tce", "cost_yuan")}
    future = forecast(len(history))
    return {"as_of": cutoff.isoformat(), "days": future, "validation_mae": errors,
            "energy_tce": fsum(p["energy_tce"] for p in future),
            "cost_yuan": round(fsum(p["cost_yuan"] for p in future), 2)}
