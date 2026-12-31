"""Tests for enterprise telemetry ingestion, incremental watermarks, quarantine, and 5-D quality monitor."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from apps.api.routers.enterprise_data import router as enterprise_router
from pipelines.ingestion.enterprise_ingest import EnterpriseDataStore, csv_template


def _build_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    db_file = tmp_path / "enterprise_api.db"
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(db_file))
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    app = FastAPI()
    app.include_router(enterprise_router)
    return TestClient(app)


def test_initial_csv_ingestion_and_watermark_advancement(tmp_path: Path):
    db_path = tmp_path / "enterprise.db"
    store = EnterpriseDataStore(db_path=db_path)

    sample_csv = csv_template(sample=True)
    result = store.ingest_csv(
        "PLANT_SH01",
        sample_csv,
        plant_name="Shanghai Precision Factory",
        industry="Automotive",
        actor="engineer-a",
        source_name="initial_csv",
        mode="incremental",
    )

    assert result["dry_run"] is False
    assert result["total_rows"] == 48
    assert result["inserted_rows"] == 48
    assert result["updated_rows"] == 0
    assert result["unchanged_rows"] == 0
    assert result["quarantined_rows"] == 0
    assert result["watermark_before"] is None
    assert result["watermark_after"] == "2026-01-15T23:00:00Z"
    assert result["quality_score"] >= 95.0
    assert result["grade"] == "A"

    # Confirm WAL mode is enabled on SQLite database
    conn = sqlite3.connect(db_path)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
        count = conn.execute("SELECT COUNT(*) FROM meter_telemetry WHERE plant_id='PLANT_SH01'").fetchone()[0]
        assert count == 48
    finally:
        conn.close()

    plants = store.list_plants()
    assert len(plants) == 1
    assert plants[0]["plant_id"] == "PLANT_SH01"
    assert plants[0]["watermark_utc"] == "2026-01-15T23:00:00Z"
    assert plants[0]["clean_row_count"] == 48
    assert plants[0]["quarantine_count"] == 0


def test_idempotent_reingestion_skips_duplicates(tmp_path: Path):
    store = EnterpriseDataStore(db_path=tmp_path / "idempotent.db")
    csv_data = (
        "meter_id,timestamp_utc,kwh,kw,tariff_yuan_per_kwh,temperature_c\n"
        "MTR-01,2026-02-01T00:00:00Z,100.5,110.0,0.42,15.0\n"
        "MTR-01,2026-02-01T01:00:00+00:00,105.0,112.0,0.42,14.5\n"
    )
    first = store.ingest_csv("P_IDEMP", csv_data)
    assert first["inserted_rows"] == 2
    assert first["unchanged_rows"] == 0

    second = store.ingest_csv("P_IDEMP", csv_data)
    assert second["inserted_rows"] == 0
    assert second["updated_rows"] == 0
    assert second["unchanged_rows"] == 2
    assert second["quarantined_rows"] == 0
    assert second["watermark_before"] == "2026-02-01T01:00:00Z"
    assert second["watermark_after"] == "2026-02-01T01:00:00Z"

    report = store.quality_report("P_IDEMP")
    assert report["dimensions"]["coverage"]["total_clean_rows"] == 2


def test_incremental_advances_watermark_and_quarantines_conflicts_vs_backfill_updates(tmp_path: Path):
    store = EnterpriseDataStore(db_path=tmp_path / "inc_backfill.db")

    # Initial load: 00:00 and 01:00
    store.ingest_records(
        "P_INC",
        [
            {"meter_id": "MTR-01", "timestamp_utc": "2026-03-01T00:00:00Z", "kwh": 50.0, "kw": 55.0},
            {"meter_id": "MTR-01", "timestamp_utc": "2026-03-01T01:00:00Z", "kwh": 60.0, "kw": 65.0},
        ],
        mode="incremental",
    )

    # Incremental batch: one conflicting historical row (01:00 changed kwh 60 -> 99) + one new row (02:00)
    inc = store.ingest_records(
        "P_INC",
        [
            {"meter_id": "MTR-01", "timestamp_utc": "2026-03-01T01:00:00Z", "kwh": 99.0, "kw": 100.0},
            {"meter_id": "MTR-01", "timestamp_utc": "2026-03-01T02:00:00Z", "kwh": 70.0, "kw": 75.0},
        ],
        mode="incremental",
    )
    assert inc["inserted_rows"] == 1
    assert inc["updated_rows"] == 0
    assert inc["quarantined_rows"] == 1
    assert inc["watermark_before"] == "2026-03-01T01:00:00Z"
    assert inc["watermark_after"] == "2026-03-01T02:00:00Z"
    assert inc["quarantined_samples"][0]["error_code"] == "conflict_existing_record"

    # Verify original value at 01:00 was NOT overwritten
    with store.connection() as db:
        row = db.execute(
            "SELECT kwh FROM meter_telemetry WHERE plant_id='P_INC' AND meter_id='MTR-01' AND timestamp_utc='2026-03-01T01:00:00Z'"
        ).fetchone()
        assert row["kwh"] == 60.0

    # Backfill mode explicitly updates historical conflicting row
    bf = store.ingest_records(
        "P_INC",
        [
            {"meter_id": "MTR-01", "timestamp_utc": "2026-03-01T01:00:00Z", "kwh": 99.0, "kw": 100.0},
        ],
        mode="backfill",
    )
    assert bf["updated_rows"] == 1
    assert bf["quarantined_rows"] == 0
    assert bf["late_arriving_rows"] == 1

    with store.connection() as db:
        row = db.execute(
            "SELECT kwh FROM meter_telemetry WHERE plant_id='P_INC' AND meter_id='MTR-01' AND timestamp_utc='2026-03-01T01:00:00Z'"
        ).fetchone()
        assert row["kwh"] == 99.0


def test_bad_data_quarantined_and_never_pollutes_clean_telemetry(tmp_path: Path):
    store = EnterpriseDataStore(db_path=tmp_path / "quarantine.db")
    records = [
        # Valid row (with timezone offset normalized to UTC)
        {
            "meter_id": "MTR-01",
            "timestamp_utc": "2026-04-01T08:00:00+08:00",
            "kwh": 120.0,
            "kw": 130.0,
            "tariff_yuan_per_kwh": 0.85,
            "temperature_c": 22.5,
        },
        # Negative kWh
        {"meter_id": "MTR-01", "timestamp_utc": "2026-04-01T01:00:00Z", "kwh": -5.0},
        # Out-of-range kWh (> 1e7)
        {"meter_id": "MTR-01", "timestamp_utc": "2026-04-01T02:00:00Z", "kwh": 2e7},
        # Bad ISO timestamp
        {"meter_id": "MTR-01", "timestamp_utc": "2026/04/01 03:00:00", "kwh": 50.0},
        # Out-of-range temperature (> 80)
        {"meter_id": "MTR-01", "timestamp_utc": "2026-04-01T04:00:00Z", "kwh": 50.0, "temperature_c": 120.0},
        # Out-of-range tariff (> 50)
        {"meter_id": "MTR-01", "timestamp_utc": "2026-04-01T05:00:00Z", "kwh": 50.0, "tariff_yuan_per_kwh": 99.0},
        # Missing meter_id
        {"meter_id": "   ", "timestamp_utc": "2026-04-01T06:00:00Z", "kwh": 50.0},
        # Invalid number
        {"meter_id": "MTR-01", "timestamp_utc": "2026-04-01T07:00:00Z", "kwh": "not-a-num"},
    ]

    result = store.ingest_records("P_BAD", records)
    assert result["total_rows"] == 8
    assert result["inserted_rows"] == 1
    assert result["quarantined_rows"] == 7
    assert result["watermark_after"] == "2026-04-01T00:00:00Z"

    q_items = store.list_quarantine("P_BAD", limit=20)
    codes = {q["error_code"] for q in q_items}
    assert codes == {
        "negative_kwh",
        "out_of_range_kwh",
        "invalid_timestamp",
        "out_of_range_temp",
        "out_of_range_tariff",
        "missing_meter_id",
        "invalid_number",
    }

    # Only the 1 valid row exists in clean meter_telemetry
    with store.connection() as db:
        rows = db.execute("SELECT timestamp_utc, kwh FROM meter_telemetry WHERE plant_id='P_BAD'").fetchall()
        assert len(rows) == 1
        assert rows[0]["timestamp_utc"] == "2026-04-01T00:00:00Z"
        assert rows[0]["kwh"] == 120.0


def test_dry_run_writes_nothing_to_db(tmp_path: Path):
    db_path = tmp_path / "dryrun.db"
    store = EnterpriseDataStore(db_path=db_path)

    res = store.ingest_csv("P_DRY", csv_template(sample=True), dry_run=True)
    assert res["dry_run"] is True
    assert res["inserted_rows"] == 48
    assert res["quarantined_rows"] == 0
    assert res["watermark_after"] == "2026-01-15T23:00:00Z"
    assert not db_path.exists()
    assert store.list_plants() == []


def test_quality_monitor_detects_hourly_gaps_and_lowers_completeness(tmp_path: Path):
    store = EnterpriseDataStore(db_path=tmp_path / "gaps.db")
    # Hours 0, 1, 2, then a 4-hour gap (3, 4, 5, 6 missing), then 7, 8, 9
    hours = [0, 1, 2, 7, 8, 9]
    records = [
        {
            "meter_id": "MTR-GAP",
            "timestamp_utc": f"2026-05-01T{h:02d}:00:00Z",
            "kwh": 100.0 + h,
        }
        for h in hours
    ]
    store.ingest_records("P_GAP", records)
    report = store.quality_report("P_GAP")

    comp = report["dimensions"]["completeness"]
    assert comp["gap_count"] == 1
    assert comp["missing_hours_total"] == 4
    assert comp["expected_hours_total"] == 10
    assert comp["observed_hours_total"] == 6
    assert comp["score"] == 60.0
    assert report["completeness_score"] == 60.0
    assert len(report["gap_windows"]) == 1
    assert report["gap_windows"][0] == {
        "meter_id": "MTR-GAP",
        "start_utc": "2026-05-01T03:00:00Z",
        "end_utc": "2026-05-01T06:00:00Z",
        "missing_hours": 4,
    }


def test_fastapi_endpoints_end_to_end_and_404(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    client = _build_client(monkeypatch, tmp_path)

    # Empty plant list initially
    resp = client.get("/api/v2/decisions/data/plants")
    assert resp.status_code == 200
    data = resp.json()
    assert data["items"] == []
    assert data["can_write"] is True

    # Download blank & sample CSV templates
    tpl_blank = client.get("/api/v2/decisions/data/template.csv")
    assert tpl_blank.status_code == 200
    assert "text/csv" in tpl_blank.headers["content-type"]
    assert "meter_id,timestamp_utc,kwh" in tpl_blank.text

    tpl_sample = client.get("/api/v2/decisions/data/template.csv?sample=true")
    assert tpl_sample.status_code == 200
    lines = [ln for ln in tpl_sample.text.lstrip("\ufeff").splitlines() if ln.strip()]
    assert len(lines) == 49  # 1 header + 48 rows

    # 404 on unknown plant
    assert client.get("/api/v2/decisions/data/quality/NO_SUCH_PLANT").status_code == 404
    assert client.get("/api/v2/decisions/data/quarantine/NO_SUCH_PLANT").status_code == 404

    # Dry-run ingest via CSV
    dry = client.post(
        "/api/v2/decisions/data/ingest",
        json={
            "plant_id": "P_API01",
            "plant_name": "Suzhou Plant",
            "industry": "Electronics",
            "source_name": "sample_upload",
            "mode": "incremental",
            "dry_run": True,
            "csv": tpl_sample.text,
        },
    )
    assert dry.status_code == 200
    assert dry.json()["dry_run"] is True
    assert dry.json()["inserted_rows"] == 48
    assert client.get("/api/v2/decisions/data/plants").json()["items"] == []

    # Real ingest via CSV
    real = client.post(
        "/api/v2/decisions/data/ingest",
        json={
            "plant_id": "P_API01",
            "plant_name": "Suzhou Plant",
            "industry": "Electronics",
            "source_name": "sample_upload",
            "mode": "incremental",
            "dry_run": False,
            "csv": tpl_sample.text,
        },
    )
    assert real.status_code == 200
    body = real.json()
    assert body["inserted_rows"] == 48
    assert body["quality_report"]["grade"] == "A"

    # Ingest a mix of 1 valid + 1 invalid JSON record
    mixed = client.post(
        "/api/v2/decisions/data/ingest",
        json={
            "plant_id": "P_API01",
            "source_name": "api_delta",
            "mode": "incremental",
            "records": [
                {"meter_id": "MTR-01", "timestamp_utc": "2026-01-16T00:00:00Z", "kwh": 110.0},
                {"meter_id": "MTR-01", "timestamp_utc": "2026-01-16T01:00:00Z", "kwh": -10.0},
            ],
        },
    )
    assert mixed.status_code == 200
    assert mixed.json()["inserted_rows"] == 1
    assert mixed.json()["quarantined_rows"] == 1

    # Plant list now contains P_API01
    plants = client.get("/api/v2/decisions/data/plants").json()["items"]
    assert len(plants) == 1
    assert plants[0]["plant_id"] == "P_API01"
    assert plants[0]["clean_row_count"] == 49
    assert plants[0]["quarantine_count"] == 1

    # Quality report endpoint
    q_rep = client.get("/api/v2/decisions/data/quality/P_API01")
    assert q_rep.status_code == 200
    q_json = q_rep.json()
    assert q_json["watermark_utc"] == "2026-01-16T00:00:00Z"
    assert set(q_json["dimensions"].keys()) == {
        "completeness",
        "validity",
        "timeliness",
        "consistency",
        "coverage",
    }

    # Quarantine endpoint
    quar = client.get("/api/v2/decisions/data/quarantine/P_API01?limit=10")
    assert quar.status_code == 200
    quar_items = quar.json()["items"]
    assert len(quar_items) == 1
    assert quar_items[0]["error_code"] == "negative_kwh"


def test_rbac_viewer_cannot_ingest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    db_file = tmp_path / "rbac.db"
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(db_file))
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv(
        "ENERGY_AUTH_TOKENS_JSON",
        json.dumps(
            {
                "viewer-tok": {
                    "subject": "viewer-1",
                    "role": "plant_viewer",
                    "allowed_plant_ids": ["P_RBAC"],
                }
            }
        ),
    )
    app = FastAPI()
    app.include_router(enterprise_router)
    client = TestClient(app)

    headers = {"Authorization": "Bearer viewer-tok"}
    get_resp = client.get("/api/v2/decisions/data/plants", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["can_write"] is False
    assert get_resp.json()["subject"] == "viewer-1"

    post_resp = client.post(
        "/api/v2/decisions/data/ingest",
        headers=headers,
        json={
            "plant_id": "P_RBAC",
            "records": [{"meter_id": "M1", "timestamp_utc": "2026-01-01T00:00:00Z", "kwh": 10.0}],
        },
    )
    assert post_resp.status_code == 403


def test_overflow_and_non_finite_values_quarantined_and_platform_mounted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    from apps.platform import app as platform_app

    db_file = tmp_path / "overflow.db"
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(db_file))
    monkeypatch.delenv("ENERGY_AUTH_MODE", raising=False)
    store = EnterpriseDataStore(db_path=db_file)
    res = store.ingest_records(
        plant_id="P_EDGE",
        records=[
            {"meter_id": "M1", "timestamp_utc": "2026-01-01T00:00:00Z", "kwh": 100.0},
            {"meter_id": "M1", "timestamp_utc": "2026-01-01T01:00:00Z", "kwh": 10**400},
            {"meter_id": "M1", "timestamp_utc": "2026-01-01T02:00:00Z", "kwh": float("inf")},
        ],
    )
    assert res["inserted_rows"] == 1
    assert res["quarantined_rows"] == 2
    q_rows = store.list_quarantine("P_EDGE")
    assert len(q_rows) == 2

    client = TestClient(platform_app)
    resp = client.get("/api/v2/decisions/data/plants")
    assert resp.status_code == 200
    assert any(p["plant_id"] == "P_EDGE" for p in resp.json()["items"])
