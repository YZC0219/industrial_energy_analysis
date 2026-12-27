"""Multi-plant asset hierarchy, SCD-2 assignment timelines, and metering invariants."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import json
import math
import re
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pipelines.streaming.device_simulator import DEVICE_FLEET

DEFAULT_GROUP_ID = "G01"
DEFAULT_PLANT_ID = "P01"
VALID_FLOW_DIRECTIONS = ("consume", "generate", "export", "net")
VALID_METER_LEVELS = ("plant", "workshop", "line", "equipment")
VALID_ASSET_TYPES = ("plant", "workshop", "line", "equipment")
VALID_STATUSES = ("active", "inactive", "decommissioned")

_IDENTIFIER_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z", re.ASCII)
_ALLOCATION_EPS = 1e-9
_SEED_EFFECTIVE_FROM = date(2024, 1, 1)


def validate_identifier(value: str, field_name: str) -> str:
    """Validate a stable business identifier against a strict ASCII allowlist."""
    if not isinstance(value, str) or not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(
            f"{field_name} must match ^[A-Za-z0-9][A-Za-z0-9_-]{{0,63}}$, got {value!r}"
        )
    return value


def _validate_required_text(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _validate_optional_text(value: str | None, field_name: str) -> None:
    if value is not None and (not isinstance(value, str) or "\x00" in value):
        raise ValueError(f"{field_name} must be a string or None")


def _validate_text(value: str, field_name: str) -> None:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError(f"{field_name} must be a string")


def _validate_choice(value: str, valid: tuple[str, ...], field_name: str) -> str:
    if not isinstance(value, str) or value not in valid:
        raise ValueError(f"{field_name} must be one of {valid}, got {value!r}")
    return value


def _validate_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a bool, got {type(value).__name__}")
    return value


def _validate_date(value: Any, field_name: str) -> date:
    if type(value) is not date:
        raise ValueError(f"{field_name} must be a datetime.date, got {type(value).__name__}")
    return value


def _validate_finite_number(
    value: Any,
    field_name: str,
    *,
    positive: bool = False,
    non_negative: bool = False,
    max_value: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number, got {value!r}")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    if positive and numeric <= 0.0:
        raise ValueError(f"{field_name} must be > 0, got {value!r}")
    if non_negative and numeric < 0.0:
        raise ValueError(f"{field_name} must be >= 0, got {value!r}")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{field_name} must be <= {max_value}, got {value!r}")
    return numeric


def _validate_date_range(
    effective_from: date,
    effective_to: date | None,
    is_active: bool,
    entity_label: str,
) -> None:
    _validate_date(effective_from, "effective_from")
    if effective_to is not None:
        _validate_date(effective_to, "effective_to")
        if effective_to < effective_from:
            raise ValueError(
                f"{entity_label} effective_to ({effective_to.isoformat()}) "
                f"cannot be earlier than effective_from ({effective_from.isoformat()})"
            )
    _validate_bool(is_active, "is_active")
    if not is_active and effective_to is None:
        raise ValueError(
            f"Inactive {entity_label} must specify effective_to to close its historical interval"
        )


@dataclass(frozen=True)
class Group:
    group_id: str
    group_name: str
    status: str = "active"

    def __post_init__(self) -> None:
        validate_identifier(self.group_id, "group_id")
        _validate_required_text(self.group_name, "group_name")
        _validate_choice(self.status, VALID_STATUSES, "status")


@dataclass(frozen=True)
class Plant:
    plant_id: str
    group_id: str
    plant_code: str
    plant_name: str
    region: str = ""
    industry_type: str = ""
    timezone: str = "Asia/Shanghai"
    status: str = "active"

    def __post_init__(self) -> None:
        validate_identifier(self.plant_id, "plant_id")
        validate_identifier(self.group_id, "group_id")
        validate_identifier(self.plant_code, "plant_code")
        _validate_required_text(self.plant_name, "plant_name")
        _validate_text(self.region, "region")
        _validate_text(self.industry_type, "industry_type")
        _validate_required_text(self.timezone, "timezone")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
            raise ValueError(f"Invalid timezone: {self.timezone!r}") from exc
        _validate_choice(self.status, VALID_STATUSES, "status")


@dataclass(frozen=True)
class Workshop:
    workshop_id: str
    plant_id: str
    workshop_code: str
    workshop_name: str
    process_type: str
    is_continuous: bool = False
    output_unit: str = ""
    area_m2: float | None = None
    manager: str | None = None
    status: str = "active"

    def __post_init__(self) -> None:
        validate_identifier(self.workshop_id, "workshop_id")
        validate_identifier(self.plant_id, "plant_id")
        validate_identifier(self.workshop_code, "workshop_code")
        _validate_required_text(self.workshop_name, "workshop_name")
        _validate_required_text(self.process_type, "process_type")
        _validate_bool(self.is_continuous, "is_continuous")
        _validate_text(self.output_unit, "output_unit")
        if self.area_m2 is not None:
            _validate_finite_number(self.area_m2, "area_m2", positive=True)
        _validate_optional_text(self.manager, "manager")
        _validate_choice(self.status, VALID_STATUSES, "status")


@dataclass(frozen=True)
class Line:
    line_id: str
    plant_id: str
    workshop_id: str
    line_code: str
    line_name: str
    status: str = "active"

    def __post_init__(self) -> None:
        validate_identifier(self.line_id, "line_id")
        validate_identifier(self.plant_id, "plant_id")
        validate_identifier(self.workshop_id, "workshop_id")
        validate_identifier(self.line_code, "line_code")
        _validate_required_text(self.line_name, "line_name")
        _validate_choice(self.status, VALID_STATUSES, "status")


@dataclass(frozen=True)
class Equipment:
    equipment_id: str
    plant_id: str
    equipment_code: str
    equipment_name: str
    equipment_type: str
    equipment_role: str = "process"
    rated_power_kw: float | None = None
    specs_json: dict[str, Any] | None = None
    status: str = "active"

    def __post_init__(self) -> None:
        validate_identifier(self.equipment_id, "equipment_id")
        validate_identifier(self.plant_id, "plant_id")
        validate_identifier(self.equipment_code, "equipment_code")
        _validate_required_text(self.equipment_name, "equipment_name")
        _validate_required_text(self.equipment_type, "equipment_type")
        _validate_required_text(self.equipment_role, "equipment_role")
        if self.rated_power_kw is not None:
            _validate_finite_number(self.rated_power_kw, "rated_power_kw", positive=True)
        if self.specs_json is not None:
            if not isinstance(self.specs_json, dict):
                raise ValueError("specs_json must be a dict or None")
            try:
                json.dumps(self.specs_json, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"specs_json must be strict JSON-serializable: {exc}") from exc
        _validate_choice(self.status, VALID_STATUSES, "status")


@dataclass(frozen=True)
class EquipmentAssignment:
    plant_id: str
    equipment_id: str
    workshop_id: str
    effective_from: date
    effective_to: date | None = None
    line_id: str | None = None
    is_active: bool = True
    change_reason: str = ""

    def __post_init__(self) -> None:
        validate_identifier(self.plant_id, "plant_id")
        validate_identifier(self.equipment_id, "equipment_id")
        validate_identifier(self.workshop_id, "workshop_id")
        if self.line_id is not None:
            validate_identifier(self.line_id, "line_id")
        _validate_date_range(
            self.effective_from,
            self.effective_to,
            self.is_active,
            "equipment assignment",
        )
        _validate_text(self.change_reason, "change_reason")

    def applies_on(self, as_of: date) -> bool:
        _validate_date(as_of, "as_of")
        return self.effective_from <= as_of and (
            self.effective_to is None or as_of <= self.effective_to
        )

    @property
    def is_current(self) -> bool:
        return self.is_active and self.effective_to is None


@dataclass(frozen=True)
class Meter:
    meter_id: str
    plant_id: str
    energy_code: str
    meter_code: str
    meter_name: str
    meter_level: str
    raw_unit: str
    canonical_unit: str
    unit_conversion_factor: float = 1.0
    multiplier: float = 1.0
    flow_direction: str = "consume"
    parent_meter_id: str | None = None
    is_submeter: bool = False
    include_in_plant_total: bool = False
    status: str = "active"

    def __post_init__(self) -> None:
        validate_identifier(self.meter_id, "meter_id")
        validate_identifier(self.plant_id, "plant_id")
        validate_identifier(self.energy_code, "energy_code")
        validate_identifier(self.meter_code, "meter_code")
        _validate_required_text(self.meter_name, "meter_name")
        _validate_choice(self.meter_level, VALID_METER_LEVELS, "meter_level")
        _validate_required_text(self.raw_unit, "raw_unit")
        _validate_required_text(self.canonical_unit, "canonical_unit")
        _validate_finite_number(
            self.unit_conversion_factor, "unit_conversion_factor", positive=True
        )
        _validate_finite_number(self.multiplier, "multiplier", positive=True)
        _validate_choice(self.flow_direction, VALID_FLOW_DIRECTIONS, "flow_direction")
        if self.parent_meter_id is not None:
            validate_identifier(self.parent_meter_id, "parent_meter_id")
            if self.parent_meter_id == self.meter_id:
                raise ValueError(
                    f"Meter {self.meter_id!r} cannot reference itself as parent_meter_id"
                )
        _validate_bool(self.is_submeter, "is_submeter")
        _validate_bool(self.include_in_plant_total, "include_in_plant_total")
        if self.is_submeter and self.include_in_plant_total:
            raise ValueError(
                f"Submeter {self.meter_id!r} must have include_in_plant_total=False "
                "to prevent double-counting"
            )
        _validate_choice(self.status, VALID_STATUSES, "status")


@dataclass(frozen=True)
class MeterBinding:
    plant_id: str
    meter_id: str
    asset_type: str
    asset_id: str
    effective_from: date
    effective_to: date | None = None
    allocation_ratio: float = 1.0
    is_active: bool = True

    def __post_init__(self) -> None:
        validate_identifier(self.plant_id, "plant_id")
        validate_identifier(self.meter_id, "meter_id")
        _validate_choice(self.asset_type, VALID_ASSET_TYPES, "asset_type")
        validate_identifier(self.asset_id, "asset_id")
        _validate_date_range(
            self.effective_from,
            self.effective_to,
            self.is_active,
            "meter binding",
        )
        _validate_finite_number(
            self.allocation_ratio,
            "allocation_ratio",
            positive=True,
            max_value=1.0,
        )

    def applies_on(self, as_of: date) -> bool:
        _validate_date(as_of, "as_of")
        return self.effective_from <= as_of and (
            self.effective_to is None or as_of <= self.effective_to
        )

    @property
    def is_current(self) -> bool:
        return self.is_active and self.effective_to is None


def normalize_meter_consumption(
    raw_reading_delta: float,
    multiplier: float = 1.0,
    unit_conversion_factor: float = 1.0,
) -> float:
    """Convert raw meter reading delta to canonical consumption units."""
    raw = _validate_finite_number(raw_reading_delta, "raw_reading_delta", non_negative=True)
    mult = _validate_finite_number(multiplier, "multiplier", positive=True)
    conv = _validate_finite_number(
        unit_conversion_factor, "unit_conversion_factor", positive=True
    )
    canonical = raw * mult * conv
    if not math.isfinite(canonical):
        raise ValueError("Normalized meter consumption overflowed finite float range")
    return 0.0 if canonical == 0.0 else canonical


def validate_meter_topology(meters: Sequence[Meter]) -> None:
    """Validate meter uniqueness, parent existence, plant isolation, and acyclicity."""
    by_id: dict[str, Meter] = {}
    plant_codes: set[tuple[str, str]] = set()
    for meter in meters:
        if not isinstance(meter, Meter):
            raise ValueError(f"Expected Meter instance, got {type(meter).__name__}")
        if meter.meter_id in by_id:
            raise ValueError(f"Duplicate meter_id: {meter.meter_id!r}")
        code_key = (meter.plant_id, meter.meter_code)
        if code_key in plant_codes:
            raise ValueError(
                f"Duplicate (plant_id, meter_code): ({meter.plant_id!r}, {meter.meter_code!r})"
            )
        by_id[meter.meter_id] = meter
        plant_codes.add(code_key)

    for meter in by_id.values():
        if meter.parent_meter_id is None:
            continue
        parent = by_id.get(meter.parent_meter_id)
        if parent is None:
            raise ValueError(
                f"Meter {meter.meter_id!r} references missing parent_meter_id "
                f"{meter.parent_meter_id!r}"
            )
        if parent.plant_id != meter.plant_id:
            raise ValueError(
                f"Cross-plant parent meter forbidden: meter {meter.meter_id!r} "
                f"(plant {meter.plant_id!r}) cannot reference parent "
                f"{parent.meter_id!r} (plant {parent.plant_id!r})"
            )

    # 0 = unvisited, 1 = visiting, 2 = verified acyclic
    state: dict[str, int] = {}
    for start_id in by_id:
        if state.get(start_id, 0) == 2:
            continue
        path: list[str] = []
        curr: str | None = start_id
        while curr is not None:
            curr_state = state.get(curr, 0)
            if curr_state == 1:
                cycle_start = path.index(curr)
                cycle = " -> ".join([*path[cycle_start:], curr])
                raise ValueError(f"Cycle detected in meter topology: {cycle}")
            if curr_state == 2:
                break
            state[curr] = 1
            path.append(curr)
            curr = by_id[curr].parent_meter_id
        for node in path:
            state[node] = 2


def validate_assignment_timeline(
    assignments: Sequence[EquipmentAssignment],
    equipment_plants: Mapping[str, str] | None = None,
    workshop_plants: Mapping[str, str] | None = None,
) -> None:
    """Validate plant isolation and non-overlapping assignment intervals per equipment."""
    by_equipment: dict[str, list[EquipmentAssignment]] = defaultdict(list)
    for item in assignments:
        if not isinstance(item, EquipmentAssignment):
            raise ValueError(
                f"Expected EquipmentAssignment instance, got {type(item).__name__}"
            )
        if equipment_plants is not None:
            owner_plant = equipment_plants.get(item.equipment_id)
            if owner_plant is None:
                raise ValueError(f"Unknown equipment_id in assignment: {item.equipment_id!r}")
            if owner_plant != item.plant_id:
                raise ValueError(
                    f"Cross-plant equipment assignment forbidden: equipment {item.equipment_id!r} "
                    f"belongs to {owner_plant!r}, not {item.plant_id!r}"
                )
        if workshop_plants is not None:
            ws_plant = workshop_plants.get(item.workshop_id)
            if ws_plant is None:
                raise ValueError(f"Unknown workshop_id in assignment: {item.workshop_id!r}")
            if ws_plant != item.plant_id:
                raise ValueError(
                    f"Cross-plant workshop assignment forbidden: workshop {item.workshop_id!r} "
                    f"belongs to {ws_plant!r}, not {item.plant_id!r}"
                )
        by_equipment[item.equipment_id].append(item)

    for equipment_id, timeline in by_equipment.items():
        plants = {item.plant_id for item in timeline}
        if len(plants) > 1:
            raise ValueError(
                f"Cross-plant transfer forbidden for equipment {equipment_id!r}: "
                f"found plants {sorted(plants)}"
            )
        ordered = sorted(
            timeline,
            key=lambda a: (a.effective_from, a.effective_to or date.max),
        )
        for prev, curr in zip(ordered, ordered[1:]):
            if prev.effective_to is None or prev.effective_to >= curr.effective_from:
                prev_end = prev.effective_to.isoformat() if prev.effective_to else "open"
                raise ValueError(
                    f"Overlapping assignment intervals for equipment {equipment_id!r}: "
                    f"[{prev.effective_from.isoformat()}, {prev_end}] overlaps "
                    f"[{curr.effective_from.isoformat()}, "
                    f"{curr.effective_to.isoformat() if curr.effective_to else 'open'}]"
                )


def validate_meter_bindings(
    bindings: Sequence[MeterBinding],
    meter_plants: Mapping[str, str] | None = None,
    asset_plants: Mapping[str, str] | None = None,
) -> None:
    """Validate plant isolation and allocation_ratio <= 1.0 across all overlapping dates."""
    by_meter: dict[str, list[MeterBinding]] = defaultdict(list)
    for binding in bindings:
        if not isinstance(binding, MeterBinding):
            raise ValueError(f"Expected MeterBinding instance, got {type(binding).__name__}")
        if binding.asset_type == "plant" and binding.asset_id != binding.plant_id:
            raise ValueError(
                f"Cross-plant meter binding forbidden: binding plant_id {binding.plant_id!r} "
                f"does not match target plant asset_id {binding.asset_id!r}"
            )
        if meter_plants is not None:
            owner_plant = meter_plants.get(binding.meter_id)
            if owner_plant is None:
                raise ValueError(f"Unknown meter_id in binding: {binding.meter_id!r}")
            if owner_plant != binding.plant_id:
                raise ValueError(
                    f"Cross-plant meter binding forbidden: meter {binding.meter_id!r} "
                    f"belongs to {owner_plant!r}, not {binding.plant_id!r}"
                )
        if asset_plants is not None:
            target_plant = asset_plants.get(binding.asset_id)
            if target_plant is None:
                raise ValueError(f"Unknown asset_id in binding: {binding.asset_id!r}")
            if target_plant != binding.plant_id:
                raise ValueError(
                    f"Cross-plant meter binding forbidden: asset {binding.asset_id!r} "
                    f"belongs to {target_plant!r}, not {binding.plant_id!r}"
                )
        by_meter[binding.meter_id].append(binding)

    for meter_id, meter_bindings in by_meter.items():
        plants = {b.plant_id for b in meter_bindings}
        if len(plants) > 1:
            raise ValueError(
                f"Cross-plant meter binding forbidden for meter {meter_id!r}: "
                f"found plants {sorted(plants)}"
            )
        # Since all allocation_ratio values are positive, the maximum simultaneous
        # allocation across any overlapping date segment is attained at some effective_from.
        candidate_dates = sorted({b.effective_from for b in meter_bindings})
        for check_date in candidate_dates:
            total = math.fsum(
                b.allocation_ratio
                for b in meter_bindings
                if b.effective_from <= check_date
                and (b.effective_to is None or check_date <= b.effective_to)
            )
            if total > 1.0 + _ALLOCATION_EPS:
                raise ValueError(
                    f"Meter {meter_id!r} total allocation_ratio ({total:.6f}) exceeds 1.0 "
                    f"on {check_date.isoformat()}"
                )


def resolve_assignment_as_of(
    assignments: Sequence[EquipmentAssignment],
    equipment_id: str,
    as_of: date,
) -> EquipmentAssignment | None:
    """Resolve the unique historical assignment of an equipment on a calendar date."""
    validate_identifier(equipment_id, "equipment_id")
    _validate_date(as_of, "as_of")
    matches = [
        item
        for item in assignments
        if item.equipment_id == equipment_id and item.applies_on(as_of)
    ]
    if len(matches) > 1:
        raise ValueError(
            f"Overlapping assignments found for equipment {equipment_id!r} on {as_of.isoformat()}"
        )
    return matches[0] if matches else None


def default_p01_equipment_seeds() -> tuple[list[Equipment], list[EquipmentAssignment]]:
    """Derive P01 equipment master records and initial assignments from DEVICE_FLEET."""
    equipments: list[Equipment] = []
    assignments: list[EquipmentAssignment] = []
    for workshop_code in sorted(DEVICE_FLEET):
        workshop_id = f"{DEFAULT_PLANT_ID}-{workshop_code}"
        for device in DEVICE_FLEET[workshop_code]:
            device_id = str(device["device_id"])
            equipment_id = f"{DEFAULT_PLANT_ID}-{device_id}"
            prefix = f"{workshop_code}-"
            equipment_type = (
                device_id[len(prefix):] if device_id.startswith(prefix) else device_id
            )
            equipments.append(
                Equipment(
                    equipment_id=equipment_id,
                    plant_id=DEFAULT_PLANT_ID,
                    equipment_code=device_id,
                    equipment_name=device_id,
                    equipment_type=equipment_type,
                    equipment_role=str(device["role"]),
                    rated_power_kw=None,
                    specs_json={
                        "source": "pipelines.streaming.device_simulator.DEVICE_FLEET",
                        "device_id": device_id,
                        "load_share": float(device["share"]),
                        "idle_frac": float(device["idle_frac"]),
                    },
                    status="active",
                )
            )
            assignments.append(
                EquipmentAssignment(
                    plant_id=DEFAULT_PLANT_ID,
                    equipment_id=equipment_id,
                    workshop_id=workshop_id,
                    effective_from=_SEED_EFFECTIVE_FROM,
                    effective_to=None,
                    line_id=None,
                    is_active=True,
                    change_reason="initial_seed_from_device_fleet",
                )
            )
    validate_assignment_timeline(assignments)
    return equipments, assignments
