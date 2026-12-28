"""Phase 2 versioned DB migrations, import_mysql multi-plant upgrade, and AssetsRepository tests.

Default offline run:
    python -m pytest tests/test_db_migrations.py

Live MySQL integration run:
    python -m pytest -m db tests/test_db_migrations.py
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from apps.api.repositories.assets_repo import (
    AssetConflictError,
    AssetNotFoundError,
    AssetValidationError,
    AssetsRepository,
    max_overlapping_allocation_ratio,
    validate_identifier,
)
from pipelines.warehouse import import_mysql as im
from pipelines.streaming.device_simulator import DEVICE_FLEET
from tools.migrate_db import (
    MigrationChecksumError,
    apply_migrations,
    check_migrations,
    compute_checksum,
    discover_migrations,
    split_sql,
    validate_db_identifier,
)

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "infrastructure" / "mysql"
MIGRATIONS_DIR = SQL_DIR / "migrations"


# =============================================================================
# Offline Contract Tests (no MySQL required)
# =============================================================================

def test_migration_files_exist_and_parse_cleanly():
    migrations = discover_migrations(MIGRATIONS_DIR)
    versions = [m.version for m in migrations]
    names = [m.name for m in migrations]
    assert versions[:4] == ["001", "002", "003", "004"]
    assert names[:4] == [
        "001_soft_delete_view",
        "002_asset_hierarchy_and_meters",
        "003_multi_plant_facts_and_views",
        "004_plant_energy_factors",
    ]
    for mig in migrations:
        stmts = split_sql(mig.path.read_text(encoding="utf-8"))
        assert len(stmts) >= 1, f"{mig.name} parsed to 0 statements"


def test_migration_checksums_are_stable_and_lf_normalized(tmp_path):
    migrations = discover_migrations(MIGRATIONS_DIR)
    for mig in migrations:
        assert re.fullmatch(r"[0-9a-f]{64}", mig.checksum)
        assert compute_checksum(mig.path) == mig.checksum

    f_lf = tmp_path / "a.sql"
    f_crlf = tmp_path / "b.sql"
    f_lf.write_bytes(b"SELECT 1;\nSELECT 2;\n")
    f_crlf.write_bytes(b"SELECT 1;\r\nSELECT 2;\r\n")
    assert compute_checksum(f_lf) == compute_checksum(f_crlf)


def test_migrations_avoid_invalid_mysql80_alter_if_not_exists_syntax():
    forbidden = (
        r"ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS",
        r"ADD\s+(?:UNIQUE\s+)?(?:INDEX|KEY)\s+IF\s+NOT\s+EXISTS",
        r"ADD\s+CONSTRAINT\s+IF\s+NOT\s+EXISTS",
        r"DROP\s+FOREIGN\s+KEY\s+IF\s+EXISTS",
        r"DROP\s+(?:INDEX|KEY)\s+IF\s+EXISTS",
    )
    for migration in discover_migrations(MIGRATIONS_DIR):
        fname = migration.path.name
        text = migration.path.read_text(encoding="utf-8")
        sql_only = "\n".join(split_sql(text))
        for pattern in forbidden:
            assert not re.search(pattern, sql_only, re.IGNORECASE), (
                f"{fname} contains unsupported MySQL 8.0 syntax matching {pattern}"
            )


def test_migration_002_declares_all_required_tables_and_device_fleet_seed_parity():
    sql = (MIGRATIONS_DIR / "002_asset_hierarchy_and_meters.sql").read_text(encoding="utf-8")
    required_tables = [
        "schema_migrations",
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
    ]
    for tbl in required_tables:
        assert re.search(rf"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+{tbl}\b", sql, re.IGNORECASE), (
            f"Missing CREATE TABLE IF NOT EXISTS {tbl} in 002"
        )

    # Check G01 & P01 seeds
    assert "'G01'" in sql and "'默认能源集团'" in sql
    assert "'P01'" in sql and "'默认示范工厂'" in sql

    # Exact 19-device seed parity with DEVICE_FLEET
    expected_devices = [
        (ws, dev["device_id"], dev["role"], float(dev["share"]), float(dev["idle_frac"]))
        for ws, devs in DEVICE_FLEET.items()
        for dev in devs
    ]
    assert len(expected_devices) == 19

    eq_pattern = re.compile(
        r"\('(?P<eq_id>P01-[^']+)',\s*'P01',\s*'(?P<code >[^']+)',\s*'[^']+',\s*'[^']+',\s*"
        r"'(?P<role>[^']+)',\s*NULL,\s*'(?P<specs>\{[^']+\})',\s*'active'\)"
        .replace("code ", "code")
    )
    found_eq = {}
    for match in eq_pattern.finditer(sql):
        specs = json.loads(match.group("specs"))
        found_eq[match.group("code")] = (
            match.group("eq_id"),
            match.group("role"),
            float(specs["share"]),
            float(specs["idle_frac"]),
        )
    assert len(found_eq) == 19

    assign_pattern = re.compile(
        r"\('P01',\s*'(?P<eq_id>P01-[^']+)',\s*'(?P<ws_id>P01-W\d+)',\s*NULL,\s*'2024-01-01',\s*NULL,\s*1,"
    )
    found_assign = {m.group("eq_id"): m.group("ws_id") for m in assign_pattern.finditer(sql)}
    assert len(found_assign) == 19

    for ws, device_id, role, share, idle_frac in expected_devices:
        assert device_id in found_eq, f"Device {device_id} missing from 002 seed"
        eq_id, seeded_role, seeded_share, seeded_idle = found_eq[device_id]
        assert eq_id == f"P01-{device_id}"
        assert seeded_role == role
        assert seeded_share == pytest.approx(share)
        assert seeded_idle == pytest.approx(idle_frac)
        assert found_assign.get(eq_id) == f"P01-{ws}"


def test_migration_003_rebuilds_views_with_multi_plant_partitioning():
    sql = (MIGRATIONS_DIR / "003_multi_plant_facts_and_views.sql").read_text(encoding="utf-8")
    for view in (
        "v_energy_enriched",
        "v_daily_workshop",
        "v_monthly_workshop",
        "v_unit_energy_baseline",
        "v_unit_energy_cusum",
        "v_current_equipment_assignment",
        "v_current_meter_binding",
    ):
        assert re.search(rf"CREATE\s+OR\s+REPLACE\s+VIEW\s+{view}\s+AS", sql, re.IGNORECASE), (
            f"Missing view {view} in 003"
        )
    assert "GROUP BY plant_id, workshop_code" in sql
    assert "GROUP BY plant_id, workshop_code, MONTH(record_date)" in sql
    assert sql.count("PARTITION BY plant_id, workshop_code ORDER BY record_date") == 2
    assert "is_active = 1 AND a.effective_to IS NULL" in sql
    assert "is_active = 1 AND b.effective_to IS NULL" in sql


def test_migrate_db_rejects_unsafe_database_identifiers():
    for bad in ("", "a; DROP DATABASE x", "db`name", "db-name", "a" * 65):
        with pytest.raises(ValueError, match="simple SQL identifier"):
            validate_db_identifier(bad)
        with pytest.raises(ValueError, match="simple SQL identifier"):
            check_migrations(None, bad)
        with pytest.raises(ValueError, match="simple SQL identifier"):
            apply_migrations(None, bad)


def test_migrate_db_detects_checksum_mismatch_offline():
    migrations = discover_migrations(MIGRATIONS_DIR)
    mig_001 = migrations[0]
    mig_002 = migrations[1]

    class FakeCursor:
        def __init__(self):
            self.last_sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql, params=None):
            self.last_sql = sql

        def fetchone(self):
            return (1,)

        def fetchall(self):
            if "schema_migrations" in self.last_sql:
                return [
                    (mig_001.version, mig_001.name, mig_001.checksum, "2026-01-01 00:00:00"),
                    (mig_002.version, mig_002.name, "0" * 64, "2026-01-01 00:00:00"),
                ]
            return []

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

    status = check_migrations(FakeConn(), "industrial_energy")
    assert status["up_to_date"] is False
    assert len(status["mismatches"]) == 1
    assert status["mismatches"][0]["version"] == "002"

    with pytest.raises(MigrationChecksumError, match="checksum mismatch"):
        apply_migrations(FakeConn(), "industrial_energy")


def test_migrate_db_cli_help():
    proc = subprocess.run(
        [sys.executable, "-m", "tools.migrate_db", "--help"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    for flag in ("--check", "--apply", "--db", "--host", "--port", "--json"):
        assert flag in proc.stdout


def test_import_mysql_plant_id_validation_and_upsert_sql():
    assert im.validate_plant_id("P01") == "P01"
    assert im.validate_plant_id("PLANT_02-A") == "PLANT_02-A"
    for bad in ("", "P01' OR 1=1", "P01; DROP", " ", "P" * 17):
        with pytest.raises(ValueError):
            im.validate_plant_id(bad)

    sql = im.build_upsert_sql(
        "fact_energy_consumption",
        ["record_date", "workshop_code", "energy_code", "consumption", "updated_at", "plant_id", "workshop_id"],
        "industrial_energy",
    )
    assert "`plant_id` = IF(" in sql
    assert "`workshop_id` = IF(" in sql
    assert "COALESCE(new.`workshop_id`, `fact_energy_consumption`.`workshop_id`)" in sql

    proc = subprocess.run(
        [sys.executable, "pipelines/warehouse/import_mysql.py", "--help"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--plant-id" in proc.stdout


def test_assets_repo_offline_identifier_and_sweepline_allocation_ratio():
    assert validate_identifier("P01-W01-L01", "line_id") == "P01-W01-L01"
    for bad in ("", " ", "P01' OR 1=1", "P01;DROP", "../etc"):
        with pytest.raises(AssetValidationError):
            validate_identifier(bad, "plant_id")

    # Sequential halves + full-year 0.4 => max simultaneous ratio = 1.0 (valid!)
    peak_ok = max_overlapping_allocation_ratio([
        (date(2025, 1, 1), date(2025, 6, 30), Decimal("0.600000")),
        (date(2025, 7, 1), date(2025, 12, 31), Decimal("0.600000")),
        (date(2025, 1, 1), date(2025, 12, 31), Decimal("0.400000")),
    ])
    assert peak_ok == Decimal("1.000000")

    # Overlapping boundary day (closed intervals touching on Jan 15) => 1.1 > 1.0
    peak_touch = max_overlapping_allocation_ratio([
        (date(2025, 1, 1), date(2025, 1, 15), Decimal("0.600000")),
        (date(2025, 1, 15), date(2025, 1, 31), Decimal("0.500000")),
    ])
    assert peak_touch == Decimal("1.100000")

    # Adjacent non-overlapping intervals => 0.6
    peak_adj = max_overlapping_allocation_ratio([
        (date(2025, 1, 1), date(2025, 1, 15), Decimal("0.600000")),
        (date(2025, 1, 16), date(2025, 1, 31), Decimal("0.600000")),
    ])
    assert peak_adj == Decimal("0.600000")


# =============================================================================
# Live MySQL Integration Tests (@pytest.mark.db)
# =============================================================================

_TEST_DB = "industrial_energy_mig_test"


def _connect_raw(db_params, database: str | None = None, dict_rows: bool = False):
    import pymysql

    opts = dict(
        host=db_params["host"],
        port=db_params["port"],
        user=db_params["user"],
        password=db_params["password"],
        charset="utf8mb4",
        autocommit=False,
        local_infile=True,
    )
    if database is not None:
        opts["database"] = database
    if dict_rows:
        opts["cursorclass"] = pymysql.cursors.DictCursor
    return pymysql.connect(**opts)


def _init_phase1_schema(conn, db: str, tmp_dir: Path | None = None) -> None:
    """Execute the exact Phase 1 infrastructure/mysql/create_table.sql against an isolated test DB via import_mysql.run_script."""
    import tempfile

    script = (SQL_DIR / "create_table.sql").read_text(encoding="utf-8")
    script = script.replace("CREATE DATABASE IF NOT EXISTS industrial_energy", f"CREATE DATABASE IF NOT EXISTS `{db}`")
    script = script.replace("USE industrial_energy;", f"USE `{db}`;")
    with tempfile.TemporaryDirectory() as td:
        tmp_sql = Path(td) / "create_table.sql"
        tmp_sql.write_text(script, encoding="utf-8")
        im.run_script(conn, str(tmp_sql), use_db=None)


def _seed_calendar_days(conn, db: str, start: date, days: int) -> list[date]:
    result: list[date] = []
    with conn.cursor() as cur:
        for i in range(days):
            d = start + timedelta(days=i)
            result.append(d)
            cur.execute(
                f"INSERT IGNORE INTO `{db}`.dim_calendar "
                "(calendar_date, year, quarter, month, `year_month`, day_of_week, "
                "weekday_name, is_weekend, holiday_name, is_holiday) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NULL, 0)",
                (
                    d, d.year, (d.month - 1) // 3 + 1, d.month, d.strftime("%Y-%m"),
                    d.isoweekday(), f"周{d.isoweekday()}", 1 if d.isoweekday() >= 6 else 0,
                ),
            )
    conn.commit()
    return result


@pytest.fixture
def isolated_phase1_db(db_params):
    """Create a fresh isolated Phase 1 schema DB and drop it on teardown."""
    conn = _connect_raw(db_params)
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS `{_TEST_DB}`")
    conn.commit()
    _init_phase1_schema(conn, _TEST_DB)
    try:
        yield conn, _TEST_DB
    finally:
        try:
            with conn.cursor() as cur:
                cur.execute(f"DROP DATABASE IF EXISTS `{_TEST_DB}`")
            conn.commit()
        finally:
            conn.close()


@pytest.mark.db
def test_fresh_init_and_migrations_create_all_tables_views_and_seeds(isolated_phase1_db):
    conn, db = isolated_phase1_db

    before = check_migrations(conn, db)
    assert before["schema_migrations_exists"] is False
    assert before["up_to_date"] is False

    applied = apply_migrations(conn, db)
    assert applied == [
        "002_asset_hierarchy_and_meters", "003_multi_plant_facts_and_views", "004_plant_energy_factors"
    ]

    after = check_migrations(conn, db)
    assert after["schema_migrations_exists"] is True
    assert after["up_to_date"] is True
    assert [m["version"] for m in after["applied"]] == ["001", "002", "003", "004"]
    assert after["pending"] == []
    assert after["mismatches"] == []

    # Second run MUST be a fast idempotent no-op
    assert apply_migrations(conn, db) == []

    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        cur.execute("SELECT COUNT(*) FROM dim_group WHERE group_id = 'G01'")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT COUNT(*) FROM dim_plant WHERE plant_id = 'P01' AND status = 'active'")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT COUNT(*) FROM dim_workshop WHERE plant_id = 'P01' AND workshop_id LIKE 'P01-%'")
        assert cur.fetchone()[0] == 8
        cur.execute("SELECT COUNT(*) FROM dim_equipment WHERE plant_id = 'P01'")
        assert cur.fetchone()[0] == 19
        cur.execute("SELECT COUNT(*) FROM v_current_equipment_assignment WHERE plant_id = 'P01'")
        assert cur.fetchone()[0] == 19
        cur.execute("SELECT COUNT(*) FROM dim_energy_factor_version WHERE plant_id = 'P01'")
        assert cur.fetchone()[0] == 6
        cur.execute("SELECT COUNT(*) FROM v_current_meter_binding")
        assert cur.fetchone()[0] == 0


@pytest.mark.db
def test_legacy_phase1_upgrade_preserves_rows_and_allows_multi_plant_duplicate_workshop_code(isolated_phase1_db):
    conn, db = isolated_phase1_db
    days = _seed_calendar_days(conn, db, date(2025, 1, 1), 5)

    # Populate Phase 1 facts & watermark BEFORE migration
    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        for idx, d in enumerate(days):
            cur.execute(
                "INSERT INTO fact_energy_consumption "
                "(record_date, workshop_code, energy_code, consumption, unit, unit_price, "
                "cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted) "
                "VALUES (%s, 'W01', 'E01', %s, 'kWh', 0.68, %s, '正常', 12.5, 'legacy', 1, '2025-01-10 08:00:00', 0)",
                (d, 1000.0 + idx * 10, (1000.0 + idx * 10) * 0.68),
            )
            cur.execute(
                "INSERT INTO fact_production (record_date, workshop_code, output_qty, output_unit) "
                "VALUES (%s, 'W01', %s, '吨')",
                (d, 50.0 + idx),
            )
        cur.execute(
            "INSERT INTO etl_watermark (target_table, watermark_col, watermark_val, last_batch_id, last_rows) "
            "VALUES ('fact_energy_consumption', 'updated_at', '2025-01-10 08:00:00', 'legacy_batch', 5)"
        )
    conn.commit()

    # Upgrade legacy DB in-place
    applied = apply_migrations(conn, db)
    assert applied == [
        "002_asset_hierarchy_and_meters", "003_multi_plant_facts_and_views", "004_plant_energy_factors"
    ]
    assert apply_migrations(conn, db) == []

    # Verify every legacy row & watermark preserved with backfilled plant_id / workshop_id
    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        cur.execute(
            "SELECT COUNT(*), MIN(plant_id), MAX(workshop_id) FROM fact_energy_consumption"
        )
        assert cur.fetchone() == (5, "P01", "P01-W01")
        cur.execute("SELECT COUNT(*), MIN(plant_id), MAX(workshop_id) FROM fact_production")
        assert cur.fetchone() == (5, "P01", "P01-W01")
        cur.execute("SELECT last_batch_id, last_rows FROM etl_watermark WHERE target_table='fact_energy_consumption'")
        assert cur.fetchone() == ("legacy_batch", 5)

        # Now add plant P02 with DUPLICATE workshop_code='W01' and same dates -> ZERO collision!
        cur.execute(
            "INSERT INTO dim_plant (plant_id, group_id, plant_code, plant_name, region, industry_type) "
            "VALUES ('P02', 'G01', 'P02', '二号示范工厂', '华南', '离散制造')"
        )
        cur.execute(
            "INSERT INTO dim_workshop "
            "(workshop_id, plant_id, workshop_code, workshop_name, process_type, is_continuous, output_unit) "
            "VALUES ('P02-W01', 'P02', 'W01', '熔炼车间', '熔炼', 1, '吨')"
        )
        for idx, d in enumerate(days):
            cur.execute(
                "INSERT INTO fact_energy_consumption "
                "(plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, "
                "unit, unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted) "
                "VALUES ('P02', %s, 'W01', 'P02-W01', 'E01', %s, 'kWh', 0.72, %s, '正常', 22.0, 'p2', 1, '2025-01-10 09:00:00', 0)",
                (d, 5000.0 + idx * 50, (5000.0 + idx * 50) * 0.72),
            )
            cur.execute(
                "INSERT INTO fact_production (plant_id, record_date, workshop_code, workshop_id, output_qty, output_unit) "
                "VALUES ('P02', %s, 'W01', 'P02-W01', %s, '吨')",
                (d, 100.0 + idx * 2),
            )
    conn.commit()

    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        cur.execute("SELECT plant_id, COUNT(*), ROUND(SUM(consumption), 2) FROM v_energy_enriched GROUP BY plant_id ORDER BY plant_id")
        rows = cur.fetchall()
        assert rows[0][0] == "P01" and rows[0][1] == 5 and float(rows[0][2]) == pytest.approx(5100.0)
        assert rows[1][0] == "P02" and rows[1][1] == 5 and float(rows[1][2]) == pytest.approx(25500.0)

        cur.execute("SELECT plant_id, workshop_id, output_qty FROM v_monthly_workshop ORDER BY plant_id")
        m_rows = cur.fetchall()
        assert len(m_rows) == 2
        assert m_rows[0][0] == "P01" and m_rows[0][1] == "P01-W01" and float(m_rows[0][2]) == pytest.approx(260.0)
        assert m_rows[1][0] == "P02" and m_rows[1][1] == "P02-W01" and float(m_rows[1][2]) == pytest.approx(520.0)


@pytest.mark.db
def test_baseline_and_cusum_views_partition_independently_by_plant_and_workshop(isolated_phase1_db):
    conn, db = isolated_phase1_db
    apply_migrations(conn, db)
    days = _seed_calendar_days(conn, db, date(2025, 1, 1), 20)

    # Seed 20 days of P01/W01 data with smooth load + mild variation
    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        for i, d in enumerate(days):
            qty = 40.0 + (i % 7) * 5.0
            cons = 8000.0 + qty * 120.0 + ((i % 3) - 1) * 150.0
            cur.execute(
                "INSERT INTO fact_energy_consumption "
                "(plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, "
                "unit, unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted) "
                "VALUES ('P01', %s, 'W01', 'P01-W01', 'E01', %s, 'kWh', 0.68, %s, '正常', 10.0, 't', 1, '2025-01-25 00:00:00', 0)",
                (d, cons, round(cons * 0.68, 2)),
            )
            cur.execute(
                "INSERT INTO fact_production (plant_id, record_date, workshop_code, workshop_id, output_qty, output_unit) "
                "VALUES ('P01', %s, 'W01', 'P01-W01', %s, '吨')",
                (d, qty),
            )
    conn.commit()

    def _snapshot_p01():
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT record_date, ROUND(ue, 6), ROUND(yhat, 6), ROUND(z_r, 6), ROUND(z_w, 6) "
                f"FROM `{db}`.v_unit_energy_baseline WHERE plant_id='P01' AND workshop_code='W01' ORDER BY record_date"
            )
            base = cur.fetchall()
            cur.execute(
                f"SELECT record_date, s_hi, s_lo, s_hi_raw, s_lo_raw, is_alarm "
                f"FROM `{db}`.v_unit_energy_cusum WHERE plant_id='P01' AND workshop_code='W01' ORDER BY record_date"
            )
            cusum = cur.fetchall()
            return base, cusum

    p01_base_before, p01_cusum_before = _snapshot_p01()
    assert len(p01_base_before) == 20
    assert len(p01_cusum_before) == 20

    # Insert P02 with DUPLICATE workshop_code='W01' and radically different magnitudes/spikes
    with conn.cursor() as cur:
        cur.execute(f"USE `{db}`")
        cur.execute(
            "INSERT INTO dim_plant (plant_id, group_id, plant_code, plant_name) "
            "VALUES ('P02', 'G01', 'P02', '高压测试厂')"
        )
        cur.execute(
            "INSERT INTO dim_workshop "
            "(workshop_id, plant_id, workshop_code, workshop_name, process_type, is_continuous, output_unit) "
            "VALUES ('P02-W01', 'P02', 'W01', '熔炼车间', '熔炼', 1, '吨')"
        )
        for i, d in enumerate(days):
            qty = 200.0 + i * 3.0
            cons = 90000.0 + (50000.0 if i >= 12 else 0.0)
            cur.execute(
                "INSERT INTO fact_energy_consumption "
                "(plant_id, record_date, workshop_code, workshop_id, energy_code, consumption, "
                "unit, unit_price, cost, record_status, avg_temperature, data_source, is_production_day, updated_at, is_deleted) "
                "VALUES ('P02', %s, 'W01', 'P02-W01', 'E01', %s, 'kWh', 0.80, %s, '正常', 25.0, 't', 1, '2025-01-25 00:00:00', 0)",
                (d, cons, round(cons * 0.80, 2)),
            )
            cur.execute(
                "INSERT INTO fact_production (plant_id, record_date, workshop_code, workshop_id, output_qty, output_unit) "
                "VALUES ('P02', %s, 'W01', 'P02-W01', %s, '吨')",
                (d, qty),
            )
    conn.commit()

    p01_base_after, p01_cusum_after = _snapshot_p01()
    assert p01_base_after == p01_base_before, "P02/W01 data leaked into P01/W01 v_unit_energy_baseline!"
    assert p01_cusum_after == p01_cusum_before, "P02/W01 data leaked into P01/W01 v_unit_energy_cusum!"

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT COUNT(*) FROM `{db}`.v_unit_energy_cusum WHERE plant_id='P02' AND workshop_code='W01'"
        )
        assert cur.fetchone()[0] == 20


@pytest.mark.db
def test_upgrade_003_in_place_and_repair_replaced_factor_view(isolated_phase1_db, tmp_path):
    conn, db = isolated_phase1_db
    for migration in discover_migrations(MIGRATIONS_DIR):
        if int(migration.version) <= 3:
            (tmp_path / migration.path.name).write_bytes(migration.path.read_bytes())
    apply_migrations(conn, db, migrations_dir=tmp_path)
    assert [m["version"] for m in check_migrations(conn, db)["pending"]] == ["004"]
    assert apply_migrations(conn, db) == ["004_plant_energy_factors"]
    assert apply_migrations(conn, db) == []

    # An older schema repair can replace the view while keeping the migration ledger.
    legacy = (tmp_path / "003_multi_plant_facts_and_views.sql").read_text(encoding="utf-8")
    with conn.cursor() as cur:
        original_view = next(
            stmt for stmt in split_sql(legacy)
            if stmt.startswith("CREATE OR REPLACE VIEW v_energy_enriched ")
        )
        cur.execute(original_view)
    pending = check_migrations(conn, db)["pending"]
    assert [(r["version"], r["reason"]) for r in pending] == [("004", "schema_reconcile_required")]
    assert apply_migrations(conn, db) == ["004_plant_energy_factors"]
    assert check_migrations(conn, db)["up_to_date"]


@pytest.mark.db
def test_reinit_after_migrations_succeeds_and_reconciles_cleanly(isolated_phase1_db):
    conn, db = isolated_phase1_db
    apply_migrations(conn, db)

    # Simulate --init re-running create_table.sql on an already-migrated DB
    _init_phase1_schema(conn, db)

    # check_migrations must detect that 003 needs reconciliation
    mid = check_migrations(conn, db)
    assert mid["schema_migrations_exists"] is True
    assert mid["up_to_date"] is False
    assert any(p["version"] == "003" for p in mid["pending"])

    # apply_migrations restores 003 cleanly without dropping schema_migrations
    reapplied = apply_migrations(conn, db)
    assert "003_multi_plant_facts_and_views" in reapplied
    assert "004_plant_energy_factors" in reapplied
    assert check_migrations(conn, db)["up_to_date"] is True
    assert apply_migrations(conn, db) == []


@pytest.mark.db
def test_load_csv_supports_legacy_csv_with_plant_id_on_migrated_schema(isolated_phase1_db, tmp_path):
    conn, db = isolated_phase1_db
    apply_migrations(conn, db)
    _seed_calendar_days(conn, db, date(2025, 2, 1), 2)

    with conn.cursor() as cur:
        cur.execute("SET GLOBAL local_infile = 1")
        cur.execute(f"USE `{db}`")
        cur.execute(
            "INSERT INTO dim_plant (plant_id, group_id, plant_code, plant_name) "
            "VALUES ('P02', 'G01', 'P02', '二号厂')"
        )
        cur.execute(
            "INSERT INTO dim_workshop "
            "(workshop_id, plant_id, workshop_code, workshop_name, process_type, is_continuous, output_unit) "
            "VALUES ('P02-W01', 'P02', 'W01', '熔炼车间', '熔炼', 1, '吨')"
        )
    conn.commit()

    energy_csv = tmp_path / "legacy_energy.csv"
    energy_csv.write_text(
        ",".join(im.ENERGY_COLS) + "\n"
        "2025-02-01,W01,E01,1234.500,kWh,0.6800,839.46,正常,15.2,csv,1,2025-02-02 01:00:00,0\n",
        encoding="utf-8",
    )
    prod_csv = tmp_path / "legacy_prod.csv"
    prod_csv.write_text(
        ",".join(im.PROD_COLS) + "\n"
        "2025-02-01,W01,88.500,吨\n",
        encoding="utf-8",
    )

    n1 = im.load_csv(
        conn, "fact_energy_consumption", "legacy_energy.csv", im.ENERGY_COLS,
        db, upsert=True, plant_id="P01", source_dir=str(tmp_path),
    )
    n2 = im.load_csv(
        conn, "fact_energy_consumption", "legacy_energy.csv", im.ENERGY_COLS,
        db, upsert=True, plant_id="P02", source_dir=str(tmp_path),
    )
    assert n1 == 1 and n2 == 2

    p1 = im.load_csv(
        conn, "fact_production", "legacy_prod.csv", im.PROD_COLS,
        db, plant_id="P01", source_dir=str(tmp_path),
    )
    p2 = im.load_csv(
        conn, "fact_production", "legacy_prod.csv", im.PROD_COLS,
        db, plant_id="P02", source_dir=str(tmp_path),
    )
    assert p1 == 1 and p2 == 2

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT plant_id, workshop_id, consumption FROM `{db}`.fact_energy_consumption ORDER BY plant_id"
        )
        assert list(cur.fetchall()) == [
            ("P01", "P01-W01", Decimal("1234.500")),
            ("P02", "P02-W01", Decimal("1234.500")),
        ]

    # Also test fallback batch INSERT path (when local_infile is disabled on server)
    # and multi-plant CSV containing explicit plant_id column.
    mp_csv = tmp_path / "multi_plant_energy.csv"
    mp_csv.write_text(
        "plant_id," + ",".join(im.ENERGY_COLS) + "\n"
        "P01,2025-02-02,W01,E01,2000.000,kWh,0.6800,1360.00,正常,14.0,csv,1,2025-02-03 01:00:00,0\n"
        "P02,2025-02-02,W01,E01,3500.000,kWh,0.7000,2450.00,正常,20.0,csv,1,2025-02-03 01:00:00,0\n",
        encoding="utf-8",
    )
    with conn.cursor() as cur:
        cur.execute("SET GLOBAL local_infile = 0")
    try:
        n3 = im.load_csv(
            conn, "fact_energy_consumption", "multi_plant_energy.csv", im.ENERGY_COLS,
            db, upsert=True, source_dir=str(tmp_path),
        )
        assert n3 == 4
    finally:
        with conn.cursor() as cur:
            cur.execute("SET GLOBAL local_infile = 1")

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT plant_id, workshop_id, record_date, consumption "
            f"FROM `{db}`.fact_energy_consumption WHERE record_date='2025-02-02' ORDER BY plant_id"
        )
        assert list(cur.fetchall()) == [
            ("P01", "P01-W01", date(2025, 2, 2), Decimal("2000.000")),
            ("P02", "P02-W01", date(2025, 2, 2), Decimal("3500.000")),
        ]


@pytest.mark.db
def test_assets_repository_full_lifecycle_and_governance_guards(isolated_phase1_db, db_params):
    conn, db = isolated_phase1_db
    apply_migrations(conn, db)

    repo = AssetsRepository(connect_fn=lambda: _connect_raw(db_params, database=db, dict_rows=True))

    # 1. Groups & Plants
    assert repo.list_active_plant_ids() == ["P01"]
    g2 = repo.create_group(group_id="G02", group_name="华南能源集团", actor="tester")
    assert g2["group_id"] == "G02"
    p2 = repo.create_plant(plant_id="P02", group_id="G01", plant_code="P02", plant_name="二号工厂", actor="tester")
    assert p2["plant_id"] == "P02"
    assert repo.list_active_plant_ids() == ["P01", "P02"]
    assert [p["plant_id"] for p in repo.list_plants(allowed_plant_ids=["P02"])] == ["P02"]
    assert repo.update_plant("P02", region="华南", actor="tester")["region"] == "华南"

    # 2. Duplicate workshop_code across plants + Line cross-plant guard
    w_p2 = repo.create_workshop(
        plant_id="P02", workshop_code="W01", workshop_name="熔炼车间",
        process_type="熔炼", is_continuous=True, output_unit="吨", actor="tester",
    )
    assert w_p2["workshop_id"] == "P02-W01"
    line_p1 = repo.create_line(
        plant_id="P01", workshop_id="P01-W01", line_code="L01", line_name="一号产线", actor="tester"
    )
    assert line_p1["line_id"] == "P01-W01-L01"
    with pytest.raises(AssetValidationError, match="跨工厂"):
        repo.create_line(
            plant_id="P01", workshop_id="P02-W01", line_code="L99", line_name="非法跨厂产线", actor="tester"
        )

    # 3. Equipment SCD2 transfer + historical asset tree + cross-plant & overlap rejection
    eq = repo.create_equipment(
        plant_id="P01", equipment_code="EQ-901", equipment_name="中频炉A",
        equipment_type="furnace", equipment_role="process", rated_power_kw=450.0,
        workshop_id="P01-W01", line_id="P01-W01-L01", effective_from="2025-01-01", actor="tester",
    )
    assert eq["equipment_id"] == "P01-EQ-901"
    assert eq["workshop_id"] == "P01-W01"

    # Transfer P01-EQ-901 from P01-W01 to P01-W02 effective 2025-07-01
    new_assign = repo.assign_equipment(
        equipment_id="P01-EQ-901", workshop_id="P01-W02",
        effective_from="2025-07-01", change_reason="workshop_reorg", actor="tester",
    )
    assert new_assign["workshop_id"] == "P01-W02"
    assert new_assign["is_active"] is True

    history = repo.list_equipment_assignments("P01-EQ-901")
    assert len(history) == 2
    assert history[0]["workshop_id"] == "P01-W01"
    assert history[0]["effective_to"] == "2025-06-30"
    assert history[0]["is_active"] is False
    assert history[1]["workshop_id"] == "P01-W02"
    assert history[1]["effective_to"] is None

    # Overlapping historical interval rejected
    with pytest.raises(AssetConflictError):
        repo.assign_equipment(
            equipment_id="P01-EQ-901", workshop_id="P01-W03",
            effective_from="2025-05-01", effective_to="2025-05-15", actor="tester",
        )
    # Cross-plant transfer rejected
    with pytest.raises(AssetValidationError, match="跨工厂"):
        repo.assign_equipment(
            equipment_id="P01-EQ-901", workshop_id="P02-W01",
            effective_from="2025-09-01", actor="tester",
        )

    # Point-in-time historical tree verification
    tree_before = repo.get_asset_tree(plant_id="P01", as_of_date="2025-06-15")
    ws_before = {w["workshop_id"]: w for w in tree_before["groups"][0]["plants"][0]["workshops"]}
    line_eqs_before = [e["equipment_id"] for e in ws_before["P01-W01"]["lines"][0]["equipment"]]
    assert "P01-EQ-901" in line_eqs_before

    tree_after = repo.get_asset_tree(plant_id="P01", as_of_date="2025-07-15")
    ws_after = {w["workshop_id"]: w for w in tree_after["groups"][0]["plants"][0]["workshops"]}
    ws2_eqs_after = [e["equipment_id"] for e in ws_after["P01-W02"]["equipment"]]
    assert "P01-EQ-901" in ws2_eqs_after

    # 4. Meters: submeter guard, cycle guard, cross-plant parent guard, allocation ratio <= 1.0
    m1 = repo.create_meter(
        plant_id="P01", energy_code="E01", meter_code="M-001", meter_name="全厂总电表",
        meter_level="plant", raw_unit="kWh", canonical_unit="kWh",
        multiplier=40.0, is_submeter=False, include_in_plant_total=True, actor="tester",
    )
    m2 = repo.create_meter(
        plant_id="P01", energy_code="E01", meter_code="M-002", meter_name="熔炼车间分表",
        meter_level="workshop", raw_unit="kWh", canonical_unit="kWh",
        parent_meter_id=m1["meter_id"], is_submeter=True, include_in_plant_total=False, actor="tester",
    )
    # Submeter cannot have include_in_plant_total=True
    with pytest.raises(AssetValidationError, match="分表"):
        repo.create_meter(
            plant_id="P01", energy_code="E01", meter_code="M-BAD", meter_name="非法分表",
            meter_level="workshop", raw_unit="kWh", canonical_unit="kWh",
            is_submeter=True, include_in_plant_total=True, actor="tester",
        )
    # Cycle M1 -> M2 -> M1 rejected
    with pytest.raises(AssetValidationError, match="环"):
        repo.update_meter(m1["meter_id"], parent_meter_id=m2["meter_id"], actor="tester")
    # Cross-plant parent rejected
    with pytest.raises(AssetValidationError, match="跨工厂"):
        repo.create_meter(
            plant_id="P02", energy_code="E01", meter_code="M-001", meter_name="二厂表",
            meter_level="plant", raw_unit="kWh", canonical_unit="kWh",
            parent_meter_id=m1["meter_id"], actor="tester",
        )

    # Meter bindings: allocation sum <= 1.0 and cross-plant guard
    b1 = repo.create_meter_binding(
        meter_id=m2["meter_id"], asset_type="workshop", asset_id="P01-W01",
        effective_from="2025-01-01", allocation_ratio=0.6, actor="tester",
    )
    b2 = repo.create_meter_binding(
        meter_id=m2["meter_id"], asset_type="workshop", asset_id="P01-W02",
        effective_from="2025-01-01", allocation_ratio=0.4, actor="tester",
    )
    assert b1["allocation_ratio"] == pytest.approx(0.6)
    assert b2["allocation_ratio"] == pytest.approx(0.4)
    # Adding 0.1 on overlapping dates exceeds 1.0
    with pytest.raises(AssetValidationError, match="超过 1.0"):
        repo.create_meter_binding(
            meter_id=m2["meter_id"], asset_type="workshop", asset_id="P01-W03",
            effective_from="2025-06-01", allocation_ratio=0.1, actor="tester",
        )
    # Cross-plant binding rejected
    with pytest.raises(AssetValidationError, match="跨工厂"):
        repo.create_meter_binding(
            meter_id=m1["meter_id"], asset_type="workshop", asset_id="P02-W01",
            effective_from="2025-01-01", allocation_ratio=1.0, actor="tester",
        )
    # Deactivating binding works
    deact = repo.deactivate_meter_binding(
        b2["id"], meter_id=m2["meter_id"], effective_to="2025-06-30", actor="tester"
    )
    assert deact["is_active"] is False
    assert deact["effective_to"] == "2025-06-30"

    # 5. Cross-plant resolver & audit logs
    resolved = repo.resolve_asset_plants(
        workshop_id="P02-W01", line_id="P01-W01-L01",
        equipment_id="P01-EQ-901", meter_id=m2["meter_id"],
    )
    assert resolved == {
        "workshop_id": "P02",
        "line_id": "P01",
        "equipment_id": "P01",
        "meter_id": "P01",
    }
    assert repo.resolve_asset_plants(workshop_id="P99-W99") == {"workshop_id": None}

    audits = repo.list_audit_logs(plant_id="P01", limit=50)
    assert len(audits) >= 6
    assert any(a["action"] == "assign" and a["entity_id"] == "P01-EQ-901" for a in audits)
