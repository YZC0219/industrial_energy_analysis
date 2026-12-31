"""Operational readiness health check and Prometheus metrics endpoints (v2)."""
from __future__ import annotations

from contextlib import closing
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response

from apps import portfolio_ledger
from apps.api.auth import (
    Principal,
    _jwt_secret,
    _load_token_policies,
    auth_mode,
    get_current_principal,
    load_jwt_users,
)
from apps.api.dependencies import ROOT
from governance.semantic.mysql_source import enabled as mysql_enabled

SERVICE_NAME = "energytrace-platform"
STUDIO_DIST = ROOT / "apps" / "web" / "portfolio-studio" / "dist"
PROMETHEUS_MEDIA_TYPE = "text/plain; version=0.0.4; charset=utf-8"
KNOWN_PROPOSAL_STATUSES: tuple[str, ...] = (
    "approved",
    "dispatched",
    "proposed",
    "rejected",
    "withdrawn",
)
_MAX_TRACKED_ROUTES = 256
_MAX_ROUTE_LENGTH = 128
_VALID_METHOD_RE = re.compile(r"\A[A-Z]{2,16}\Z", re.ASCII)
_STARTED_AT = time.monotonic()

_DYNAMIC_ROUTE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*):[^}]+\}"), r"{\1}"),
    (re.compile(r"(/proposals)/([^/]+)"), r"\1/{id}"),
    (re.compile(r"(/tasks)/([^/]+)"), r"\1/{id}"),
    (re.compile(r"(/incidents)/([^/]+)"), r"\1/{id}"),
    (re.compile(r"(/diagnostics)/(?!ask(?:/|$))([^/]+)"), r"\1/{id}"),
    (re.compile(r"(/documents)/([^/]+)"), r"\1/{id}"),
    (re.compile(r"(/assets/(?:equipment|lines|meters|plants|workshops))/([^/]+)"), r"\1/{id}"),
    (re.compile(r"(/bindings)/([^/]+)"), r"\1/{id}"),
    (re.compile(r"(/semantic/(?:definitions|metrics|queries))/([^/]+)"), r"\1/{id}"),
    (
        re.compile(r"(/api/v2/decisions/data/(?:quality|quarantine|analytics|portfolio-candidates))/([^/]+)"),
        r"\1/{plant_id}",
    ),
    (re.compile(r"(/api/v2/decisions/opsd)/(?!portfolio(?:/|$))([^/]+)"), r"\1/{site}"),
    (re.compile(r"\A(/decisions)/(?!openapi\.json$|docs$)([^/]+)\Z"), r"\1/{asset}"),
    (re.compile(r"\A(/studio)/(.+)\Z"), r"\1/{asset_path}"),
    (
        re.compile(
            r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)"
        ),
        "/{id}",
    ),
    (re.compile(r"/[0-9a-fA-F]{8,}(?=/|$)"), "/{id}"),
    (re.compile(r"/\d+(?=/|$)"), "/{id}"),
)


def uptime_seconds() -> float:
    """Return monotonic process uptime in seconds."""
    return round(max(0.0, time.monotonic() - _STARTED_AT), 3)


def normalize_path_group(path: str) -> str:
    """Group dynamic path identifiers into low-cardinality route templates."""
    if not isinstance(path, str):
        return "/other"
    cleaned = path.split("?", 1)[0].split("#", 1)[0]
    cleaned = cleaned.replace("\r", "").replace("\n", "").replace("\x00", "").strip()
    if not cleaned:
        return "/"
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    cleaned = re.sub(r"/{2,}", "/", cleaned)
    if len(cleaned) > 1 and cleaned.endswith("/"):
        cleaned = cleaned.rstrip("/")
    for pattern, replacement in _DYNAMIC_ROUTE_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > _MAX_ROUTE_LENGTH:
        return "/other"
    return cleaned


def _sanitize_method(method: str) -> str:
    if isinstance(method, str):
        candidate = method.strip().upper()
        if _VALID_METHOD_RE.fullmatch(candidate):
            return candidate
    return "OTHER"


def _sanitize_status(status_code: int) -> str:
    try:
        code = int(status_code)
    except (TypeError, ValueError):
        return "unknown"
    if 100 <= code <= 599:
        return str(code)
    return "unknown"


def _sanitize_duration_ms(duration_ms: float) -> float:
    try:
        value = float(duration_ms)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value) or value < 0.0:
        return 0.0
    return value


def _escape_prom_label(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "")
    )


