"""Tests for v2 operational health, Prometheus metrics, Request-ID middleware, and OpenAPI invariants."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import re
from typing import Any

from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
import pytest

from apps.api import auth
from apps.api.app import app as legacy
from apps.api.routers import ops
from apps.opsd_portfolio_plan import DEFAULT_OPSD_POLICY
from apps.platform import ObservabilityMiddleware, app
from pipelines.ingestion.enterprise_ingest import EnterpriseDataStore

HEALTH_URL = "/api/v2/decisions/ops/health"
METRICS_URL = "/api/v2/decisions/ops/metrics"
OPT_URL = "/api/v2/decisions/opsd/portfolio/optimize"
PROPOSALS_URL = "/api/v2/decisions/opsd/portfolio/proposals"

STRONG_SECRET = "EnergyTrace-Ops-Test-JWT-Secret-Key-2026-HighEntropy-554433!"
HEX16_RE = re.compile(r"\A[0-9a-f]{16}\Z")
PROM_SAMPLE_RE = re.compile(
    r'\A(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)'
    r'(?:\{(?P<labels>[a-zA-Z_][a-zA-Z0-9_]*="(?:\\.|[^"\\])*"'
    r'(?:,[a-zA-Z_][a-zA-Z0-9_]*="(?:\\.|[^"\\])*")*)\})?'
    r' (?P<value>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\Z'
)


@pytest.fixture(autouse=True)
def clean_observability_state():
    ops.reset_metrics()
    auth._MEMORY_REVOCATIONS.clear()
    yield
    ops.reset_metrics()
    auth._MEMORY_REVOCATIONS.clear()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    db_path = tmp_path / "never_created_dir" / "decisions.sqlite3"
    ent_db_path = tmp_path / "never_created_enterprise_dir" / "enterprise_data.db"
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(db_path))
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(ent_db_path))
    with TestClient(app) as session:
        yield session, db_path


def _parse_prometheus(text: str) -> dict[str, list[tuple[str, float]]]:
    """Validate Prometheus 0.0.4 exposition syntax and return metric samples."""
    assert text.endswith("\n")
    samples: dict[str, list[tuple[str, float]]] = {}
    for line in text.splitlines():
        assert line, "unexpected blank line in Prometheus exposition"
        if line.startswith("# HELP ") or line.startswith("# TYPE "):
            parts = line.split(" ", 3)
            assert len(parts) >= 4
            continue
        match = PROM_SAMPLE_RE.fullmatch(line)
        assert match is not None, f"invalid Prometheus line: {line!r}"
        name = match.group("name")
        labels = match.group("labels") or ""
        value = float(match.group("value"))
        samples.setdefault(name, []).append((labels, value))
    return samples


def _configure_jwt(monkeypatch) -> None:
    monkeypatch.setenv("ENERGY_AUTH_MODE", "jwt")
    monkeypatch.setenv("ENERGY_JWT_SECRET", STRONG_SECRET)
    monkeypatch.setenv("ENERGY_JWT_REVOCATION_BACKEND", "memory")
    monkeypatch.setenv(
        "ENERGY_JWT_USERS_JSON",
        json.dumps({
            "ops_reader": {
                "subject": "ops_jwt_user",
                "role": "plant_viewer",
                "allowed_plant_ids": ["REAL_OPSD_DE"],
                "password_hash": auth.hash_password("OpsJwtPass!2026", iterations=100_000),
            },
        }),
    )


def test_health_unauthenticated_no_leaks_and_zero_sqlite_creation(client, monkeypatch, tmp_path):
    session, db_path = client

    # Disabled mode: healthy, no SQLite file or parent dir created.
    res = session.get(HEALTH_URL)
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "energytrace-platform"
    assert body["device_control"] is False
    assert body["auth_mode"] == "disabled"
    assert body["data_backend"] == "csv"
    assert isinstance(body["studio_built"], bool)
    assert body["ledger_file_exists"] is False
    assert body["enterprise_db_exists"] is False
    assert isinstance(body["uptime_seconds"], float) and body["uptime_seconds"] >= 0.0
    assert body["v1_paths_count"] == 33
    assert not db_path.exists()
    assert not db_path.parent.exists()

    # Token & JWT modes: /health remains unauthenticated and leaks zero secrets or OS paths.
    secret_token = "SUPER-SECRET-TOKEN-DO-NOT-LEAK-987654"
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv(
        "ENERGY_AUTH_TOKENS_JSON",
        json.dumps({
            secret_token: {
                "subject": "secret_user",
                "role": "plant_viewer",
                "allowed_plant_ids": ["P01"],
            }
        }),
    )
    tok_res = session.get(HEALTH_URL)
    assert tok_res.status_code == 200
    tok_text = tok_res.text
    assert tok_res.json()["status"] == "ok" and tok_res.json()["auth_mode"] == "token"
    for forbidden in (secret_token, "secret_user", str(tmp_path), str(db_path), "decisions.sqlite3", ":\\"):
        assert forbidden not in tok_text

    _configure_jwt(monkeypatch)
    jwt_res = session.get(HEALTH_URL)
    assert jwt_res.status_code == 200
    jwt_text = jwt_res.text
    assert jwt_res.json()["status"] == "ok" and jwt_res.json()["auth_mode"] == "jwt"
    for forbidden in (STRONG_SECRET, "OpsJwtPass!2026", "ops_jwt_user", str(tmp_path), "decisions.sqlite3", ":\\"):
        assert forbidden not in jwt_text

    # Misconfigured auth mode -> degraded + safe "invalid" label (never echoes raw invalid env value).
    monkeypatch.setenv("ENERGY_AUTH_MODE", "secret-typo-mode-xyz")
    bad_mode = session.get(HEALTH_URL)
    assert bad_mode.status_code == 200
    assert bad_mode.json()["status"] == "degraded"
    assert bad_mode.json()["auth_mode"] == "invalid"
    assert "secret-typo-mode-xyz" not in bad_mode.text

    # Misconfigured JWT secret -> degraded without leaking weak secret.
    monkeypatch.setenv("ENERGY_AUTH_MODE", "jwt")
    monkeypatch.setenv("ENERGY_JWT_SECRET", "weak-secret-should-not-leak")
    bad_jwt = session.get(HEALTH_URL)
    assert bad_jwt.status_code == 200
    assert bad_jwt.json()["status"] == "degraded"
    assert bad_jwt.json()["auth_mode"] == "jwt"
    assert "weak-secret-should-not-leak" not in bad_jwt.text

    # Corrupt existing SQLite file -> degraded, ledger_file_exists=True, zero OS path leakage.
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    corrupt_db = tmp_path / "corrupt.sqlite3"
    corrupt_db.write_bytes(b"not-a-valid-sqlite-database")
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(corrupt_db))
    bad_db = session.get(HEALTH_URL)
    assert bad_db.status_code == 200
    assert bad_db.json()["status"] == "degraded"
    assert bad_db.json()["ledger_file_exists"] is True
    assert str(corrupt_db) not in bad_db.text and "corrupt.sqlite3" not in bad_db.text

    # Data backend reporting reflects mysql vs csv safely.
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(db_path))
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    mysql_res = session.get(HEALTH_URL)
    assert mysql_res.status_code == 200
    assert mysql_res.json()["data_backend"] == "mysql" and mysql_res.json()["status"] == "ok"
    assert not db_path.exists()


def test_request_id_echo_sanitization_timing_and_response_types(client):
    session, _ = client

    # Valid X-Request-ID is echoed verbatim and X-Response-Time-Ms is a valid float.
    valid_id = "trace-2026_abc.01-Z"
    ok = session.get(HEALTH_URL, headers={"X-Request-ID": valid_id})
    assert ok.status_code == 200
    assert ok.headers["x-request-id"] == valid_id
    assert float(ok.headers["x-response-time-ms"]) >= 0.0

    # Missing X-Request-ID generates a 16-char hex ID.
    gen = session.get(HEALTH_URL)
    assert HEX16_RE.fullmatch(gen.headers["x-request-id"])
    assert float(gen.headers["x-response-time-ms"]) >= 0.0

    # Unsafe X-Request-ID values via HTTP are replaced with a fresh 16-char hex ID.
    for unsafe in ("../etc/passwd", "../", "bad id", "a" * 65, "", "id;evil=1", "req/123"):
        resp = session.get(HEALTH_URL, headers={"X-Request-ID": unsafe})
        assert resp.status_code == 200
        returned = resp.headers["x-request-id"]
        assert returned != unsafe and HEX16_RE.fullmatch(returned)
        assert float(resp.headers["x-response-time-ms"]) >= 0.0

    # Raw CRLF / trailing-newline / duplicate X-Request-ID headers tested directly via ASGI middleware.
    async def run_asgi(raw_headers: list[tuple[bytes, bytes]]) -> tuple[dict[str, str], bytes]:
        async def stream_app(scope, receive, send):
            async def chunks():
                yield b"chunk-1-"
                yield b"chunk-2"

            response = StreamingResponse(chunks(), media_type="text/plain")
            await response(scope, receive, send)

        wrapped = ObservabilityMiddleware(stream_app)
        sent: list[dict[str, Any]] = []
        never_disconnect = asyncio.Event()

        async def receive():
            await never_disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/stream-check",
            "raw_path": b"/stream-check",
            "query_string": b"",
            "headers": raw_headers,
        }
        await wrapped(scope, receive, send)
        start_msg = next(m for m in sent if m["type"] == "http.response.start")
        hdrs = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start_msg["headers"]}
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return hdrs, body

    for bad_raw in (
        [(b"x-request-id", b"evil\r\nX-Injected: yes")],
        [(b"x-request-id", b"trailing-newline\n")],
        [(b"x-request-id", b"../traversal")],
        [(b"x-request-id", b"id-one"), (b"x-request-id", b"id-two")],
    ):
        hdrs, body = asyncio.run(run_asgi(bad_raw))
        assert body == b"chunk-1-chunk-2"
        assert HEX16_RE.fullmatch(hdrs["x-request-id"])
        assert "\r" not in hdrs["x-request-id"] and "\n" not in hdrs["x-request-id"]
        assert float(hdrs["x-response-time-ms"]) >= 0.0

    # FileResponse and custom 422 error handler remain unbroken and carry observability headers.
    asset = session.get("/decisions/workspace.js", headers={"X-Request-ID": "file-check.1"})
    assert asset.status_code == 200 and asset.headers["x-request-id"] == "file-check.1"
    assert float(asset.headers["x-response-time-ms"]) >= 0.0 and len(asset.content) > 0

    val_err = session.post(OPT_URL, json={**DEFAULT_OPSD_POLICY, "extra_field": 1}, headers={"X-Request-ID": "err-422"})
    assert val_err.status_code == 422 and "请检查输入字段" in val_err.json()["detail"]
    assert val_err.headers["x-request-id"] == "err-422"
    assert float(val_err.headers["x-response-time-ms"]) >= 0.0


def test_metrics_prometheus_format_cardinality_and_proposal_gauges(client):
    session, db_path = client

    # Hit health twice + 5 different proposal IDs + 5 random unmatched 404 URLs.
    assert session.get(HEALTH_URL).status_code == 200
    assert session.get(HEALTH_URL).status_code == 200
    for idx in range(5):
        assert session.get(f"{PROPOSALS_URL}/missing-id-{idx:04d}").status_code == 404
        assert session.get(f"/random-probe-{idx}-abcdef1234").status_code == 404

    # Empty DB: metrics returns valid Prometheus text, zero proposal gauges, and creates zero SQLite files!
    m1 = session.get(METRICS_URL)
    assert m1.status_code == 200
    assert m1.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    assert m1.headers["cache-control"] == "no-store"
    assert not db_path.exists()
    assert not db_path.parent.exists()

    parsed = _parse_prometheus(m1.text)
    assert "energytrace_uptime_seconds" in parsed
    assert parsed["energytrace_uptime_seconds"][0][1] >= 0.0
    assert ('mode="disabled"', 1.0) in parsed["energytrace_auth_mode_info"]

    req_map = dict(parsed["energytrace_http_requests_total"])
    assert req_map['method="GET",route="/api/v2/decisions/ops/health",status="200"'] == 2.0
    # Dynamic proposal IDs grouped into a single low-cardinality route!
    assert req_map['method="GET",route="/api/v2/decisions/opsd/portfolio/proposals/{id}",status="404"'] == 5.0
    assert not any("missing-id-" in labels for labels, _ in parsed["energytrace_http_requests_total"])
    # Arbitrary 404 probes grouped into /unmatched!
    assert req_map['method="GET",route="/unmatched",status="404"'] == 5.0
    assert not any("random-probe-" in labels for labels, _ in parsed["energytrace_http_requests_total"])

    sum_map = dict(parsed["energytrace_http_request_duration_ms_sum"])
    cnt_map = dict(parsed["energytrace_http_request_duration_ms_count"])
    health_key = 'method="GET",route="/api/v2/decisions/ops/health"'
    assert cnt_map[health_key] == 2.0 and sum_map[health_key] >= 0.0
    prop_key = 'method="GET",route="/api/v2/decisions/opsd/portfolio/proposals/{id}"'
    assert cnt_map[prop_key] == 5.0 and sum_map[prop_key] >= 0.0

    prop_gauges = dict(parsed["energytrace_portfolio_proposals_total"])
    for st in ("approved", "dispatched", "proposed", "rejected", "withdrawn"):
        assert prop_gauges[f'status="{st}"'] == 0.0

    # Create a real proposal -> proposed=1, approve -> approved=1, dispatch -> dispatched=1.
    opt = session.post(OPT_URL, json=DEFAULT_OPSD_POLICY)
    assert opt.status_code == 200
    created = session.post(PROPOSALS_URL, json={
        "title": "观测指标验证组合",
        "actor": "能源经理",
        "rationale": "验证 Prometheus 立项状态指标",
        "request": DEFAULT_OPSD_POLICY,
        "portfolio_token": opt.json()["portfolio_token"],
    })
    assert created.status_code == 201
    pid = created.json()["id"]

    m2 = _parse_prometheus(session.get(METRICS_URL).text)
    assert dict(m2["energytrace_portfolio_proposals_total"])['status="proposed"'] == 1.0
    assert dict(m2["energytrace_portfolio_proposals_total"])['status="approved"'] == 0.0

    approved = session.post(f"{PROPOSALS_URL}/{pid}/events", json={
        "operation": "approve", "revision": 1, "actor": "副总", "note": "同意立项",
    })
    assert approved.status_code == 200
    m3 = _parse_prometheus(session.get(METRICS_URL).text)
    assert dict(m3["energytrace_portfolio_proposals_total"])['status="proposed"'] == 0.0
    assert dict(m3["energytrace_portfolio_proposals_total"])['status="approved"'] == 1.0

    # Health now sees ledger_file_exists=True and stays healthy.
    h_after = session.get(HEALTH_URL).json()
    assert h_after["status"] == "ok" and h_after["ledger_file_exists"] is True

    # Thread-safety check on concurrent record_http_request calls + direct dynamic path grouping.
    def _record_batch(i: int) -> None:
        ops.record_http_request("GET", f"/proposals/abc{i:05d}def", 200, 1.5)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_record_batch, range(40)))
    m4 = _parse_prometheus(session.get(METRICS_URL).text)
    assert dict(m4["energytrace_http_requests_total"])['method="GET",route="/proposals/{id}",status="200"'] == 40.0
    assert dict(m4["energytrace_http_request_duration_ms_count"])['method="GET",route="/proposals/{id}"'] == 40.0
    assert dict(m4["energytrace_http_request_duration_ms_sum"])['method="GET",route="/proposals/{id}"'] == pytest.approx(60.0)


def test_metrics_auth_enforcement_token_and_jwt_modes(client, monkeypatch):
    session, db_path = client

    # Token mode: 401 without/invalid token, 200 with valid Bearer or X-API-Token.
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv(
        "ENERGY_AUTH_TOKENS_JSON",
        json.dumps({
            "metrics-reader-tok": {
                "subject": "metrics_scraper",
                "role": "plant_viewer",
                "allowed_plant_ids": ["P01"],
            }
        }),
    )
    unauth_tok = session.get(METRICS_URL)
    assert unauth_tok.status_code == 401
    assert unauth_tok.headers.get("www-authenticate") == "Bearer"
    assert session.get(METRICS_URL, headers={"Authorization": "Bearer wrong-token"}).status_code == 401

    ok_bearer = session.get(METRICS_URL, headers={"Authorization": "Bearer metrics-reader-tok"})
    assert ok_bearer.status_code == 200
    assert ('mode="token"', 1.0) in _parse_prometheus(ok_bearer.text)["energytrace_auth_mode_info"]

    ok_api_hdr = session.get(METRICS_URL, headers={"X-API-Token": "metrics-reader-tok"})
    assert ok_api_hdr.status_code == 200

    # JWT mode: 401 without token or with refresh cookie as Bearer, 200 with valid access JWT.
    _configure_jwt(monkeypatch)
    unauth_jwt = session.get(METRICS_URL)
    assert unauth_jwt.status_code == 401
    assert unauth_jwt.headers.get("www-authenticate") == "Bearer"

    login = session.post("/api/v2/decisions/auth/login", json={
        "username": "ops_reader",
        "password": "OpsJwtPass!2026",
    })
    assert login.status_code == 200
    access_token = login.json()["access_token"]
    refresh_cookie = session.cookies.get("energytrace_refresh")
    assert refresh_cookie

    assert session.get(METRICS_URL, headers={"Authorization": f"Bearer {refresh_cookie}"}).status_code == 401
    ok_jwt = session.get(METRICS_URL, headers={"Authorization": f"Bearer {access_token}"})
    assert ok_jwt.status_code == 200
    assert ('mode="jwt"', 1.0) in _parse_prometheus(ok_jwt.text)["energytrace_auth_mode_info"]

    # Invalid auth mode fails closed with 503 on /metrics.
    monkeypatch.setenv("ENERGY_AUTH_MODE", "invalid_mode_value")
    assert session.get(METRICS_URL).status_code == 503
    assert not db_path.exists()


def test_openapi_v1_frozen_at_33_and_v2_scoped_with_ops(client, monkeypatch):
    session, _ = client

    for mode in ("disabled", "token", "jwt"):
        with monkeypatch.context() as mp:
            if mode == "jwt":
                _configure_jwt(mp)
            elif mode == "token":
                mp.setenv("ENERGY_AUTH_MODE", "token")
                mp.setenv("ENERGY_AUTH_TOKENS_JSON", "{}")
            else:
                mp.setenv("ENERGY_AUTH_MODE", "disabled")
            v1_paths = session.get("/openapi.json").json()["paths"]
            assert len(v1_paths) == 33
            assert v1_paths == legacy.openapi()["paths"]
            assert not any(p.startswith(("/api/v2/", "/studio")) for p in v1_paths)

    v2_paths = session.get("/decisions/openapi.json").json()["paths"]
    assert all(p.startswith("/api/v2/decisions/") for p in v2_paths)
    assert set(v2_paths[HEALTH_URL]) == {"get"}
    assert set(v2_paths[METRICS_URL]) == {"get"}


def test_enterprise_data_route_normalization():
    assert (
        ops.normalize_path_group("/api/v2/decisions/data/analytics/cn_plant_01")
        == "/api/v2/decisions/data/analytics/{plant_id}"
    )
    assert (
        ops.normalize_path_group("/api/v2/decisions/data/portfolio-candidates/cn_plant_01")
        == "/api/v2/decisions/data/portfolio-candidates/{plant_id}"
    )
    assert (
        ops.normalize_path_group("/api/v2/decisions/data/quality/cn_plant_01")
        == "/api/v2/decisions/data/quality/{plant_id}"
    )
    assert (
        ops.normalize_path_group("/api/v2/decisions/data/quarantine/cn_plant_01")
        == "/api/v2/decisions/data/quarantine/{plant_id}"
    )


def test_enterprise_db_health_and_metrics_observability(client, monkeypatch, tmp_path):
    session, _ = client

    missing_ent_db = tmp_path / "missing_ent_dir" / "enterprise_data.db"
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(missing_ent_db))

    # Absent enterprise DB: healthy, enterprise_db_exists=False, metrics report 0, zero file creation.
    h_missing = session.get(HEALTH_URL)
    assert h_missing.status_code == 200
    assert h_missing.json()["status"] == "ok"
    assert h_missing.json()["enterprise_db_exists"] is False
    assert not missing_ent_db.exists()
    assert not missing_ent_db.parent.exists()

    m_missing = _parse_prometheus(session.get(METRICS_URL).text)
    assert m_missing["energytrace_enterprise_plants_total"] == [("", 0.0)]
    assert m_missing["energytrace_enterprise_telemetry_rows_total"] == [("", 0.0)]
    assert not missing_ent_db.exists()
    assert not missing_ent_db.parent.exists()

    # Populated enterprise DB (WAL mode): health reports enterprise_db_exists=True and metrics match exact counts.
    populated_ent_db = tmp_path / "ent_store" / "enterprise_data.db"
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(populated_ent_db))
    store = EnterpriseDataStore(populated_ent_db)
    store.ingest_records(
        "cn_plant_01",
        [
            {"meter_id": "M1", "timestamp_utc": "2026-01-15T00:00:00Z", "kwh": 100.0},
            {"meter_id": "M1", "timestamp_utc": "2026-01-15T01:00:00Z", "kwh": 110.0},
            {"meter_id": "M1", "timestamp_utc": "2026-01-15T02:00:00Z", "kwh": -5.0},  # quarantined
        ],
        plant_name="Plant One",
    )
    store.ingest_records(
        "cn_plant_02",
        [
            {"meter_id": "M2", "timestamp_utc": "2026-01-15T00:00:00Z", "kwh": 80.0},
        ],
        plant_name="Plant Two",
    )

    h_populated = session.get(HEALTH_URL)
    assert h_populated.status_code == 200
    assert h_populated.json()["status"] == "ok"
    assert h_populated.json()["enterprise_db_exists"] is True

    m_populated = _parse_prometheus(session.get(METRICS_URL).text)
    assert m_populated["energytrace_enterprise_plants_total"] == [("", 2.0)]
    assert m_populated["energytrace_enterprise_telemetry_rows_total"] == [("", 3.0)]

    # Corrupt enterprise DB: health becomes degraded with enterprise_db_exists=True and zero path leakage; metrics degrade gracefully to 0.
    corrupt_ent_db = tmp_path / "corrupt_enterprise.db"
    corrupt_ent_db.write_bytes(b"corrupt-enterprise-sqlite-bytes")
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(corrupt_ent_db))

    h_corrupt = session.get(HEALTH_URL)
    assert h_corrupt.status_code == 200
    assert h_corrupt.json()["status"] == "degraded"
    assert h_corrupt.json()["enterprise_db_exists"] is True
    assert str(corrupt_ent_db) not in h_corrupt.text and "corrupt_enterprise.db" not in h_corrupt.text

    m_corrupt = _parse_prometheus(session.get(METRICS_URL).text)
    assert m_corrupt["energytrace_enterprise_plants_total"] == [("", 0.0)]
    assert m_corrupt["energytrace_enterprise_telemetry_rows_total"] == [("", 0.0)]
