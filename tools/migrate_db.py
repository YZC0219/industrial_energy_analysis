"""Pure-PyMySQL versioned database migration runner for Phase 2+.

Usage:
    python -m tools.migrate_db --check
    python -m tools.migrate_db --apply
    python -m tools.migrate_db --check --json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymysql

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MIGRATIONS_DIR = ROOT / "infrastructure" / "mysql" / "migrations"

_DB_IDENTIFIER = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_MIGRATION_FILENAME = re.compile(r"^(\d+)_(.+)\.sql$")

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS `{db}`.`schema_migrations` (
    version      VARCHAR(32)  NOT NULL COMMENT '迁移版本号',
    name         VARCHAR(128) NOT NULL COMMENT '迁移脚本名称',
    checksum     CHAR(64)     NOT NULL COMMENT 'SHA-256 校验和',
    applied_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '应用时间',
    PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据库迁移版本记录(不随 --init 删除)'
""".strip()


class MigrationChecksumError(RuntimeError):
    """Raised when an applied migration file's checksum no longer matches DB state."""


@dataclass(frozen=True)
class MigrationFile:
    version: str
    name: str
    path: Path
    checksum: str


def validate_db_identifier(db: str) -> str:
    """Strictly validate MySQL schema identifier before interpolating into backticks."""
    if not isinstance(db, str) or not _DB_IDENTIFIER.fullmatch(db):
        raise ValueError("database must be a simple SQL identifier")
    return db


def compute_checksum(path: Path) -> str:
    """Return deterministic LF-normalized SHA-256 hex digest for a migration file."""
    normalized = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def split_sql(script: str) -> list[str]:
    """Split a SQL script on semicolons while ignoring comments and quoted strings."""
    statements: list[str] = []
    current: list[str] = []
    quote: str | None = None
    line_comment = False
    block_comment = False
    i = 0
    length = len(script)

    while i < length:
        char = script[i]
        nxt = script[i + 1] if i + 1 < length else ""

        if line_comment:
            if char == "\n":
                line_comment = False
                current.append(char)
            i += 1
            continue
        if block_comment:
            if char == "*" and nxt == "/":
                block_comment = False
                i += 2
            else:
                i += 1
            continue
        if quote:
            current.append(char)
            if char == "\\" and nxt:
                current.append(nxt)
                i += 2
                continue
            if char == quote:
                if nxt == quote:
                    current.append(nxt)
                    i += 2
                    continue
                quote = None
            i += 1
            continue

        if char in ("'", '"', "`"):
            quote = char
            current.append(char)
            i += 1
        elif char == "-" and nxt == "-" and (i + 2 == length or script[i + 2].isspace()):
            line_comment = True
            i += 2
        elif char == "#":
            line_comment = True
            i += 1
        elif char == "/" and nxt == "*":
            block_comment = True
            i += 2
        elif char == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current.clear()
            i += 1
        else:
            current.append(char)
            i += 1

    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def discover_migrations(migrations_dir: Path | None = None) -> list[MigrationFile]:
    """Discover and sort versioned SQL migration files."""
    directory = Path(migrations_dir) if migrations_dir is not None else DEFAULT_MIGRATIONS_DIR
    if not directory.is_dir():
        raise FileNotFoundError(f"Migrations directory not found: {directory}")

    found: list[tuple[int, str, MigrationFile]] = []
    seen_versions: set[str] = set()
    for path in sorted(directory.glob("*.sql")):
        match = _MIGRATION_FILENAME.fullmatch(path.name)
        if not match:
            continue
        version = match.group(1)
        if version in seen_versions:
            raise ValueError(f"Duplicate migration version detected: {version}")
        seen_versions.add(version)
        found.append((
            int(version),
            version,
            MigrationFile(
                version=version,
                name=path.stem,
                path=path,
                checksum=compute_checksum(path),
            ),
        ))
    found.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in found]


def _table_exists(cur, db: str, table: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND TABLE_TYPE = 'BASE TABLE'",
        (db, table),
    )
    row = cur.fetchone()
    return bool(row and row[0] > 0)


def _view_exists(cur, db: str, view: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) FROM information_schema.VIEWS "
        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
        (db, view),
    )
    row = cur.fetchone()
    return bool(row and row[0] > 0)


def _column_exists(cur, db: str, table: str, column: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s",
        (db, table, column),
    )
    row = cur.fetchone()
    return bool(row and row[0] > 0)