class _MetricsCollector:
    """Thread-safe in-process HTTP metrics store with bounded route cardinality."""

    def __init__(self, *, max_routes: int = _MAX_TRACKED_ROUTES) -> None:
        self._lock = threading.Lock()
        self._max_routes = max_routes
        self._tracked_routes: set[str] = set()
        self._requests: dict[tuple[str, str, str], int] = {}
        self._duration_sum_ms: dict[tuple[str, str], float] = {}
        self._duration_count: dict[tuple[str, str], int] = {}

    def record(self, method: str, path_group: str, status_code: int, duration_ms: float) -> None:
        norm_method = _sanitize_method(method)
        norm_route = normalize_path_group(path_group)
        norm_status = _sanitize_status(status_code)
        norm_ms = _sanitize_duration_ms(duration_ms)

        with self._lock:
            if norm_route not in self._tracked_routes:
                if len(self._tracked_routes) >= self._max_routes:
                    norm_route = "/other"
                else:
                    self._tracked_routes.add(norm_route)

            req_key = (norm_method, norm_route, norm_status)
            self._requests[req_key] = self._requests.get(req_key, 0) + 1

            dur_key = (norm_method, norm_route)
            self._duration_sum_ms[dur_key] = self._duration_sum_ms.get(dur_key, 0.0) + norm_ms
            self._duration_count[dur_key] = self._duration_count.get(dur_key, 0) + 1

    def snapshot(
        self,
    ) -> tuple[
        dict[tuple[str, str, str], int],
        dict[tuple[str, str], float],
        dict[tuple[str, str], int],
    ]:
        with self._lock:
            return (
                dict(self._requests),
                dict(self._duration_sum_ms),
                dict(self._duration_count),
            )

    def reset(self) -> None:
        with self._lock:
            self._tracked_routes.clear()
            self._requests.clear()
            self._duration_sum_ms.clear()
            self._duration_count.clear()


_METRICS = _MetricsCollector()


def record_http_request(method: str, path_group: str, status_code: int, duration_ms: float) -> None:
    """Record a completed HTTP request into the thread-safe in-process metrics store."""
    _METRICS.record(method, path_group, status_code, duration_ms)


def reset_metrics() -> None:
    """Reset in-process HTTP metrics counters (primarily for isolated tests)."""
    _METRICS.reset()


def _ledger_path() -> Path:
    return Path(os.getenv("ENERGY_DECISIONS_DB", ROOT / "var/decisions.sqlite3"))


def _enterprise_db_path() -> Path:
    env_val = os.getenv("ENERGY_ENTERPRISE_DB", "").strip()
    return Path(env_val) if env_val else ROOT / "var/enterprise_data.db"


def _probe_ledger_read_only(path: Path) -> tuple[bool, bool]:
    """Return (exists, healthy) without ever creating SQLite files or directories."""
    if not path.is_file():
        return False, True
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        return True, True
    except (sqlite3.Error, OSError):
        return True, False


def _enterprise_db_counts() -> tuple[int, int]:
    """Read-only enterprise plant and telemetry row counts; never creates SQLite files."""
    path = _enterprise_db_path()
    if not path.is_file():
        return 0, 0
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name IN ('enterprise_plants', 'meter_telemetry')"
                ).fetchall()
            }
            plants = (
                int(db.execute("SELECT COUNT(*) FROM enterprise_plants").fetchone()[0])
                if "enterprise_plants" in tables
                else 0
            )
            telemetry = (
                int(db.execute("SELECT COUNT(*) FROM meter_telemetry").fetchone()[0])
                if "meter_telemetry" in tables
                else 0
            )
        return plants, telemetry
    except (sqlite3.Error, OSError):
        return 0, 0


def _proposal_status_counts() -> dict[str, int]:
    """Read-only proposal status counts from an existing SQLite ledger; never creates files."""
    counts = {status: 0 for status in KNOWN_PROPOSAL_STATUSES}
    path = _ledger_path()
    if not path.is_file():
        return counts
    scope = portfolio_ledger._scope()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            has_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='portfolio_proposals'"
            ).fetchone()
            if not has_table:
                return counts
            rows = db.execute(
                "SELECT status, COUNT(*) FROM portfolio_proposals WHERE scope = ? GROUP BY status",
                (scope,),
            ).fetchall()
        for status, total in rows:
            if isinstance(status, str) and status:
                counts[status] = int(total)
    except (sqlite3.Error, OSError):
        return counts
    return counts


def _inspect_auth_state() -> tuple[str, bool]:
    """Return (safe_auth_mode, ready) without exposing secrets or raw env values."""
    try:
        mode = auth_mode()
    except HTTPException:
        return "invalid", False
    if mode == "disabled":
        return mode, True
    if mode == "token":
        try:
            _load_token_policies()
        except HTTPException:
            return mode, False
        return mode, True
    if mode == "jwt":
        try:
            _jwt_secret()
            load_jwt_users()
        except HTTPException:
            return mode, False
        revocation_backend = os.getenv("ENERGY_JWT_REVOCATION_BACKEND", "memory").strip().lower()
        if revocation_backend not in ("memory", "redis"):
            return mode, False
        if revocation_backend == "redis" and not os.getenv("ENERGY_REDIS_URL", "").strip():
            return mode, False
        return mode, True
    return "invalid", False


