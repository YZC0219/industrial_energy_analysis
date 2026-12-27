"""Phase 2 Multi-Plant Asset Hierarchy, SCD-2 Assignments, and Meter CRUD API."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from typing import Any, Iterator, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
import pymysql

from apps.api.auth import (
    GENERIC_INVALID_SCOPE_DETAIL,
    Principal,
    authorize_plant,
    authorize_plant_entity,
    get_current_principal,
    require_group_admin,
    require_writer,
    resolve_principal,
)
from apps.api.dependencies import get_assets_repo, validate_query_identifier
from apps.api.repositories.assets_repo import (
    AssetConflictError,
    AssetNotFoundError,
    AssetValidationError,
    AssetsRepository,
)
from domain.assets.context_resolver import CrossPlantScopeError, PlantScopeError

router = APIRouter(prefix="/api/v1/assets", tags=["资产管理"])

BasicStatus = Literal["active", "inactive"]
ExtendedStatus = Literal["active", "inactive", "retired"]
MeterLevel = Literal["plant", "workshop", "line", "equipment"]
FlowDirection = Literal["consume", "generate", "export", "net"]
AssetType = Literal["plant", "workshop", "line", "equipment"]


# ---------------------------------------------------------------------------
# Pydantic v2 Request Schemas
# ---------------------------------------------------------------------------

class GroupCreate(BaseModel):
    group_id: str = Field(..., min_length=1, max_length=16)
    group_name: str = Field(..., min_length=1, max_length=128)
    status: BasicStatus = "active"


class PlantCreate(BaseModel):
    plant_id: str = Field(..., min_length=1, max_length=16)
    group_id: str = Field(default="G01", min_length=1, max_length=16)
    plant_code: str | None = Field(default=None, min_length=1, max_length=32)
    plant_name: str = Field(..., min_length=1, max_length=128)
    region: str | None = Field(default=None, max_length=64)
    industry_type: str | None = Field(default=None, max_length=64)
    timezone: str = Field(default="Asia/Shanghai", min_length=1, max_length=64)
    status: BasicStatus = "active"


class PlantUpdate(BaseModel):
    plant_name: str | None = Field(default=None, min_length=1, max_length=128)
    region: str | None = Field(default=None, max_length=64)
    industry_type: str | None = Field(default=None, max_length=64)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    status: BasicStatus | None = None


class WorkshopCreate(BaseModel):
    plant_id: str = Field(..., min_length=1, max_length=16)
    workshop_code: str = Field(..., min_length=1, max_length=8)
    workshop_name: str = Field(..., min_length=1, max_length=64)
    process_type: str = Field(..., min_length=1, max_length=32)
    is_continuous: bool = False
    output_unit: str = Field(default="吨", min_length=1, max_length=16)
    area_m2: float | None = Field(default=None, ge=0)
    manager: str | None = Field(default=None, max_length=64)
    status: BasicStatus = "active"
    workshop_id: str | None = Field(default=None, min_length=1, max_length=32)


class WorkshopUpdate(BaseModel):
    workshop_name: str | None = Field(default=None, min_length=1, max_length=64)
    process_type: str | None = Field(default=None, min_length=1, max_length=32)
    is_continuous: bool | None = None
    output_unit: str | None = Field(default=None, min_length=1, max_length=16)
    area_m2: float | None = Field(default=None, ge=0)
    manager: str | None = Field(default=None, max_length=64)
    status: BasicStatus | None = None


class LineCreate(BaseModel):
    plant_id: str = Field(..., min_length=1, max_length=16)
    workshop_id: str = Field(..., min_length=1, max_length=32)
    line_code: str = Field(..., min_length=1, max_length=32)
    line_name: str = Field(..., min_length=1, max_length=128)
    status: BasicStatus = "active"
    line_id: str | None = Field(default=None, min_length=1, max_length=64)


class LineUpdate(BaseModel):
    workshop_id: str | None = Field(default=None, min_length=1, max_length=32)
    line_name: str | None = Field(default=None, min_length=1, max_length=128)
    status: BasicStatus | None = None


class EquipmentCreate(BaseModel):
    plant_id: str = Field(..., min_length=1, max_length=16)
    equipment_code: str = Field(..., min_length=1, max_length=64)
    equipment_name: str = Field(..., min_length=1, max_length=128)
    equipment_type: str = Field(default="general", min_length=1, max_length=64)
    equipment_role: str = Field(default="process", min_length=1, max_length=32)
    rated_power_kw: float | None = Field(default=None, ge=0)
    specs_json: dict[str, Any] | None = None
    status: ExtendedStatus = "active"
    equipment_id: str | None = Field(default=None, min_length=1, max_length=64)
    workshop_id: str | None = Field(default=None, min_length=1, max_length=32)
    line_id: str | None = Field(default=None, min_length=1, max_length=64)
    effective_from: date | None = None
    change_reason: str = Field(default="initial_registration", max_length=255)


class EquipmentUpdate(BaseModel):
    equipment_name: str | None = Field(default=None, min_length=1, max_length=128)
    equipment_type: str | None = Field(default=None, min_length=1, max_length=64)
    equipment_role: str | None = Field(default=None, min_length=1, max_length=32)
    rated_power_kw: float | None = Field(default=None, ge=0)
    specs_json: dict[str, Any] | None = None
    status: ExtendedStatus | None = None


class EquipmentAssignmentCreate(BaseModel):
    workshop_id: str = Field(..., min_length=1, max_length=32)
    effective_from: date
    line_id: str | None = Field(default=None, min_length=1, max_length=64)
    effective_to: date | None = None
    change_reason: str | None = Field(default=None, max_length=255)


class MeterCreate(BaseModel):
    plant_id: str = Field(..., min_length=1, max_length=16)
    energy_code: str = Field(..., min_length=1, max_length=8)
    meter_code: str = Field(..., min_length=1, max_length=64)
    meter_name: str = Field(..., min_length=1, max_length=128)
    meter_level: MeterLevel
    raw_unit: str = Field(..., min_length=1, max_length=16)
    canonical_unit: str = Field(..., min_length=1, max_length=16)
    unit_conversion_factor: float = Field(default=1.0, gt=0)
    multiplier: float = Field(default=1.0, gt=0)
    flow_direction: FlowDirection = "consume"
    parent_meter_id: str | None = Field(default=None, min_length=1, max_length=64)
    is_submeter: bool = False
    include_in_plant_total: bool | None = None
    status: ExtendedStatus = "active"
    meter_id: str | None = Field(default=None, min_length=1, max_length=64)


class MeterUpdate(BaseModel):
    parent_meter_id: str | None = Field(default=None, min_length=1, max_length=64)
    meter_name: str | None = Field(default=None, min_length=1, max_length=128)
    meter_level: MeterLevel | None = None
    raw_unit: str | None = Field(default=None, min_length=1, max_length=16)
    canonical_unit: str | None = Field(default=None, min_length=1, max_length=16)
    unit_conversion_factor: float | None = Field(default=None, gt=0)
    multiplier: float | None = Field(default=None, gt=0)
    flow_direction: FlowDirection | None = None
    is_submeter: bool | None = None
    include_in_plant_total: bool | None = None
    status: ExtendedStatus | None = None


class MeterBindingCreate(BaseModel):
    asset_type: AssetType
    asset_id: str = Field(..., min_length=1, max_length=64)
    effective_from: date
    allocation_ratio: float = Field(default=1.0, gt=0, le=1.0)
    effective_to: date | None = None


# ---------------------------------------------------------------------------
# Error Mapping & Helpers
# ---------------------------------------------------------------------------

@contextmanager
def _handle_repo_errors(principal: Principal | None = None) -> Iterator[None]:
    restricted = principal is not None and principal.allowed_plant_ids is not None
    try:
        yield
    except HTTPException:
        raise
    except AssetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AssetConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (CrossPlantScopeError, PlantScopeError) as exc:
        detail = GENERIC_INVALID_SCOPE_DETAIL if restricted else str(exc)
        raise HTTPException(status_code=422, detail=detail) from exc
    except (AssetValidationError, ValueError) as exc:
        message = str(exc)
        if restricted and "跨工厂" in message:
            message = GENERIC_INVALID_SCOPE_DETAIL
        raise HTTPException(status_code=422, detail=message) from exc
    except (pymysql.MySQLError, OSError) as exc:
        raise HTTPException(status_code=503, detail="资产主数据服务暂不可用") from exc


def _require_same_plant_reference(
    principal: Principal,
    repo: AssetsRepository,
    *,
    target_plant_id: str,
    asset_type: str,
    asset_id: str | None,
) -> None:
    """Prevent cross-plant existence/plant_id leaks when restricted tokens reference another asset."""
    if asset_id is None or principal.allowed_plant_ids is None:
        return
    if asset_type == "plant":
        if asset_id != target_plant_id:
            raise HTTPException(status_code=422, detail=GENERIC_INVALID_SCOPE_DETAIL)
        return
    lookup = {
        "workshop": repo.get_workshop,
        "line": repo.get_line,
        "equipment": repo.get_equipment,
        "meter": repo.get_meter,
    }[asset_type]
    ref = lookup(asset_id)
    if ref is None or ref["plant_id"] != target_plant_id:
        raise HTTPException(status_code=422, detail=GENERIC_INVALID_SCOPE_DETAIL)


def _patch_kwargs(payload: BaseModel) -> dict[str, Any]:
    return {field: getattr(payload, field) for field in payload.model_fields_set}


# ---------------------------------------------------------------------------
# Asset Tree (6-Layer Historical View)
# ---------------------------------------------------------------------------

@router.get("/tree")
def get_asset_tree(
    group_id: str | None = Query(default=None),
    plant_id: str | None = Query(default=None),
    as_of_date: date | None = Query(default=None, description="按历史日期回看资产归属 YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_group_id = validate_query_identifier(group_id, "group_id")
    valid_plant_id = validate_query_identifier(plant_id, "plant_id")
    if valid_plant_id is not None:
        authorize_plant(active_principal, valid_plant_id)
    with _handle_repo_errors():
        return repo.get_asset_tree(
            group_id=valid_group_id,
            plant_id=valid_plant_id,
            as_of_date=as_of_date,
            allowed_plant_ids=active_principal.allowed_plant_ids,
        )


# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------

@router.get("/groups")
def list_groups(
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    with _handle_repo_errors():
        groups = repo.list_groups()
        if active_principal.allowed_plant_ids is not None:
            allowed_plants = repo.list_plants(allowed_plant_ids=active_principal.allowed_plant_ids)
            allowed_group_ids = {p["group_id"] for p in allowed_plants}
            groups = [g for g in groups if g["group_id"] in allowed_group_ids]
        return {"total": len(groups), "items": groups}


@router.post("/groups", status_code=201)
def create_group(
    payload: GroupCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    require_group_admin(active_principal)
    valid_group_id = validate_query_identifier(payload.group_id, "group_id")
    assert valid_group_id is not None
    with _handle_repo_errors():
        return repo.create_group(
            group_id=valid_group_id,
            group_name=payload.group_name,
            status=payload.status,
            actor=active_principal.subject,
        )


# ---------------------------------------------------------------------------
# Plants
# ---------------------------------------------------------------------------

@router.get("/plants")
def list_plants(
    group_id: str | None = Query(default=None),
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_group_id = validate_query_identifier(group_id, "group_id")
    with _handle_repo_errors():
        items = repo.list_plants(
            group_id=valid_group_id,
            allowed_plant_ids=active_principal.allowed_plant_ids,
        )
        return {"total": len(items), "items": items}


@router.post("/plants", status_code=201)
def create_plant(
    payload: PlantCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    require_group_admin(active_principal)
    valid_plant_id = validate_query_identifier(payload.plant_id, "plant_id")
    assert valid_plant_id is not None
    authorize_plant(active_principal, valid_plant_id)
    valid_group_id = validate_query_identifier(payload.group_id, "group_id")
    assert valid_group_id is not None
    valid_code = validate_query_identifier(payload.plant_code, "plant_code")
    with _handle_repo_errors(active_principal):
        return repo.create_plant(
            plant_id=valid_plant_id,
            group_id=valid_group_id,
            plant_code=valid_code,
            plant_name=payload.plant_name,
            region=payload.region,
            industry_type=payload.industry_type,
            timezone=payload.timezone,
            status=payload.status,
            actor=active_principal.subject,
        )


@router.patch("/plants/{plant_id}")
def update_plant(
    plant_id: str,
    payload: PlantUpdate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_plant_id = validate_query_identifier(plant_id, "plant_id")
    assert valid_plant_id is not None
    # Auth-before-existence: never reveal whether an unauthorized plant_id exists.
    authorize_plant(active_principal, valid_plant_id)
    with _handle_repo_errors():
        return repo.update_plant(
            valid_plant_id,
            **_patch_kwargs(payload),
            actor=active_principal.subject,
        )


# ---------------------------------------------------------------------------
# Workshops
# ---------------------------------------------------------------------------

@router.get("/workshops")
def list_workshops(
    plant_id: str | None = Query(default=None),
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_plant_id = validate_query_identifier(plant_id, "plant_id")
    if valid_plant_id is not None:
        authorize_plant(active_principal, valid_plant_id)
    with _handle_repo_errors():
        items = repo.list_workshops(
            plant_id=valid_plant_id,
            allowed_plant_ids=active_principal.allowed_plant_ids,
        )
        return {"total": len(items), "items": items}


@router.post("/workshops", status_code=201)
def create_workshop(
    payload: WorkshopCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_plant_id = validate_query_identifier(payload.plant_id, "plant_id")
    assert valid_plant_id is not None
    authorize_plant(active_principal, valid_plant_id)
    valid_ws_code = validate_query_identifier(payload.workshop_code, "workshop_code")
    assert valid_ws_code is not None
    valid_ws_id = validate_query_identifier(payload.workshop_id, "workshop_id")
    with _handle_repo_errors():
        return repo.create_workshop(
            plant_id=valid_plant_id,
            workshop_code=valid_ws_code,
            workshop_name=payload.workshop_name,
            process_type=payload.process_type,
            is_continuous=payload.is_continuous,
            output_unit=payload.output_unit,
            area_m2=payload.area_m2,
            manager=payload.manager,
            status=payload.status,
            workshop_id=valid_ws_id,
            actor=active_principal.subject,
        )


@router.patch("/workshops/{workshop_id}")
def update_workshop(
    workshop_id: str,
    payload: WorkshopUpdate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_ws_id = validate_query_identifier(workshop_id, "workshop_id")
    assert valid_ws_id is not None
    with _handle_repo_errors(active_principal):
        authorize_plant_entity(
            active_principal,
            repo.get_workshop(valid_ws_id),
            not_found_detail=f"车间不存在: {valid_ws_id}",
        )
        return repo.update_workshop(
            valid_ws_id,
            **_patch_kwargs(payload),
            actor=active_principal.subject,
        )


# ---------------------------------------------------------------------------
# Production Lines
# ---------------------------------------------------------------------------

@router.get("/lines")
def list_lines(
    plant_id: str | None = Query(default=None),
    workshop_id: str | None = Query(default=None),
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_plant_id = validate_query_identifier(plant_id, "plant_id")
    valid_ws_id = validate_query_identifier(workshop_id, "workshop_id")
    if valid_plant_id is not None:
        authorize_plant(active_principal, valid_plant_id)
    with _handle_repo_errors(active_principal):
        if valid_ws_id is not None and active_principal.allowed_plant_ids is not None:
            authorize_plant_entity(
                active_principal,
                repo.get_workshop(valid_ws_id),
                not_found_detail=f"车间不存在: {valid_ws_id}",
            )
        items = repo.list_lines(
            plant_id=valid_plant_id,
            workshop_id=valid_ws_id,
            allowed_plant_ids=active_principal.allowed_plant_ids,
        )
        return {"total": len(items), "items": items}


@router.post("/lines", status_code=201)
def create_line(
    payload: LineCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_plant_id = validate_query_identifier(payload.plant_id, "plant_id")
    assert valid_plant_id is not None
    authorize_plant(active_principal, valid_plant_id)
    valid_ws_id = validate_query_identifier(payload.workshop_id, "workshop_id")
    assert valid_ws_id is not None
    valid_line_code = validate_query_identifier(payload.line_code, "line_code")
    assert valid_line_code is not None
    valid_line_id = validate_query_identifier(payload.line_id, "line_id")
    with _handle_repo_errors(active_principal):
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=valid_plant_id,
            asset_type="workshop",
            asset_id=valid_ws_id,
        )
        return repo.create_line(
            plant_id=valid_plant_id,
            workshop_id=valid_ws_id,
            line_code=valid_line_code,
            line_name=payload.line_name,
            status=payload.status,
            line_id=valid_line_id,
            actor=active_principal.subject,
        )


@router.patch("/lines/{line_id}")
def update_line(
    line_id: str,
    payload: LineUpdate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_line_id = validate_query_identifier(line_id, "line_id")
    assert valid_line_id is not None
    valid_target_ws_id = validate_query_identifier(payload.workshop_id, "workshop_id")
    with _handle_repo_errors(active_principal):
        existing = authorize_plant_entity(
            active_principal,
            repo.get_line(valid_line_id),
            not_found_detail=f"产线不存在: {valid_line_id}",
        )
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=existing["plant_id"],
            asset_type="workshop",
            asset_id=valid_target_ws_id,
        )
        return repo.update_line(
            valid_line_id,
            **_patch_kwargs(payload),
            actor=active_principal.subject,
        )


# ---------------------------------------------------------------------------
# Equipment & Historical Assignments (SCD Type 2)
# ---------------------------------------------------------------------------

@router.get("/equipment")
def list_equipment(
    plant_id: str | None = Query(default=None),
    workshop_id: str | None = Query(default=None),
    as_of_date: date | None = Query(default=None, description="按历史日期查询设备归属 YYYY-MM-DD"),
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_plant_id = validate_query_identifier(plant_id, "plant_id")
    valid_ws_id = validate_query_identifier(workshop_id, "workshop_id")
    if valid_plant_id is not None:
        authorize_plant(active_principal, valid_plant_id)
    with _handle_repo_errors(active_principal):
        if valid_ws_id is not None and active_principal.allowed_plant_ids is not None:
            authorize_plant_entity(
                active_principal,
                repo.get_workshop(valid_ws_id),
                not_found_detail=f"车间不存在: {valid_ws_id}",
            )
        items = repo.list_equipment(
            plant_id=valid_plant_id,
            workshop_id=valid_ws_id,
            as_of_date=as_of_date,
            allowed_plant_ids=active_principal.allowed_plant_ids,
        )
        return {"total": len(items), "items": items}


@router.post("/equipment", status_code=201)
def create_equipment(
    payload: EquipmentCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_plant_id = validate_query_identifier(payload.plant_id, "plant_id")
    assert valid_plant_id is not None
    authorize_plant(active_principal, valid_plant_id)
    valid_code = validate_query_identifier(payload.equipment_code, "equipment_code")
    assert valid_code is not None
    valid_eq_id = validate_query_identifier(payload.equipment_id, "equipment_id")
    valid_ws_id = validate_query_identifier(payload.workshop_id, "workshop_id")
    valid_line_id = validate_query_identifier(payload.line_id, "line_id")
    with _handle_repo_errors(active_principal):
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=valid_plant_id,
            asset_type="workshop",
            asset_id=valid_ws_id,
        )
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=valid_plant_id,
            asset_type="line",
            asset_id=valid_line_id,
        )
        return repo.create_equipment(
            plant_id=valid_plant_id,
            equipment_code=valid_code,
            equipment_name=payload.equipment_name,
            equipment_type=payload.equipment_type,
            equipment_role=payload.equipment_role,
            rated_power_kw=payload.rated_power_kw,
            specs_json=payload.specs_json,
            status=payload.status,
            equipment_id=valid_eq_id,
            workshop_id=valid_ws_id,
            line_id=valid_line_id,
            effective_from=payload.effective_from,
            change_reason=payload.change_reason,
            actor=active_principal.subject,
        )


@router.patch("/equipment/{equipment_id}")
def update_equipment(
    equipment_id: str,
    payload: EquipmentUpdate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_eq_id = validate_query_identifier(equipment_id, "equipment_id")
    assert valid_eq_id is not None
    with _handle_repo_errors(active_principal):
        authorize_plant_entity(
            active_principal,
            repo.get_equipment(valid_eq_id),
            not_found_detail=f"设备不存在: {valid_eq_id}",
        )
        return repo.update_equipment(
            valid_eq_id,
            **_patch_kwargs(payload),
            actor=active_principal.subject,
        )


@router.get("/equipment/{equipment_id}/assignments")
def list_equipment_assignments(
    equipment_id: str,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_eq_id = validate_query_identifier(equipment_id, "equipment_id")
    assert valid_eq_id is not None
    with _handle_repo_errors(active_principal):
        authorize_plant_entity(
            active_principal,
            repo.get_equipment(valid_eq_id),
            not_found_detail=f"设备不存在: {valid_eq_id}",
        )
        items = repo.list_equipment_assignments(valid_eq_id)
        return {"total": len(items), "items": items}


@router.post("/equipment/{equipment_id}/assignments", status_code=201)
def create_equipment_assignment(
    equipment_id: str,
    payload: EquipmentAssignmentCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_eq_id = validate_query_identifier(equipment_id, "equipment_id")
    assert valid_eq_id is not None
    valid_ws_id = validate_query_identifier(payload.workshop_id, "workshop_id")
    assert valid_ws_id is not None
    valid_line_id = validate_query_identifier(payload.line_id, "line_id")
    with _handle_repo_errors(active_principal):
        existing = authorize_plant_entity(
            active_principal,
            repo.get_equipment(valid_eq_id),
            not_found_detail=f"设备不存在: {valid_eq_id}",
        )
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=existing["plant_id"],
            asset_type="workshop",
            asset_id=valid_ws_id,
        )
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=existing["plant_id"],
            asset_type="line",
            asset_id=valid_line_id,
        )
        return repo.assign_equipment(
            equipment_id=valid_eq_id,
            workshop_id=valid_ws_id,
            effective_from=payload.effective_from,
            line_id=valid_line_id,
            effective_to=payload.effective_to,
            change_reason=payload.change_reason,
            actor=active_principal.subject,
        )


# ---------------------------------------------------------------------------
# Meters & Historical Bindings (SCD Type 2)
# ---------------------------------------------------------------------------

@router.get("/meters")
def list_meters(
    plant_id: str | None = Query(default=None),
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_plant_id = validate_query_identifier(plant_id, "plant_id")
    if valid_plant_id is not None:
        authorize_plant(active_principal, valid_plant_id)
    with _handle_repo_errors(active_principal):
        items = repo.list_meters(
            plant_id=valid_plant_id,
            allowed_plant_ids=active_principal.allowed_plant_ids,
        )
        return {"total": len(items), "items": items}


@router.post("/meters", status_code=201)
def create_meter(
    payload: MeterCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_plant_id = validate_query_identifier(payload.plant_id, "plant_id")
    assert valid_plant_id is not None
    authorize_plant(active_principal, valid_plant_id)
    valid_energy = validate_query_identifier(payload.energy_code, "energy_code")
    assert valid_energy is not None
    valid_mcode = validate_query_identifier(payload.meter_code, "meter_code")
    assert valid_mcode is not None
    valid_mid = validate_query_identifier(payload.meter_id, "meter_id")
    valid_parent = validate_query_identifier(payload.parent_meter_id, "parent_meter_id")
    with _handle_repo_errors(active_principal):
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=valid_plant_id,
            asset_type="meter",
            asset_id=valid_parent,
        )
        return repo.create_meter(
            plant_id=valid_plant_id,
            energy_code=valid_energy,
            meter_code=valid_mcode,
            meter_name=payload.meter_name,
            meter_level=payload.meter_level,
            raw_unit=payload.raw_unit,
            canonical_unit=payload.canonical_unit,
            unit_conversion_factor=payload.unit_conversion_factor,
            multiplier=payload.multiplier,
            flow_direction=payload.flow_direction,
            parent_meter_id=valid_parent,
            is_submeter=payload.is_submeter,
            include_in_plant_total=payload.include_in_plant_total,
            status=payload.status,
            meter_id=valid_mid,
            actor=active_principal.subject,
        )


@router.patch("/meters/{meter_id}")
def update_meter(
    meter_id: str,
    payload: MeterUpdate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_mid = validate_query_identifier(meter_id, "meter_id")
    assert valid_mid is not None
    valid_parent = validate_query_identifier(payload.parent_meter_id, "parent_meter_id")
    with _handle_repo_errors(active_principal):
        existing = authorize_plant_entity(
            active_principal,
            repo.get_meter(valid_mid),
            not_found_detail=f"计量表不存在: {valid_mid}",
        )
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=existing["plant_id"],
            asset_type="meter",
            asset_id=valid_parent,
        )
        return repo.update_meter(
            valid_mid,
            **_patch_kwargs(payload),
            actor=active_principal.subject,
        )


@router.get("/meters/{meter_id}/bindings")
def list_meter_bindings(
    meter_id: str,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    valid_mid = validate_query_identifier(meter_id, "meter_id")
    assert valid_mid is not None
    with _handle_repo_errors(active_principal):
        authorize_plant_entity(
            active_principal,
            repo.get_meter(valid_mid),
            not_found_detail=f"计量表不存在: {valid_mid}",
        )
        items = repo.list_meter_bindings(valid_mid)
        return {"total": len(items), "items": items}


@router.post("/meters/{meter_id}/bindings", status_code=201)
def create_meter_binding(
    meter_id: str,
    payload: MeterBindingCreate,
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_mid = validate_query_identifier(meter_id, "meter_id")
    assert valid_mid is not None
    valid_aid = validate_query_identifier(payload.asset_id, "asset_id")
    assert valid_aid is not None
    with _handle_repo_errors(active_principal):
        existing = authorize_plant_entity(
            active_principal,
            repo.get_meter(valid_mid),
            not_found_detail=f"计量表不存在: {valid_mid}",
        )
        _require_same_plant_reference(
            active_principal,
            repo,
            target_plant_id=existing["plant_id"],
            asset_type=payload.asset_type,
            asset_id=valid_aid,
        )
        return repo.create_meter_binding(
            meter_id=valid_mid,
            asset_type=payload.asset_type,
            asset_id=valid_aid,
            effective_from=payload.effective_from,
            allocation_ratio=payload.allocation_ratio,
            effective_to=payload.effective_to,
            actor=active_principal.subject,
        )


@router.delete("/meters/{meter_id}/bindings/{binding_id}")
def delete_meter_binding(
    meter_id: str,
    binding_id: int,
    effective_to: date | None = Query(default=None, description="历史停用生效结束日期"),
    principal: Principal = Depends(get_current_principal),
    repo: AssetsRepository = Depends(get_assets_repo),
) -> dict[str, Any]:
    active_principal = resolve_principal(principal)
    require_writer(active_principal)
    valid_mid = validate_query_identifier(meter_id, "meter_id")
    assert valid_mid is not None
    with _handle_repo_errors(active_principal):
        authorize_plant_entity(
            active_principal,
            repo.get_meter(valid_mid),
            not_found_detail=f"计量表不存在: {valid_mid}",
        )
        try:
            return repo.deactivate_meter_binding(
                binding_id,
                meter_id=valid_mid,
                effective_to=effective_to,
                actor=active_principal.subject,
            )
        except AssetNotFoundError as exc:
            if active_principal.allowed_plant_ids is not None:
                raise HTTPException(
                    status_code=404,
                    detail=f"表计绑定记录不存在: {binding_id}",
                ) from exc
            raise
