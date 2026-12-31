"""Enterprise meter telemetry ingestion, incremental watermarks, quarantine, and 5-D quality monitor."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import statistics
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / "var" / "enterprise_data.db"
ENV_DB_PATH = "ENERGY_ENTERPRISE_DB"

TEMPLATE_COLUMNS = (
    "meter_id",
    "timestamp_utc",
    "kwh",
    "kw",
    "tariff_yuan_per_kwh",
    "temperature_c",
)
REQUIRED_COLUMNS = frozenset({"meter_id", "timestamp_utc", "kwh"})

_PLANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_ISO_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?$"
)

IngestionMode = Literal["incremental", "backfill"]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_for_json(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Mapping):
        return {str(k): _sanitize_for_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_for_json(v) for v in value]
    return value


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _validate_plant_id(plant_id: str) -> str:
    if not isinstance(plant_id, str):
        raise ValueError("plant_id must be a string")
    cleaned = plant_id.strip()
    if not _PLANT_ID_RE.match(cleaned):
        raise ValueError(
            "plant_id must be 1-64 characters matching [A-Za-z0-9_.-] and start with an alphanumeric character"
        )
    return cleaned


def _parse_iso_utc(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or not _ISO_TS_RE.match(text):
        return None
    normalized = f"{text[:-1]}+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts_dt(ts_utc: str) -> datetime:
    return datetime.strptime(ts_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _parse_finite_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if raw == "":
            return None
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(val):
        return None
    return val


def _is_blank(raw: Any) -> bool:
    if raw is None:
        return True
    if isinstance(raw, str) and raw.strip() == "":
        return True
    return False


def _content_hash(
    kwh: float,
    kw: float | None,
    tariff_yuan_per_kwh: float | None,
    temperature_c: float | None,
) -> str:
    payload = [
        round(kwh, 6),
        round(kw, 6) if kw is not None else None,
        round(tariff_yuan_per_kwh, 6) if tariff_yuan_per_kwh is not None else None,
        round(temperature_c, 6) if temperature_c is not None else None,
    ]
    return hashlib.sha256(_json_dumps(payload).encode("utf-8")).hexdigest()


def _grade_from_score(score: float) -> str:
    if score >= 90.0:
        return "A"
    if score >= 75.0:
        return "B"
    if score >= 60.0:
        return "C"
    return "D"


def _validate_row(
    raw_row: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, tuple[str, str] | None]:
    """Validate and normalize one telemetry row.

    Returns ``(normalized_row, None)`` on success or ``(None, (error_code, error_detail))``
    when the row should be routed to ``telemetry_quarantine``.
    """
    raw_meter = raw_row.get("meter_id")
    if not isinstance(raw_meter, str) or not raw_meter.strip():
        return None, ("missing_meter_id", "meter_id is required and must be a non-empty string")
    meter_id = raw_meter.strip()

    ts_utc = _parse_iso_utc(raw_row.get("timestamp_utc"))
    if ts_utc is None:
        return None, (
            "invalid_timestamp",
            f"timestamp_utc={raw_row.get('timestamp_utc')!r} is not a valid ISO-8601 timestamp",
        )

    raw_kwh = raw_row.get("kwh")
    kwh = _parse_finite_float(raw_kwh)
    if kwh is None:
        return None, ("invalid_number", f"kwh={raw_kwh!r} is not a valid finite number")
    if kwh < 0.0:
        return None, ("negative_kwh", f"kwh={kwh} must be >= 0")
    if kwh > 1e7:
        return None, ("out_of_range_kwh", f"kwh={kwh} exceeds maximum allowed 1e7")

    kw: float | None = None
    if not _is_blank(raw_row.get("kw")):
        kw = _parse_finite_float(raw_row.get("kw"))
        if kw is None or kw < 0.0:
            return None, ("invalid_number", f"kw={raw_row.get('kw')!r} must be a finite float >= 0")

    tariff: float | None = None
    if not _is_blank(raw_row.get("tariff_yuan_per_kwh")):
        tariff = _parse_finite_float(raw_row.get("tariff_yuan_per_kwh"))
        if tariff is None:
            return None, (
                "invalid_number",
                f"tariff_yuan_per_kwh={raw_row.get('tariff_yuan_per_kwh')!r} is not a valid finite number",
            )
        if tariff < 0.0 or tariff > 50.0:
            return None, (
                "out_of_range_tariff",
                f"tariff_yuan_per_kwh={tariff} must be within [0, 50]",
            )

    temp: float | None = None
    if not _is_blank(raw_row.get("temperature_c")):
        temp = _parse_finite_float(raw_row.get("temperature_c"))
        if temp is None:
            return None, (
                "invalid_number",
                f"temperature_c={raw_row.get('temperature_c')!r} is not a valid finite number",
            )
        if temp < -60.0 or temp > 80.0:
            return None, (
                "out_of_range_temp",
                f"temperature_c={temp} must be within [-60, 80]",
            )

    return (
        {
            "meter_id": meter_id,
            "timestamp_utc": ts_utc,
            "kwh": kwh,
            "kw": kw,
            "tariff_yuan_per_kwh": tariff,
            "temperature_c": temp,
            "content_hash": _content_hash(kwh, kw, tariff, temp),
        },
        None,
    )


def _count_kwh_spikes(values: list[float]) -> int:
    """Detect extreme kWh spikes using both 5-sigma and 3*IQR criteria."""
    n = len(values)
    if n < 5:
        return 0
    mean_v = statistics.fmean(values)
    stdev_v = statistics.pstdev(values)
    sorted_v = sorted(values)
    q1 = sorted_v[n // 4]
    q3 = sorted_v[(3 * n) // 4]
    iqr = q3 - q1

    sigma_limit = mean_v + 5.0 * stdev_v if stdev_v > 0 else float("inf")
    iqr_limit = q3 + 3.0 * iqr if iqr > 0 else float("inf")
    threshold = min(sigma_limit, iqr_limit)
    if not math.isfinite(threshold):
        return 0
    return sum(1 for v in values if v > threshold)


def csv_template(sample: bool = False) -> str:
    """Generate a UTF-8 CSV template for enterprise meter telemetry."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(TEMPLATE_COLUMNS)
    if sample:
        base_dt = datetime(2026, 1, 15, 0, 0, 0, tzinfo=timezone.utc)
        meters = [
            ("MTR-01", 120.0, 1.0),
            ("MTR-02", 85.0, 0.85),
        ]
        for meter_id, base_load, scale in meters:
            for hour in range(24):
                ts = (base_dt + timedelta(hours=hour)).strftime("%Y-%m-%dT%H:%M:%SZ")
                # Realistic industrial diurnal profile
                if 8 <= hour < 12 or 14 <= hour < 18:
                    factor = 1.45
                    tariff = 1.18
                elif 12 <= hour < 14 or 18 <= hour < 22:
                    factor = 1.10
                    tariff = 0.78
                else:
                    factor = 0.65
                    tariff = 0.38
                kwh = round(base_load * factor * (1.0 + 0.04 * math.sin(hour * 0.5)) * scale, 2)
                kw = round(kwh * 1.08, 2)
                temp = round(14.0 + 7.5 * math.sin((hour - 6) * math.pi / 12.0), 1)
                writer.writerow([meter_id, ts, kwh, kw, tariff, temp])
    return buf.getvalue()