def _inspect_data_backend() -> tuple[str, bool]:
    """Return (safe_data_backend, valid) without exposing raw env values."""
    try:
        return ("mysql" if mysql_enabled() else "csv"), True
    except ValueError:
        return "invalid", False


def _studio_built() -> bool:
    return STUDIO_DIST.is_dir() and (STUDIO_DIST / "index.html").is_file()


def _v1_paths_count() -> int:
    from apps.api.app import app as legacy

    return len(legacy.openapi()["paths"])


def render_prometheus_metrics() -> str:
    """Format current process and portfolio metrics in Prometheus text exposition 0.0.4."""
    requests, duration_sum_ms, duration_count = _METRICS.snapshot()
    mode, _ = _inspect_auth_state()
    proposal_counts = _proposal_status_counts()
    enterprise_plants, enterprise_telemetry_rows = _enterprise_db_counts()

    lines: list[str] = [
        "# HELP energytrace_uptime_seconds Seconds since the EnergyTrace platform process started.",
        "# TYPE energytrace_uptime_seconds gauge",
        f"energytrace_uptime_seconds {uptime_seconds():.3f}",
        "# HELP energytrace_auth_mode_info Active authentication mode configured for the platform.",
        "# TYPE energytrace_auth_mode_info gauge",
        f'energytrace_auth_mode_info{{mode="{_escape_prom_label(mode)}"}} 1',
        "# HELP energytrace_http_requests_total Total HTTP requests handled by the platform.",
        "# TYPE energytrace_http_requests_total counter",
    ]
    for (method, route, status), count in sorted(requests.items()):
        lines.append(
            "energytrace_http_requests_total"
            f'{{method="{_escape_prom_label(method)}",'
            f'route="{_escape_prom_label(route)}",'
            f'status="{_escape_prom_label(status)}"}} {count}'
        )

    lines.extend([
        "# HELP energytrace_http_request_duration_ms HTTP request duration in milliseconds.",
        "# TYPE energytrace_http_request_duration_ms summary",
    ])
    for (method, route), total_ms in sorted(duration_sum_ms.items()):
        labels = (
            f'method="{_escape_prom_label(method)}",'
            f'route="{_escape_prom_label(route)}"'
        )
        lines.append(f"energytrace_http_request_duration_ms_sum{{{labels}}} {total_ms:.3f}")
        lines.append(
            f"energytrace_http_request_duration_ms_count{{{labels}}} {duration_count[(method, route)]}"
        )

    lines.extend([
        "# HELP energytrace_portfolio_proposals_total Current portfolio proposals by approval status.",
        "# TYPE energytrace_portfolio_proposals_total gauge",
    ])
    for status, count in sorted(proposal_counts.items()):
        lines.append(
            f'energytrace_portfolio_proposals_total{{status="{_escape_prom_label(status)}"}} {count}'
        )

    lines.extend([
        "# HELP energytrace_enterprise_plants_total Registered enterprise plants in the telemetry store.",
        "# TYPE energytrace_enterprise_plants_total gauge",
        f"energytrace_enterprise_plants_total {enterprise_plants}",
        "# HELP energytrace_enterprise_telemetry_rows_total Clean ingested enterprise meter telemetry rows.",
        "# TYPE energytrace_enterprise_telemetry_rows_total gauge",
        f"energytrace_enterprise_telemetry_rows_total {enterprise_telemetry_rows}",
    ])

    return "\n".join(lines) + "\n"


router = APIRouter(prefix="/api/v2/decisions/ops", tags=["Ops"])


@router.get("/health")
def ops_health(response: Response) -> dict[str, Any]:
    """Unauthenticated liveness and readiness probe without secrets or filesystem paths."""
    response.headers["Cache-Control"] = "no-store"
    mode, auth_ready = _inspect_auth_state()
    data_backend, backend_valid = _inspect_data_backend()
    ledger_exists, ledger_healthy = _probe_ledger_read_only(_ledger_path())
    ent_exists, ent_healthy = _probe_ledger_read_only(_enterprise_db_path())
    v1_count = _v1_paths_count()
    healthy = auth_ready and backend_valid and ledger_healthy and ent_healthy and v1_count == 33
    return {
        "status": "ok" if healthy else "degraded",
        "service": SERVICE_NAME,
        "device_control": False,
        "auth_mode": mode,
        "data_backend": data_backend,
        "studio_built": _studio_built(),
        "ledger_file_exists": ledger_exists,
        "enterprise_db_exists": ent_exists,
        "uptime_seconds": uptime_seconds(),
        "v1_paths_count": v1_count,
    }


@router.get("/metrics")
def ops_metrics(principal: Principal = Depends(get_current_principal)) -> Response:
    """Prometheus text exposition metrics protected by platform authentication."""
    return Response(
        content=render_prometheus_metrics(),
        media_type=PROMETHEUS_MEDIA_TYPE,
        headers={"Cache-Control": "no-store"},
    )
