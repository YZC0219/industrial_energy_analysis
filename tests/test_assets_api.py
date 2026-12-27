"""Comprehensive FastAPI tests for Phase 2 Asset CRUD API and Multi-Plant Auth/Isolation."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
import json
from typing import Any, Iterable

from fastapi.testclient import TestClient
import pymysql
import pytest

from apps.api.dependencies import get_assets_repo
from apps.api.repositories.assets_repo import (
    AssetConflictError,
    AssetNotFoundError,
    AssetValidationError,
    _UNSET,
    max_overlapping_allocation_ratio,
    validate_identifier,
)
from apps.api.app import app


def _as_date(val: date | str) -> date:
    if isinstance(val, date):
        return val
    return date.fromisoformat(val)


def _overlaps(a_start: date, a_end: date | None, b_start: date, b_end: date | None) -> bool:
    eff_a = a_end or date(9999, 12, 31)
    eff_b = b_end or date(9999, 12, 31)
    return a_start <= eff_b and b_start <= eff_a


class InMemoryAssetsRepository:
    """Faithful in-memory double of AssetsRepository enforcing all Phase 2 governance invariants."""

    def __init__(self) -> None:
        self.groups: dict[str, dict[str, Any]] = {
            "G01": {"group_id": "G01", "group_name": "默认能源集团", "status": "active", "created_at": "2024-01-01T00:00:00"},
        }
        self.plants: dict[str, dict[str, Any]] = {
            "P01": {
                "plant_id": "P01", "group_id": "G01", "plant_code": "P01",
                "plant_name": "默认示范工厂", "region": "华东", "industry_type": "离散制造",
                "timezone": "Asia/Shanghai", "status": "active", "created_at": "2024-01-01T00:00:00",
            },
            "P02": {
                "plant_id": "P02", "group_id": "G01", "plant_code": "P02",
                "plant_name": "华南二期工厂", "region": "华南", "industry_type": "离散制造",
                "timezone": "Asia/Shanghai", "status": "active", "created_at": "2024-01-01T00:00:00",
            },
        }
        self.workshops: dict[str, dict[str, Any]] = {
            "P01-W01": {
                "workshop_id": "P01-W01", "plant_id": "P01", "workshop_code": "W01",
                "workshop_name": "熔炼车间", "process_type": "熔炼", "is_continuous": True,
                "output_unit": "吨", "area_m2": 3200.0, "manager": "张工", "status": "active",
            },
            "P01-W02": {
                "workshop_id": "P01-W02", "plant_id": "P01", "workshop_code": "W02",
                "workshop_name": "轧制车间", "process_type": "轧制", "is_continuous": False,
                "output_unit": "吨", "area_m2": 2800.0, "manager": "李工", "status": "active",
            },
            "P02-W01": {
                "workshop_id": "P02-W01", "plant_id": "P02", "workshop_code": "W01",
                "workshop_name": "熔炼车间", "process_type": "熔炼", "is_continuous": True,
                "output_unit": "吨", "area_m2": 3500.0, "manager": "王工", "status": "active",
            },
        }
        self.lines: dict[str, dict[str, Any]] = {}
        self.equipment: dict[str, dict[str, Any]] = {}
        self.assignments: list[dict[str, Any]] = []
        self.meters: dict[str, dict[str, Any]] = {}
        self.bindings: list[dict[str, Any]] = []
        self.audit_logs: list[dict[str, Any]] = []
        self._energy_codes = {"E01", "E02", "E03", "E04", "E05", "E06"}
        self._next_assign_id = 1
        self._next_binding_id = 1

    def _audit(self, actor: str, action: str, entity_type: str, entity_id: str, plant_id: str | None, payload: dict[str, Any]) -> None:
        self.audit_logs.append({
            "id": len(self.audit_logs) + 1,
            "actor": actor,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "plant_id": plant_id,
            "payload_json": deepcopy(payload),
        })

    def _filter_plant(self, rows: list[dict[str, Any]], plant_id: str | None, allowed_plant_ids: Iterable[str] | None) -> list[dict[str, Any]]:
        allowed = set(allowed_plant_ids) if allowed_plant_ids is not None else None
        out = []
        for row in rows:
            pid = row["plant_id"]
            if allowed is not None and pid not in allowed:
                continue
            if plant_id is not None and pid != plant_id:
                continue
            out.append(deepcopy(row))
        return out

    # Groups
    def list_groups(self) -> list[dict[str, Any]]:
        return [deepcopy(self.groups[k]) for k in sorted(self.groups)]

    def create_group(self, *, group_id: str, group_name: str, status: str = "active", actor: str = "system") -> dict[str, Any]:
        validate_identifier(group_id, "group_id", max_len=16)
        if group_id in self.groups:
            raise AssetConflictError(f"集团已存在: {group_id}")
        row = {"group_id": group_id, "group_name": group_name, "status": status, "created_at": "2025-01-01T00:00:00"}
        self.groups[group_id] = row
        self._audit(actor, "create", "group", group_id, None, row)
        return deepcopy(row)

    # Plants
    def list_active_plant_ids(self) -> list[str]:
        return sorted(p["plant_id"] for p in self.plants.values() if p["status"] == "active")

    def list_plants(self, group_id: str | None = None, allowed_plant_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        rows = [p for p in self.plants.values() if group_id is None or p["group_id"] == group_id]
        rows.sort(key=lambda r: r["plant_id"])
        return self._filter_plant(rows, None, allowed_plant_ids)

    def get_plant(self, plant_id: str) -> dict[str, Any] | None:
        return deepcopy(self.plants.get(plant_id))

    def create_plant(
        self,
        *,
        plant_id: str,
        group_id: str = "G01",
        plant_code: str | None = None,
        plant_name: str,
        region: str | None = None,
        industry_type: str | None = None,
        timezone: str = "Asia/Shanghai",
        status: str = "active",
        actor: str = "system",
    ) -> dict[str, Any]:
        if group_id not in self.groups:
            raise AssetNotFoundError(f"所属集团不存在: {group_id}")
        code = plant_code or plant_id
        if plant_id in self.plants or any(p["plant_code"] == code for p in self.plants.values()):
            raise AssetConflictError(f"工厂已存在: {plant_id}")
        row = {
            "plant_id": plant_id, "group_id": group_id, "plant_code": code,
            "plant_name": plant_name, "region": region, "industry_type": industry_type,
            "timezone": timezone, "status": status, "created_at": "2025-01-01T00:00:00",
        }
        self.plants[plant_id] = row
        self._audit(actor, "create", "plant", plant_id, plant_id, row)
        return deepcopy(row)

    def update_plant(
        self,
        plant_id: str,
        *,
        plant_name: str | None = None,
        region: str | None = _UNSET,  # type: ignore[assignment]
        industry_type: str | None = _UNSET,  # type: ignore[assignment]
        timezone: str | None = None,
        status: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"工厂不存在: {plant_id}")
        row = self.plants[plant_id]
        updates: dict[str, Any] = {}
        if plant_name is not None:
            updates["plant_name"] = plant_name
        if region is not _UNSET:
            updates["region"] = region
        if industry_type is not _UNSET:
            updates["industry_type"] = industry_type
        if timezone is not None:
            updates["timezone"] = timezone
        if status is not None:
            updates["status"] = status
        row.update(updates)
        if updates:
            self._audit(actor, "update", "plant", plant_id, plant_id, updates)
        return deepcopy(row)

    # Workshops
    def list_workshops(self, plant_id: str | None = None, allowed_plant_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        rows = sorted(self.workshops.values(), key=lambda r: (r["plant_id"], r["workshop_code"]))
        return self._filter_plant(rows, plant_id, allowed_plant_ids)

    def get_workshop(self, workshop_id: str) -> dict[str, Any] | None:
        return deepcopy(self.workshops.get(workshop_id))

    def create_workshop(
        self,
        *,
        plant_id: str,
        workshop_code: str,
        workshop_name: str,
        process_type: str,
        is_continuous: bool = False,
        output_unit: str = "吨",
        area_m2: float | None = None,
        manager: str | None = None,
        status: str = "active",
        workshop_id: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"所属工厂不存在: {plant_id}")
        wid = workshop_id or f"{plant_id}-{workshop_code}"
        if wid in self.workshops or any(
            w["plant_id"] == plant_id and w["workshop_code"] == workshop_code
            for w in self.workshops.values()
        ):
            raise AssetConflictError(f"唯一业务编码冲突: {wid}")
        row = {
            "workshop_id": wid, "plant_id": plant_id, "workshop_code": workshop_code,
            "workshop_name": workshop_name, "process_type": process_type,
            "is_continuous": bool(is_continuous), "output_unit": output_unit,
            "area_m2": area_m2, "manager": manager, "status": status,
        }
        self.workshops[wid] = row
        self._audit(actor, "create", "workshop", wid, plant_id, row)
        return deepcopy(row)

    def update_workshop(self, workshop_id: str, *, actor: str = "system", **kwargs: Any) -> dict[str, Any]:
        if workshop_id not in self.workshops:
            raise AssetNotFoundError(f"车间不存在: {workshop_id}")
        row = self.workshops[workshop_id]
        updates = {k: v for k, v in kwargs.items() if v is not _UNSET}
        row.update(updates)
        if updates:
            self._audit(actor, "update", "workshop", workshop_id, row["plant_id"], updates)
        return deepcopy(row)

    # Lines
    def list_lines(
        self,
        plant_id: str | None = None,
        workshop_id: str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        rows = [ln for ln in self.lines.values() if workshop_id is None or ln["workshop_id"] == workshop_id]
        rows.sort(key=lambda r: (r["plant_id"], r["workshop_id"], r["line_code"]))
        return self._filter_plant(rows, plant_id, allowed_plant_ids)

    def get_line(self, line_id: str) -> dict[str, Any] | None:
        return deepcopy(self.lines.get(line_id))

    def create_line(
        self,
        *,
        plant_id: str,
        workshop_id: str,
        line_code: str,
        line_name: str,
        status: str = "active",
        line_id: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        ws = self.workshops.get(workshop_id)
        if ws is None:
            raise AssetNotFoundError(f"所属车间不存在: {workshop_id}")
        if ws["plant_id"] != plant_id:
            raise AssetValidationError(f"跨工厂关联被拒绝: 车间 {workshop_id} 属于 {ws['plant_id']}，而非 {plant_id}")
        lid = line_id or f"{workshop_id}-{line_code}"
        if lid in self.lines or any(
            ln["plant_id"] == plant_id and ln["line_code"] == line_code for ln in self.lines.values()
        ):
            raise AssetConflictError(f"产线编码冲突: {lid}")
        row = {
            "line_id": lid, "plant_id": plant_id, "workshop_id": workshop_id,
            "line_code": line_code, "line_name": line_name, "status": status,
            "created_at": "2025-01-01T00:00:00",
        }
        self.lines[lid] = row
        self._audit(actor, "create", "line", lid, plant_id, row)
        return deepcopy(row)

    def update_line(self, line_id: str, *, actor: str = "system", **kwargs: Any) -> dict[str, Any]:
        if line_id not in self.lines:
            raise AssetNotFoundError(f"产线不存在: {line_id}")
        row = self.lines[line_id]
        if "workshop_id" in kwargs and kwargs["workshop_id"] is not None:
            ws = self.workshops.get(kwargs["workshop_id"])
            if ws is None:
                raise AssetNotFoundError(f"目标车间不存在: {kwargs['workshop_id']}")
            if ws["plant_id"] != row["plant_id"]:
                raise AssetValidationError("跨工厂关联被拒绝")
        updates = {k: v for k, v in kwargs.items() if v is not _UNSET}
        row.update(updates)
        if updates:
            self._audit(actor, "update", "line", line_id, row["plant_id"], updates)
        return deepcopy(row)

    # Equipment & SCD2 Assignments
    def _assignment_for(self, equipment_id: str, as_of: date | None) -> dict[str, Any] | None:
        for a in self.assignments:
            if a["equipment_id"] != equipment_id:
                continue
            if as_of is None:
                if a["is_active"] and a["effective_to"] is None:
                    return a
            else:
                a_from = _as_date(a["effective_from"])
                a_to = _as_date(a["effective_to"]) if a["effective_to"] else None
                if a_from <= as_of and (a_to is None or as_of <= a_to):
                    return a
        return None

    def _enrich_equipment(self, eq: dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
        out = deepcopy(eq)
        a = self._assignment_for(eq["equipment_id"], as_of)
        out["workshop_id"] = a["workshop_id"] if a else None
        out["line_id"] = a["line_id"] if a else None
        out["effective_from"] = a["effective_from"] if a else None
        out["effective_to"] = a["effective_to"] if a else None
        return out

    def list_equipment(
        self,
        plant_id: str | None = None,
        workshop_id: str | None = None,
        as_of_date: date | str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        ref = _as_date(as_of_date) if as_of_date is not None else None
        rows = [self._enrich_equipment(eq, ref) for eq in sorted(self.equipment.values(), key=lambda r: (r["plant_id"], r["equipment_code"]))]
        rows = self._filter_plant(rows, plant_id, allowed_plant_ids)
        if workshop_id is not None:
            rows = [r for r in rows if r["workshop_id"] == workshop_id]
        return rows

    def get_equipment(self, equipment_id: str) -> dict[str, Any] | None:
        eq = self.equipment.get(equipment_id)
        return self._enrich_equipment(eq) if eq else None

    def create_equipment(
        self,
        *,
        plant_id: str,
        equipment_code: str,
        equipment_name: str,
        equipment_type: str = "general",
        equipment_role: str = "process",
        rated_power_kw: float | None = None,
        specs_json: dict[str, Any] | None = None,
        status: str = "active",
        equipment_id: str | None = None,
        workshop_id: str | None = None,
        line_id: str | None = None,
        effective_from: date | str | None = None,
        change_reason: str = "initial_registration",
        actor: str = "system",
    ) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"所属工厂不存在: {plant_id}")
        if line_id is not None and workshop_id is None:
            raise AssetValidationError("指定 line_id 时必须同时指定 workshop_id")
        eid = equipment_id or f"{plant_id}-{equipment_code}"
        if eid in self.equipment or any(
            e["plant_id"] == plant_id and e["equipment_code"] == equipment_code
            for e in self.equipment.values()
        ):
            raise AssetConflictError(f"设备编码冲突: {eid}")
        if workshop_id is not None:
            ws = self.workshops.get(workshop_id)
            if ws is None:
                raise AssetNotFoundError(f"所属车间不存在: {workshop_id}")
            if ws["plant_id"] != plant_id:
                raise AssetValidationError("跨工厂归属被拒绝")
            if line_id is not None:
                ln = self.lines.get(line_id)
                if ln is None:
                    raise AssetNotFoundError(f"所属产线不存在: {line_id}")
                if ln["plant_id"] != plant_id or ln["workshop_id"] != workshop_id:
                    raise AssetValidationError("产线不属于目标工厂/车间")
        row = {
            "equipment_id": eid, "plant_id": plant_id, "equipment_code": equipment_code,
            "equipment_name": equipment_name, "equipment_type": equipment_type,
            "equipment_role": equipment_role, "rated_power_kw": rated_power_kw,
            "specs_json": deepcopy(specs_json), "status": status, "created_at": "2025-01-01T00:00:00",
        }
        self.equipment[eid] = row
        if workshop_id is not None:
            eff = _as_date(effective_from) if effective_from is not None else date.today()
            self.assignments.append({
                "id": self._next_assign_id, "plant_id": plant_id, "equipment_id": eid,
                "workshop_id": workshop_id, "line_id": line_id,
                "effective_from": eff.isoformat(), "effective_to": None,
                "is_active": True, "change_reason": change_reason, "created_at": "2025-01-01T00:00:00",
            })
            self._next_assign_id += 1
        self._audit(actor, "create", "equipment", eid, plant_id, row)
        return self._enrich_equipment(row)

    def update_equipment(self, equipment_id: str, *, actor: str = "system", **kwargs: Any) -> dict[str, Any]:
        if equipment_id not in self.equipment:
            raise AssetNotFoundError(f"设备不存在: {equipment_id}")
        row = self.equipment[equipment_id]
        updates = {k: v for k, v in kwargs.items() if v is not _UNSET}
        row.update(updates)
        if updates:
            self._audit(actor, "update", "equipment", equipment_id, row["plant_id"], updates)
        return self._enrich_equipment(row)

    def list_equipment_assignments(self, equipment_id: str) -> list[dict[str, Any]]:
        if equipment_id not in self.equipment:
            raise AssetNotFoundError(f"设备不存在: {equipment_id}")
        rows = [deepcopy(a) for a in self.assignments if a["equipment_id"] == equipment_id]
        rows.sort(key=lambda r: (r["effective_from"], r["id"]))
        return rows

    def assign_equipment(
        self,
        *,
        equipment_id: str,
        workshop_id: str,
        effective_from: date | str,
        line_id: str | None = None,
        effective_to: date | str | None = None,
        change_reason: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        eq = self.equipment.get(equipment_id)
        if eq is None:
            raise AssetNotFoundError(f"设备不存在: {equipment_id}")
        ws = self.workshops.get(workshop_id)
        if ws is None:
            raise AssetNotFoundError(f"目标车间不存在: {workshop_id}")
        if ws["plant_id"] != eq["plant_id"]:
            raise AssetValidationError(
                f"跨工厂调拨被拒绝: 设备 {equipment_id} 属于 {eq['plant_id']}，车间 {workshop_id} 属于 {ws['plant_id']}"
            )
        if line_id is not None:
            ln = self.lines.get(line_id)
            if ln is None:
                raise AssetNotFoundError(f"目标产线不存在: {line_id}")
            if ln["plant_id"] != eq["plant_id"] or ln["workshop_id"] != workshop_id:
                raise AssetValidationError("目标产线不属于目标工厂或车间")

        eff_from = _as_date(effective_from)
        eff_to = _as_date(effective_to) if effective_to is not None else None
        if eff_to is not None and eff_to < eff_from:
            raise AssetValidationError("effective_to 不能早于 effective_from")

        to_close: dict[str, Any] | None = None
        for row in self.assignments:
            if row["equipment_id"] != equipment_id:
                continue
            r_from = _as_date(row["effective_from"])
            r_to = _as_date(row["effective_to"]) if row["effective_to"] else None
            if row["is_active"] and r_to is None and r_from < eff_from and eff_to is None:
                to_close = row
                continue
            if _overlaps(r_from, r_to, eff_from, eff_to):
                raise AssetConflictError("设备归属时间区间重叠")

        if to_close is not None:
            to_close["effective_to"] = (eff_from - timedelta(days=1)).isoformat()
            to_close["is_active"] = False

        rec = {
            "id": self._next_assign_id,
            "plant_id": eq["plant_id"],
            "equipment_id": equipment_id,
            "workshop_id": workshop_id,
            "line_id": line_id,
            "effective_from": eff_from.isoformat(),
            "effective_to": eff_to.isoformat() if eff_to else None,
            "is_active": eff_to is None,
            "change_reason": change_reason,
            "created_at": "2025-01-01T00:00:00",
        }
        self._next_assign_id += 1
        self.assignments.append(rec)
        self._audit(actor, "assign", "equipment", equipment_id, eq["plant_id"], rec)
        return deepcopy(rec)

    # Meters & Bindings
    def _check_meter_invariants(
        self,
        *,
        meter_id: str,
        plant_id: str,
        energy_code: str,
        parent_meter_id: str | None,
        is_submeter: bool,
        include_in_plant_total: bool,
    ) -> None:
        if energy_code not in self._energy_codes:
            raise AssetValidationError(f"未知能源品种编码: {energy_code}")
        if is_submeter and include_in_plant_total:
            raise AssetValidationError("分表(is_submeter=1)禁止设置 include_in_plant_total=1，以防全厂重复累加")
        if parent_meter_id is not None:
            if parent_meter_id == meter_id:
                raise AssetValidationError(f"表计拓扑成环: {meter_id} 不能以自身为母表")
            visited = {meter_id}
            curr: str | None = parent_meter_id
            depth = 0
            while curr is not None:
                if curr in visited:
                    raise AssetValidationError(f"表计拓扑检测到环路: {meter_id} -> {parent_meter_id}")
                visited.add(curr)
                parent = self.meters.get(curr)
                if parent is None:
                    raise AssetNotFoundError(f"上级母表不存在: {curr}")
                if depth == 0 and parent["plant_id"] != plant_id:
                    raise AssetValidationError("跨工厂母表被拒绝")
                curr = parent["parent_meter_id"]
                depth += 1

    def list_meters(self, plant_id: str | None = None, allowed_plant_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        rows = sorted(self.meters.values(), key=lambda r: (r["plant_id"], r["meter_code"]))
        return self._filter_plant(rows, plant_id, allowed_plant_ids)

    def get_meter(self, meter_id: str) -> dict[str, Any] | None:
        return deepcopy(self.meters.get(meter_id))

    def create_meter(
        self,
        *,
        plant_id: str,
        energy_code: str,
        meter_code: str,
        meter_name: str,
        meter_level: str,
        raw_unit: str,
        canonical_unit: str,
        unit_conversion_factor: float = 1.0,
        multiplier: float = 1.0,
        flow_direction: str = "consume",
        parent_meter_id: str | None = None,
        is_submeter: bool = False,
        include_in_plant_total: bool | None = None,
        status: str = "active",
        meter_id: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        if plant_id not in self.plants:
            raise AssetNotFoundError(f"所属工厂不存在: {plant_id}")
        mid = meter_id or f"{plant_id}-{meter_code}"
        if mid in self.meters or any(
            m["plant_id"] == plant_id and m["meter_code"] == meter_code for m in self.meters.values()
        ):
            raise AssetConflictError(f"计量表编码冲突: {mid}")
        inc_total = (not bool(is_submeter)) if include_in_plant_total is None else bool(include_in_plant_total)
        self._check_meter_invariants(
            meter_id=mid,
            plant_id=plant_id,
            energy_code=energy_code,
            parent_meter_id=parent_meter_id,
            is_submeter=bool(is_submeter),
            include_in_plant_total=inc_total,
        )
        row = {
            "meter_id": mid, "plant_id": plant_id, "energy_code": energy_code,
            "parent_meter_id": parent_meter_id, "meter_code": meter_code,
            "meter_name": meter_name, "meter_level": meter_level,
            "raw_unit": raw_unit, "canonical_unit": canonical_unit,
            "unit_conversion_factor": float(unit_conversion_factor),
            "multiplier": float(multiplier), "flow_direction": flow_direction,
            "is_submeter": bool(is_submeter), "include_in_plant_total": inc_total,
            "status": status, "created_at": "2025-01-01T00:00:00",
        }
        self.meters[mid] = row
        self._audit(actor, "create", "meter", mid, plant_id, row)
        return deepcopy(row)

    def update_meter(self, meter_id: str, *, actor: str = "system", **kwargs: Any) -> dict[str, Any]:
        if meter_id not in self.meters:
            raise AssetNotFoundError(f"计量表不存在: {meter_id}")
        row = self.meters[meter_id]
        updates = {k: v for k, v in kwargs.items() if v is not _UNSET}
        eff_parent = updates["parent_meter_id"] if "parent_meter_id" in updates else row["parent_meter_id"]
        eff_sub = bool(updates.get("is_submeter", row["is_submeter"]))
        eff_inc = bool(updates.get("include_in_plant_total", row["include_in_plant_total"]))
        self._check_meter_invariants(
            meter_id=meter_id,
            plant_id=row["plant_id"],
            energy_code=row["energy_code"],
            parent_meter_id=eff_parent,
            is_submeter=eff_sub,
            include_in_plant_total=eff_inc,
        )
        row.update(updates)
        if updates:
            self._audit(actor, "update", "meter", meter_id, row["plant_id"], updates)
        return deepcopy(row)

    def list_meter_bindings(self, meter_id: str) -> list[dict[str, Any]]:
        if meter_id not in self.meters:
            raise AssetNotFoundError(f"计量表不存在: {meter_id}")
        rows = [deepcopy(b) for b in self.bindings if b["meter_id"] == meter_id]
        rows.sort(key=lambda r: (r["effective_from"], r["id"]))
        return rows

    def _lookup_asset_plant(self, asset_type: str, asset_id: str) -> str | None:
        if asset_type == "plant":
            p = self.plants.get(asset_id)
            return p["plant_id"] if p else None
        if asset_type == "workshop":
            w = self.workshops.get(asset_id)
            return w["plant_id"] if w else None
        if asset_type == "line":
            ln = self.lines.get(asset_id)
            return ln["plant_id"] if ln else None
        if asset_type == "equipment":
            eq = self.equipment.get(asset_id)
            return eq["plant_id"] if eq else None
        raise AssetValidationError(f"无效绑定资产类型: {asset_type}")

    def create_meter_binding(
        self,
        *,
        meter_id: str,
        asset_type: str,
        asset_id: str,
        effective_from: date | str,
        allocation_ratio: float = 1.0,
        effective_to: date | str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        meter = self.meters.get(meter_id)
        if meter is None:
            raise AssetNotFoundError(f"计量表不存在: {meter_id}")
        target_plant = self._lookup_asset_plant(asset_type, asset_id)
        if target_plant is None:
            raise AssetNotFoundError(f"绑定目标资产不存在: {asset_type}:{asset_id}")
        if target_plant != meter["plant_id"]:
            raise AssetValidationError("跨工厂表计绑定被拒绝")
        eff_from = _as_date(effective_from)
        eff_to = _as_date(effective_to) if effective_to is not None else None
        if eff_to is not None and eff_to < eff_from:
            raise AssetValidationError("effective_to 不能早于 effective_from")

        ratio = Decimal(str(allocation_ratio))
        intervals: list[tuple[date, date | None, Decimal]] = [(eff_from, eff_to, ratio)]
        for row in self.bindings:
            if row["meter_id"] != meter_id:
                continue
            r_from = _as_date(row["effective_from"])
            r_to = _as_date(row["effective_to"]) if row["effective_to"] else None
            if not _overlaps(r_from, r_to, eff_from, eff_to):
                continue
            if row["asset_type"] == asset_type and row["asset_id"] == asset_id:
                raise AssetConflictError("表计与目标资产在重叠区间内已存在绑定")
            intervals.append((r_from, r_to, Decimal(str(row["allocation_ratio"]))))

        if max_overlapping_allocation_ratio(intervals) > Decimal("1.000000"):
            raise AssetValidationError("表计在重叠生效区间内的分摊比例之和超过 1.0")

        rec = {
            "id": self._next_binding_id,
            "plant_id": meter["plant_id"],
            "meter_id": meter_id,
            "asset_type": asset_type,
            "asset_id": asset_id,
            "allocation_ratio": float(ratio),
            "effective_from": eff_from.isoformat(),
            "effective_to": eff_to.isoformat() if eff_to else None,
            "is_active": eff_to is None or eff_to >= date.today(),
            "created_at": "2025-01-01T00:00:00",
        }
        self._next_binding_id += 1
        self.bindings.append(rec)
        self._audit(actor, "bind", "meter", meter_id, meter["plant_id"], rec)
        return deepcopy(rec)

    def deactivate_meter_binding(
        self,
        binding_id: int,
        *,
        meter_id: str | None = None,
        effective_to: date | str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        target = next((b for b in self.bindings if b["id"] == binding_id), None)
        if target is None:
            raise AssetNotFoundError(f"表计绑定记录不存在: {binding_id}")
        if meter_id is not None and target["meter_id"] != meter_id:
            raise AssetNotFoundError(f"绑定记录 {binding_id} 不属于计量表 {meter_id}")
        eff_from = _as_date(target["effective_from"])
        end = _as_date(effective_to) if effective_to is not None else max(eff_from, date.today())
        if end < eff_from:
            raise AssetValidationError("effective_to 不能早于绑定生效开始日期")
        target["effective_to"] = end.isoformat()
        target["is_active"] = False
        self._audit(actor, "deactivate", "meter_binding", str(binding_id), target["plant_id"], target)
        return deepcopy(target)

    def get_asset_tree(
        self,
        group_id: str | None = None,
        plant_id: str | None = None,
        as_of_date: date | str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        target_date = _as_date(as_of_date) if as_of_date is not None else date.today()
        plants = self.list_plants(group_id=group_id, allowed_plant_ids=allowed_plant_ids)
        if plant_id is not None:
            plants = [p for p in plants if p["plant_id"] == plant_id]
        if not plants:
            return {"as_of_date": target_date.isoformat(), "groups": []}

        matched_pids = {p["plant_id"] for p in plants}
        matched_gids = sorted({p["group_id"] for p in plants})

        # Point-in-time bindings
        meters_by_target: dict[tuple[str, str], list[dict[str, Any]]] = {}
        bound_mids: set[str] = set()
        for b in self.bindings:
            if b["plant_id"] not in matched_pids:
                continue
            b_from = _as_date(b["effective_from"])
            b_to = _as_date(b["effective_to"]) if b["effective_to"] else None
            if not (b_from <= target_date and (b_to is None or target_date <= b_to)):
                continue
            m = self.meters.get(b["meter_id"])
            if m is None:
                continue
            bound_mids.add(b["meter_id"])
            entry = deepcopy(m)
            entry["binding"] = {
                "id": b["id"], "allocation_ratio": b["allocation_ratio"],
                "effective_from": b["effective_from"], "effective_to": b["effective_to"],
                "is_active": b["is_active"],
            }
            meters_by_target.setdefault((b["asset_type"], b["asset_id"]), []).append(entry)

        eq_rows = self.list_equipment(plant_id=plant_id, as_of_date=target_date, allowed_plant_ids=allowed_plant_ids)
        eq_by_line: dict[str, list[dict[str, Any]]] = {}
        eq_by_ws: dict[str, list[dict[str, Any]]] = {}
        unassigned_eq: dict[str, list[dict[str, Any]]] = {}
        for eq in eq_rows:
            if eq["plant_id"] not in matched_pids:
                continue
            node = deepcopy(eq)
            node["meters"] = meters_by_target.get(("equipment", eq["equipment_id"]), [])
            if eq["line_id"]:
                eq_by_line.setdefault(eq["line_id"], []).append(node)
            elif eq["workshop_id"]:
                eq_by_ws.setdefault(eq["workshop_id"], []).append(node)
            else:
                unassigned_eq.setdefault(eq["plant_id"], []).append(node)

        lines_by_ws: dict[str, list[dict[str, Any]]] = {}
        for ln in self.list_lines(plant_id=plant_id, allowed_plant_ids=allowed_plant_ids):
            if ln["plant_id"] not in matched_pids:
                continue
            node = deepcopy(ln)
            node["meters"] = meters_by_target.get(("line", ln["line_id"]), [])
            node["equipment"] = eq_by_line.get(ln["line_id"], [])
            lines_by_ws.setdefault(ln["workshop_id"], []).append(node)

        ws_by_plant: dict[str, list[dict[str, Any]]] = {}
        for ws in self.list_workshops(plant_id=plant_id, allowed_plant_ids=allowed_plant_ids):
            if ws["plant_id"] not in matched_pids:
                continue
            node = deepcopy(ws)
            node["meters"] = meters_by_target.get(("workshop", ws["workshop_id"]), [])
            node["lines"] = lines_by_ws.get(ws["workshop_id"], [])
            node["equipment"] = eq_by_ws.get(ws["workshop_id"], [])
            ws_by_plant.setdefault(ws["plant_id"], []).append(node)

        unbound_by_plant: dict[str, list[dict[str, Any]]] = {}
        for m in self.list_meters(plant_id=plant_id, allowed_plant_ids=allowed_plant_ids):
            if m["plant_id"] in matched_pids and m["meter_id"] not in bound_mids:
                unbound_by_plant.setdefault(m["plant_id"], []).append(deepcopy(m))

        plants_by_group: dict[str, list[dict[str, Any]]] = {}
        for p in plants:
            node = deepcopy(p)
            node["meters"] = meters_by_target.get(("plant", p["plant_id"]), [])
            node["workshops"] = ws_by_plant.get(p["plant_id"], [])
            node["unassigned_equipment"] = unassigned_eq.get(p["plant_id"], [])
            node["unbound_meters"] = unbound_by_plant.get(p["plant_id"], [])
            plants_by_group.setdefault(p["group_id"], []).append(node)

        groups = []
        for gid in matched_gids:
            g_node = deepcopy(self.groups[gid])
            g_node["plants"] = plants_by_group.get(gid, [])
            groups.append(g_node)
        return {"as_of_date": target_date.isoformat(), "groups": groups}

    def resolve_asset_plants(
        self,
        *,
        workshop_id: str | None = None,
        line_id: str | None = None,
        equipment_id: str | None = None,
        meter_id: str | None = None,
    ) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        if workshop_id is not None:
            ws = self.workshops.get(workshop_id)
            out["workshop_id"] = ws["plant_id"] if ws else None
        if line_id is not None:
            ln = self.lines.get(line_id)
            out["line_id"] = ln["plant_id"] if ln else None
        if equipment_id is not None:
            eq = self.equipment.get(equipment_id)
            out["equipment_id"] = eq["plant_id"] if eq else None
        if meter_id is not None:
            m = self.meters.get(meter_id)
            out["meter_id"] = m["plant_id"] if m else None
        return out


@pytest.fixture
def repo_and_client(monkeypatch):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    repo = InMemoryAssetsRepository()
    app.dependency_overrides[get_assets_repo] = lambda: repo
    try:
        with TestClient(app) as client:
            yield repo, client
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


# ---------------------------------------------------------------------------
# 1. Full 6-Layer CRUD & Same Local Codes Across Plants (ISO-01 / ISO-02)
# ---------------------------------------------------------------------------

def test_full_asset_crud_lifecycle_and_same_codes_across_plants(repo_and_client):
    repo, client = repo_and_client

    # Groups
    assert client.get("/api/v1/assets/groups").json()["total"] == 1
    resp = client.post("/api/v1/assets/groups", json={"group_id": "G02", "group_name": "北方集团"})
    assert resp.status_code == 201
    assert resp.json()["group_id"] == "G02"
    # Duplicate group -> 409
    assert client.post("/api/v1/assets/groups", json={"group_id": "G02", "group_name": "重复"}).status_code == 409

    # Plants
    resp = client.post("/api/v1/assets/plants", json={
        "plant_id": "P03", "group_id": "G02", "plant_name": "北方示范厂", "region": "华北",
    })
    assert resp.status_code == 201
    assert resp.json()["plant_code"] == "P03"
    patch = client.patch("/api/v1/assets/plants/P03", json={"region": None, "plant_name": "北方示范厂(改)"})
    assert patch.status_code == 200
    assert patch.json()["region"] is None
    assert patch.json()["plant_name"] == "北方示范厂(改)"

    # Workshops: same workshop_code W03 allowed in P01 and P02 independently
    for pid in ("P01", "P02"):
        r = client.post("/api/v1/assets/workshops", json={
            "plant_id": pid, "workshop_code": "W03", "workshop_name": "热处理车间", "process_type": "热处理",
        })
        assert r.status_code == 201
        assert r.json()["workshop_id"] == f"{pid}-W03"
    # Duplicate (P01, W03) -> 409
    assert client.post("/api/v1/assets/workshops", json={
        "plant_id": "P01", "workshop_code": "W03", "workshop_name": "重复车间", "process_type": "热处理",
    }).status_code == 409
    assert client.patch("/api/v1/assets/workshops/P01-W03", json={"manager": "赵工"}).json()["manager"] == "赵工"

    # Lines
    r = client.post("/api/v1/assets/lines", json={
        "plant_id": "P01", "workshop_id": "P01-W01", "line_code": "L01", "line_name": "熔炼一线",
    })
    assert r.status_code == 201
    assert r.json()["line_id"] == "P01-W01-L01"
    assert client.patch("/api/v1/assets/lines/P01-W01-L01", json={"line_name": "熔炼1号线"}).status_code == 200
    # Cross-plant line creation rejected -> 422
    assert client.post("/api/v1/assets/lines", json={
        "plant_id": "P01", "workshop_id": "P02-W01", "line_code": "L99", "line_name": "非法跨厂产线",
    }).status_code == 422

    # Equipment: identical equipment_code EQ-001 in P01 and P02
    for pid in ("P01", "P02"):
        r = client.post("/api/v1/assets/equipment", json={
            "plant_id": pid, "equipment_code": "EQ-001", "equipment_name": "主电炉1号",
            "equipment_type": "furnace", "equipment_role": "process",
            "rated_power_kw": 850.5, "specs_json": {"shift": "24h"},
            "workshop_id": f"{pid}-W01", "effective_from": "2025-01-01",
        })
        assert r.status_code == 201
        assert r.json()["equipment_id"] == f"{pid}-EQ-001"
    assert client.patch("/api/v1/assets/equipment/P01-EQ-001", json={"rated_power_kw": 900.0}).json()["rated_power_kw"] == 900.0

    # List filtered by plant_id returns strictly scoped equipment
    p01_eq = client.get("/api/v1/assets/equipment", params={"plant_id": "P01"}).json()
    assert [e["equipment_id"] for e in p01_eq["items"]] == ["P01-EQ-001"]
    p02_eq = client.get("/api/v1/assets/equipment", params={"plant_id": "P02"}).json()
    assert [e["equipment_id"] for e in p02_eq["items"]] == ["P02-EQ-001"]

    # Audit log captures mutations with actor
    assert len(repo.audit_logs) >= 10
    assert all(entry["actor"] == "local-dev" for entry in repo.audit_logs)


# ---------------------------------------------------------------------------
# 2. Historical Equipment Transfer (SCD2) & as_of_date Asset Tree
# ---------------------------------------------------------------------------

def test_equipment_historical_transfer_and_as_of_date_tree(repo_and_client):
    _, client = repo_and_client
    r = client.post("/api/v1/assets/equipment", json={
        "plant_id": "P01", "equipment_code": "EQ-T1", "equipment_name": "可调拨空压机",
        "workshop_id": "P01-W01", "effective_from": "2025-01-01",
    })
    assert r.status_code == 201

    # Transfer from P01-W01 to P01-W02 effective 2025-06-01
    transfer = client.post("/api/v1/assets/equipment/P01-EQ-T1/assignments", json={
        "workshop_id": "P01-W02", "effective_from": "2025-06-01", "change_reason": "车间产线重组",
    })
    assert transfer.status_code == 201

    history = client.get("/api/v1/assets/equipment/P01-EQ-T1/assignments").json()["items"]
    assert len(history) == 2
    assert history[0]["workshop_id"] == "P01-W01"
    assert history[0]["effective_to"] == "2025-05-31"
    assert history[0]["is_active"] is False
    assert history[1]["workshop_id"] == "P01-W02"
    assert history[1]["effective_to"] is None
    assert history[1]["is_active"] is True

    # Tree on 2025-03-15 shows equipment under P01-W01
    tree_before = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-03-15"}).json()
    ws_before = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_before["groups"][0]["plants"][0]["workshops"]}
    assert ws_before["P01-W01"] == ["P01-EQ-T1"]
    assert ws_before["P01-W02"] == []

    # Tree on 2025-07-01 shows equipment under P01-W02
    tree_after = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-07-01"}).json()
    ws_after = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_after["groups"][0]["plants"][0]["workshops"]}
    assert ws_after["P01-W01"] == []
    assert ws_after["P01-W02"] == ["P01-EQ-T1"]

    # Overlapping closed historical interval rejected -> 409
    overlap = client.post("/api/v1/assets/equipment/P01-EQ-T1/assignments", json={
        "workshop_id": "P01-W02", "effective_from": "2025-04-01", "effective_to": "2025-05-01",
    })
    assert overlap.status_code == 409

    # Cross-plant transfer rejected -> 422 (ISO-05)
    cross = client.post("/api/v1/assets/equipment/P01-EQ-T1/assignments", json={
        "workshop_id": "P02-W01", "effective_from": "2025-08-01",
    })
    assert cross.status_code == 422


# ---------------------------------------------------------------------------
# 3. Meter Topology Cycles, Submeter Double-Count & Cross-Plant Binding Guards
# ---------------------------------------------------------------------------

def test_meter_governance_invariants_cycles_submeter_and_bindings(repo_and_client):
    _, client = repo_and_client

    # Create main meter and two child meters in P01
    m1 = client.post("/api/v1/assets/meters", json={
        "plant_id": "P01", "energy_code": "E01", "meter_code": "M-MAIN",
        "meter_name": "全厂总电表", "meter_level": "plant",
        "raw_unit": "kWh", "canonical_unit": "kWh", "multiplier": 40.0,
        "is_submeter": False, "include_in_plant_total": True,
    })
    assert m1.status_code == 201
    assert m1.json()["meter_id"] == "P01-M-MAIN"

    # Submeter with include_in_plant_total=True rejected -> 422
    bad_sub = client.post("/api/v1/assets/meters", json={
        "plant_id": "P01", "energy_code": "E01", "meter_code": "M-BAD",
        "meter_name": "违规分表", "meter_level": "workshop",
        "raw_unit": "kWh", "canonical_unit": "kWh",
        "parent_meter_id": "P01-M-MAIN", "is_submeter": True, "include_in_plant_total": True,
    })
    assert bad_sub.status_code == 422

    # Valid submeter chain: P01-M-MAIN -> P01-M-SUB1 -> P01-M-SUB2
    assert client.post("/api/v1/assets/meters", json={
        "plant_id": "P01", "energy_code": "E01", "meter_code": "M-SUB1",
        "meter_name": "一车间分表", "meter_level": "workshop",
        "raw_unit": "kWh", "canonical_unit": "kWh",
        "parent_meter_id": "P01-M-MAIN", "is_submeter": True, "include_in_plant_total": False,
    }).status_code == 201
    assert client.post("/api/v1/assets/meters", json={
        "plant_id": "P01", "energy_code": "E01", "meter_code": "M-SUB2",
        "meter_name": "电炉分表", "meter_level": "equipment",
        "raw_unit": "kWh", "canonical_unit": "kWh",
        "parent_meter_id": "P01-M-SUB1", "is_submeter": True, "include_in_plant_total": False,
    }).status_code == 201

    # Self-cycle rejected -> 422
    assert client.patch("/api/v1/assets/meters/P01-M-MAIN", json={"parent_meter_id": "P01-M-MAIN"}).status_code == 422
    # 3-node cycle (MAIN -> SUB2 -> SUB1 -> MAIN) rejected -> 422
    assert client.patch("/api/v1/assets/meters/P01-M-MAIN", json={"parent_meter_id": "P01-M-SUB2"}).status_code == 422
    # Flipping submeter to include_in_plant_total=True rejected -> 422
    assert client.patch("/api/v1/assets/meters/P01-M-SUB1", json={"include_in_plant_total": True}).status_code == 422

    # Cross-plant parent meter rejected -> 422
    assert client.post("/api/v1/assets/meters", json={
        "plant_id": "P02", "energy_code": "E01", "meter_code": "M-CROSS",
        "meter_name": "跨厂分表", "meter_level": "workshop",
        "raw_unit": "kWh", "canonical_unit": "kWh",
        "parent_meter_id": "P01-M-MAIN", "is_submeter": True, "include_in_plant_total": False,
    }).status_code == 422

    # Cross-plant meter binding rejected -> 422 (ISO-05)
    assert client.post("/api/v1/assets/meters/P01-M-SUB1/bindings", json={
        "asset_type": "workshop", "asset_id": "P02-W01", "effective_from": "2025-01-01",
    }).status_code == 422

    # Split allocation_ratio: 0.6 + 0.5 > 1.0 rejected -> 422; 0.6 + 0.4 == 1.0 accepted -> 201
    b1 = client.post("/api/v1/assets/meters/P01-M-SUB1/bindings", json={
        "asset_type": "workshop", "asset_id": "P01-W01",
        "effective_from": "2025-01-01", "allocation_ratio": 0.6,
    })
    assert b1.status_code == 201
    assert client.post("/api/v1/assets/meters/P01-M-SUB1/bindings", json={
        "asset_type": "workshop", "asset_id": "P01-W02",
        "effective_from": "2025-02-01", "allocation_ratio": 0.5,
    }).status_code == 422
    b2 = client.post("/api/v1/assets/meters/P01-M-SUB1/bindings", json={
        "asset_type": "workshop", "asset_id": "P01-W02",
        "effective_from": "2025-02-01", "allocation_ratio": 0.4,
    })
    assert b2.status_code == 201
    assert client.get("/api/v1/assets/meters/P01-M-SUB1/bindings").json()["total"] == 2

    # Deactivate binding -> DELETE sets effective_to and is_active=False
    deleted = client.delete(
        f"/api/v1/assets/meters/P01-M-SUB1/bindings/{b2.json()['id']}",
        params={"effective_to": "2025-06-30"},
    )
    assert deleted.status_code == 200
    assert deleted.json()["is_active"] is False
    assert deleted.json()["effective_to"] == "2025-06-30"


# ---------------------------------------------------------------------------
# 4. Multi-Plant Auth & Isolation (ENERGY_AUTH_MODE=token)
# ---------------------------------------------------------------------------

def test_token_auth_rbac_and_no_existence_leakage(monkeypatch):
    tokens = {
        "tok-group-admin": {"subject": "alice-group", "role": "group_admin", "allowed_plant_ids": None},
        "tok-p01-admin": {"subject": "bob-p01", "role": "plant_admin", "allowed_plant_ids": ["P01"]},
        "tok-p01-viewer": {"subject": "carol-viewer", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
    }
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps(tokens))

    repo = InMemoryAssetsRepository()
    # Seed one equipment and one meter per plant
    repo.create_equipment(plant_id="P01", equipment_code="EQ-1", equipment_name="P01炉", workshop_id="P01-W01", effective_from="2025-01-01")
    repo.create_equipment(plant_id="P02", equipment_code="EQ-1", equipment_name="P02炉", workshop_id="P02-W01", effective_from="2025-01-01")
    repo.create_meter(plant_id="P01", energy_code="E01", meter_code="M1", meter_name="P01总表", meter_level="plant", raw_unit="kWh", canonical_unit="kWh")
    repo.create_meter(plant_id="P02", energy_code="E01", meter_code="M1", meter_name="P02总表", meter_level="plant", raw_unit="kWh", canonical_unit="kWh")

    app.dependency_overrides[get_assets_repo] = lambda: repo
    try:
        with TestClient(app) as client:
            # Missing / invalid tokens -> 401
            r_missing = client.get("/api/v1/assets/plants")
            assert r_missing.status_code == 401
            assert r_missing.headers.get("www-authenticate") == "Bearer"
            assert client.get("/api/v1/assets/plants", headers={"Authorization": "Bearer wrong"}).status_code == 401
            assert client.get("/api/v1/assets/plants", headers={"Authorization": "Basic abc"}).status_code == 401

            # X-API-Token header also supported
            r_x = client.get("/api/v1/assets/plants", headers={"X-API-Token": "tok-p01-viewer"})
            assert r_x.status_code == 200
            assert [p["plant_id"] for p in r_x.json()["items"]] == ["P01"]

            viewer_hdr = {"Authorization": "Bearer tok-p01-viewer"}
            p01_admin_hdr = {"Authorization": "Bearer tok-p01-admin"}
            group_hdr = {"Authorization": "Bearer tok-group-admin"}

            # Viewer can read P01 only; never sees P02 in lists or tree
            assert [w["plant_id"] for w in client.get("/api/v1/assets/workshops", headers=viewer_hdr).json()["items"]] == ["P01", "P01"]
            assert len(client.get("/api/v1/assets/tree", headers=viewer_hdr).json()["groups"][0]["plants"]) == 1
            assert client.get("/api/v1/assets/equipment/P01-EQ-1/assignments", headers=viewer_hdr).status_code == 200

            # Viewer cannot write even in P01 -> 403
            assert client.post("/api/v1/assets/workshops", headers=viewer_hdr, json={
                "plant_id": "P01", "workshop_code": "W09", "workshop_name": "测试", "process_type": "测试",
            }).status_code == 403
            assert client.patch("/api/v1/assets/plants/P01", headers=viewer_hdr, json={"plant_name": "改名"}).status_code == 403

            # Cross-plant read/write on existing P02 AND nonexistent P99 return identical 403 without leaking existence!
            r_p02 = client.get("/api/v1/assets/tree", params={"plant_id": "P02"}, headers=viewer_hdr)
            r_p99 = client.get("/api/v1/assets/tree", params={"plant_id": "P99"}, headers=viewer_hdr)
            assert r_p02.status_code == 403 and r_p99.status_code == 403
            assert r_p02.json()["detail"] == r_p99.json()["detail"] == "无权访问目标工厂数据"

            p_p02 = client.patch("/api/v1/assets/plants/P02", json={"plant_name": "入侵"}, headers=p01_admin_hdr)
            p_p99 = client.patch("/api/v1/assets/plants/P99", json={"plant_name": "探测"}, headers=p01_admin_hdr)
            assert p_p02.status_code == 403 and p_p99.status_code == 403
            assert p_p02.json()["detail"] == p_p99.json()["detail"] == "无权访问目标工厂数据"

            # Entity-by-ID cross-plant read/write -> 403
            assert client.get("/api/v1/assets/equipment/P02-EQ-1/assignments", headers=p01_admin_hdr).status_code == 403
            assert client.patch("/api/v1/assets/workshops/P02-W01", json={"manager": "hack"}, headers=p01_admin_hdr).status_code == 403
            assert client.post("/api/v1/assets/meters/P02-M1/bindings", headers=p01_admin_hdr, json={
                "asset_type": "workshop", "asset_id": "P02-W01", "effective_from": "2025-01-01",
            }).status_code == 403

            # plant_admin cannot create groups -> 403, CAN write P01 with actor audit trail
            assert client.post("/api/v1/assets/groups", headers=p01_admin_hdr, json={"group_id": "G9", "group_name": "非法"}).status_code == 403
            ok = client.post("/api/v1/assets/workshops", headers=p01_admin_hdr, json={
                "plant_id": "P01", "workshop_code": "W09", "workshop_name": "新车间", "process_type": "机加工",
            })
            assert ok.status_code == 201
            assert repo.audit_logs[-1]["actor"] == "bob-p01"

            # group_admin can read & write both P01 and P02
            assert client.get("/api/v1/assets/plants", headers=group_hdr).json()["total"] == 2
            assert client.patch("/api/v1/assets/plants/P02", headers=group_hdr, json={"region": "粤港澳"}).status_code == 200
            assert repo.audit_logs[-1]["actor"] == "alice-group"
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_invalid_auth_config_and_sqli_and_db_failure(monkeypatch):
    # Invalid ENERGY_AUTH_MODE -> 503
    monkeypatch.setenv("ENERGY_AUTH_MODE", "magic")
    with TestClient(app) as client:
        assert client.get("/api/v1/assets/plants").status_code == 503

    # Invalid ENERGY_AUTH_TOKENS_JSON -> 503
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", "{not-json")
    with TestClient(app) as client:
        assert client.get("/api/v1/assets/plants").status_code == 503

    # SQLi plant_id rejected -> 422
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    repo = InMemoryAssetsRepository()
    app.dependency_overrides[get_assets_repo] = lambda: repo
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/assets/workshops", params={"plant_id": "P01' OR 1=1"}).status_code == 422
            assert client.get("/api/v1/assets/tree", params={"plant_id": "P01; DROP TABLE dim_plant"}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)

    # DB failure -> 503
    class FailingRepo:
        def list_plants(self, **_kwargs):
            raise pymysql.OperationalError(2003, "Can't connect to MySQL")

    app.dependency_overrides[get_assets_repo] = lambda: FailingRepo()
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/assets/plants").status_code == 503
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


# ---------------------------------------------------------------------------
# 5. Security Audit Hardening Regressions (CRITICAL-02, HIGH-01/02, MEDIUM-01/04/05/06)
# ---------------------------------------------------------------------------

def test_all_11_child_asset_existence_side_channels_and_plant_create_rbac(monkeypatch):
    tokens = {
        "tok-group-admin": {"subject": "grp", "role": "group_admin", "allowed_plant_ids": None},
        "tok-p01-admin": {"subject": "p1adm", "role": "plant_admin", "allowed_plant_ids": ["P01"]},
        "tok-p01-viewer": {"subject": "p1view", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
    }
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps(tokens))

    repo = InMemoryAssetsRepository()
    repo.create_line(plant_id="P01", workshop_id="P01-W01", line_code="L1", line_name="P01产线")
    repo.create_line(plant_id="P02", workshop_id="P02-W01", line_code="L1", line_name="P02产线")
    repo.create_equipment(plant_id="P01", equipment_code="EQ1", equipment_name="P01炉", workshop_id="P01-W01", effective_from="2025-01-01")
    repo.create_equipment(plant_id="P02", equipment_code="EQ1", equipment_name="P02炉", workshop_id="P02-W01", effective_from="2025-01-01")
    repo.create_meter(plant_id="P01", energy_code="E01", meter_code="M1", meter_name="P01表", meter_level="plant", raw_unit="kWh", canonical_unit="kWh")
    repo.create_meter(plant_id="P02", energy_code="E01", meter_code="M1", meter_name="P02表", meter_level="plant", raw_unit="kWh", canonical_unit="kWh")
    p02_binding = repo.create_meter_binding(
        meter_id="P02-M1", asset_type="workshop", asset_id="P02-W01", effective_from="2025-01-01",
    )

    hdr_grp = {"Authorization": "Bearer tok-group-admin"}
    hdr_adm = {"Authorization": "Bearer tok-p01-admin"}
    hdr_view = {"Authorization": "Bearer tok-p01-viewer"}

    app.dependency_overrides[get_assets_repo] = lambda: repo
    try:
        with TestClient(app) as client:
            # MEDIUM-04: plant_admin cannot create plants or probe groups; group_admin can.
            assert client.post("/api/v1/assets/plants", headers=hdr_adm, json={
                "plant_id": "P01", "group_id": "G99", "plant_name": "探测集团",
            }).status_code == 403
            assert client.post("/api/v1/assets/plants", headers=hdr_grp, json={
                "plant_id": "P03", "group_id": "G01", "plant_name": "三厂",
            }).status_code == 201

            # HIGH-01: All 9 ID-based endpoints return identical 403 for foreign existing vs nonexistent IDs.
            id_pairs = [
                ("PATCH", "/api/v1/assets/workshops/P02-W01", "/api/v1/assets/workshops/P02-W99", {"manager": "x"}, hdr_adm),
                ("PATCH", "/api/v1/assets/lines/P02-W01-L1", "/api/v1/assets/lines/P02-W99-L9", {"line_name": "x"}, hdr_adm),
                ("PATCH", "/api/v1/assets/equipment/P02-EQ1", "/api/v1/assets/equipment/P02-EQ99", {"equipment_name": "x"}, hdr_adm),
                ("GET", "/api/v1/assets/equipment/P02-EQ1/assignments", "/api/v1/assets/equipment/P02-EQ99/assignments", None, hdr_view),
                ("POST", "/api/v1/assets/equipment/P02-EQ1/assignments", "/api/v1/assets/equipment/P02-EQ99/assignments",
                 {"workshop_id": "P01-W01", "effective_from": "2025-07-01"}, hdr_adm),
                ("PATCH", "/api/v1/assets/meters/P02-M1", "/api/v1/assets/meters/P02-M99", {"meter_name": "x"}, hdr_adm),
                ("GET", "/api/v1/assets/meters/P02-M1/bindings", "/api/v1/assets/meters/P02-M99/bindings", None, hdr_view),
                ("POST", "/api/v1/assets/meters/P02-M1/bindings", "/api/v1/assets/meters/P02-M99/bindings",
                 {"asset_type": "workshop", "asset_id": "P01-W01", "effective_from": "2025-01-01"}, hdr_adm),
                ("DELETE", f"/api/v1/assets/meters/P02-M1/bindings/{p02_binding['id']}",
                 f"/api/v1/assets/meters/P02-M99/bindings/{p02_binding['id']}", None, hdr_adm),
            ]
            for method, exist_url, miss_url, body, headers in id_pairs:
                r_exist = client.request(method, exist_url, json=body, headers=headers)
                r_miss = client.request(method, miss_url, json=body, headers=headers)
                assert r_exist.status_code == 403, f"{method} {exist_url}"
                assert r_miss.status_code == 403, f"{method} {miss_url}"
                assert r_exist.json()["detail"] == r_miss.json()["detail"] == "无权访问目标工厂数据"

            # Unrestricted group_admin retains 404 for nonexistent IDs.
            assert client.get("/api/v1/assets/equipment/P02-EQ99/assignments", headers=hdr_grp).status_code == 404
            assert client.patch("/api/v1/assets/workshops/P02-W99", json={"manager": "x"}, headers=hdr_grp).status_code == 404
            assert client.get("/api/v1/assets/meters/P02-M99/bindings", headers=hdr_grp).status_code == 404

            # HIGH-01: Both workshop-filtered list endpoints return identical 403 for P02-W01 vs P02-W99.
            for list_url in ("/api/v1/assets/lines", "/api/v1/assets/equipment"):
                r_exist = client.get(list_url, params={"workshop_id": "P02-W01"}, headers=hdr_view)
                r_miss = client.get(list_url, params={"workshop_id": "P02-W99"}, headers=hdr_view)
                assert r_exist.status_code == 403 and r_miss.status_code == 403
                assert r_exist.json()["detail"] == r_miss.json()["detail"] == "无权访问目标工厂数据"
                # Authorized workshop succeeds.
                assert client.get(list_url, params={"workshop_id": "P01-W01"}, headers=hdr_view).status_code == 200

            # MEDIUM-01: Cross-plant write references under restricted token return identical 422 without leaking 'P02'.
            ref_pairs = [
                ("POST", "/api/v1/assets/lines",
                 {"plant_id": "P01", "workshop_id": "P02-W01", "line_code": "L9", "line_name": "x"},
                 {"plant_id": "P01", "workshop_id": "P02-W99", "line_code": "L9", "line_name": "x"}),
                ("PATCH", "/api/v1/assets/lines/P01-W01-L1",
                 {"workshop_id": "P02-W01"},
                 {"workshop_id": "P02-W99"}),
                ("POST", "/api/v1/assets/equipment",
                 {"plant_id": "P01", "equipment_code": "EQ9", "equipment_name": "x", "workshop_id": "P02-W01"},
                 {"plant_id": "P01", "equipment_code": "EQ9", "equipment_name": "x", "workshop_id": "P02-W99"}),
                ("POST", "/api/v1/assets/equipment/P01-EQ1/assignments",
                 {"workshop_id": "P02-W01", "effective_from": "2025-07-01"},
                 {"workshop_id": "P02-W99", "effective_from": "2025-07-01"}),
                ("POST", "/api/v1/assets/meters",
                 {"plant_id": "P01", "energy_code": "E01", "meter_code": "M9", "meter_name": "x",
                  "meter_level": "workshop", "raw_unit": "kWh", "canonical_unit": "kWh",
                  "parent_meter_id": "P02-M1", "is_submeter": True, "include_in_plant_total": False},
                 {"plant_id": "P01", "energy_code": "E01", "meter_code": "M9", "meter_name": "x",
                  "meter_level": "workshop", "raw_unit": "kWh", "canonical_unit": "kWh",
                  "parent_meter_id": "P02-M99", "is_submeter": True, "include_in_plant_total": False}),
                ("PATCH", "/api/v1/assets/meters/P01-M1",
                 {"parent_meter_id": "P02-M1"},
                 {"parent_meter_id": "P02-M99"}),
                ("POST", "/api/v1/assets/meters/P01-M1/bindings",
                 {"asset_type": "equipment", "asset_id": "P02-EQ1", "effective_from": "2025-01-01"},
                 {"asset_type": "equipment", "asset_id": "P02-EQ99", "effective_from": "2025-01-01"}),
            ]
            for method, url, exist_body, miss_body in ref_pairs:
                r_e = client.request(method, url, json=exist_body, headers=hdr_adm)
                r_m = client.request(method, url, json=miss_body, headers=hdr_adm)
                assert r_e.status_code == 422 and r_m.status_code == 422, f"{method} {url}"
                assert "P02" not in r_e.json()["detail"]
                assert r_e.json()["detail"] == r_m.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_assets_repo, None)


def test_legacy_routes_enforce_token_auth_and_rbac(tmp_path, monkeypatch):
    from test_api import seed_outputs

    seed_outputs(tmp_path)
    (tmp_path / "report.html").write_text("<html>report</html>", encoding="utf-8")
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_DB", str(tmp_path / "feedback.sqlite3"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "tok-grp": {"subject": "grp", "role": "group_admin", "allowed_plant_ids": None},
        "tok-p01-adm": {"subject": "p1adm", "role": "plant_admin", "allowed_plant_ids": ["P01"]},
        "tok-p01-view": {"subject": "p1view", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
        "tok-p02-view": {"subject": "p2view", "role": "plant_viewer", "allowed_plant_ids": ["P02"]},
    }))
    hdr_grp = {"Authorization": "Bearer tok-grp"}
    hdr_p01_adm = {"Authorization": "Bearer tok-p01-adm"}
    hdr_p01_view = {"Authorization": "Bearer tok-p01-view"}
    hdr_p02_view = {"Authorization": "Bearer tok-p02-view"}

    with TestClient(app) as client:
        # Anonymous requests blocked with 401 across ALL legacy routes + /report.
        assert client.get("/api/v1/diagnostics-model").status_code == 401
        assert client.get("/api/v1/diagnostics").status_code == 401
        assert client.get("/api/v1/diagnostics/abc").status_code == 401
        assert client.post("/api/v1/diagnostics/abc/feedback", json={"status": "confirmed", "operator": "a", "reason": "r"}).status_code == 401
        assert client.post("/api/v1/diagnostics/ask", json={"question": "总能耗"}).status_code == 401
        assert client.get("/api/v1/pipeline").status_code == 401
        assert client.get("/api/v1/pipeline?refresh=1").status_code == 401
        assert client.get("/api/v1/documents/1").status_code == 401
        assert client.post("/api/v1/documents", params={"filename": "a.json"}, content=b"{}").status_code == 401
        assert client.get("/report").status_code == 401

        # Authenticated group_admin and P01 users succeed on diagnostics/pipeline/report.
        assert client.get("/api/v1/diagnostics-model", headers=hdr_p01_view).status_code == 200
        diag_list = client.get("/api/v1/diagnostics", headers=hdr_p01_view)
        assert diag_list.status_code == 200
        inc_id = diag_list.json()["items"][0]["id"]
        assert client.get(f"/api/v1/diagnostics/{inc_id}", headers=hdr_p01_view).status_code == 200
        assert client.post("/api/v1/diagnostics/ask", json={"question": "总能耗"}, headers=hdr_p01_view).status_code == 200
        assert client.get("/api/v1/pipeline", headers=hdr_p01_view).status_code == 200
        assert client.get("/report", headers=hdr_p01_view).status_code == 200
        assert client.get("/report", headers=hdr_grp).status_code == 200

        # plant_viewer cannot post diagnostic feedback -> 403; plant_admin can -> 200.
        fb = {"status": "confirmed", "operator": "操作员", "reason": "核对完成", "action": ""}
        assert client.post(f"/api/v1/diagnostics/{inc_id}/feedback", json=fb, headers=hdr_p01_view).status_code == 403
        assert client.post(f"/api/v1/diagnostics/{inc_id}/feedback", json=fb, headers=hdr_p01_adm).status_code == 200

        # P02-only viewer cannot access P01 diagnostics or /report -> 403.
        assert client.get("/api/v1/diagnostics", headers=hdr_p02_view).status_code == 403
        assert client.post("/api/v1/diagnostics/ask", json={"question": "总能耗"}, headers=hdr_p02_view).status_code == 403
        assert client.get("/report", headers=hdr_p02_view).status_code == 403

        # Global unscoped documents reject plant-scoped tokens (both viewer and plant_admin) -> 403.
        assert client.get("/api/v1/documents/1", headers=hdr_p01_view).status_code == 403
        assert client.get("/api/v1/documents/1", headers=hdr_p01_adm).status_code == 403
        assert client.post("/api/v1/documents", params={"filename": "a.json"}, content=b"{}", headers=hdr_p01_view).status_code == 403
        assert client.post("/api/v1/documents", params={"filename": "a.json"}, content=b"{}", headers=hdr_p01_adm).status_code == 403


def test_csv_hyphenated_plant_id_meter_prefix_semantic_scope_and_ranking_q02(tmp_path, monkeypatch):
    from domain.energy.analysis_context import AnalysisContext
    from governance.semantic import catalog as catalog_mod
    import hashlib

    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")

    # 1) MEDIUM-06: CSV ranking exclude_utility=True reads cost_yuan & co2_t from Q02 even without Q03.
    (tmp_path / "Q01_能源消费总览.csv").write_text(
        "统计天数,车间数,能源品种数,综合能耗_tce,能源费用_元,碳排放_tCO2\n"
        "30,3,6,100.0,10000.0,200.0\n",
        encoding="utf-8-sig",
    )
    (tmp_path / "Q02_剔除公用工程后的能耗总览.csv").write_text(
        "综合能耗_tce,能源费用_元,碳排放_tCO2\n"
        "70.0,7000.0,140.0\n",
        encoding="utf-8-sig",
    )
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path))
    with TestClient(app) as client:
        r_ex = client.get("/api/v1/plants/ranking", params={"exclude_utility": "true"})
        assert r_ex.status_code == 200
        item = r_ex.json()["items"][0]
        assert item["tce"] == 70.0
        assert item["cost_yuan"] == 7000.0
        assert item["co2_t"] == 140.0

    # 2) MEDIUM-05 & HIGH-02: Hyphenated plant_id PLANT-01 + meter_id cross-plant prefix + CSV semantic filtering.
    hyphen_dir = tmp_path / "hyphen_plant"
    hyphen_dir.mkdir()
    ctx = AnalysisContext(plant_id="PLANT-01")
    cat = catalog_mod.catalog(context=ctx)
    q28_entry = next(q for q in cat["queries"] if q["id"] == "Q28")
    q28_bytes = (
        "日期,车间编码,车间,工序,日型,是否生产日,综合能耗_tce,能源费用_元,碳排放_tCO2,产量,单位产品能耗_kgce\n"
        "2025-01-01,W01,熔炼车间,熔炼,工作日,1,10.0,100.0,20.0,50.0,200.0\n"
        "2025-01-01,W02,轧制车间,轧制,工作日,1,5.0,50.0,10.0,25.0,200.0\n"
    ).encode("utf-8-sig")
    (hyphen_dir / q28_entry["artifact"]).write_bytes(q28_bytes)
    (hyphen_dir / "fact_meter_reading_daily.csv").write_text(
        "record_date,plant_id,meter_id,energy_code,canonical_consumption,canonical_unit,"
        "flow_direction,is_reliable_window,is_submeter,include_in_plant_total\n"
        "2025-01-01,PLANT-01,PLANT-01-M-001,E01,500,kWh,consume,1,0,1\n",
        encoding="utf-8-sig",
    )
    manifest = {
        "success": True,
        "semantic_version": cat["version"],
        "plant_id": "PLANT-01",
        "analysis_context": ctx.to_manifest_dict(),
        "queries": {
            "Q28": {
                "artifact": q28_entry["artifact"],
                "sha256": hashlib.sha256(q28_bytes).hexdigest(),
                "sql_sha256": q28_entry["sql_sha256"],
            },
        },
    }
    (hyphen_dir / "semantic_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(hyphen_dir))

    with TestClient(app) as client:
        # Hyphenated plant_id PLANT-01 accepts PLANT-01-W01 and filters Q28 accurately.
        r_ok = client.get("/api/v1/semantic/queries/Q28", params={"plant_id": "PLANT-01", "workshop_id": "PLANT-01-W01"})
        assert r_ok.status_code == 200
        assert [row["车间编码"] for row in r_ok.json()["rows"]] == ["W01"]
        # Rejects cross-plant prefixes including PLANT-02 and PLANT-010.
        assert client.get("/api/v1/semantic/queries/Q28", params={"plant_id": "PLANT-01", "workshop_id": "PLANT-02-W01"}).status_code == 422
        assert client.get("/api/v1/semantic/queries/Q28", params={"plant_id": "PLANT-01", "workshop_id": "PLANT-010-W01"}).status_code == 422
        # Factory-level Q01 rejects workshop_id with 422 in CSV mode too.
        assert client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "PLANT-01", "workshop_id": "PLANT-01-W01"}).status_code == 422
        # Meter metric accepts PLANT-01-M-001 and rejects cross-plant PLANT-02-M-001.
        r_m_ok = client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
            "plant_id": "PLANT-01", "meter_id": "PLANT-01-M-001",
        })
        assert r_m_ok.status_code == 200 and r_m_ok.json()["value"] == 500.0
        assert client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
            "plant_id": "PLANT-01", "meter_id": "PLANT-02-M-001",
        }).status_code == 422


@pytest.mark.db
def test_assets_api_live_mysql_crud_and_transfer(db_params, monkeypatch):
    """Live isolated MySQL integration test exercising real AssetsRepository via FastAPI."""
    from pathlib import Path
    import uuid
    from apps.api.repositories.assets_repo import AssetsRepository
    from tools.migrate_db import apply_migrations, split_sql

    root = Path(__file__).resolve().parents[1]
    db_name = f"test_assets_api_{uuid.uuid4().hex[:8]}"
    admin_conn = pymysql.connect(**db_params)
    try:
        with admin_conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4")
        admin_conn.commit()

        # Bootstrap base schema + Phase 2 migrations strictly in the isolated DB.
        boot = pymysql.connect(database=db_name, charset="utf8mb4", **db_params)
        try:
            create_sql = (root / "infrastructure" / "mysql" / "create_table.sql").read_text(encoding="utf-8")
            create_sql = create_sql.replace(
                "CREATE DATABASE IF NOT EXISTS industrial_energy",
                f"CREATE DATABASE IF NOT EXISTS `{db_name}`",
            ).replace("USE industrial_energy;", f"USE `{db_name}`;")
            with boot.cursor() as cur:
                for stmt in split_sql(create_sql):
                    cur.execute(stmt)
            boot.commit()
            apply_migrations(boot, db_name, migrations_dir=root / "infrastructure" / "mysql" / "migrations")
        finally:
            boot.close()

        monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
        live_repo = AssetsRepository(
            connect_fn=lambda: pymysql.connect(
                database=db_name,
                charset="utf8mb4",
                cursorclass=pymysql.cursors.DictCursor,
                **db_params,
            )
        )
        app.dependency_overrides[get_assets_repo] = lambda: live_repo
        try:
            with TestClient(app) as client:
                assert client.get("/api/v1/assets/plants").json()["total"] == 1
                assert client.post("/api/v1/assets/plants", json={
                    "plant_id": "P02", "group_id": "G01", "plant_name": "隔离测试二厂",
                }).status_code == 201
                assert client.post("/api/v1/assets/workshops", json={
                    "plant_id": "P01", "workshop_code": "W01", "workshop_name": "熔炼车间", "process_type": "熔炼",
                }).status_code in (201, 409)
                assert client.post("/api/v1/assets/workshops", json={
                    "plant_id": "P01", "workshop_code": "W02", "workshop_name": "轧制车间", "process_type": "轧制",
                }).status_code in (201, 409)
                assert client.post("/api/v1/assets/equipment", json={
                    "plant_id": "P01", "equipment_code": "LIVE-EQ-1", "equipment_name": "实时测试设备",
                    "workshop_id": "P01-W01", "effective_from": "2025-01-01",
                }).status_code == 201
                assert client.post("/api/v1/assets/equipment/P01-LIVE-EQ-1/assignments", json={
                    "workshop_id": "P01-W02", "effective_from": "2025-06-01", "change_reason": "live_transfer",
                }).status_code == 201
                tree_early = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-03-01"}).json()
                ws_early = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_early["groups"][0]["plants"][0]["workshops"]}
                assert "P01-LIVE-EQ-1" in ws_early["P01-W01"]
                tree_late = client.get("/api/v1/assets/tree", params={"plant_id": "P01", "as_of_date": "2025-07-01"}).json()
                ws_late = {w["workshop_id"]: [e["equipment_id"] for e in w["equipment"]] for w in tree_late["groups"][0]["plants"][0]["workshops"]}
                assert "P01-LIVE-EQ-1" in ws_late["P01-W02"]
        finally:
            app.dependency_overrides.pop(get_assets_repo, None)
    finally:
        with admin_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{db_name}`")
        admin_conn.commit()
        admin_conn.close()