def _needs_reconcile(cur, db: str, version: str) -> bool:
    """Detect schema reset (e.g., after re-running create_table.sql via --init)."""
    if version == "002":
        required_tables = (
            "dim_group",
            "dim_plant",
            "dim_line",
            "dim_equipment",
            "rel_equipment_assignment",
            "dim_meter",
            "rel_meter_asset",
            "dim_energy_factor_version",
            "fact_meter_reading_daily",
            "asset_audit_log",
        )
        return any(not _table_exists(cur, db, tbl) for tbl in required_tables)
    if version == "003":
        checks = (
            _column_exists(cur, db, "dim_workshop", "plant_id"),
            _column_exists(cur, db, "dim_workshop", "workshop_id"),
            _column_exists(cur, db, "fact_energy_consumption", "plant_id"),
            _column_exists(cur, db, "fact_energy_consumption", "workshop_id"),
            _column_exists(cur, db, "fact_production", "plant_id"),
            _column_exists(cur, db, "fact_production", "workshop_id"),
            _view_exists(cur, db, "v_current_equipment_assignment"),
            _view_exists(cur, db, "v_current_meter_binding"),
        )
        return not all(checks)
    if version == "004":
        # Both --init and a repair of 003 can replace this view without removing it.
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.VIEW_TABLE_USAGE "
            "WHERE VIEW_SCHEMA = %s AND VIEW_NAME = 'v_energy_enriched' "
            "AND TABLE_SCHEMA = %s AND TABLE_NAME = 'dim_energy_factor_version'",
            (db, db),
        )
        return not cur.fetchone()[0]
    return False


def _load_recorded(cur, db: str) -> dict[str, dict[str, Any]]:
    cur.execute(
        f"SELECT version, name, checksum, applied_at "
        f"FROM `{db}`.`schema_migrations` ORDER BY version"
    )
    rows = cur.fetchall()
    recorded: dict[str, dict[str, Any]] = {}
    for row in rows:
        if isinstance(row, dict):
            version = str(row["version"])
            applied_at = row.get("applied_at")
            recorded[version] = {
                "version": version,
                "name": str(row["name"]),
                "checksum": str(row["checksum"]),
                "applied_at": applied_at.isoformat() if hasattr(applied_at, "isoformat") else (
                    str(applied_at) if applied_at is not None else None
                ),
            }
        else:
            version, name, checksum, applied_at = row
            recorded[str(version)] = {
                "version": str(version),
                "name": str(name),
                "checksum": str(checksum),
                "applied_at": applied_at.isoformat() if hasattr(applied_at, "isoformat") else (
                    str(applied_at) if applied_at is not None else None
                ),
            }
    return recorded


def check_migrations(
    conn,
    db: str,
    *,
    migrations_dir: Path | None = None,
) -> dict[str, Any]:
    """Inspect applied vs pending migrations and detect checksum drift (read-only)."""
    validate_db_identifier(db)
    migrations = discover_migrations(migrations_dir)

    with conn.cursor() as cur:
        has_table = _table_exists(cur, db, "schema_migrations")
        recorded = _load_recorded(cur, db) if has_table else {}
        applied: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        mismatches: list[dict[str, Any]] = []

        for mig in migrations:
            rec = recorded.get(mig.version)
            if rec is None:
                pending.append({
                    "version": mig.version,
                    "name": mig.name,
                    "checksum": mig.checksum,
                    "path": str(mig.path),
                })
                continue

            if rec["checksum"] != mig.checksum:
                mismatches.append({
                    "version": mig.version,
                    "name": mig.name,
                    "expected_checksum": mig.checksum,
                    "recorded_checksum": rec["checksum"],
                })
            if _needs_reconcile(cur, db, mig.version):
                pending.append({
                    "version": mig.version,
                    "name": mig.name,
                    "checksum": mig.checksum,
                    "path": str(mig.path),
                    "reason": "schema_reconcile_required",
                })
            else:
                applied.append(rec)

    return {
        "database": db,
        "schema_migrations_exists": has_table,
        "applied": applied,
        "pending": pending,
        "mismatches": mismatches,
        "up_to_date": len(pending) == 0 and len(mismatches) == 0,
    }


def _execute_sql_file(cur, path: Path) -> None:
    statements = split_sql(path.read_text(encoding="utf-8"))
    for stmt in statements:
        cur.execute(stmt)