class EnterpriseDataStore:
    """SQLite (WAL) store for enterprise telemetry ingestion and quality monitoring."""

    def __init__(self, db_path: str | Path | None = None):
        if db_path is not None:
            self.db_path = Path(db_path)
        else:
            env_val = os.getenv(ENV_DB_PATH, "").strip()
            self.db_path = Path(env_val) if env_val else DEFAULT_DB_PATH

    @staticmethod
    def csv_template(sample: bool = False) -> str:
        return csv_template(sample=sample)

    @staticmethod
    def ensure_schema(db: sqlite3.Connection) -> None:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS enterprise_plants (
                plant_id TEXT PRIMARY KEY,
                plant_name TEXT NOT NULL,
                industry TEXT NOT NULL DEFAULT '',
                timezone TEXT NOT NULL DEFAULT 'UTC',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS meter_telemetry (
                plant_id TEXT NOT NULL,
                meter_id TEXT NOT NULL,
                timestamp_utc TEXT NOT NULL,
                kwh REAL NOT NULL,
                kw REAL,
                tariff_yuan_per_kwh REAL,
                temperature_c REAL,
                source_batch_id TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                ingested_at TEXT NOT NULL,
                PRIMARY KEY (plant_id, meter_id, timestamp_utc)
            )
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_meter_telemetry_plant_ts
            ON meter_telemetry(plant_id, timestamp_utc)
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS ingestion_batches (
                batch_id TEXT PRIMARY KEY,
                plant_id TEXT NOT NULL,
                actor TEXT NOT NULL,
                source_name TEXT NOT NULL,
                mode TEXT NOT NULL,
                total_rows INTEGER NOT NULL,
                inserted_rows INTEGER NOT NULL,
                updated_rows INTEGER NOT NULL,
                unchanged_rows INTEGER NOT NULL,
                quarantined_rows INTEGER NOT NULL,
                watermark_before TEXT,
                watermark_after TEXT,
                quality_score REAL NOT NULL,
                quality_summary_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ingestion_batches_plant_created
            ON ingestion_batches(plant_id, created_at DESC)
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_quarantine (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT NOT NULL,
                plant_id TEXT NOT NULL,
                row_number INTEGER NOT NULL,
                raw_payload_json TEXT NOT NULL,
                error_code TEXT NOT NULL,
                error_detail TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_telemetry_quarantine_plant_id
            ON telemetry_quarantine(plant_id, id DESC)
            """
        )

    @contextmanager
    def connection(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            self.ensure_schema(db)
            with db:
                yield db
        finally:
            db.close()

    def _read_existing_state(
        self, db: sqlite3.Connection, plant_id: str
    ) -> tuple[dict[tuple[str, str], str], str | None]:
        rows = db.execute(
            """
            SELECT meter_id, timestamp_utc, content_hash
            FROM meter_telemetry
            WHERE plant_id = ?
            """,
            (plant_id,),
        ).fetchall()
        existing_hashes = {(r["meter_id"], r["timestamp_utc"]): r["content_hash"] for r in rows}
        wm_row = db.execute(
            "SELECT MAX(timestamp_utc) AS wm FROM meter_telemetry WHERE plant_id = ?",
            (plant_id,),
        ).fetchone()
        watermark = wm_row["wm"] if wm_row else None
        return existing_hashes, watermark

    def ingest_csv(
        self,
        plant_id: str,
        csv_text: str,
        *,
        plant_name: str | None = None,
        industry: str | None = None,
        timezone_name: str = "UTC",
        actor: str = "system",
        source_name: str = "csv_upload",
        mode: IngestionMode = "incremental",
        dry_run: bool = False,
        allow_update: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(csv_text, str) or not csv_text.strip():
            raise ValueError("CSV payload must not be empty")
        cleaned_csv = csv_text.lstrip("\ufeff")
        reader = csv.DictReader(io.StringIO(cleaned_csv))
        if not reader.fieldnames:
            raise ValueError("CSV payload is missing a header row")
        normalized_headers = {h.strip() for h in reader.fieldnames if h is not None}
        missing = sorted(REQUIRED_COLUMNS - normalized_headers)
        if missing:
            raise ValueError(f"CSV header is missing required columns: {', '.join(missing)}")

        records: list[dict[str, Any]] = []
        for raw in reader:
            row = {
                (k.strip() if isinstance(k, str) else k): (v.strip() if isinstance(v, str) else v)
                for k, v in raw.items()
                if k is not None
            }
            if all(_is_blank(v) for v in row.values()):
                continue
            records.append(row)

        return self.ingest_records(
            plant_id,
            records,
            plant_name=plant_name,
            industry=industry,
            timezone_name=timezone_name,
            actor=actor,
            source_name=source_name,
            mode=mode,
            dry_run=dry_run,
            allow_update=allow_update,
        )

    def ingest_records(
        self,
        plant_id: str,
        records: Iterable[Mapping[str, Any]],
        *,
        plant_name: str | None = None,
        industry: str | None = None,
        timezone_name: str = "UTC",
        actor: str = "system",
        source_name: str = "json_ingest",
        mode: IngestionMode = "incremental",
        dry_run: bool = False,
        allow_update: bool = False,
    ) -> dict[str, Any]:
        plant_id = _validate_plant_id(plant_id)
        if mode not in ("incremental", "backfill"):
            raise ValueError("mode must be 'incremental' or 'backfill'")
        record_list = list(records)
        if not record_list:
            raise ValueError("At least one telemetry record is required")

        now_iso = _utc_now_iso()
        batch_id = f"batch-{uuid4().hex[:12]}"
        effective_allow_update = (mode == "backfill") or bool(allow_update)

        # Read existing hashes & watermark without mutating DB when dry_run=True
        if dry_run:
            existing_hashes: dict[tuple[str, str], str] = {}
            watermark_before: str | None = None
            if self.db_path.is_file():
                db = sqlite3.connect(self.db_path, timeout=10)
                try:
                    db.row_factory = sqlite3.Row
                    tables = {
                        r["name"]
                        for r in db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                    if "meter_telemetry" in tables:
                        existing_hashes, watermark_before = self._read_existing_state(db, plant_id)
                finally:
                    db.close()

            outcome = self._process_records(
                record_list=record_list,
                existing_hashes=existing_hashes,
                watermark_before=watermark_before,
                allow_update=effective_allow_update,
                batch_id=batch_id,
                plant_id=plant_id,
                now_iso=now_iso,
            )
            clean_total = outcome["inserted_rows"] + outcome["updated_rows"] + outcome["unchanged_rows"]
            projected_validity = round(
                100.0 * clean_total / outcome["total_rows"], 2
            ) if outcome["total_rows"] else 0.0
            return {
                "batch_id": batch_id,
                "plant_id": plant_id,
                "plant_name": (plant_name or plant_id).strip(),
                "actor": actor,
                "source_name": source_name,
                "mode": mode,
                "dry_run": True,
                "total_rows": outcome["total_rows"],
                "inserted_rows": outcome["inserted_rows"],
                "updated_rows": outcome["updated_rows"],
                "unchanged_rows": outcome["unchanged_rows"],
                "quarantined_rows": outcome["quarantined_rows"],
                "late_arriving_rows": outcome["late_arriving_rows"],
                "watermark_before": watermark_before,
                "watermark_after": outcome["watermark_after"],
                "quality_score": projected_validity,
                "grade": _grade_from_score(projected_validity),
                "quarantined_samples": outcome["quarantine_rows"][:20],
                "created_at": now_iso,
            }

        with self.connection() as db:
            existing_plant = db.execute(
                "SELECT * FROM enterprise_plants WHERE plant_id = ?",
                (plant_id,),
            ).fetchone()
            if existing_plant is None:
                resolved_name = (plant_name or plant_id).strip() or plant_id
                resolved_industry = (industry or "").strip()
                resolved_tz = (timezone_name or "UTC").strip() or "UTC"
                db.execute(
                    """
                    INSERT INTO enterprise_plants (
                        plant_id, plant_name, industry, timezone, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (plant_id, resolved_name, resolved_industry, resolved_tz, now_iso, now_iso),
                )
            else:
                resolved_name = (
                    plant_name.strip()
                    if isinstance(plant_name, str) and plant_name.strip()
                    else existing_plant["plant_name"]
                )
                resolved_industry = (
                    industry.strip()
                    if isinstance(industry, str) and industry.strip()
                    else existing_plant["industry"]
                )
                resolved_tz = (
                    timezone_name.strip()
                    if isinstance(timezone_name, str) and timezone_name.strip()
                    else existing_plant["timezone"]
                )
                db.execute(
                    """
                    UPDATE enterprise_plants
                    SET plant_name = ?, industry = ?, timezone = ?, updated_at = ?
                    WHERE plant_id = ?
                    """,
                    (resolved_name, resolved_industry, resolved_tz, now_iso, plant_id),
                )

            existing_hashes, watermark_before = self._read_existing_state(db, plant_id)
            outcome = self._process_records(
                record_list=record_list,
                existing_hashes=existing_hashes,
                watermark_before=watermark_before,
                allow_update=effective_allow_update,
                batch_id=batch_id,
                plant_id=plant_id,
                now_iso=now_iso,
            )

            for item in outcome["to_insert"]:
                db.execute(
                    """
                    INSERT INTO meter_telemetry (
                        plant_id, meter_id, timestamp_utc, kwh, kw,
                        tariff_yuan_per_kwh, temperature_c,
                        source_batch_id, content_hash, ingested_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        plant_id,
                        item["meter_id"],
                        item["timestamp_utc"],
                        item["kwh"],
                        item["kw"],
                        item["tariff_yuan_per_kwh"],
                        item["temperature_c"],
                        batch_id,
                        item["content_hash"],
                        now_iso,
                    ),
                )

            for item in outcome["to_update"]:
                db.execute(
                    """
                    UPDATE meter_telemetry
                    SET kwh = ?, kw = ?, tariff_yuan_per_kwh = ?, temperature_c = ?,
                        source_batch_id = ?, content_hash = ?, ingested_at = ?
                    WHERE plant_id = ? AND meter_id = ? AND timestamp_utc = ?
                    """,
                    (
                        item["kwh"],
                        item["kw"],
                        item["tariff_yuan_per_kwh"],
                        item["temperature_c"],
                        batch_id,
                        item["content_hash"],
                        now_iso,
                        plant_id,
                        item["meter_id"],
                        item["timestamp_utc"],
                    ),
                )

            for q in outcome["quarantine_rows"]:
                db.execute(
                    """
                    INSERT INTO telemetry_quarantine (
                        batch_id, plant_id, row_number, raw_payload_json,
                        error_code, error_detail, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        plant_id,
                        q["row_number"],
                        q["raw_payload_json"],
                        q["error_code"],
                        q["error_detail"],
                        now_iso,
                    ),
                )

            # Insert provisional batch row so quality_report includes this batch's stats
            provisional_summary = {"late_arriving_rows": outcome["late_arriving_rows"]}
            db.execute(
                """
                INSERT INTO ingestion_batches (
                    batch_id, plant_id, actor, source_name, mode,
                    total_rows, inserted_rows, updated_rows, unchanged_rows, quarantined_rows,
                    watermark_before, watermark_after, quality_score, quality_summary_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    plant_id,
                    actor,
                    source_name,
                    mode,
                    outcome["total_rows"],
                    outcome["inserted_rows"],
                    outcome["updated_rows"],
                    outcome["unchanged_rows"],
                    outcome["quarantined_rows"],
                    watermark_before,
                    outcome["watermark_after"],
                    0.0,
                    _json_dumps(provisional_summary),
                    now_iso,
                ),
            )

            report = self._build_quality_report(db, plant_id)
            batch_summary = {
                "late_arriving_rows": outcome["late_arriving_rows"],
                "grade": report["grade"],
                "completeness_score": report["completeness_score"],
                "validity_score": report["validity_score"],
                "timeliness_score": report["timeliness_score"],
                "consistency_score": report["consistency_score"],
                "coverage_score": report["coverage_score"],
            }
            db.execute(
                """
                UPDATE ingestion_batches
                SET quality_score = ?, quality_summary_json = ?
                WHERE batch_id = ?
                """,
                (report["quality_score"], _json_dumps(batch_summary), batch_id),
            )
            # Refresh recent_batches inside returned report with final score
            report = self._build_quality_report(db, plant_id)

        return {
            "batch_id": batch_id,
            "plant_id": plant_id,
            "plant_name": resolved_name,
            "actor": actor,
            "source_name": source_name,
            "mode": mode,
            "dry_run": False,
            "total_rows": outcome["total_rows"],
            "inserted_rows": outcome["inserted_rows"],
            "updated_rows": outcome["updated_rows"],
            "unchanged_rows": outcome["unchanged_rows"],
            "quarantined_rows": outcome["quarantined_rows"],
            "late_arriving_rows": outcome["late_arriving_rows"],
            "watermark_before": watermark_before,
            "watermark_after": outcome["watermark_after"],
            "quality_score": report["quality_score"],
            "grade": report["grade"],
            "quality_report": report,
            "quarantined_samples": outcome["quarantine_rows"][:20],
            "created_at": now_iso,
        }

    def _process_records(
        self,
        *,
        record_list: list[Mapping[str, Any]],
        existing_hashes: dict[tuple[str, str], str],
        watermark_before: str | None,
        allow_update: bool,
        batch_id: str,
        plant_id: str,
        now_iso: str,
    ) -> dict[str, Any]:
        # Track both DB-persisted keys and in-batch pending inserts/updates
        known_hashes = dict(existing_hashes)
        pending_inserts: dict[tuple[str, str], dict[str, Any]] = {}
        pending_updates: dict[tuple[str, str], dict[str, Any]] = {}
        quarantine_rows: list[dict[str, Any]] = []

        inserted_rows = 0
        updated_rows = 0
        unchanged_rows = 0
        late_arriving_rows = 0
        watermark_after = watermark_before

        for idx, raw_row in enumerate(record_list, start=1):
            if not isinstance(raw_row, Mapping):
                quarantine_rows.append(
                    {
                        "batch_id": batch_id,
                        "plant_id": plant_id,
                        "row_number": idx,
                        "raw_payload_json": _json_dumps({"raw": str(raw_row)}),
                        "error_code": "invalid_row",
                        "error_detail": "Record must be a mapping/object",
                        "created_at": now_iso,
                    }
                )
                continue

            normalized, err = _validate_row(raw_row)
            if err is not None:
                error_code, error_detail = err
                quarantine_rows.append(
                    {
                        "batch_id": batch_id,
                        "plant_id": plant_id,
                        "row_number": idx,
                        "raw_payload_json": _json_dumps(_sanitize_for_json(dict(raw_row))),
                        "error_code": error_code,
                        "error_detail": error_detail,
                        "created_at": now_iso,
                    }
                )
                continue

            assert normalized is not None
            key = (normalized["meter_id"], normalized["timestamp_utc"])
            new_hash = normalized["content_hash"]

            if key not in known_hashes:
                known_hashes[key] = new_hash
                pending_inserts[key] = normalized
                inserted_rows += 1
                if watermark_before is not None and normalized["timestamp_utc"] < watermark_before:
                    late_arriving_rows += 1
                if watermark_after is None or normalized["timestamp_utc"] > watermark_after:
                    watermark_after = normalized["timestamp_utc"]
            elif known_hashes[key] == new_hash:
                unchanged_rows += 1
            else:
                if allow_update:
                    known_hashes[key] = new_hash
                    if key in pending_inserts:
                        pending_inserts[key] = normalized
                    else:
                        pending_updates[key] = normalized
                    updated_rows += 1
                    if watermark_before is not None and normalized["timestamp_utc"] < watermark_before:
                        late_arriving_rows += 1
                    if watermark_after is None or normalized["timestamp_utc"] > watermark_after:
                        watermark_after = normalized["timestamp_utc"]
                else:
                    quarantine_rows.append(
                        {
                            "batch_id": batch_id,
                            "plant_id": plant_id,
                            "row_number": idx,
                            "raw_payload_json": _json_dumps(_sanitize_for_json(dict(raw_row))),
                            "error_code": "conflict_existing_record",
                            "error_detail": (
                                f"Conflicting values for ({normalized['meter_id']}, "
                                f"{normalized['timestamp_utc']}) in incremental mode; "
                                "use mode='backfill' to overwrite historical records"
                            ),
                            "created_at": now_iso,
                        }
                    )

        return {
            "total_rows": len(record_list),
            "inserted_rows": inserted_rows,
            "updated_rows": updated_rows,
            "unchanged_rows": unchanged_rows,
            "quarantined_rows": len(quarantine_rows),
            "late_arriving_rows": late_arriving_rows,
            "watermark_after": watermark_after,
            "to_insert": list(pending_inserts.values()),
            "to_update": list(pending_updates.values()),
            "quarantine_rows": quarantine_rows,
        }

    def _build_quality_report(self, db: sqlite3.Connection, plant_id: str) -> dict[str, Any]:
        plant_row = db.execute(
            "SELECT * FROM enterprise_plants WHERE plant_id = ?",
            (plant_id,),
        ).fetchone()
        if plant_row is None:
            raise LookupError(f"Plant '{plant_id}' not found")

        telemetry_rows = db.execute(
            """
            SELECT meter_id, timestamp_utc, kwh, kw, tariff_yuan_per_kwh, temperature_c
            FROM meter_telemetry
            WHERE plant_id = ?
            ORDER BY meter_id ASC, timestamp_utc ASC
            """,
            (plant_id,),
        ).fetchall()

        batches_rows = db.execute(
            """
            SELECT * FROM ingestion_batches
            WHERE plant_id = ?
            ORDER BY created_at DESC, rowid DESC
            """,
            (plant_id,),
        ).fetchall()

        quarantine_count_row = db.execute(
            "SELECT COUNT(*) AS cnt FROM telemetry_quarantine WHERE plant_id = ?",
            (plant_id,),
        ).fetchone()
        quarantined_total = int(quarantine_count_row["cnt"]) if quarantine_count_row else 0

        conflict_count_row = db.execute(
            """
            SELECT COUNT(*) AS cnt FROM telemetry_quarantine
            WHERE plant_id = ? AND error_code = 'conflict_existing_record'
            """,
            (plant_id,),
        ).fetchone()
        conflict_total = int(conflict_count_row["cnt"]) if conflict_count_row else 0

        recent_quarantine_rows = db.execute(
            """
            SELECT id, batch_id, plant_id, row_number, raw_payload_json,
                   error_code, error_detail, created_at
            FROM telemetry_quarantine
            WHERE plant_id = ?
            ORDER BY id DESC
            LIMIT 20
            """,
            (plant_id,),
        ).fetchall()

        # Group telemetry by meter
        by_meter: dict[str, list[sqlite3.Row]] = {}
        all_kwh: list[float] = []
        min_ts_all: str | None = None
        max_ts_all: str | None = None
        for r in telemetry_rows:
            by_meter.setdefault(r["meter_id"], []).append(r)
            all_kwh.append(float(r["kwh"]))
            ts = r["timestamp_utc"]
            if min_ts_all is None or ts < min_ts_all:
                min_ts_all = ts
            if max_ts_all is None or ts > max_ts_all:
                max_ts_all = ts

        # 1. Completeness: hourly continuity per meter
        gap_windows: list[dict[str, Any]] = []
        expected_hours_total = 0
        observed_hours_total = 0
        missing_hours_total = 0
        meter_summary: list[dict[str, Any]] = []

        for meter_id, rows in sorted(by_meter.items()):
            dts = [_parse_ts_dt(r["timestamp_utc"]) for r in rows]
            observed = len(dts)
            expected = int((dts[-1] - dts[0]).total_seconds() // 3600) + 1
            meter_missing = 0
            meter_gaps = 0
            for prev_dt, curr_dt in zip(dts, dts[1:]):
                delta_hours = int((curr_dt - prev_dt).total_seconds() // 3600)
                if delta_hours > 1:
                    missing_hrs = delta_hours - 1
                    meter_missing += missing_hrs
                    meter_gaps += 1
                    gap_windows.append(
                        {
                            "meter_id": meter_id,
                            "start_utc": (prev_dt + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "end_utc": (curr_dt - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "missing_hours": missing_hrs,
                        }
                    )
            expected_hours_total += max(expected, observed)
            observed_hours_total += observed
            missing_hours_total += meter_missing
            kwh_vals = [float(r["kwh"]) for r in rows]
            meter_summary.append(
                {
                    "meter_id": meter_id,
                    "row_count": observed,
                    "min_timestamp_utc": rows[0]["timestamp_utc"],
                    "max_timestamp_utc": rows[-1]["timestamp_utc"],
                    "total_kwh": round(sum(kwh_vals), 3),
                    "avg_kwh": round(statistics.fmean(kwh_vals), 3),
                    "max_kwh": round(max(kwh_vals), 3),
                    "gap_count": meter_gaps,
                    "missing_hours": meter_missing,
                }
            )

        gap_windows.sort(key=lambda g: (-g["missing_hours"], g["start_utc"], g["meter_id"]))
        if expected_hours_total > 0:
            completeness_score = round(
                100.0 * max(0.0, (expected_hours_total - missing_hours_total) / expected_hours_total),
                2,
            )
        else:
            completeness_score = 0.0

        # 2. Validity: clean vs clean + quarantined + extreme spike detection
        clean_total = len(telemetry_rows)
        spike_count = _count_kwh_spikes(all_kwh)
        denom_valid = clean_total + quarantined_total
        if denom_valid > 0:
            clean_ratio = clean_total / denom_valid
            spike_ratio = (spike_count / clean_total) if clean_total > 0 else 0.0
            validity_score = round(
                max(0.0, min(100.0, 100.0 * clean_ratio * max(0.5, 1.0 - spike_ratio))),
                2,
            )
        else:
            clean_ratio = 0.0
            validity_score = 0.0

        # 3. Timeliness: watermark, latest batch time, late-arriving ratio
        latest_batch_at = batches_rows[0]["created_at"] if batches_rows else None
        late_arriving_rows = 0
        total_written_rows = 0
        for b in batches_rows:
            total_written_rows += int(b["inserted_rows"]) + int(b["updated_rows"])
            try:
                summary = json.loads(b["quality_summary_json"] or "{}")
                late_arriving_rows += int(summary.get("late_arriving_rows", 0))
            except (ValueError, TypeError):
                pass
        late_arriving_ratio = (
            round(late_arriving_rows / total_written_rows, 4) if total_written_rows > 0 else 0.0
        )
        if clean_total > 0 and max_ts_all is not None:
            timeliness_score = round(max(0.0, min(100.0, 100.0 - late_arriving_ratio * 50.0)), 2)
        else:
            timeliness_score = 0.0

        # 4. Consistency: duplicate and conflict rates across batches
        total_ingested_rows = sum(int(b["total_rows"]) for b in batches_rows)
        duplicate_rows = sum(int(b["unchanged_rows"]) for b in batches_rows)
        if total_ingested_rows > 0:
            duplicate_rate = round(duplicate_rows / total_ingested_rows, 4)
            conflict_rate = round(conflict_total / total_ingested_rows, 4)
            consistency_score = round(
                max(0.0, min(100.0, 100.0 - conflict_rate * 100.0 - duplicate_rate * 25.0)),
                2,
            )
        else:
            duplicate_rate = 0.0
            conflict_rate = 0.0
            consistency_score = 0.0

        # 5. Coverage: active meters, clean rows, date range
        active_meters = len(by_meter)
        if clean_total > 0:
            coverage_score = round(
                min(
                    100.0,
                    50.0 + min(active_meters, 2) * 15.0 + min(clean_total / 24.0, 1.0) * 20.0,
                ),
                2,
            )
        else:
            coverage_score = 0.0

        overall_score = round(
            0.30 * completeness_score
            + 0.30 * validity_score
            + 0.15 * timeliness_score
            + 0.15 * consistency_score
            + 0.10 * coverage_score,
            2,
        )
        grade = _grade_from_score(overall_score)

        recent_batches = [
            {
                "batch_id": b["batch_id"],
                "plant_id": b["plant_id"],
                "actor": b["actor"],
                "source_name": b["source_name"],
                "mode": b["mode"],
                "total_rows": b["total_rows"],
                "inserted_rows": b["inserted_rows"],
                "updated_rows": b["updated_rows"],
                "unchanged_rows": b["unchanged_rows"],
                "quarantined_rows": b["quarantined_rows"],
                "watermark_before": b["watermark_before"],
                "watermark_after": b["watermark_after"],
                "quality_score": b["quality_score"],
                "created_at": b["created_at"],
            }
            for b in batches_rows[:20]
        ]

        recent_quarantine = [
            {
                "id": q["id"],
                "batch_id": q["batch_id"],
                "plant_id": q["plant_id"],
                "row_number": q["row_number"],
                "raw_payload": json.loads(q["raw_payload_json"]),
                "error_code": q["error_code"],
                "error_detail": q["error_detail"],
                "created_at": q["created_at"],
            }
            for q in recent_quarantine_rows
        ]

        return {
            "plant": {
                "plant_id": plant_row["plant_id"],
                "plant_name": plant_row["plant_name"],
                "industry": plant_row["industry"],
                "timezone": plant_row["timezone"],
                "created_at": plant_row["created_at"],
                "updated_at": plant_row["updated_at"],
            },
            "watermark_utc": max_ts_all,
            "quality_score": overall_score,
            "grade": grade,
            "completeness_score": completeness_score,
            "validity_score": validity_score,
            "timeliness_score": timeliness_score,
            "consistency_score": consistency_score,
            "coverage_score": coverage_score,
            "dimensions": {
                "completeness": {
                    "score": completeness_score,
                    "gap_count": len(gap_windows),
                    "missing_hours_total": missing_hours_total,
                    "expected_hours_total": expected_hours_total,
                    "observed_hours_total": observed_hours_total,
                },
                "validity": {
                    "score": validity_score,
                    "clean_rows": clean_total,
                    "quarantined_rows": quarantined_total,
                    "clean_ratio": round(clean_ratio, 4),
                    "spike_count": spike_count,
                },
                "timeliness": {
                    "score": timeliness_score,
                    "watermark_utc": max_ts_all,
                    "latest_batch_at": latest_batch_at,
                    "late_arriving_rows": late_arriving_rows,
                    "late_arriving_ratio": late_arriving_ratio,
                },
                "consistency": {
                    "score": consistency_score,
                    "total_ingested_rows": total_ingested_rows,
                    "duplicate_rows": duplicate_rows,
                    "conflict_rows": conflict_total,
                    "duplicate_rate": duplicate_rate,
                    "conflict_rate": conflict_rate,
                },
                "coverage": {
                    "score": coverage_score,
                    "active_meters": active_meters,
                    "total_clean_rows": clean_total,
                    "min_timestamp_utc": min_ts_all,
                    "max_timestamp_utc": max_ts_all,
                },
            },
            "gap_windows": gap_windows[:10],
            "recent_batches": recent_batches,
            "recent_quarantine": recent_quarantine,
            "meter_summary": meter_summary,
        }

    def quality_report(self, plant_id: str) -> dict[str, Any]:
        plant_id = _validate_plant_id(plant_id)
        if not self.db_path.is_file():
            raise LookupError(f"Plant '{plant_id}' not found")
        with self.connection() as db:
            return self._build_quality_report(db, plant_id)

    def list_plants(self) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        with self.connection() as db:
            plants = db.execute(
                "SELECT * FROM enterprise_plants ORDER BY updated_at DESC, plant_id ASC"
            ).fetchall()
            items: list[dict[str, Any]] = []
            for p in plants:
                pid = p["plant_id"]
                tel = db.execute(
                    """
                    SELECT COUNT(*) AS clean_rows,
                           COUNT(DISTINCT meter_id) AS active_meters,
                           MAX(timestamp_utc) AS watermark_utc
                    FROM meter_telemetry
                    WHERE plant_id = ?
                    """,
                    (pid,),
                ).fetchone()
                q_row = db.execute(
                    "SELECT COUNT(*) AS cnt FROM telemetry_quarantine WHERE plant_id = ?",
                    (pid,),
                ).fetchone()
                b_row = db.execute(
                    """
                    SELECT quality_score, created_at
                    FROM ingestion_batches
                    WHERE plant_id = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT 1
                    """,
                    (pid,),
                ).fetchone()
                b_cnt = db.execute(
                    "SELECT COUNT(*) AS cnt FROM ingestion_batches WHERE plant_id = ?",
                    (pid,),
                ).fetchone()
                latest_score = float(b_row["quality_score"]) if b_row else 0.0
                items.append(
                    {
                        "plant_id": pid,
                        "plant_name": p["plant_name"],
                        "industry": p["industry"],
                        "timezone": p["timezone"],
                        "created_at": p["created_at"],
                        "updated_at": p["updated_at"],
                        "watermark_utc": tel["watermark_utc"] if tel else None,
                        "clean_row_count": int(tel["clean_rows"]) if tel else 0,
                        "active_meters": int(tel["active_meters"]) if tel else 0,
                        "quarantine_count": int(q_row["cnt"]) if q_row else 0,
                        "batch_count": int(b_cnt["cnt"]) if b_cnt else 0,
                        "latest_quality_score": latest_score,
                        "latest_grade": _grade_from_score(latest_score),
                        "last_ingested_at": b_row["created_at"] if b_row else None,
                    }
                )
            return items

    def list_quarantine(self, plant_id: str, limit: int = 50) -> list[dict[str, Any]]:
        plant_id = _validate_plant_id(plant_id)
        if not self.db_path.is_file():
            raise LookupError(f"Plant '{plant_id}' not found")
        with self.connection() as db:
            exists = db.execute(
                "SELECT 1 FROM enterprise_plants WHERE plant_id = ?",
                (plant_id,),
            ).fetchone()
            if exists is None:
                raise LookupError(f"Plant '{plant_id}' not found")
            rows = db.execute(
                """
                SELECT id, batch_id, plant_id, row_number, raw_payload_json,
                       error_code, error_detail, created_at
                FROM telemetry_quarantine
                WHERE plant_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (plant_id, max(1, min(int(limit), 500))),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "batch_id": r["batch_id"],
                    "plant_id": r["plant_id"],
                    "row_number": r["row_number"],
                    "raw_payload": json.loads(r["raw_payload_json"]),
                    "error_code": r["error_code"],
                    "error_detail": r["error_detail"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
