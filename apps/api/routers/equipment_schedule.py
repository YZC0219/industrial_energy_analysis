"""Read-only, single-day equipment scheduling simulations."""
from typing import Annotated

from fastapi import APIRouter
from pydantic import Field

from .decisions import DecisionRoute, Input, Name, Reader

router = APIRouter(prefix="/api/v2/decisions/equipment-schedule", route_class=DecisionRoute)

NonNegative = Annotated[float, Field(strict=True, ge=0, le=1e9, allow_inf_nan=False)]
Positive = Annotated[float, Field(strict=True, gt=0, le=1e9, allow_inf_nan=False)]
Hour = Annotated[int, Field(strict=True, ge=0, le=23)]
Flag = Annotated[int, Field(strict=True, ge=0, le=1)]
Series = Annotated[list[NonNegative], Field(min_length=24, max_length=24)]


class EquipmentSpec(Input):
    id: Name
    rate: Positive
    kwh_per_unit: NonNegative
    on_kw: NonNegative
    startup_cost: NonNegative
    demand: Positive
    ramp: Positive
    min_up: int = Field(strict=True, ge=1, le=23)
    max_starts: int = Field(strict=True, ge=1, le=1000)
    min_rate: NonNegative = 0
    min_down: Hour = 0
    maintenance_hours: list[Hour] = Field(default_factory=list, max_length=24)
    baseline_units: Series
    baseline_on: list[Flag] = Field(min_length=24, max_length=24)


class ScheduleRequest(Input):
    prices: Series
    base_kw: Series
    site_limit_kw: Positive
    equipment: list[EquipmentSpec] = Field(min_length=1, max_length=20)
    precedence: list[tuple[Name, Name]] = Field(default_factory=list, max_length=400)


def _solver():
    # SciPy is an optional extension. Keep unrelated platform routes available.
    try:
        from intelligence.optimization import equipment_schedule
    except ImportError as exc:
        raise RuntimeError("Equipment scheduling extension unavailable") from exc
    return equipment_schedule


@router.get("/demo")
def demo(principal: Reader):
    return {
        "inputs": _solver().demo_inputs(),
        "device_control": False,
        "field_descriptions": {
            "prices": "逐小时电价（元/kWh，24 项）",
            "base_kw": "逐小时厂区基础负荷（kW，24 项）",
            "site_limit_kw": "厂区总功率上限（kW）",
            "precedence": "可选的 [上游设备 ID, 下游设备 ID] 列表，流转至少间隔一小时",
            "equipment": {
                "id": "设备唯一标识",
                "rate": "每小时最大产量",
                "min_rate": "开机最低小时产量，默认 0，不超过产能和爬坡上限",
                "kwh_per_unit": "单位产量耗电量（kWh）",
                "on_kw": "开机固定功率（kW）",
                "startup_cost": "单次启动成本（元）",
                "demand": "当日总产量要求",
                "ramp": "相邻小时产量变化上限",
                "min_up": "最短连续开机小时数",
                "min_down": "最短连续停机小时数，默认 0，含停机当小时和检修，不跨日",
                "maintenance_hours": "强制停机的小时序号列表（0 至 23），默认空",
                "max_starts": "当日启动次数上限",
                "baseline_units": "基线逐小时产量（24 项）",
                "baseline_on": "基线逐小时状态（24 项，0 停机，1 开机）",
            },
        },
    }


def _peak_kw(body: ScheduleRequest, schedules=None):
    loads = body.base_kw.copy()
    by_id = {s["id"]: s for s in schedules} if schedules is not None else None
    for spec in body.equipment:
        units, on = spec.baseline_units, spec.baseline_on
        if by_id is not None:
            units, on = by_id[spec.id]["units"], by_id[spec.id]["on"]
        for hour in range(24):
            loads[hour] += units[hour] * spec.kwh_per_unit + on[hour] * spec.on_kw
    return max(loads)


@router.post("/simulate")
def simulate(body: ScheduleRequest, principal: Reader):
    result = _solver().optimize_equipment(**body.model_dump())
    return {
        **result,
        "baseline_peak_kw": _peak_kw(body),
        "optimized_peak_kw": _peak_kw(body, result["schedules"]),
        "device_control": False,
    }