def _record_migration(cur, db: str, mig: MigrationFile) -> None:
    cur.execute(
        f"INSERT INTO `{db}`.`schema_migrations` (version, name, checksum, applied_at) "
        f"VALUES (%s, %s, %s, NOW()) "
        f"ON DUPLICATE KEY UPDATE "
        f"name = VALUES(name), checksum = VALUES(checksum), applied_at = NOW()",
        (mig.version, mig.name, mig.checksum),
    )


def apply_migrations(
    conn,
    db: str,
    *,
    migrations_dir: Path | None = None,
) -> list[str]:
    """Idempotently apply pending migrations to `db` and return applied migration names."""
    validate_db_identifier(db)
    migrations = discover_migrations(migrations_dir)
    applied_names: list[str] = []

    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        cur.execute(SCHEMA_MIGRATIONS_DDL.format(db=db))
    conn.commit()

    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        recorded = _load_recorded(cur, db)

        # Reject checksum tampering before applying anything new.
        for mig in migrations:
            rec = recorded.get(mig.version)
            if rec is not None and rec["checksum"] != mig.checksum:
                raise MigrationChecksumError(
                    f"Migration {mig.name} (version {mig.version}) checksum mismatch: "
                    f"recorded={rec['checksum']} current={mig.checksum}"
                )

        for mig in migrations:
            rec = recorded.get(mig.version)

            if mig.version == "001":
                if rec is not None:
                    continue
                if _column_exists(cur, db, "fact_energy_consumption", "is_deleted"):
                    # Phase 1 schema already includes soft-delete column; record baseline
                    # without overwriting an upgraded multi-plant v_energy_enriched view.
                    _record_migration(cur, db, mig)
                    conn.commit()
                    recorded[mig.version] = {
                        "version": mig.version,
                        "name": mig.name,
                        "checksum": mig.checksum,
                    }
                    continue
                try:
                    cur.execute(
                        f"ALTER TABLE `{db}`.`fact_energy_consumption` "
                        "ADD COLUMN `is_deleted` TINYINT(1) NOT NULL DEFAULT 0 "
                        "COMMENT '软删除标记; 增量 CDC tombstone' AFTER `updated_at`"
                    )
                    _execute_sql_file(cur, mig.path)
                    _record_migration(cur, db, mig)
                    conn.commit()
                    applied_names.append(mig.name)
                except Exception:
                    conn.rollback()
                    raise
                continue

            if rec is not None and not _needs_reconcile(cur, db, mig.version):
                continue

            try:
                _execute_sql_file(cur, mig.path)
                _record_migration(cur, db, mig)
                conn.commit()
                applied_names.append(mig.name)
            except Exception:
                conn.rollback()
                raise

    return applied_names


def _connect(args: argparse.Namespace):
    return pymysql.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        charset="utf8mb4",
        autocommit=False,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MySQL 8.0 versioned schema migration runner"
    )
    parser.add_argument("--host", default=os.getenv("MYSQL_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MYSQL_PORT", "3307")))
    parser.add_argument("--user", default=os.getenv("MYSQL_USER", "root"))
    parser.add_argument("--password", default=os.getenv("MYSQL_PWD", ""))
    parser.add_argument("--db", default=os.getenv("MYSQL_DB", "industrial_energy"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Inspect applied/pending migrations")
    mode.add_argument("--apply", action="store_true", help="Apply all pending migrations")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        validate_db_identifier(args.db)
    except ValueError as exc:
        parser.error(str(exc))

    conn = _connect(args)
    try:
        if args.check:
            status = check_migrations(conn, args.db)
            if args.json:
                print(json.dumps(status, ensure_ascii=False, indent=2))
            else:
                print(f"Database: {status['database']}")
                print(f"Applied ({len(status['applied'])}): "
                      + (", ".join(m["name"] for m in status["applied"]) or "(none)"))
                print(f"Pending ({len(status['pending'])}): "
                      + (", ".join(m["name"] for m in status["pending"]) or "(none)"))
                if status["mismatches"]:
                    print("Checksum mismatches: "
                          + ", ".join(m["name"] for m in status["mismatches"]))
                print(f"Up to date: {status['up_to_date']}")
            if status["mismatches"]:
                return 3
            return 0 if status["up_to_date"] else 2

        applied = apply_migrations(conn, args.db)
        status = check_migrations(conn, args.db)
        payload = {"applied_now": applied, "status": status}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            if applied:
                print("Applied migrations: " + ", ".join(applied))
            else:
                print("No pending migrations (already up to date).")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
