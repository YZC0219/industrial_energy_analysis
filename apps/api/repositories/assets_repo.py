"""Parameterized MySQL repository for Phase 2 multi-plant asset hierarchy and meters.

Enforces core data governance invariants at the persistence boundary:
  1. Strict business-identifier validation and 100% parameterized SQL (%s).
  2. Same-plant boundary checks on every workshop/line/equipment/meter link.
  3. SCD Type 2 historical assignments (rel_equipment_assignment, rel_meter_asset)
     with atomic transitions and zero-overlap enforcement.
  4. Meter hierarchy acyclicity, submeter double-counting guard
     (is_submeter=1 => include_in_plant_total=0), and exact sweep-line
     allocation_ratio <= 1.0 enforcement across overlapping intervals.
  5. Transactional audit logging into asset_audit_log.
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable, Iterable, Iterator

import pymysql

from governance.semantic.mysql_source import connect as mysql_connect

_UNSET = object()

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_VALID_STATUS = frozenset({"active", "inactive"})
_VALID_EQUIPMENT_STATUS = frozenset({"active", "inactive", "retired"})
_VALID_METER_STATUS = frozenset({"active", "inactive", "retired"})
_VALID_METER_LEVELS = frozenset({"plant", "workshop", "line", "equipment"})
_VALID_FLOW_DIRECTIONS = frozenset({"consume", "generate", "export", "net"})
_VALID_ASSET_TYPES = frozenset({"plant", "workshop", "line", "equipment"})
_BOOL_FIELDS = frozenset({
    "is_continuous",
    "is_active",
    "is_submeter",
    "include_in_plant_total",
    "is_reliable_window",
})
_JSON_FIELDS = frozenset({"specs_json", "payload_json"})

_MAX_DATE = date(9999, 12, 31)
_ONE = Decimal("1.000000")

# Strict column whitelists for dynamic PATCH updates
_PLANT_UPDATE_COLS = frozenset({"plant_name", "region", "industry_type", "timezone", "status"})
_WORKSHOP_UPDATE_COLS = frozenset({
    "workshop_name", "process_type", "is_continuous", "output_unit", "area_m2", "manager", "status",
})
_LINE_UPDATE_COLS = frozenset({"workshop_id", "line_name", "status"})
_EQUIPMENT_UPDATE_COLS = frozenset({
    "equipment_name", "equipment_type", "equipment_role", "rated_power_kw", "specs_json", "status",
})
_METER_UPDATE_COLS = frozenset({
    "parent_meter_id", "meter_name", "meter_level", "raw_unit", "canonical_unit",
    "unit_conversion_factor", "multiplier", "flow_direction", "is_submeter",
    "include_in_plant_total", "status",
})


class AssetRepoError(ValueError):
    """Base error raised by the asset repository."""


class AssetNotFoundError(AssetRepoError):
    """Raised when a referenced asset entity does not exist."""


class AssetConflictError(AssetRepoError):
    """Raised on duplicate business keys or overlapping historical intervals."""


class AssetValidationError(AssetRepoError):
    """Raised when a domain/governance invariant is violated."""


def validate_identifier(value: str, field_name: str, *, max_len: int = 64) -> str:
    """Validate stable business identifiers and codes strictly."""
    if not isinstance(value, str) or not value or len(value) > max_len:
        raise AssetValidationError(f"{field_name} 必须为 1~{max_len} 字符的有效业务编码")
    if not _ID_PATTERN.fullmatch(value):
        raise AssetValidationError(f"{field_name} 包含非法字符: {value!r}")
    return value


def _validate_non_empty_text(value: str, field_name: str, *, max_len: int = 128) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AssetValidationError(f"{field_name} 不能为空")
    text = value.strip()
    if len(text) > max_len:
        raise AssetValidationError(f"{field_name} 长度不能超过 {max_len}")
    return text


def _to_date(value: date | datetime | str, field_name: str = "date") -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise AssetValidationError(f"{field_name} 必须是 YYYY-MM-DD 日期格式") from exc
        if parsed.isoformat() != value:
            raise AssetValidationError(f"{field_name} 必须是规范 YYYY-MM-DD 日期格式")
        return parsed
    raise AssetValidationError(f"{field_name} 类型无效")


def _to_decimal(value: Decimal | int | float | str, field_name: str) -> Decimal:
    try:
        dec = Decimal(str(value))
    except Exception as exc:
        raise AssetValidationError(f"{field_name} 必须是有效数值") from exc
    if not dec.is_finite():
        raise AssetValidationError(f"{field_name} 必须是有限数值")
    return dec


def _normalize_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out: dict[str, Any] = {}
    for key, val in row.items():
        if val is None:
            out[key] = None
        elif key in _BOOL_FIELDS:
            out[key] = bool(val)
        elif key in _JSON_FIELDS:
            if isinstance(val, (str, bytes, bytearray)):
                out[key] = json.loads(val)
            else:
                out[key] = val
        elif isinstance(val, Decimal):
            out[key] = float(val)
        elif isinstance(val, datetime):
            out[key] = val.isoformat()
        elif isinstance(val, date):
            out[key] = val.isoformat()
        else:
            out[key] = val
    return out


def _normalize_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def _serialize_json(payload: Any) -> str | None:
    if payload is None:
        return None
    return json.dumps(payload, ensure_ascii=False, default=str)


def _intervals_overlap(
    start_a: date, end_a: date | None, start_b: date, end_b: date | None
) -> bool:
    eff_end_a = end_a if end_a is not None else _MAX_DATE
    eff_end_b = end_b if end_b is not None else _MAX_DATE
    return start_a <= eff_end_b and start_b <= eff_end_a


def max_overlapping_allocation_ratio(
    intervals: Iterable[tuple[date, date | None, Decimal]],
) -> Decimal:
    """Compute peak simultaneous allocation_ratio across closed date intervals via sweep-line."""
    events: list[tuple[date, int, Decimal]] = []
    for start, end, ratio in intervals:
        events.append((start, 1, ratio))
        if end is not None and end < _MAX_DATE:
            events.append((end + timedelta(days=1), 0, -ratio))
    # Process removals (order=0) before additions (order=1) on the same day.
    events.sort(key=lambda item: (item[0], item[1]))
    running = Decimal("0")
    peak = Decimal("0")
    i = 0
    total_events = len(events)
    while i < total_events:
        day = events[i][0]
        while i < total_events and events[i][0] == day:
            running += events[i][2]
            i += 1
        if running > peak:
            peak = running
    return peak


def _handle_integrity_error(exc: pymysql.err.IntegrityError, context: str) -> None:
    errno = exc.args[0] if exc.args else None
    if errno == 1062:
        raise AssetConflictError(f"{context}: 唯一业务编码冲突") from exc
    if errno in (1451, 1452, 3819):
        raise AssetValidationError(f"{context}: 外键或约束校验失败") from exc
    raise AssetRepoError(f"{context}: 数据库完整性错误") from exc


def record_audit(
    conn,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: str,
    plant_id: str | None,
    payload: dict[str, Any] | None,
) -> None:
    """Insert an audit row within the caller's active transaction (does not commit)."""
    actor_clean = _validate_non_empty_text(actor or "system", "actor", max_len=64)
    action_clean = _validate_non_empty_text(action, "action", max_len=32)
    entity_type_clean = _validate_non_empty_text(entity_type, "entity_type", max_len=32)
    entity_id_clean = _validate_non_empty_text(entity_id, "entity_id", max_len=64)
    plant_clean = validate_identifier(plant_id, "plant_id", max_len=16) if plant_id is not None else None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO asset_audit_log "
            "(actor, action, entity_type, entity_id, plant_id, payload_json) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (
                actor_clean,
                action_clean,
                entity_type_clean,
                entity_id_clean,
                plant_clean,
                _serialize_json(payload),
            ),
        )


def _apply_plant_scope(
    clauses: list[str],
    params: list[Any],
    column: str,
    *,
    plant_id: str | None = None,
    allowed_plant_ids: Iterable[str] | None = None,
) -> bool:
    """Append parameterized plant scope filters. Returns False if scope is provably empty."""
    allowed_set: list[str] | None = None
    if allowed_plant_ids is not None:
        allowed_set = sorted({validate_identifier(p, "plant_id", max_len=16) for p in allowed_plant_ids})
        if not allowed_set:
            return False

    if plant_id is not None:
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        if allowed_set is not None and pid not in allowed_set:
            return False
        clauses.append(f"{column} = %s")
        params.append(pid)
        return True

    if allowed_set is not None:
        placeholders = ", ".join(["%s"] * len(allowed_set))
        clauses.append(f"{column} IN ({placeholders})")
        params.extend(allowed_set)
    return True


