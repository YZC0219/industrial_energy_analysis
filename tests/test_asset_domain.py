"""Unit tests for Phase 2 asset models, Decision-1A resolver, and AnalysisContext."""
from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime
import math
from types import SimpleNamespace

import pytest

from domain.assets import (
    DEFAULT_GROUP_ID,
    DEFAULT_PLANT_ID,
    VALID_ASSET_TYPES,
    VALID_FLOW_DIRECTIONS,
    VALID_METER_LEVELS,
    VALID_STATUSES,
    CrossPlantScopeError,
    Equipment,
    EquipmentAssignment,
    Group,
    Line,
    Meter,
    MeterBinding,
    Plant,
    PlantNotFoundError,
    PlantScopeError,
    PlantSelectionRequired,
    Workshop,
    default_p01_equipment_seeds,
    normalize_meter_consumption,
    resolve_assignment_as_of,
    resolve_plant_context,
    validate_assignment_timeline,
    validate_identifier,
    validate_meter_bindings,
    validate_meter_topology,
    validate_scope_consistency,
)
from domain.energy.analysis_context import (
    ASSET_SCOPE_KEYS,
    DEFAULT_CONTEXT,
    PERIOD_KEYS,
    AnalysisContext,
    Period,
    UnsupportedScope,
    context_from_args,
)
from pipelines.streaming.device_simulator import DEVICE_FLEET


# ---------------------------------------------------------------------------
# Constants & identifier validation
# ---------------------------------------------------------------------------


def test_domain_constants():
    assert DEFAULT_GROUP_ID == "G01"
    assert DEFAULT_PLANT_ID == "P01"
    assert VALID_FLOW_DIRECTIONS == ("consume", "generate", "export", "net")
    assert VALID_METER_LEVELS == ("plant", "workshop", "line", "equipment")
    assert VALID_ASSET_TYPES == ("plant", "workshop", "line", "equipment")
    assert VALID_STATUSES == ("active", "inactive", "decommissioned")


@pytest.mark.parametrize(
    "value",
    ["X", "P01", "G01", "P01-W01", "P01-W01-L01", "P01_EQ_001", "W07-boiler-feed", "A" * 64],
)
def test_validate_identifier_accepts_valid_codes(value):
    assert validate_identifier(value, "id") == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        " P01",
        "P01 ",
        "P01\n",
        "-P01",
        "_P01",
        "A" * 65,
        "P01' OR '1'='1",
        "P01; DROP TABLE dim_plant;--",
        "P01/W01",
        "P01.W01",
        "P01 W01",
        "熔炼车间",
        "P０１",
        None,
        123,
    ],
)
def test_validate_identifier_rejects_unsafe_or_malformed_values(value):
    with pytest.raises(ValueError):
        validate_identifier(value, "plant_id")


# ---------------------------------------------------------------------------
# Entity invariants
# ---------------------------------------------------------------------------


def test_group_plant_workshop_line_equipment_invariants():
    group = Group(group_id="G01", group_name="华东制造业集团")
    assert group.status == "active"
    with pytest.raises(FrozenInstanceError):
        group.group_name = "mutated"  # type: ignore[misc]

    plant = Plant(
        plant_id="P01",
        group_id="G01",
        plant_code="PLANT-EAST-01",
        plant_name="华东一厂",
        region="华东",
        industry_type="装备制造",
    )
    assert plant.timezone == "Asia/Shanghai"

    # Same workshop_code allowed across distinct plants via globally unique workshop_id
    w1 = Workshop(
        workshop_id="P01-W01",
        plant_id="P01",
        workshop_code="W01",
        workshop_name="熔炼车间",
        process_type="熔炼",
        is_continuous=True,
        output_unit="吨",
        area_m2=4200.0,
        manager="张伟",
    )
    w2 = Workshop(
        workshop_id="P02-W01",
        plant_id="P02",
        workshop_code="W01",
        workshop_name="熔炼车间",
        process_type="熔炼",
    )
    assert w1.workshop_code == w2.workshop_code == "W01"

    line = Line(
        line_id="P01-W01-L01",
        plant_id="P01",
        workshop_id="P01-W01",
        line_code="L01",
        line_name="1号熔炼产线",
    )
    assert line.status == "active"

    eq = Equipment(
        equipment_id="P01-EQ-001",
        plant_id="P01",
        equipment_code="EQ-001",
        equipment_name="1号中频电炉",
        equipment_type="furnace",
        equipment_role="process",
        rated_power_kw=1200.0,
        specs_json={"voltage_v": 380, "phases": 3},
    )
    assert eq.rated_power_kw == 1200.0


def test_entity_invalid_fields_rejected():
    with pytest.raises(ValueError):
        Group(group_id="G01", group_name="   ")
    with pytest.raises(ValueError):
        Group(group_id="G01", group_name="集团", status="deleted")
    with pytest.raises(ValueError):
        Plant(
            plant_id="P01",
            group_id="G01",
            plant_code="P01",
            plant_name="一厂",
            timezone="Mars/Olympus_Mons",
        )
    with pytest.raises(ValueError):
        Workshop(
            workshop_id="P01-W01",
            plant_id="P01",
            workshop_code="W01",
            workshop_name="熔炼车间",
            process_type="熔炼",
            area_m2=0.0,
        )
    with pytest.raises(ValueError):
        Workshop(
            workshop_id="P01-W01",
            plant_id="P01",
            workshop_code="W01",
            workshop_name="熔炼车间",
            process_type="熔炼",
            is_continuous=1,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        Line(
            line_id="P01-W01-L01",
            plant_id="P01",
            workshop_id="P01-W01",
            line_code="L01",
            line_name="",
        )
    with pytest.raises(ValueError):
        Equipment(
            equipment_id="P01-EQ-001",
            plant_id="P01",
            equipment_code="EQ-001",
            equipment_name="电炉",
            equipment_type="furnace",
            rated_power_kw=float("nan"),
        )
    with pytest.raises(ValueError):
        Equipment(
            equipment_id="P01-EQ-001",
            plant_id="P01",
            equipment_code="EQ-001",
            equipment_name="电炉",
            equipment_type="furnace",
            rated_power_kw=True,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        Equipment(
            equipment_id="P01-EQ-001",
            plant_id="P01",
            equipment_code="EQ-001",
            equipment_name="电炉",
            equipment_type="furnace",
            specs_json={"bad": float("inf")},
        )


def test_meter_invariants_and_submeter_double_counting_guard():
    for direction in VALID_FLOW_DIRECTIONS:
        m = Meter(
            meter_id=f"P01-M-{direction}",
            plant_id="P01",
            energy_code="E01",
            meter_code=f"M-{direction}",
            meter_name="电表",
            meter_level="plant",
            raw_unit="MWh",
            canonical_unit="kWh",
            unit_conversion_factor=1000.0,
            multiplier=40.0,
            flow_direction=direction,
            is_submeter=False,
            include_in_plant_total=True,
        )
        assert m.flow_direction == direction

    # Submeter with include_in_plant_total=False is valid
    sub = Meter(
        meter_id="P01-M-SUB1",
        plant_id="P01",
        energy_code="E01",
        meter_code="M-SUB1",
        meter_name="分表",
        meter_level="equipment",
        raw_unit="kWh",
        canonical_unit="kWh",
        parent_meter_id="P01-M-consume",
        is_submeter=True,
        include_in_plant_total=False,
    )
    assert sub.is_submeter and not sub.include_in_plant_total

    # Submeter included in plant total MUST fail to prevent double-counting
    with pytest.raises(ValueError, match="double-counting"):
        Meter(
            meter_id="P01-M-BAD",
            plant_id="P01",
            energy_code="E01",
            meter_code="M-BAD",
            meter_name="分表",
            meter_level="equipment",
            raw_unit="kWh",
            canonical_unit="kWh",
            is_submeter=True,
            include_in_plant_total=True,
        )

    # Self-parent MUST fail
    with pytest.raises(ValueError, match="itself"):
        Meter(
            meter_id="P01-M-SELF",
            plant_id="P01",
            energy_code="E01",
            meter_code="M-SELF",
            meter_name="自环表",
            meter_level="workshop",
            raw_unit="kWh",
            canonical_unit="kWh",
            parent_meter_id="P01-M-SELF",
        )

    # Invalid numeric / enum fields
    for kwargs in (
        {"multiplier": 0.0},
        {"multiplier": -2.0},
        {"multiplier": float("inf")},
        {"multiplier": True},
        {"unit_conversion_factor": 0.0},
        {"unit_conversion_factor": float("nan")},
        {"flow_direction": "reverse"},
        {"meter_level": "group"},
    ):
        with pytest.raises(ValueError):
            Meter(
                meter_id="P01-M-X",
                plant_id="P01",
                energy_code="E01",
                meter_code="M-X",
                meter_name="表",
                meter_level=kwargs.get("meter_level", "workshop"),
                raw_unit="kWh",
                canonical_unit="kWh",
                unit_conversion_factor=kwargs.get("unit_conversion_factor", 1.0),
                multiplier=kwargs.get("multiplier", 1.0),
                flow_direction=kwargs.get("flow_direction", "consume"),
            )


def test_normalize_meter_consumption():
    # CT 40 * PT 10 = 400 multiplier, MWh -> kWh = 1000 conversion
    assert normalize_meter_consumption(2.5, multiplier=400.0, unit_conversion_factor=1000.0) == pytest.approx(
        1_000_000.0
    )
    assert normalize_meter_consumption(0.0, multiplier=50.0, unit_conversion_factor=1.0) == 0.0
    assert math.copysign(1.0, normalize_meter_consumption(-0.0)) == 1.0

    for args in (
        (-0.01, 1.0, 1.0),
        (float("nan"), 1.0, 1.0),
        (float("inf"), 1.0, 1.0),
        (True, 1.0, 1.0),
        (10.0, 0.0, 1.0),
        (10.0, -1.0, 1.0),
        (10.0, 1.0, 0.0),
        (1e308, 10.0, 1.0),
    ):
        with pytest.raises(ValueError):
            normalize_meter_consumption(*args)


# ---------------------------------------------------------------------------
# Meter topology validation (uniqueness, cross-plant, cycles)
# ---------------------------------------------------------------------------


def _meter(
    meter_id: str,
    *,
    plant_id: str = "P01",
    meter_code: str | None = None,
    parent_meter_id: str | None = None,
    level: str = "workshop",
    is_submeter: bool = False,
) -> Meter:
    return Meter(
        meter_id=meter_id,
        plant_id=plant_id,
        energy_code="E01",
        meter_code=meter_code or meter_id,
        meter_name=meter_id,
        meter_level=level,
        raw_unit="kWh",
        canonical_unit="kWh",
        parent_meter_id=parent_meter_id,
        is_submeter=is_submeter,
        include_in_plant_total=not is_submeter and parent_meter_id is None,
    )


def test_meter_topology_valid_and_multi_plant_same_code():
    meters = [
        _meter("P01-M-001", plant_id="P01", meter_code="M-001", level="plant"),
        _meter("P01-M-002", plant_id="P01", meter_code="M-002", parent_meter_id="P01-M-001", is_submeter=True),
        _meter("P01-M-003", plant_id="P01", meter_code="M-003", parent_meter_id="P01-M-002", level="equipment", is_submeter=True),
        # P02 uses the same local meter_code "M-001" — valid because plant_id differs
        _meter("P02-M-001", plant_id="P02", meter_code="M-001", level="plant"),
    ]
    validate_meter_topology(meters)
    validate_meter_topology([])


def test_meter_topology_rejects_duplicates_missing_parent_cross_plant_and_cycles():
    # Duplicate meter_id
    with pytest.raises(ValueError, match="Duplicate meter_id"):
        validate_meter_topology([_meter("P01-M-001"), _meter("P01-M-001")])

    # Duplicate (plant_id, meter_code)
    with pytest.raises(ValueError, match="Duplicate \\(plant_id, meter_code\\)"):
        validate_meter_topology([
            _meter("P01-M-001", meter_code="M-001"),
            _meter("P01-M-002", meter_code="M-001"),
        ])

    # Missing parent
    with pytest.raises(ValueError, match="missing parent_meter_id"):
        validate_meter_topology([_meter("P01-M-002", parent_meter_id="P01-M-999", is_submeter=True)])

    # Cross-plant parent
    with pytest.raises(ValueError, match="Cross-plant"):
        validate_meter_topology([
            _meter("P01-M-001", plant_id="P01"),
            _meter("P02-M-002", plant_id="P02", parent_meter_id="P01-M-001", is_submeter=True),
        ])

    # 2-node cycle A -> B -> A
    with pytest.raises(ValueError, match="Cycle"):
        validate_meter_topology([
            _meter("P01-M-A", parent_meter_id="P01-M-B", is_submeter=True),
            _meter("P01-M-B", parent_meter_id="P01-M-A", is_submeter=True),
        ])

    # 3-node cycle with tail D -> A -> B -> C -> A
    with pytest.raises(ValueError, match="Cycle"):
        validate_meter_topology([
            _meter("P01-M-D", parent_meter_id="P01-M-A", is_submeter=True),
            _meter("P01-M-A", parent_meter_id="P01-M-B", is_submeter=True),
            _meter("P01-M-B", parent_meter_id="P01-M-C", is_submeter=True),
            _meter("P01-M-C", parent_meter_id="P01-M-A", is_submeter=True),
        ])


# ---------------------------------------------------------------------------
# Historical assignment timelines & as_of resolution
# ---------------------------------------------------------------------------


def test_assignment_invariants_and_historical_reassignment_as_of():
    # Invalid date ordering / inactive open interval / datetime rejected
    with pytest.raises(ValueError):
        EquipmentAssignment("P01", "P01-EQ-001", "P01-W01", date(2025, 6, 1), date(2025, 5, 31))
    with pytest.raises(ValueError):
        EquipmentAssignment("P01", "P01-EQ-001", "P01-W01", date(2025, 1, 1), None, is_active=False)
    with pytest.raises(ValueError):
        EquipmentAssignment("P01", "P01-EQ-001", "P01-W01", datetime(2025, 1, 1, 0, 0))  # type: ignore[arg-type]

    # Bounded active assignment allowed when dates are valid
    bounded = EquipmentAssignment("P01", "P01-EQ-001", "P01-W01", date(2025, 1, 1), date(2025, 3, 31), is_active=True)
    assert not bounded.is_current and bounded.applies_on(date(2025, 3, 31))

    # Multi-hop transfer: W01 -> W02 (with 1-month gap) -> W03 (given unsorted)
    a3 = EquipmentAssignment(
        "P01", "P01-EQ-001", "P01-W03", date(2025, 8, 1), None,
        line_id="P01-W03-L01", is_active=True, change_reason="line_reorg",
    )
    a1 = EquipmentAssignment(
        "P01", "P01-EQ-001", "P01-W01", date(2024, 1, 1), date(2025, 5, 31),
        is_active=False, change_reason="initial",
    )
    a2 = EquipmentAssignment(
        "P01", "P01-EQ-001", "P01-W02", date(2025, 7, 1), date(2025, 7, 31),
        is_active=False, change_reason="temp_transfer",
    )
    timeline = [a3, a1, a2]
    validate_assignment_timeline(
        timeline,
        equipment_plants={"P01-EQ-001": "P01"},
        workshop_plants={"P01-W01": "P01", "P01-W02": "P01", "P01-W03": "P01"},
    )

    assert resolve_assignment_as_of(timeline, "P01-EQ-001", date(2023, 12, 31)) is None
    assert resolve_assignment_as_of(timeline, "P01-EQ-001", date(2024, 1, 1)) == a1
    assert resolve_assignment_as_of(timeline, "P01-EQ-001", date(2025, 5, 31)) == a1
    assert resolve_assignment_as_of(timeline, "P01-EQ-001", date(2025, 6, 15)) is None
    assert resolve_assignment_as_of(timeline, "P01-EQ-001", date(2025, 7, 1)) == a2
    assert resolve_assignment_as_of(timeline, "P01-EQ-001", date(2025, 8, 1)) == a3
    assert resolve_assignment_as_of(timeline, "P01-EQ-001", date(2026, 12, 31)) == a3
    assert a3.is_current and not a1.is_current


def test_assignment_timeline_rejects_overlaps_and_cross_plant():
    # Single-day inclusive boundary overlap on 2025-06-30
    overlap = [
        EquipmentAssignment("P01", "P01-EQ-001", "P01-W01", date(2024, 1, 1), date(2025, 6, 30), is_active=False),
        EquipmentAssignment("P01", "P01-EQ-001", "P01-W02", date(2025, 6, 30), None, is_active=True),
    ]
    with pytest.raises(ValueError, match="Overlapping"):
        validate_assignment_timeline(overlap)
    with pytest.raises(ValueError, match="Overlapping"):
        resolve_assignment_as_of(overlap, "P01-EQ-001", date(2025, 6, 30))

    # Two open-ended intervals overlap
    with pytest.raises(ValueError, match="Overlapping"):
        validate_assignment_timeline([
            EquipmentAssignment("P01", "P01-EQ-001", "P01-W01", date(2024, 1, 1), None),
            EquipmentAssignment("P01", "P01-EQ-001", "P01-W02", date(2025, 1, 1), None),
        ])

    # Cross-plant transfer of same equipment_id forbidden even without plant maps
    with pytest.raises(ValueError, match="Cross-plant"):
        validate_assignment_timeline([
            EquipmentAssignment("P01", "P01-EQ-001", "P01-W01", date(2024, 1, 1), date(2024, 12, 31), is_active=False),
            EquipmentAssignment("P02", "P01-EQ-001", "P02-W01", date(2025, 1, 1), None, is_active=True),
        ])

    # Cross-plant mismatch via equipment_plants / workshop_plants
    a = EquipmentAssignment("P01", "P01-EQ-001", "P02-W01", date(2024, 1, 1), None)
    with pytest.raises(ValueError, match="Cross-plant"):
        validate_assignment_timeline([a], equipment_plants={"P01-EQ-001": "P02"})
    with pytest.raises(ValueError, match="Cross-plant"):
        validate_assignment_timeline(
            [a],
            equipment_plants={"P01-EQ-001": "P01"},
            workshop_plants={"P02-W01": "P02"},
        )


# ---------------------------------------------------------------------------
# Meter bindings (allocation ratio & cross-plant)
# ---------------------------------------------------------------------------


def test_meter_bindings_allocation_and_cross_plant():
    for bad_ratio in (0.0, -0.5, 1.001, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            MeterBinding("P01", "P01-M-001", "workshop", "P01-W01", date(2025, 1, 1), allocation_ratio=bad_ratio)

    # Valid split summing to 1.0 + sequential rebinding after closing H1
    valid_bindings = [
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W01", date(2025, 1, 1), date(2025, 6, 30), allocation_ratio=1 / 3, is_active=False),
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W02", date(2025, 1, 1), date(2025, 6, 30), allocation_ratio=1 / 3, is_active=False),
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W03", date(2025, 1, 1), date(2025, 6, 30), allocation_ratio=1 / 3, is_active=False),
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W01", date(2025, 7, 1), None, allocation_ratio=1.0, is_active=True),
    ]
    validate_meter_bindings(
        valid_bindings,
        meter_plants={"P01-M-001": "P01"},
        asset_plants={"P01-W01": "P01", "P01-W02": "P01", "P01-W03": "P01"},
    )

    # 3-way overlapping segment where pairwise <= 1.0 but triple sum = 1.2 > 1.0
    triple_overlap = [
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W01", date(2025, 1, 1), date(2025, 6, 30), allocation_ratio=0.4),
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W02", date(2025, 3, 1), date(2025, 9, 30), allocation_ratio=0.4),
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W03", date(2025, 6, 1), None, allocation_ratio=0.4),
    ]
    with pytest.raises(ValueError, match="allocation_ratio"):
        validate_meter_bindings(triple_overlap)

    # Boundary single-day excess (0.6 + 0.5 = 1.1 on 2025-06-30)
    boundary_excess = [
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W01", date(2025, 1, 1), date(2025, 6, 30), allocation_ratio=0.6),
        MeterBinding("P01", "P01-M-001", "workshop", "P01-W02", date(2025, 6, 30), None, allocation_ratio=0.5),
    ]
    with pytest.raises(ValueError, match="2025-06-30"):
        validate_meter_bindings(boundary_excess)

    # Cross-plant bindings rejected across all checks
    with pytest.raises(ValueError, match="Cross-plant"):
        validate_meter_bindings(
            [MeterBinding("P01", "P01-M-001", "equipment", "P02-EQ-001", date(2025, 1, 1))],
            meter_plants={"P01-M-001": "P01"},
            asset_plants={"P02-EQ-001": "P02"},
        )
    with pytest.raises(ValueError, match="Cross-plant"):
        validate_meter_bindings(
            [MeterBinding("P01", "P01-M-001", "plant", "P02", date(2025, 1, 1))]
        )
    with pytest.raises(ValueError, match="Cross-plant"):
        validate_meter_bindings([
            MeterBinding("P01", "P01-M-001", "workshop", "P01-W01", date(2025, 1, 1), date(2025, 6, 30), is_active=False),
            MeterBinding("P02", "P01-M-001", "workshop", "P02-W01", date(2025, 7, 1), None, is_active=True),
        ])


# ---------------------------------------------------------------------------
# Decision-1A plant context resolver & cross-plant scope guard
# ---------------------------------------------------------------------------


def test_decision_1a_plant_context_resolution():
    # Single plant with stable ID P01 -> resolves to P01
    assert resolve_plant_context(None, ["P01"]) == "P01"

    # Single plant that is NOT P01 without env default -> MUST reject (never infer first row)
    with pytest.raises(PlantSelectionRequired):
        resolve_plant_context(None, ["P02"])
    # Single non-P01 with matching env default -> OK
    assert resolve_plant_context(None, ["P02"], env_default_plant_id="P02") == "P02"

    # Multi-plant without env default -> MUST reject (HTTP 422)
    with pytest.raises(PlantSelectionRequired):
        resolve_plant_context(None, ["P01", "P02"])

    # Multi-plant with valid active env default -> OK
    assert resolve_plant_context(None, ["P01", "P02"], env_default_plant_id="P02") == "P02"
    assert resolve_plant_context(None, ["P01", "P02"], env_default_plant_id="P01") == "P01"

    # Multi-plant with invalid or inactive env default -> PlantSelectionRequired
    with pytest.raises(PlantSelectionRequired):
        resolve_plant_context(None, ["P01", "P02"], env_default_plant_id="P99")
    with pytest.raises(PlantSelectionRequired):
        resolve_plant_context(None, ["P01", "P02"], env_default_plant_id="P01' OR 1=1")
    with pytest.raises(PlantSelectionRequired):
        resolve_plant_context(None, ["P01", "P02"], env_default_plant_id="")

    # Empty active plant list -> PlantSelectionRequired
    with pytest.raises(PlantSelectionRequired):
        resolve_plant_context(None, [])

    # Explicit valid plant_id succeeds and takes precedence over env default
    assert resolve_plant_context("P02", ["P01", "P02"], env_default_plant_id="P01") == "P02"

    # Explicit missing plant_id -> PlantNotFoundError (subclass of PlantScopeError)
    with pytest.raises(PlantNotFoundError):
        resolve_plant_context("P99", ["P01", "P02"])

    # Explicit malformed / SQLi plant_id -> PlantScopeError (not PlantNotFoundError)
    for bad in ("P01' OR 1=1", "P01; DROP TABLE dim_plant", "", " "):
        with pytest.raises(PlantScopeError) as exc_info:
            resolve_plant_context(bad, ["P01", "P02"])
        assert not isinstance(exc_info.value, PlantNotFoundError)

    # Guard against passing a raw string instead of a sequence of plant IDs
    with pytest.raises(PlantScopeError):
        resolve_plant_context(None, "P01")  # type: ignore[arg-type]


def test_validate_scope_consistency():
    validate_scope_consistency(
        "P01",
        workshop_plant="P01",
        line_plant="P01",
        equipment_plant="P01",
        meter_plant="P01",
    )
    validate_scope_consistency("P01")

    for field in ("workshop_plant", "line_plant", "equipment_plant", "meter_plant"):
        with pytest.raises(CrossPlantScopeError):
            validate_scope_consistency("P01", **{field: "P02"})

    with pytest.raises(PlantScopeError):
        validate_scope_consistency("P01' OR 1=1")
    with pytest.raises(PlantScopeError):
        validate_scope_consistency("P01", workshop_plant="bad plant")


# ---------------------------------------------------------------------------
# DEVICE_FLEET seed parity
# ---------------------------------------------------------------------------


def test_default_p01_equipment_seeds_parity_with_device_fleet():
    equipments, assignments = default_p01_equipment_seeds()

    fleet_devices = [
        (ws, dev)
        for ws in sorted(DEVICE_FLEET)
        for dev in DEVICE_FLEET[ws]
    ]
    assert len(fleet_devices) == 19
    assert len(equipments) == 19
    assert len(assignments) == 19

    assert sorted({a.workshop_id for a in assignments}) == [f"P01-W0{i}" for i in range(1, 9)]
    assert len({e.equipment_id for e in equipments}) == 19
    assert len({e.equipment_code for e in equipments}) == 19

    for (ws, dev), eq, asgn in zip(fleet_devices, equipments, assignments):
        assert eq.plant_id == DEFAULT_PLANT_ID
        assert eq.equipment_code == dev["device_id"]
        assert eq.equipment_id == f"P01-{dev['device_id']}"
        assert eq.equipment_role == dev["role"]
        assert eq.specs_json is not None
        assert eq.specs_json["load_share"] == pytest.approx(dev["share"])
        assert eq.specs_json["idle_frac"] == pytest.approx(dev["idle_frac"])
        assert asgn.plant_id == DEFAULT_PLANT_ID
        assert asgn.equipment_id == eq.equipment_id
        assert asgn.workshop_id == f"P01-{ws}"
        assert asgn.effective_from == date(2024, 1, 1)
        assert asgn.effective_to is None
        assert asgn.is_active is True
        assert asgn.is_current is True

    validate_assignment_timeline(
        assignments,
        equipment_plants={e.equipment_id: e.plant_id for e in equipments},
        workshop_plants={f"P01-{ws}": DEFAULT_PLANT_ID for ws in DEVICE_FLEET},
    )


# ---------------------------------------------------------------------------
# AnalysisContext backward compatibility & Phase 2 extensions
# ---------------------------------------------------------------------------


def test_analysis_context_phase1_compat_and_phase2_extensions():
    assert PERIOD_KEYS == ("baseline_period", "comparison_period", "analysis_period")
    assert ASSET_SCOPE_KEYS == (
        "group_id",
        "plant_id",
        "workshop_id",
        "line_id",
        "equipment_id",
        "meter_id",
    )

    # Positional constructor order preserved
    p_base = Period.parse("2024-01-01/2024-12-31")
    p_comp = Period.parse("2025-01-01/2025-12-31")
    p_full = Period.parse("2024-01-01/2025-12-31")
    pos = AnalysisContext(p_base, p_comp, p_full, "P01", "P01-W01", "P01-EQ-001")
    assert pos.plant_id == "P01"
    assert pos.workshop_id == "P01-W01"
    assert pos.equipment_id == "P01-EQ-001"
    assert pos.group_id is None and pos.line_id is None and pos.meter_id is None
    assert pos.period == p_full

    # Default context manifest dict equals legacy periods() for 100% compatibility
    assert DEFAULT_CONTEXT.periods() == {
        "baseline_period": "2024-01-01/2024-12-31",
        "comparison_period": "2025-01-01/2025-12-31",
        "analysis_period": "2024-01-01/2025-12-31",
    }
    assert DEFAULT_CONTEXT.to_manifest_dict() == DEFAULT_CONTEXT.periods()
    assert AnalysisContext.from_periods(DEFAULT_CONTEXT.periods()) == DEFAULT_CONTEXT
    assert AnalysisContext.from_manifest_dict(DEFAULT_CONTEXT.periods()) == DEFAULT_CONTEXT
    assert not DEFAULT_CONTEXT.has_asset_scope()
    assert DEFAULT_CONTEXT.asset_scope() == {k: None for k in ASSET_SCOPE_KEYS}

    # with_scope, asset_scope, has_asset_scope, hashability, manifest roundtrip
    scoped = DEFAULT_CONTEXT.with_scope(
        group_id="G01",
        plant_id="P01",
        workshop_id="P01-W01",
        line_id="P01-W01-L01",
        equipment_id="P01-W01-furnace",
        meter_id="P01-M-001",
        metric_codes=["total_energy_tce", "electricity_kwh"],
    )
    assert scoped.has_asset_scope()
    assert scoped.metric_codes == ("total_energy_tce", "electricity_kwh")
    assert hash(scoped) == hash(AnalysisContext.from_manifest_dict(scoped.to_manifest_dict()))
    manifest = scoped.to_manifest_dict()
    assert manifest["plant_id"] == "P01"
    assert manifest["metric_codes"] == ["total_energy_tce", "electricity_kwh"]
    assert AnalysisContext.from_manifest_dict(manifest) == scoped

    # Clearing scope via with_scope
    cleared = scoped.with_scope(meter_id=None, metric_codes=None)
    assert cleared.meter_id is None and cleared.metric_codes is None

    # require_factory rejects every one of the 6 asset scope fields
    for key in ASSET_SCOPE_KEYS:
        ctx = DEFAULT_CONTEXT.with_scope(**{key: "ID-01"})
        with pytest.raises(UnsupportedScope, match=key):
            ctx.require_factory()

    # Identifier validation rejects SQLi and whitespace on all 6 scope keys
    for key in ASSET_SCOPE_KEYS:
        for bad in (" ", "", "P01' OR 1=1", "P01; DROP TABLE x"):
            with pytest.raises(ValueError):
                replace(DEFAULT_CONTEXT, **{key: bad})

    # metric_codes validation
    for bad_metrics in ("total_energy_tce", (), ("dup", "dup"), ("bad metric",), ["list_not_tuple"]):
        with pytest.raises(ValueError):
            AnalysisContext(metric_codes=bad_metrics)  # type: ignore[arg-type]

    # from_manifest_dict strict validation
    with pytest.raises(ValueError):
        AnalysisContext.from_manifest_dict("not_a_dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        AnalysisContext.from_manifest_dict({"analysis_period": "2025-01-01/2025-12-31"})
    with pytest.raises(ValueError):
        AnalysisContext.from_manifest_dict({**DEFAULT_CONTEXT.periods(), "extra_key": "x"})
    with pytest.raises(ValueError):
        AnalysisContext.from_manifest_dict({**DEFAULT_CONTEXT.periods(), "metric_codes": "total_energy_tce"})

    # Explicit None optional fields accepted by from_manifest_dict
    explicit_none = {**DEFAULT_CONTEXT.periods(), "plant_id": "P01", "workshop_id": None, "metric_codes": None}
    assert AnalysisContext.from_manifest_dict(explicit_none) == DEFAULT_CONTEXT.with_scope(plant_id="P01")

    # context_from_args supports extended asset scope attributes seamlessly
    ns = SimpleNamespace(
        baseline_period=None,
        comparison_period=None,
        analysis_period="2025-01-01/2025-06-30",
        plant_id="P01",
        line_id="P01-W01-L01",
        meter_id="P01-M-001",
    )
    ctx_args = context_from_args(ns)
    assert ctx_args.plant_id == "P01"
    assert ctx_args.line_id == "P01-W01-L01"
    assert ctx_args.meter_id == "P01-M-001"
    assert ctx_args.period == Period.parse("2025-01-01/2025-06-30")