class AssetsRepository:
    """MySQL repository for multi-plant asset hierarchy, SCD2 assignments, and meters."""

    def __init__(self, connect_fn: Callable[[], Any] | None = None) -> None:
        self._connect_fn = connect_fn or (lambda: mysql_connect(dict_rows=True))

    @contextmanager
    def _read_conn(self) -> Iterator[Any]:
        conn = self._connect_fn()
        try:
            yield conn
        finally:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.close()

    @contextmanager
    def _write_conn(self) -> Iterator[Any]:
        conn = self._connect_fn()
        try:
            yield conn
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()

    @staticmethod
    def record_audit(
        conn,
        actor: str,
        action: str,
        entity_type: str,
        entity_id: str,
        plant_id: str | None,
        payload: dict[str, Any] | None,
    ) -> None:
        record_audit(conn, actor, action, entity_type, entity_id, plant_id, payload)

    # ------------------------------------------------------------------
    # Groups
    # ------------------------------------------------------------------

    def list_groups(self) -> list[dict[str, Any]]:
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT group_id, group_name, status, created_at "
                "FROM dim_group ORDER BY group_id"
            )
            return _normalize_rows(cur.fetchall())

    def create_group(
        self,
        *,
        group_id: str,
        group_name: str,
        status: str = "active",
        actor: str = "system",
    ) -> dict[str, Any]:
        gid = validate_identifier(group_id, "group_id", max_len=16)
        gname = _validate_non_empty_text(group_name, "group_name", max_len=128)
        if status not in _VALID_STATUS:
            raise AssetValidationError(f"无效集团状态: {status!r}")

        with self._write_conn() as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO dim_group (group_id, group_name, status) "
                        "VALUES (%s, %s, %s)",
                        (gid, gname, status),
                    )
                    record_audit(
                        conn, actor, "create", "group", gid, None,
                        {"group_id": gid, "group_name": gname, "status": status},
                    )
                    cur.execute(
                        "SELECT group_id, group_name, status, created_at "
                        "FROM dim_group WHERE group_id = %s",
                        (gid,),
                    )
                    row = _normalize_row(cur.fetchone())
            except pymysql.err.IntegrityError as exc:
                _handle_integrity_error(exc, f"创建集团 {gid}")
        assert row is not None
        return row

    # ------------------------------------------------------------------
    # Plants
    # ------------------------------------------------------------------

    def list_active_plant_ids(self) -> list[str]:
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT plant_id FROM dim_plant WHERE status = 'active' ORDER BY plant_id"
            )
            return [str(r["plant_id"]) for r in cur.fetchall()]

    def list_plants(
        self,
        group_id: str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if group_id is not None:
            clauses.append("group_id = %s")
            params.append(validate_identifier(group_id, "group_id", max_len=16))
        if not _apply_plant_scope(clauses, params, "plant_id", allowed_plant_ids=allowed_plant_ids):
            return []
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT plant_id, group_id, plant_code, plant_name, region, "
                "industry_type, timezone, status, created_at "
                f"FROM dim_plant {where} ORDER BY plant_id",
                tuple(params),
            )
            return _normalize_rows(cur.fetchall())

    def get_plant(self, plant_id: str) -> dict[str, Any] | None:
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT plant_id, group_id, plant_code, plant_name, region, "
                "industry_type, timezone, status, created_at "
                "FROM dim_plant WHERE plant_id = %s",
                (pid,),
            )
            return _normalize_row(cur.fetchone())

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
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        gid = validate_identifier(group_id, "group_id", max_len=16)
        pcode = validate_identifier(plant_code or pid, "plant_code", max_len=32)
        pname = _validate_non_empty_text(plant_name, "plant_name", max_len=128)
        tz = _validate_non_empty_text(timezone, "timezone", max_len=64)
        if status not in _VALID_STATUS:
            raise AssetValidationError(f"无效工厂状态: {status!r}")

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT group_id FROM dim_group WHERE group_id = %s", (gid,))
                if cur.fetchone() is None:
                    raise AssetNotFoundError(f"所属集团不存在: {gid}")
                try:
                    cur.execute(
                        "INSERT INTO dim_plant "
                        "(plant_id, group_id, plant_code, plant_name, region, industry_type, timezone, status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (pid, gid, pcode, pname, region, industry_type, tz, status),
                    )
                except pymysql.err.IntegrityError as exc:
                    _handle_integrity_error(exc, f"创建工厂 {pid}")
                record_audit(
                    conn, actor, "create", "plant", pid, pid,
                    {
                        "plant_id": pid, "group_id": gid, "plant_code": pcode,
                        "plant_name": pname, "region": region,
                        "industry_type": industry_type, "timezone": tz, "status": status,
                    },
                )
                cur.execute(
                    "SELECT plant_id, group_id, plant_code, plant_name, region, "
                    "industry_type, timezone, status, created_at "
                    "FROM dim_plant WHERE plant_id = %s",
                    (pid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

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
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        updates: dict[str, Any] = {}
        if plant_name is not None:
            updates["plant_name"] = _validate_non_empty_text(plant_name, "plant_name", max_len=128)
        if region is not _UNSET:
            updates["region"] = region
        if industry_type is not _UNSET:
            updates["industry_type"] = industry_type
        if timezone is not None:
            updates["timezone"] = _validate_non_empty_text(timezone, "timezone", max_len=64)
        if status is not None:
            if status not in _VALID_STATUS:
                raise AssetValidationError(f"无效工厂状态: {status!r}")
            updates["status"] = status

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT plant_id FROM dim_plant WHERE plant_id = %s FOR UPDATE", (pid,))
                if cur.fetchone() is None:
                    raise AssetNotFoundError(f"工厂不存在: {pid}")
                if updates:
                    assert set(updates) <= _PLANT_UPDATE_COLS
                    set_sql = ", ".join(f"`{col}` = %s" for col in updates)
                    cur.execute(
                        f"UPDATE dim_plant SET {set_sql} WHERE plant_id = %s",
                        (*updates.values(), pid),
                    )
                    record_audit(conn, actor, "update", "plant", pid, pid, updates)
                cur.execute(
                    "SELECT plant_id, group_id, plant_code, plant_name, region, "
                    "industry_type, timezone, status, created_at "
                    "FROM dim_plant WHERE plant_id = %s",
                    (pid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    # ------------------------------------------------------------------
    # Workshops
    # ------------------------------------------------------------------

    def list_workshops(
        self,
        plant_id: str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not _apply_plant_scope(
            clauses, params, "plant_id", plant_id=plant_id, allowed_plant_ids=allowed_plant_ids
        ):
            return []
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT workshop_id, plant_id, workshop_code, workshop_name, "
                "process_type, is_continuous, output_unit, area_m2, manager, status "
                f"FROM dim_workshop {where} ORDER BY plant_id, workshop_code",
                tuple(params),
            )
            return _normalize_rows(cur.fetchall())

    def get_workshop(self, workshop_id: str) -> dict[str, Any] | None:
        wid = validate_identifier(workshop_id, "workshop_id", max_len=32)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT workshop_id, plant_id, workshop_code, workshop_name, "
                "process_type, is_continuous, output_unit, area_m2, manager, status "
                "FROM dim_workshop WHERE workshop_id = %s",
                (wid,),
            )
            return _normalize_row(cur.fetchone())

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
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        wcode = validate_identifier(workshop_code, "workshop_code", max_len=8)
        wid = validate_identifier(workshop_id or f"{pid}-{wcode}", "workshop_id", max_len=32)
        wname = _validate_non_empty_text(workshop_name, "workshop_name", max_len=64)
        ptype = _validate_non_empty_text(process_type, "process_type", max_len=32)
        ounit = _validate_non_empty_text(output_unit, "output_unit", max_len=16)
        if status not in _VALID_STATUS:
            raise AssetValidationError(f"无效车间状态: {status!r}")
        area_val = _to_decimal(area_m2, "area_m2") if area_m2 is not None else None
        if area_val is not None and area_val < 0:
            raise AssetValidationError("area_m2 不能为负数")

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT plant_id FROM dim_plant WHERE plant_id = %s", (pid,))
                if cur.fetchone() is None:
                    raise AssetNotFoundError(f"所属工厂不存在: {pid}")
                try:
                    cur.execute(
                        "INSERT INTO dim_workshop "
                        "(workshop_id, plant_id, workshop_code, workshop_name, process_type, "
                        "is_continuous, output_unit, area_m2, manager, status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            wid, pid, wcode, wname, ptype,
                            1 if is_continuous else 0, ounit, area_val, manager, status,
                        ),
                    )
                except pymysql.err.IntegrityError as exc:
                    _handle_integrity_error(exc, f"创建车间 {wid}")
                record_audit(
                    conn, actor, "create", "workshop", wid, pid,
                    {
                        "workshop_id": wid, "plant_id": pid, "workshop_code": wcode,
                        "workshop_name": wname, "process_type": ptype,
                        "is_continuous": bool(is_continuous), "output_unit": ounit,
                        "area_m2": float(area_val) if area_val is not None else None,
                        "manager": manager, "status": status,
                    },
                )
                cur.execute(
                    "SELECT workshop_id, plant_id, workshop_code, workshop_name, "
                    "process_type, is_continuous, output_unit, area_m2, manager, status "
                    "FROM dim_workshop WHERE workshop_id = %s",
                    (wid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    def update_workshop(
        self,
        workshop_id: str,
        *,
        workshop_name: str | None = None,
        process_type: str | None = None,
        is_continuous: bool | None = None,
        output_unit: str | None = None,
        area_m2: float | None = _UNSET,  # type: ignore[assignment]
        manager: str | None = _UNSET,  # type: ignore[assignment]
        status: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        wid = validate_identifier(workshop_id, "workshop_id", max_len=32)
        updates: dict[str, Any] = {}
        if workshop_name is not None:
            updates["workshop_name"] = _validate_non_empty_text(workshop_name, "workshop_name", max_len=64)
        if process_type is not None:
            updates["process_type"] = _validate_non_empty_text(process_type, "process_type", max_len=32)
        if is_continuous is not None:
            updates["is_continuous"] = 1 if is_continuous else 0
        if output_unit is not None:
            updates["output_unit"] = _validate_non_empty_text(output_unit, "output_unit", max_len=16)
        if area_m2 is not _UNSET:
            if area_m2 is None:
                updates["area_m2"] = None
            else:
                area_val = _to_decimal(area_m2, "area_m2")
                if area_val < 0:
                    raise AssetValidationError("area_m2 不能为负数")
                updates["area_m2"] = area_val
        if manager is not _UNSET:
            updates["manager"] = manager
        if status is not None:
            if status not in _VALID_STATUS:
                raise AssetValidationError(f"无效车间状态: {status!r}")
            updates["status"] = status

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT workshop_id, plant_id FROM dim_workshop WHERE workshop_id = %s FOR UPDATE",
                    (wid,),
                )
                existing = cur.fetchone()
                if existing is None:
                    raise AssetNotFoundError(f"车间不存在: {wid}")
                if updates:
                    assert set(updates) <= _WORKSHOP_UPDATE_COLS
                    set_sql = ", ".join(f"`{col}` = %s" for col in updates)
                    cur.execute(
                        f"UPDATE dim_workshop SET {set_sql} WHERE workshop_id = %s",
                        (*updates.values(), wid),
                    )
                    record_audit(conn, actor, "update", "workshop", wid, existing["plant_id"], updates)
                cur.execute(
                    "SELECT workshop_id, plant_id, workshop_code, workshop_name, "
                    "process_type, is_continuous, output_unit, area_m2, manager, status "
                    "FROM dim_workshop WHERE workshop_id = %s",
                    (wid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    # ------------------------------------------------------------------
    # Production Lines
    # ------------------------------------------------------------------

    def list_lines(
        self,
        plant_id: str | None = None,
        workshop_id: str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not _apply_plant_scope(
            clauses, params, "plant_id", plant_id=plant_id, allowed_plant_ids=allowed_plant_ids
        ):
            return []
        if workshop_id is not None:
            clauses.append("workshop_id = %s")
            params.append(validate_identifier(workshop_id, "workshop_id", max_len=32))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT line_id, plant_id, workshop_id, line_code, line_name, status, created_at "
                f"FROM dim_line {where} ORDER BY plant_id, workshop_id, line_code",
                tuple(params),
            )
            return _normalize_rows(cur.fetchall())

    def get_line(self, line_id: str) -> dict[str, Any] | None:
        lid = validate_identifier(line_id, "line_id", max_len=64)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT line_id, plant_id, workshop_id, line_code, line_name, status, created_at "
                "FROM dim_line WHERE line_id = %s",
                (lid,),
            )
            return _normalize_row(cur.fetchone())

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
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        wid = validate_identifier(workshop_id, "workshop_id", max_len=32)
        lcode = validate_identifier(line_code, "line_code", max_len=32)
        lid = validate_identifier(line_id or f"{wid}-{lcode}", "line_id", max_len=64)
        lname = _validate_non_empty_text(line_name, "line_name", max_len=128)
        if status not in _VALID_STATUS:
            raise AssetValidationError(f"无效产线状态: {status!r}")

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT workshop_id, plant_id FROM dim_workshop WHERE workshop_id = %s",
                    (wid,),
                )
                ws = cur.fetchone()
                if ws is None:
                    raise AssetNotFoundError(f"所属车间不存在: {wid}")
                if ws["plant_id"] != pid:
                    raise AssetValidationError(
                        f"跨工厂关联被拒绝: 车间 {wid} 属于工厂 {ws['plant_id']}，而非 {pid}"
                    )
                try:
                    cur.execute(
                        "INSERT INTO dim_line "
                        "(line_id, plant_id, workshop_id, line_code, line_name, status) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (lid, pid, wid, lcode, lname, status),
                    )
                except pymysql.err.IntegrityError as exc:
                    _handle_integrity_error(exc, f"创建产线 {lid}")
                record_audit(
                    conn, actor, "create", "line", lid, pid,
                    {
                        "line_id": lid, "plant_id": pid, "workshop_id": wid,
                        "line_code": lcode, "line_name": lname, "status": status,
                    },
                )
                cur.execute(
                    "SELECT line_id, plant_id, workshop_id, line_code, line_name, status, created_at "
                    "FROM dim_line WHERE line_id = %s",
                    (lid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    def update_line(
        self,
        line_id: str,
        *,
        workshop_id: str | None = None,
        line_name: str | None = None,
        status: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        lid = validate_identifier(line_id, "line_id", max_len=64)
        updates: dict[str, Any] = {}
        if workshop_id is not None:
            updates["workshop_id"] = validate_identifier(workshop_id, "workshop_id", max_len=32)
        if line_name is not None:
            updates["line_name"] = _validate_non_empty_text(line_name, "line_name", max_len=128)
        if status is not None:
            if status not in _VALID_STATUS:
                raise AssetValidationError(f"无效产线状态: {status!r}")
            updates["status"] = status

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT line_id, plant_id, workshop_id FROM dim_line WHERE line_id = %s FOR UPDATE",
                    (lid,),
                )
                existing = cur.fetchone()
                if existing is None:
                    raise AssetNotFoundError(f"产线不存在: {lid}")
                if "workshop_id" in updates:
                    cur.execute(
                        "SELECT workshop_id, plant_id FROM dim_workshop WHERE workshop_id = %s",
                        (updates["workshop_id"],),
                    )
                    ws = cur.fetchone()
                    if ws is None:
                        raise AssetNotFoundError(f"目标车间不存在: {updates['workshop_id']}")
                    if ws["plant_id"] != existing["plant_id"]:
                        raise AssetValidationError(
                            f"跨工厂关联被拒绝: 产线 {lid} 属于 {existing['plant_id']}，"
                            f"目标车间 {updates['workshop_id']} 属于 {ws['plant_id']}"
                        )
                if updates:
                    assert set(updates) <= _LINE_UPDATE_COLS
                    set_sql = ", ".join(f"`{col}` = %s" for col in updates)
                    cur.execute(
                        f"UPDATE dim_line SET {set_sql} WHERE line_id = %s",
                        (*updates.values(), lid),
                    )
                    record_audit(conn, actor, "update", "line", lid, existing["plant_id"], updates)
                cur.execute(
                    "SELECT line_id, plant_id, workshop_id, line_code, line_name, status, created_at "
                    "FROM dim_line WHERE line_id = %s",
                    (lid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    # ------------------------------------------------------------------
    # Equipment & Historical Assignments (SCD Type 2)
    # ------------------------------------------------------------------

    def list_equipment(
        self,
        plant_id: str | None = None,
        workshop_id: str | None = None,
        as_of_date: date | str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        join_params: list[Any] = []

        if as_of_date is not None:
            ref_date = _to_date(as_of_date, "as_of_date")
            join_cond = (
                "a.equipment_id = e.equipment_id "
                "AND a.effective_from <= %s "
                "AND (a.effective_to IS NULL OR a.effective_to >= %s)"
            )
            join_params.extend([ref_date, ref_date])
        else:
            join_cond = (
                "a.equipment_id = e.equipment_id "
                "AND a.is_active = 1 AND a.effective_to IS NULL"
            )

        if not _apply_plant_scope(
            clauses, params, "e.plant_id", plant_id=plant_id, allowed_plant_ids=allowed_plant_ids
        ):
            return []

        join_type = "LEFT JOIN"
        if workshop_id is not None:
            wid = validate_identifier(workshop_id, "workshop_id", max_len=32)
            join_type = "INNER JOIN"
            clauses.append("a.workshop_id = %s")
            params.append(wid)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT e.equipment_id, e.plant_id, e.equipment_code, e.equipment_name, "
            "e.equipment_type, e.equipment_role, e.rated_power_kw, e.specs_json, "
            "e.status, e.created_at, a.workshop_id, a.line_id, "
            "a.effective_from, a.effective_to "
            "FROM dim_equipment e "
            f"{join_type} rel_equipment_assignment a ON {join_cond} "
            f"{where} "
            "ORDER BY e.plant_id, e.equipment_code"
        )
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(sql, tuple(join_params + params))
            return _normalize_rows(cur.fetchall())

    def get_equipment(self, equipment_id: str) -> dict[str, Any] | None:
        eid = validate_identifier(equipment_id, "equipment_id", max_len=64)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT e.equipment_id, e.plant_id, e.equipment_code, e.equipment_name, "
                "e.equipment_type, e.equipment_role, e.rated_power_kw, e.specs_json, "
                "e.status, e.created_at, a.workshop_id, a.line_id, "
                "a.effective_from, a.effective_to "
                "FROM dim_equipment e "
                "LEFT JOIN rel_equipment_assignment a "
                "  ON a.equipment_id = e.equipment_id "
                " AND a.is_active = 1 AND a.effective_to IS NULL "
                "WHERE e.equipment_id = %s",
                (eid,),
            )
            return _normalize_row(cur.fetchone())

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
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        ecode = validate_identifier(equipment_code, "equipment_code", max_len=64)
        eid = validate_identifier(equipment_id or f"{pid}-{ecode}", "equipment_id", max_len=64)
        ename = _validate_non_empty_text(equipment_name, "equipment_name", max_len=128)
        etype = _validate_non_empty_text(equipment_type, "equipment_type", max_len=64)
        erole = _validate_non_empty_text(equipment_role, "equipment_role", max_len=32)
        if status not in _VALID_EQUIPMENT_STATUS:
            raise AssetValidationError(f"无效设备状态: {status!r}")
        power_val = _to_decimal(rated_power_kw, "rated_power_kw") if rated_power_kw is not None else None
        if power_val is not None and power_val < 0:
            raise AssetValidationError("rated_power_kw 不能为负数")
        if line_id is not None and workshop_id is None:
            raise AssetValidationError("指定 line_id 时必须同时指定 workshop_id")

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT plant_id FROM dim_plant WHERE plant_id = %s", (pid,))
                if cur.fetchone() is None:
                    raise AssetNotFoundError(f"所属工厂不存在: {pid}")

                wid = None
                lid = None
                if workshop_id is not None:
                    wid = validate_identifier(workshop_id, "workshop_id", max_len=32)
                    cur.execute(
                        "SELECT workshop_id, plant_id FROM dim_workshop WHERE workshop_id = %s",
                        (wid,),
                    )
                    ws = cur.fetchone()
                    if ws is None:
                        raise AssetNotFoundError(f"所属车间不存在: {wid}")
                    if ws["plant_id"] != pid:
                        raise AssetValidationError(
                            f"跨工厂归属被拒绝: 车间 {wid} 属于 {ws['plant_id']}，而非 {pid}"
                        )
                    if line_id is not None:
                        lid = validate_identifier(line_id, "line_id", max_len=64)
                        cur.execute(
                            "SELECT line_id, plant_id, workshop_id FROM dim_line WHERE line_id = %s",
                            (lid,),
                        )
                        ln = cur.fetchone()
                        if ln is None:
                            raise AssetNotFoundError(f"所属产线不存在: {lid}")
                        if ln["plant_id"] != pid or ln["workshop_id"] != wid:
                            raise AssetValidationError("产线不属于目标工厂/车间")

                try:
                    cur.execute(
                        "INSERT INTO dim_equipment "
                        "(equipment_id, plant_id, equipment_code, equipment_name, "
                        "equipment_type, equipment_role, rated_power_kw, specs_json, status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            eid, pid, ecode, ename, etype, erole,
                            power_val, _serialize_json(specs_json), status,
                        ),
                    )
                    if wid is not None:
                        eff_date = _to_date(effective_from, "effective_from") if effective_from is not None else date.today()
                        cur.execute(
                            "INSERT INTO rel_equipment_assignment "
                            "(plant_id, equipment_id, workshop_id, line_id, "
                            "effective_from, effective_to, is_active, change_reason) "
                            "VALUES (%s, %s, %s, %s, %s, NULL, 1, %s)",
                            (pid, eid, wid, lid, eff_date, change_reason),
                        )
                except pymysql.err.IntegrityError as exc:
                    _handle_integrity_error(exc, f"创建设备 {eid}")

                record_audit(
                    conn, actor, "create", "equipment", eid, pid,
                    {
                        "equipment_id": eid, "plant_id": pid, "equipment_code": ecode,
                        "equipment_name": ename, "equipment_type": etype,
                        "equipment_role": erole,
                        "rated_power_kw": float(power_val) if power_val is not None else None,
                        "workshop_id": wid, "line_id": lid, "status": status,
                    },
                )
                cur.execute(
                    "SELECT e.equipment_id, e.plant_id, e.equipment_code, e.equipment_name, "
                    "e.equipment_type, e.equipment_role, e.rated_power_kw, e.specs_json, "
                    "e.status, e.created_at, a.workshop_id, a.line_id, "
                    "a.effective_from, a.effective_to "
                    "FROM dim_equipment e "
                    "LEFT JOIN rel_equipment_assignment a "
                    "  ON a.equipment_id = e.equipment_id "
                    " AND a.is_active = 1 AND a.effective_to IS NULL "
                    "WHERE e.equipment_id = %s",
                    (eid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    def update_equipment(
        self,
        equipment_id: str,
        *,
        equipment_name: str | None = None,
        equipment_type: str | None = None,
        equipment_role: str | None = None,
        rated_power_kw: float | None = _UNSET,  # type: ignore[assignment]
        specs_json: dict[str, Any] | None = _UNSET,  # type: ignore[assignment]
        status: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        eid = validate_identifier(equipment_id, "equipment_id", max_len=64)
        updates: dict[str, Any] = {}
        audit_payload: dict[str, Any] = {}
        if equipment_name is not None:
            updates["equipment_name"] = _validate_non_empty_text(equipment_name, "equipment_name", max_len=128)
            audit_payload["equipment_name"] = updates["equipment_name"]
        if equipment_type is not None:
            updates["equipment_type"] = _validate_non_empty_text(equipment_type, "equipment_type", max_len=64)
            audit_payload["equipment_type"] = updates["equipment_type"]
        if equipment_role is not None:
            updates["equipment_role"] = _validate_non_empty_text(equipment_role, "equipment_role", max_len=32)
            audit_payload["equipment_role"] = updates["equipment_role"]
        if rated_power_kw is not _UNSET:
            if rated_power_kw is None:
                updates["rated_power_kw"] = None
                audit_payload["rated_power_kw"] = None
            else:
                power_val = _to_decimal(rated_power_kw, "rated_power_kw")
                if power_val < 0:
                    raise AssetValidationError("rated_power_kw 不能为负数")
                updates["rated_power_kw"] = power_val
                audit_payload["rated_power_kw"] = float(power_val)
        if specs_json is not _UNSET:
            updates["specs_json"] = _serialize_json(specs_json)
            audit_payload["specs_json"] = specs_json
        if status is not None:
            if status not in _VALID_EQUIPMENT_STATUS:
                raise AssetValidationError(f"无效设备状态: {status!r}")
            updates["status"] = status
            audit_payload["status"] = status

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT equipment_id, plant_id FROM dim_equipment WHERE equipment_id = %s FOR UPDATE",
                    (eid,),
                )
                existing = cur.fetchone()
                if existing is None:
                    raise AssetNotFoundError(f"设备不存在: {eid}")
                if updates:
                    assert set(updates) <= _EQUIPMENT_UPDATE_COLS
                    set_sql = ", ".join(f"`{col}` = %s" for col in updates)
                    cur.execute(
                        f"UPDATE dim_equipment SET {set_sql} WHERE equipment_id = %s",
                        (*updates.values(), eid),
                    )
                    record_audit(conn, actor, "update", "equipment", eid, existing["plant_id"], audit_payload)
                cur.execute(
                    "SELECT e.equipment_id, e.plant_id, e.equipment_code, e.equipment_name, "
                    "e.equipment_type, e.equipment_role, e.rated_power_kw, e.specs_json, "
                    "e.status, e.created_at, a.workshop_id, a.line_id, "
                    "a.effective_from, a.effective_to "
                    "FROM dim_equipment e "
                    "LEFT JOIN rel_equipment_assignment a "
                    "  ON a.equipment_id = e.equipment_id "
                    " AND a.is_active = 1 AND a.effective_to IS NULL "
                    "WHERE e.equipment_id = %s",
                    (eid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    def list_equipment_assignments(self, equipment_id: str) -> list[dict[str, Any]]:
        eid = validate_identifier(equipment_id, "equipment_id", max_len=64)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT equipment_id FROM dim_equipment WHERE equipment_id = %s", (eid,))
            if cur.fetchone() is None:
                raise AssetNotFoundError(f"设备不存在: {eid}")
            cur.execute(
                "SELECT id, plant_id, equipment_id, workshop_id, line_id, "
                "effective_from, effective_to, is_active, change_reason, created_at "
                "FROM rel_equipment_assignment "
                "WHERE equipment_id = %s ORDER BY effective_from ASC, id ASC",
                (eid,),
            )
            return _normalize_rows(cur.fetchall())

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
        """Atomically record a new workshop/line assignment for an equipment (SCD Type 2)."""
        eid = validate_identifier(equipment_id, "equipment_id", max_len=64)
        wid = validate_identifier(workshop_id, "workshop_id", max_len=32)
        lid = validate_identifier(line_id, "line_id", max_len=64) if line_id is not None else None
        eff_from = _to_date(effective_from, "effective_from")
        eff_to = _to_date(effective_to, "effective_to") if effective_to is not None else None
        if eff_to is not None and eff_to < eff_from:
            raise AssetValidationError("effective_to 不能早于 effective_from")

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT equipment_id, plant_id FROM dim_equipment WHERE equipment_id = %s FOR UPDATE",
                    (eid,),
                )
                eq = cur.fetchone()
                if eq is None:
                    raise AssetNotFoundError(f"设备不存在: {eid}")
                plant_id = eq["plant_id"]

                cur.execute(
                    "SELECT workshop_id, plant_id FROM dim_workshop WHERE workshop_id = %s",
                    (wid,),
                )
                ws = cur.fetchone()
                if ws is None:
                    raise AssetNotFoundError(f"目标车间不存在: {wid}")
                if ws["plant_id"] != plant_id:
                    raise AssetValidationError(
                        f"跨工厂调拨被拒绝: 设备 {eid} 属于 {plant_id}，车间 {wid} 属于 {ws['plant_id']}"
                    )

                if lid is not None:
                    cur.execute(
                        "SELECT line_id, plant_id, workshop_id FROM dim_line WHERE line_id = %s",
                        (lid,),
                    )
                    ln = cur.fetchone()
                    if ln is None:
                        raise AssetNotFoundError(f"目标产线不存在: {lid}")
                    if ln["plant_id"] != plant_id:
                        raise AssetValidationError(
                            f"跨工厂调拨被拒绝: 产线 {lid} 属于 {ln['plant_id']}，而非 {plant_id}"
                        )
                    if ln["workshop_id"] != wid:
                        raise AssetValidationError(
                            f"产线 {lid} 归属车间为 {ln['workshop_id']}，与目标车间 {wid} 不一致"
                        )

                cur.execute(
                    "SELECT id, workshop_id, line_id, effective_from, effective_to, is_active "
                    "FROM rel_equipment_assignment "
                    "WHERE equipment_id = %s ORDER BY effective_from ASC, id ASC FOR UPDATE",
                    (eid,),
                )
                existing_rows = cur.fetchall()

                to_close_id: int | None = None
                for row in existing_rows:
                    row_from = _to_date(row["effective_from"], "effective_from")
                    row_to = _to_date(row["effective_to"], "effective_to") if row["effective_to"] is not None else None
                    if row["is_active"] and row_to is None and row_from < eff_from and eff_to is None:
                        # Standard forward relocation: auto-close current active assignment at eff_from - 1 day.
                        to_close_id = int(row["id"])
                        continue
                    if _intervals_overlap(row_from, row_to, eff_from, eff_to):
                        raise AssetConflictError(
                            f"设备 {eid} 在区间 [{eff_from}, {eff_to or '∞'}] 与既有归属 "
                            f"[{row_from}, {row_to or '∞'}] 重叠"
                        )

                closed_end = eff_from - timedelta(days=1)
                if to_close_id is not None:
                    cur.execute(
                        "UPDATE rel_equipment_assignment "
                        "SET effective_to = %s, is_active = 0 "
                        "WHERE id = %s",
                        (closed_end, to_close_id),
                    )

                new_is_active = 1 if eff_to is None else 0
                try:
                    cur.execute(
                        "INSERT INTO rel_equipment_assignment "
                        "(plant_id, equipment_id, workshop_id, line_id, "
                        "effective_from, effective_to, is_active, change_reason) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (plant_id, eid, wid, lid, eff_from, eff_to, new_is_active, change_reason),
                    )
                    new_id = cur.lastrowid
                except pymysql.err.IntegrityError as exc:
                    _handle_integrity_error(exc, f"变更设备 {eid} 归属")

                record_audit(
                    conn, actor, "assign", "equipment", eid, plant_id,
                    {
                        "assignment_id": new_id,
                        "workshop_id": wid,
                        "line_id": lid,
                        "effective_from": eff_from.isoformat(),
                        "effective_to": eff_to.isoformat() if eff_to else None,
                        "closed_assignment_id": to_close_id,
                        "change_reason": change_reason,
                    },
                )
                cur.execute(
                    "SELECT id, plant_id, equipment_id, workshop_id, line_id, "
                    "effective_from, effective_to, is_active, change_reason, created_at "
                    "FROM rel_equipment_assignment WHERE id = %s",
                    (new_id,),
                )
                result = _normalize_row(cur.fetchone())
        assert result is not None
        return result

    # ------------------------------------------------------------------
    # Meters & Meter-Asset Bindings
    # ------------------------------------------------------------------

    def list_meters(
        self,
        plant_id: str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not _apply_plant_scope(
            clauses, params, "plant_id", plant_id=plant_id, allowed_plant_ids=allowed_plant_ids
        ):
            return []
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT meter_id, plant_id, energy_code, parent_meter_id, meter_code, "
                "meter_name, meter_level, raw_unit, canonical_unit, unit_conversion_factor, "
                "multiplier, flow_direction, is_submeter, include_in_plant_total, status, created_at "
                f"FROM dim_meter {where} ORDER BY plant_id, meter_code",
                tuple(params),
            )
            return _normalize_rows(cur.fetchall())

    def get_meter(self, meter_id: str) -> dict[str, Any] | None:
        mid = validate_identifier(meter_id, "meter_id", max_len=64)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT meter_id, plant_id, energy_code, parent_meter_id, meter_code, "
                "meter_name, meter_level, raw_unit, canonical_unit, unit_conversion_factor, "
                "multiplier, flow_direction, is_submeter, include_in_plant_total, status, created_at "
                "FROM dim_meter WHERE meter_id = %s",
                (mid,),
            )
            return _normalize_row(cur.fetchone())

    @staticmethod
    def _validate_meter_invariants(
        cur,
        *,
        meter_id: str,
        plant_id: str,
        energy_code: str,
        parent_meter_id: str | None,
        meter_level: str,
        unit_conversion_factor: Decimal,
        multiplier: Decimal,
        flow_direction: str,
        is_submeter: bool,
        include_in_plant_total: bool,
        status: str,
    ) -> None:
        if meter_level not in _VALID_METER_LEVELS:
            raise AssetValidationError(f"无效表计层级 meter_level: {meter_level!r}")
        if flow_direction not in _VALID_FLOW_DIRECTIONS:
            raise AssetValidationError(f"无效计量方向 flow_direction: {flow_direction!r}")
        if status not in _VALID_METER_STATUS:
            raise AssetValidationError(f"无效表计状态: {status!r}")
        if unit_conversion_factor <= 0:
            raise AssetValidationError("unit_conversion_factor 必须大于 0")
        if multiplier <= 0:
            raise AssetValidationError("multiplier 必须大于 0")
        if is_submeter and include_in_plant_total:
            raise AssetValidationError("分表(is_submeter=1)禁止设置 include_in_plant_total=1，以防全厂重复累加")

        cur.execute("SELECT energy_code FROM dim_energy_type WHERE energy_code = %s", (energy_code,))
        if cur.fetchone() is None:
            raise AssetValidationError(f"未知能源品种编码: {energy_code}")

        if parent_meter_id is not None:
            if parent_meter_id == meter_id:
                raise AssetValidationError(f"表计拓扑成环: {meter_id} 不能以自身为母表")
            visited = {meter_id}
            current: str | None = parent_meter_id
            depth = 0
            while current is not None:
                if current in visited:
                    raise AssetValidationError(f"表计拓扑检测到环路: {meter_id} -> {parent_meter_id}")
                visited.add(current)
                cur.execute(
                    "SELECT meter_id, plant_id, parent_meter_id FROM dim_meter WHERE meter_id = %s",
                    (current,),
                )
                parent_row = cur.fetchone()
                if parent_row is None:
                    raise AssetNotFoundError(f"上级母表不存在: {current}")
                if depth == 0 and parent_row["plant_id"] != plant_id:
                    raise AssetValidationError(
                        f"跨工厂母表被拒绝: 表计 {meter_id} 属于 {plant_id}，"
                        f"母表 {current} 属于 {parent_row['plant_id']}"
                    )
                current = parent_row["parent_meter_id"]
                depth += 1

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
        unit_conversion_factor: float | Decimal = 1.0,
        multiplier: float | Decimal = 1.0,
        flow_direction: str = "consume",
        parent_meter_id: str | None = None,
        is_submeter: bool = False,
        include_in_plant_total: bool | None = None,
        status: str = "active",
        meter_id: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        pid = validate_identifier(plant_id, "plant_id", max_len=16)
        ecode = validate_identifier(energy_code, "energy_code", max_len=8)
        mcode = validate_identifier(meter_code, "meter_code", max_len=64)
        mid = validate_identifier(meter_id or f"{pid}-{mcode}", "meter_id", max_len=64)
        mname = _validate_non_empty_text(meter_name, "meter_name", max_len=128)
        runit = _validate_non_empty_text(raw_unit, "raw_unit", max_len=16)
        cunit = _validate_non_empty_text(canonical_unit, "canonical_unit", max_len=16)
        ucf = _to_decimal(unit_conversion_factor, "unit_conversion_factor")
        mult = _to_decimal(multiplier, "multiplier")
        pmid = validate_identifier(parent_meter_id, "parent_meter_id", max_len=64) if parent_meter_id else None
        inc_total = (not bool(is_submeter)) if include_in_plant_total is None else bool(include_in_plant_total)

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT plant_id FROM dim_plant WHERE plant_id = %s", (pid,))
                if cur.fetchone() is None:
                    raise AssetNotFoundError(f"所属工厂不存在: {pid}")
                self._validate_meter_invariants(
                    cur,
                    meter_id=mid,
                    plant_id=pid,
                    energy_code=ecode,
                    parent_meter_id=pmid,
                    meter_level=meter_level,
                    unit_conversion_factor=ucf,
                    multiplier=mult,
                    flow_direction=flow_direction,
                    is_submeter=bool(is_submeter),
                    include_in_plant_total=inc_total,
                    status=status,
                )
                try:
                    cur.execute(
                        "INSERT INTO dim_meter "
                        "(meter_id, plant_id, energy_code, parent_meter_id, meter_code, meter_name, "
                        "meter_level, raw_unit, canonical_unit, unit_conversion_factor, multiplier, "
                        "flow_direction, is_submeter, include_in_plant_total, status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            mid, pid, ecode, pmid, mcode, mname, meter_level,
                            runit, cunit, ucf, mult, flow_direction,
                            1 if is_submeter else 0, 1 if inc_total else 0, status,
                        ),
                    )
                except pymysql.err.IntegrityError as exc:
                    _handle_integrity_error(exc, f"创建计量表 {mid}")
                record_audit(
                    conn, actor, "create", "meter", mid, pid,
                    {
                        "meter_id": mid, "plant_id": pid, "energy_code": ecode,
                        "parent_meter_id": pmid, "meter_code": mcode, "meter_name": mname,
                        "meter_level": meter_level, "is_submeter": bool(is_submeter),
                        "include_in_plant_total": inc_total, "flow_direction": flow_direction,
                    },
                )
                cur.execute(
                    "SELECT meter_id, plant_id, energy_code, parent_meter_id, meter_code, "
                    "meter_name, meter_level, raw_unit, canonical_unit, unit_conversion_factor, "
                    "multiplier, flow_direction, is_submeter, include_in_plant_total, status, created_at "
                    "FROM dim_meter WHERE meter_id = %s",
                    (mid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    def update_meter(
        self,
        meter_id: str,
        *,
        parent_meter_id: str | None = _UNSET,  # type: ignore[assignment]
        meter_name: str | None = None,
        meter_level: str | None = None,
        raw_unit: str | None = None,
        canonical_unit: str | None = None,
        unit_conversion_factor: float | Decimal | None = None,
        multiplier: float | Decimal | None = None,
        flow_direction: str | None = None,
        is_submeter: bool | None = None,
        include_in_plant_total: bool | None = None,
        status: str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        mid = validate_identifier(meter_id, "meter_id", max_len=64)

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT meter_id, plant_id, energy_code, parent_meter_id, meter_name, "
                    "meter_level, raw_unit, canonical_unit, unit_conversion_factor, multiplier, "
                    "flow_direction, is_submeter, include_in_plant_total, status "
                    "FROM dim_meter WHERE meter_id = %s FOR UPDATE",
                    (mid,),
                )
                existing = cur.fetchone()
                if existing is None:
                    raise AssetNotFoundError(f"计量表不存在: {mid}")

                updates: dict[str, Any] = {}
                if parent_meter_id is not _UNSET:
                    updates["parent_meter_id"] = (
                        validate_identifier(parent_meter_id, "parent_meter_id", max_len=64)
                        if parent_meter_id is not None else None
                    )
                if meter_name is not None:
                    updates["meter_name"] = _validate_non_empty_text(meter_name, "meter_name", max_len=128)
                if meter_level is not None:
                    updates["meter_level"] = meter_level
                if raw_unit is not None:
                    updates["raw_unit"] = _validate_non_empty_text(raw_unit, "raw_unit", max_len=16)
                if canonical_unit is not None:
                    updates["canonical_unit"] = _validate_non_empty_text(canonical_unit, "canonical_unit", max_len=16)
                if unit_conversion_factor is not None:
                    updates["unit_conversion_factor"] = _to_decimal(unit_conversion_factor, "unit_conversion_factor")
                if multiplier is not None:
                    updates["multiplier"] = _to_decimal(multiplier, "multiplier")
                if flow_direction is not None:
                    updates["flow_direction"] = flow_direction
                if is_submeter is not None:
                    updates["is_submeter"] = 1 if is_submeter else 0
                if include_in_plant_total is not None:
                    updates["include_in_plant_total"] = 1 if include_in_plant_total else 0
                if status is not None:
                    updates["status"] = status

                eff_parent = updates["parent_meter_id"] if "parent_meter_id" in updates else existing["parent_meter_id"]
                eff_level = updates.get("meter_level", existing["meter_level"])
                eff_ucf = _to_decimal(updates.get("unit_conversion_factor", existing["unit_conversion_factor"]), "unit_conversion_factor")
                eff_mult = _to_decimal(updates.get("multiplier", existing["multiplier"]), "multiplier")
                eff_flow = updates.get("flow_direction", existing["flow_direction"])
                eff_sub = bool(updates.get("is_submeter", existing["is_submeter"]))
                eff_inc = bool(updates.get("include_in_plant_total", existing["include_in_plant_total"]))
                eff_status = updates.get("status", existing["status"])

                self._validate_meter_invariants(
                    cur,
                    meter_id=mid,
                    plant_id=existing["plant_id"],
                    energy_code=existing["energy_code"],
                    parent_meter_id=eff_parent,
                    meter_level=eff_level,
                    unit_conversion_factor=eff_ucf,
                    multiplier=eff_mult,
                    flow_direction=eff_flow,
                    is_submeter=eff_sub,
                    include_in_plant_total=eff_inc,
                    status=eff_status,
                )

                if updates:
                    assert set(updates) <= _METER_UPDATE_COLS
                    set_sql = ", ".join(f"`{col}` = %s" for col in updates)
                    cur.execute(
                        f"UPDATE dim_meter SET {set_sql} WHERE meter_id = %s",
                        (*updates.values(), mid),
                    )
                    record_audit(conn, actor, "update", "meter", mid, existing["plant_id"], updates)

                cur.execute(
                    "SELECT meter_id, plant_id, energy_code, parent_meter_id, meter_code, "
                    "meter_name, meter_level, raw_unit, canonical_unit, unit_conversion_factor, "
                    "multiplier, flow_direction, is_submeter, include_in_plant_total, status, created_at "
                    "FROM dim_meter WHERE meter_id = %s",
                    (mid,),
                )
                row = _normalize_row(cur.fetchone())
        assert row is not None
        return row

    def list_meter_bindings(self, meter_id: str) -> list[dict[str, Any]]:
        mid = validate_identifier(meter_id, "meter_id", max_len=64)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT meter_id FROM dim_meter WHERE meter_id = %s", (mid,))
            if cur.fetchone() is None:
                raise AssetNotFoundError(f"计量表不存在: {mid}")
            cur.execute(
                "SELECT id, plant_id, meter_id, asset_type, asset_id, allocation_ratio, "
                "effective_from, effective_to, is_active, created_at "
                "FROM rel_meter_asset WHERE meter_id = %s "
                "ORDER BY effective_from ASC, id ASC",
                (mid,),
            )
            return _normalize_rows(cur.fetchall())

    @staticmethod
    def _lookup_asset_plant(cur, asset_type: str, asset_id: str) -> str | None:
        if asset_type == "plant":
            cur.execute("SELECT plant_id FROM dim_plant WHERE plant_id = %s", (asset_id,))
        elif asset_type == "workshop":
            cur.execute("SELECT plant_id FROM dim_workshop WHERE workshop_id = %s", (asset_id,))
        elif asset_type == "line":
            cur.execute("SELECT plant_id FROM dim_line WHERE line_id = %s", (asset_id,))
        elif asset_type == "equipment":
            cur.execute("SELECT plant_id FROM dim_equipment WHERE equipment_id = %s", (asset_id,))
        else:
            raise AssetValidationError(f"无效绑定资产类型: {asset_type!r}")
        row = cur.fetchone()
        return str(row["plant_id"]) if row else None

    def create_meter_binding(
        self,
        *,
        meter_id: str,
        asset_type: str,
        asset_id: str,
        effective_from: date | str,
        allocation_ratio: float | Decimal = 1.0,
        effective_to: date | str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        mid = validate_identifier(meter_id, "meter_id", max_len=64)
        if asset_type not in _VALID_ASSET_TYPES:
            raise AssetValidationError(f"无效绑定资产类型: {asset_type!r}")
        aid = validate_identifier(asset_id, "asset_id", max_len=64)
        ratio = _to_decimal(allocation_ratio, "allocation_ratio")
        if ratio <= 0 or ratio > _ONE:
            raise AssetValidationError("allocation_ratio 必须在 (0, 1] 范围内")
        eff_from = _to_date(effective_from, "effective_from")
        eff_to = _to_date(effective_to, "effective_to") if effective_to is not None else None
        if eff_to is not None and eff_to < eff_from:
            raise AssetValidationError("effective_to 不能早于 effective_from")

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT meter_id, plant_id FROM dim_meter WHERE meter_id = %s FOR UPDATE",
                    (mid,),
                )
                meter = cur.fetchone()
                if meter is None:
                    raise AssetNotFoundError(f"计量表不存在: {mid}")
                plant_id = meter["plant_id"]

                target_plant = self._lookup_asset_plant(cur, asset_type, aid)
                if target_plant is None:
                    raise AssetNotFoundError(f"绑定目标资产不存在: {asset_type}:{aid}")
                if target_plant != plant_id:
                    raise AssetValidationError(
                        f"跨工厂表计绑定被拒绝: 表计 {mid} 属于 {plant_id}，"
                        f"目标 {asset_type}:{aid} 属于 {target_plant}"
                    )

                cur.execute(
                    "SELECT id, asset_type, asset_id, allocation_ratio, "
                    "effective_from, effective_to, is_active "
                    "FROM rel_meter_asset WHERE meter_id = %s FOR UPDATE",
                    (mid,),
                )
                existing_bindings = cur.fetchall()
                overlapping_intervals: list[tuple[date, date | None, Decimal]] = [
                    (eff_from, eff_to, ratio)
                ]
                for row in existing_bindings:
                    row_from = _to_date(row["effective_from"], "effective_from")
                    row_to = _to_date(row["effective_to"], "effective_to") if row["effective_to"] is not None else None
                    if not _intervals_overlap(row_from, row_to, eff_from, eff_to):
                        continue
                    if row["asset_type"] == asset_type and row["asset_id"] == aid:
                        raise AssetConflictError(
                            f"表计 {mid} 与 {asset_type}:{aid} 在重叠日期区间内已存在绑定"
                        )
                    overlapping_intervals.append(
                        (row_from, row_to, _to_decimal(row["allocation_ratio"], "allocation_ratio"))
                    )

                peak_ratio = max_overlapping_allocation_ratio(overlapping_intervals)
                if peak_ratio > _ONE:
                    raise AssetValidationError(
                        f"表计 {mid} 在重叠生效区间内的分摊比例之和超过 1.0 (峰值={peak_ratio})"
                    )

                new_is_active = 1 if (eff_to is None or eff_to >= date.today()) else 0
                try:
                    cur.execute(
                        "INSERT INTO rel_meter_asset "
                        "(plant_id, meter_id, asset_type, asset_id, allocation_ratio, "
                        "effective_from, effective_to, is_active) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (plant_id, mid, asset_type, aid, ratio, eff_from, eff_to, new_is_active),
                    )
                    new_id = cur.lastrowid
                except pymysql.err.IntegrityError as exc:
                    _handle_integrity_error(exc, f"创建表计绑定 {mid} -> {aid}")

                record_audit(
                    conn, actor, "bind", "meter", mid, plant_id,
                    {
                        "binding_id": new_id,
                        "asset_type": asset_type,
                        "asset_id": aid,
                        "allocation_ratio": float(ratio),
                        "effective_from": eff_from.isoformat(),
                        "effective_to": eff_to.isoformat() if eff_to else None,
                    },
                )
                cur.execute(
                    "SELECT id, plant_id, meter_id, asset_type, asset_id, allocation_ratio, "
                    "effective_from, effective_to, is_active, created_at "
                    "FROM rel_meter_asset WHERE id = %s",
                    (new_id,),
                )
                result = _normalize_row(cur.fetchone())
        assert result is not None
        return result

    def deactivate_meter_binding(
        self,
        binding_id: int,
        *,
        meter_id: str | None = None,
        effective_to: date | str | None = None,
        actor: str = "system",
    ) -> dict[str, Any]:
        if not isinstance(binding_id, int) or binding_id <= 0:
            raise AssetValidationError("binding_id 必须是正整数")
        mid_check = validate_identifier(meter_id, "meter_id", max_len=64) if meter_id is not None else None

        with self._write_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, plant_id, meter_id, asset_type, asset_id, "
                    "effective_from, effective_to, is_active "
                    "FROM rel_meter_asset WHERE id = %s FOR UPDATE",
                    (binding_id,),
                )
                existing = cur.fetchone()
                if existing is None:
                    raise AssetNotFoundError(f"表计绑定记录不存在: {binding_id}")
                if mid_check is not None and existing["meter_id"] != mid_check:
                    raise AssetNotFoundError(
                        f"绑定记录 {binding_id} 不属于计量表 {mid_check}"
                    )

                eff_from = _to_date(existing["effective_from"], "effective_from")
                end_date = (
                    _to_date(effective_to, "effective_to")
                    if effective_to is not None
                    else max(eff_from, date.today())
                )
                if end_date < eff_from:
                    raise AssetValidationError("effective_to 不能早于绑定生效开始日期")

                cur.execute(
                    "UPDATE rel_meter_asset SET is_active = 0, effective_to = %s WHERE id = %s",
                    (end_date, binding_id),
                )
                record_audit(
                    conn, actor, "deactivate", "meter_binding", str(binding_id),
                    existing["plant_id"],
                    {
                        "binding_id": binding_id,
                        "meter_id": existing["meter_id"],
                        "effective_to": end_date.isoformat(),
                    },
                )
                cur.execute(
                    "SELECT id, plant_id, meter_id, asset_type, asset_id, allocation_ratio, "
                    "effective_from, effective_to, is_active, created_at "
                    "FROM rel_meter_asset WHERE id = %s",
                    (binding_id,),
                )
                result = _normalize_row(cur.fetchone())
        assert result is not None
        return result

    # ------------------------------------------------------------------
    # 6-Layer Asset Tree (Historical / Point-in-Time)
    # ------------------------------------------------------------------

    def get_asset_tree(
        self,
        group_id: str | None = None,
        plant_id: str | None = None,
        as_of_date: date | str | None = None,
        allowed_plant_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        target_date = _to_date(as_of_date, "as_of_date") if as_of_date is not None else date.today()

        group_clauses: list[str] = []
        group_params: list[Any] = []
        if group_id is not None:
            group_clauses.append("group_id = %s")
            group_params.append(validate_identifier(group_id, "group_id", max_len=16))

        plant_clauses: list[str] = []
        plant_params: list[Any] = []
        if group_id is not None:
            plant_clauses.append("group_id = %s")
            plant_params.append(validate_identifier(group_id, "group_id", max_len=16))
        if not _apply_plant_scope(
            plant_clauses, plant_params, "plant_id",
            plant_id=plant_id, allowed_plant_ids=allowed_plant_ids,
        ):
            return {"as_of_date": target_date.isoformat(), "groups": []}

        with self._read_conn() as conn, conn.cursor() as cur:
            p_where = f"WHERE {' AND '.join(plant_clauses)}" if plant_clauses else ""
            cur.execute(
                "SELECT plant_id, group_id, plant_code, plant_name, region, "
                "industry_type, timezone, status, created_at "
                f"FROM dim_plant {p_where} ORDER BY plant_id",
                tuple(plant_params),
            )
            plants = _normalize_rows(cur.fetchall())
            if not plants:
                return {"as_of_date": target_date.isoformat(), "groups": []}

            matched_group_ids = sorted({p["group_id"] for p in plants})
            g_placeholders = ", ".join(["%s"] * len(matched_group_ids))
            cur.execute(
                "SELECT group_id, group_name, status, created_at "
                f"FROM dim_group WHERE group_id IN ({g_placeholders}) ORDER BY group_id",
                tuple(matched_group_ids),
            )
            groups = _normalize_rows(cur.fetchall())

            matched_plant_ids = [p["plant_id"] for p in plants]
            p_placeholders = ", ".join(["%s"] * len(matched_plant_ids))
            p_tuple = tuple(matched_plant_ids)

            cur.execute(
                "SELECT workshop_id, plant_id, workshop_code, workshop_name, "
                "process_type, is_continuous, output_unit, area_m2, manager, status "
                f"FROM dim_workshop WHERE plant_id IN ({p_placeholders}) "
                "ORDER BY plant_id, workshop_code",
                p_tuple,
            )
            workshops = _normalize_rows(cur.fetchall())

            cur.execute(
                "SELECT line_id, plant_id, workshop_id, line_code, line_name, status, created_at "
                f"FROM dim_line WHERE plant_id IN ({p_placeholders}) "
                "ORDER BY plant_id, workshop_id, line_code",
                p_tuple,
            )
            lines = _normalize_rows(cur.fetchall())

            cur.execute(
                "SELECT e.equipment_id, e.plant_id, e.equipment_code, e.equipment_name, "
                "e.equipment_type, e.equipment_role, e.rated_power_kw, e.specs_json, "
                "e.status, e.created_at, a.workshop_id, a.line_id, "
                "a.effective_from, a.effective_to "
                "FROM dim_equipment e "
                "LEFT JOIN rel_equipment_assignment a "
                "  ON a.equipment_id = e.equipment_id "
                " AND a.effective_from <= %s "
                " AND (a.effective_to IS NULL OR a.effective_to >= %s) "
                f"WHERE e.plant_id IN ({p_placeholders}) "
                "ORDER BY e.plant_id, e.equipment_code",
                (target_date, target_date, *matched_plant_ids),
            )
            equipment_rows = _normalize_rows(cur.fetchall())

            cur.execute(
                "SELECT meter_id, plant_id, energy_code, parent_meter_id, meter_code, "
                "meter_name, meter_level, raw_unit, canonical_unit, unit_conversion_factor, "
                "multiplier, flow_direction, is_submeter, include_in_plant_total, status, created_at "
                f"FROM dim_meter WHERE plant_id IN ({p_placeholders}) "
                "ORDER BY plant_id, meter_code",
                p_tuple,
            )
            meters = _normalize_rows(cur.fetchall())

            cur.execute(
                "SELECT id, plant_id, meter_id, asset_type, asset_id, allocation_ratio, "
                "effective_from, effective_to, is_active "
                "FROM rel_meter_asset "
                f"WHERE plant_id IN ({p_placeholders}) "
                "  AND effective_from <= %s "
                "  AND (effective_to IS NULL OR effective_to >= %s) "
                "ORDER BY id ASC",
                (*matched_plant_ids, target_date, target_date),
            )
            bindings = _normalize_rows(cur.fetchall())

        # Index meters and their point-in-time bindings
        meters_by_id = {m["meter_id"]: m for m in meters}
        bound_meter_ids: set[str] = set()
        meters_by_target: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for b in bindings:
            meter_obj = meters_by_id.get(b["meter_id"])
            if meter_obj is None:
                continue
            bound_meter_ids.add(b["meter_id"])
            entry = dict(meter_obj)
            entry["binding"] = {
                "id": b["id"],
                "allocation_ratio": b["allocation_ratio"],
                "effective_from": b["effective_from"],
                "effective_to": b["effective_to"],
                "is_active": b["is_active"],
            }
            meters_by_target.setdefault((b["asset_type"], b["asset_id"]), []).append(entry)

        # Build equipment nodes grouped by line_id / workshop_id / unassigned
        eq_by_line: dict[str, list[dict[str, Any]]] = {}
        eq_by_workshop: dict[str, list[dict[str, Any]]] = {}
        unassigned_eq_by_plant: dict[str, list[dict[str, Any]]] = {}
        for eq in equipment_rows:
            eq_node = dict(eq)
            eq_node["meters"] = meters_by_target.get(("equipment", eq["equipment_id"]), [])
            if eq["line_id"]:
                eq_by_line.setdefault(eq["line_id"], []).append(eq_node)
            elif eq["workshop_id"]:
                eq_by_workshop.setdefault(eq["workshop_id"], []).append(eq_node)
            else:
                unassigned_eq_by_plant.setdefault(eq["plant_id"], []).append(eq_node)

        # Build line nodes grouped by workshop_id
        lines_by_ws: dict[str, list[dict[str, Any]]] = {}
        for ln in lines:
            ln_node = dict(ln)
            ln_node["meters"] = meters_by_target.get(("line", ln["line_id"]), [])
            ln_node["equipment"] = eq_by_line.get(ln["line_id"], [])
            lines_by_ws.setdefault(ln["workshop_id"], []).append(ln_node)

        # Build workshop nodes grouped by plant_id
        ws_by_plant: dict[str, list[dict[str, Any]]] = {}
        for ws in workshops:
            ws_node = dict(ws)
            ws_node["meters"] = meters_by_target.get(("workshop", ws["workshop_id"]), [])
            ws_node["lines"] = lines_by_ws.get(ws["workshop_id"], [])
            ws_node["equipment"] = eq_by_workshop.get(ws["workshop_id"], [])
            ws_by_plant.setdefault(ws["plant_id"], []).append(ws_node)

        # Unbound meters grouped by plant_id
        unbound_meters_by_plant: dict[str, list[dict[str, Any]]] = {}
        for m in meters:
            if m["meter_id"] not in bound_meter_ids:
                unbound_meters_by_plant.setdefault(m["plant_id"], []).append(dict(m))

        # Build plant nodes grouped by group_id
        plants_by_group: dict[str, list[dict[str, Any]]] = {}
        for p in plants:
            p_node = dict(p)
            p_node["meters"] = meters_by_target.get(("plant", p["plant_id"]), [])
            p_node["workshops"] = ws_by_plant.get(p["plant_id"], [])
            p_node["unassigned_equipment"] = unassigned_eq_by_plant.get(p["plant_id"], [])
            p_node["unbound_meters"] = unbound_meters_by_plant.get(p["plant_id"], [])
            plants_by_group.setdefault(p["group_id"], []).append(p_node)

        group_nodes: list[dict[str, Any]] = []
        for g in groups:
            g_node = dict(g)
            g_node["plants"] = plants_by_group.get(g["group_id"], [])
            group_nodes.append(g_node)

        return {"as_of_date": target_date.isoformat(), "groups": group_nodes}

    # ------------------------------------------------------------------
    # Cross-Plant Consistency & Audit Queries
    # ------------------------------------------------------------------

    def resolve_asset_plants(
        self,
        *,
        workshop_id: str | None = None,
        line_id: str | None = None,
        equipment_id: str | None = None,
        meter_id: str | None = None,
    ) -> dict[str, str | None]:
        """Resolve owning plant_id for each requested asset identifier (None if missing)."""
        requested: list[tuple[str, str, str, str]] = []
        if workshop_id is not None:
            requested.append((
                "workshop_id", "dim_workshop", "workshop_id",
                validate_identifier(workshop_id, "workshop_id", max_len=32),
            ))
        if line_id is not None:
            requested.append((
                "line_id", "dim_line", "line_id",
                validate_identifier(line_id, "line_id", max_len=64),
            ))
        if equipment_id is not None:
            requested.append((
                "equipment_id", "dim_equipment", "equipment_id",
                validate_identifier(equipment_id, "equipment_id", max_len=64),
            ))
        if meter_id is not None:
            requested.append((
                "meter_id", "dim_meter", "meter_id",
                validate_identifier(meter_id, "meter_id", max_len=64),
            ))
        if not requested:
            return {}

        result: dict[str, str | None] = {}
        with self._read_conn() as conn, conn.cursor() as cur:
            for field_name, table, col, val in requested:
                cur.execute(f"SELECT plant_id FROM `{table}` WHERE `{col}` = %s", (val,))
                row = cur.fetchone()
                result[field_name] = str(row["plant_id"]) if row else None
        return result

    def list_audit_logs(
        self,
        *,
        plant_id: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise AssetValidationError("limit 必须为 1~1000 的整数")
        clauses: list[str] = []
        params: list[Any] = []
        if plant_id is not None:
            clauses.append("plant_id = %s")
            params.append(validate_identifier(plant_id, "plant_id", max_len=16))
        if entity_type is not None:
            clauses.append("entity_type = %s")
            params.append(_validate_non_empty_text(entity_type, "entity_type", max_len=32))
        if entity_id is not None:
            clauses.append("entity_id = %s")
            params.append(_validate_non_empty_text(entity_id, "entity_id", max_len=64))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._read_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, actor, action, entity_type, entity_id, plant_id, payload_json, created_at "
                f"FROM asset_audit_log {where} ORDER BY id DESC LIMIT %s",
                tuple(params),
            )
            return _normalize_rows(cur.fetchall())


# ---------------------------------------------------------------------------
# Module-level convenience facade (uses default governance.semantic.mysql_source.connect)
# ---------------------------------------------------------------------------

_DEFAULT_REPO = AssetsRepository()

list_active_plant_ids = _DEFAULT_REPO.list_active_plant_ids
list_groups = _DEFAULT_REPO.list_groups
create_group = _DEFAULT_REPO.create_group
list_plants = _DEFAULT_REPO.list_plants
get_plant = _DEFAULT_REPO.get_plant
create_plant = _DEFAULT_REPO.create_plant
update_plant = _DEFAULT_REPO.update_plant
list_workshops = _DEFAULT_REPO.list_workshops
get_workshop = _DEFAULT_REPO.get_workshop
create_workshop = _DEFAULT_REPO.create_workshop
update_workshop = _DEFAULT_REPO.update_workshop
list_lines = _DEFAULT_REPO.list_lines
get_line = _DEFAULT_REPO.get_line
create_line = _DEFAULT_REPO.create_line
update_line = _DEFAULT_REPO.update_line
list_equipment = _DEFAULT_REPO.list_equipment
get_equipment = _DEFAULT_REPO.get_equipment
create_equipment = _DEFAULT_REPO.create_equipment
update_equipment = _DEFAULT_REPO.update_equipment
list_equipment_assignments = _DEFAULT_REPO.list_equipment_assignments
assign_equipment = _DEFAULT_REPO.assign_equipment
list_meters = _DEFAULT_REPO.list_meters
get_meter = _DEFAULT_REPO.get_meter
create_meter = _DEFAULT_REPO.create_meter
update_meter = _DEFAULT_REPO.update_meter
list_meter_bindings = _DEFAULT_REPO.list_meter_bindings
create_meter_binding = _DEFAULT_REPO.create_meter_binding
deactivate_meter_binding = _DEFAULT_REPO.deactivate_meter_binding
get_asset_tree = _DEFAULT_REPO.get_asset_tree
resolve_asset_plants = _DEFAULT_REPO.resolve_asset_plants
list_audit_logs = _DEFAULT_REPO.list_audit_logs
