"""Phase 2 tests for live MySQL custom periods, Decision 1A, v3 metrics, and cross-plant ranking."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pymysql
import pytest

from apps.api import dependencies as deps_mod
from apps.api.routers import plants as plants_router_mod
from governance.semantic import catalog as catalog_mod
from governance.semantic import mysql_source
from apps.api.app import app

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tests" / "baseline"


class _StubAssetsRepo:
    def __init__(
        self,
        active_plants: list[str],
        asset_plants: dict[str, str | None] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._active = list(active_plants)
        self._asset_plants = dict(asset_plants or {})
        self._error = error

    def list_active_plant_ids(self) -> list[str]:
        if self._error is not None:
            raise self._error
        return list(self._active)

    def resolve_asset_plants(
        self,
        *,
        workshop_id: str | None = None,
        line_id: str | None = None,
        equipment_id: str | None = None,
        meter_id: str | None = None,
    ) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        for key, val in (
            ("workshop_id", workshop_id),
            ("line_id", line_id),
            ("equipment_id", equipment_id),
            ("meter_id", meter_id),
        ):
            if val is not None:
                out[key] = self._asset_plants.get(val)
        return out


# ---------------------------------------------------------------------------
# 1. Live MySQL Custom Periods & Scope Pushdown
# ---------------------------------------------------------------------------

def test_mysql_live_custom_period_and_plant_scope_pushdown(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.delenv("ENERGY_DEFAULT_PLANT_ID", raising=False)
    monkeypatch.setattr(deps_mod, "get_assets_repo", lambda: _StubAssetsRepo(["P01", "P02"]))

    captured: list[tuple[str, str, tuple[Any, ...]]] = []

    def fake_analytical_rows(entry, sql, params=()):
        captured.append((entry["id"], sql, tuple(params)))
        qid = entry["id"]
        if qid == "Q28":
            return [{
                "日期": "2025-03-10", "车间编码": "W01", "车间": "熔炼车间", "工序": "熔炼",
                "日型": "工作日", "是否生产日": "1",
                "综合能耗_tce": "12.5", "能源费用_元": "4500.00", "碳排放_tCO2": "30.2",
                "产量": "100", "单位产品能耗_kgce": "125.0",
            }]
        if qid == "Q01":
            return [{
                "统计天数": "181", "车间数": "2", "能源品种数": "6",
                "综合能耗_tce": "1234.56", "能源费用_元": "500000.00", "碳排放_tCO2": "3000.12",
                "日均能耗_tce": "6.82", "日均费用_元": "2762.43",
            }]
        if qid == "Q02":
            return [{"综合能耗_tce": "1000.00", "能源费用_元": "400000.00", "碳排放_tCO2": "2400.0"}]
        if qid == "Q03":
            return [{
                "车间编码": "W01", "车间": "熔炼车间", "工序": "熔炼",
                "综合能耗_tce": "1000.00", "能耗占比_pct": "81.0",
                "能源费用_元": "400000.00", "费用占比_pct": "80.0",
                "碳排放_tCO2": "2400.0", "能耗排名": "1",
            }]
        if qid == "Q16":
            return [{
                "日期": "2025-03-10", "车间": "熔炼车间", "产量": "100",
                "单位产品能耗_kgce": "160.0", "车间均值": "120.0", "标准差": "15.0", "Z值": "2.67",
            }]
        if qid == "Q22":
            return [{
                "年月": "2025-03", "车间编码": "W01", "车间": "熔炼车间",
                "当月能耗_tce": "300.0", "上月能耗_tce": "200.0", "环比_pct": "50.0",
            }]
        if qid == "Q29":
            return [{
                "日期": "2025-03-10", "车间编码": "W01", "能源编码": "E01",
                "实物消耗量": "50000", "折标煤_tce": "6.145",
                "费用_元": "35000", "碳排放_tCO2": "28.5",
            }]
        raise AssertionError(f"Unexpected query_id: {qid}")

    monkeypatch.setattr(mysql_source, "analytical_rows", fake_analytical_rows)

    with TestClient(app) as client:
        # 1) /api/v1/metrics with plant_id=P02 & custom analysis_period
        r_metrics = client.get("/api/v1/metrics", params={
            "plant_id": "P02",
            "analysis_period": "2025-01-01/2025-06-30",
        })
        assert r_metrics.status_code == 200
        body = r_metrics.json()
        assert body["tce"] == 12.5
        assert body["cost_yuan"] == 4500.0
        assert body["context"]["plant_id"] == "P02"
        assert body["context"]["analysis_period"] == "2025-01-01/2025-06-30"
        qid, sql, params = captured[-1]
        assert qid == "Q28"
        assert "plant_id = %s" in sql
        assert "P02" in params
        assert "2025-01-01" in params and "2025-06-30" in params

        # 2) /api/v1/metrics narrows CTE dates when date_from/date_to & workshop_code are supplied
        r_narrow = client.get("/api/v1/metrics", params={
            "plant_id": "P02",
            "analysis_period": "2025-01-01/2025-06-30",
            "date_from": "2025-03-01",
            "date_to": "2025-03-31",
            "workshop_code": "W01",
        })
        assert r_narrow.status_code == 200
        _, narrow_sql, narrow_params = captured[-1]
        assert "workshop_code = %s" in narrow_sql
        assert "2025-03-01" in narrow_params and "2025-03-31" in narrow_params and "W01" in narrow_params

        # 3) /api/v1/semantic/queries/Q01 with custom period
        r_q01 = client.get("/api/v1/semantic/queries/Q01", params={
            "plant_id": "P02",
            "analysis_period": "2025-01-01/2025-06-30",
        })
        assert r_q01.status_code == 200
        q01_json = r_q01.json()
        assert q01_json["source"] == "mysql"
        assert q01_json["analysis_context"]["analysis_period"] == "2025-01-01/2025-06-30"
        assert q01_json["rows"][0]["综合能耗_tce"] == "1234.56"

        # 4) /api/v1/semantic/metrics/electricity_kwh live MySQL pushdown
        r_elec = client.get("/api/v1/semantic/metrics/electricity_kwh", params={
            "plant_id": "P02",
            "analysis_period": "2025-01-01/2025-06-30",
        })
        assert r_elec.status_code == 200
        elec = r_elec.json()
        assert elec["value"] == 50000.0
        assert elec["definition"]["metric_code"] == "electricity_kwh"
        assert elec["context"]["plant_id"] == "P02"
        assert elec["provenance"]["source"] == "mysql"
        _, q29_sql, q29_params = captured[-1]
        assert "energy_code = %s" in q29_sql and "E01" in q29_params

        # 5) /api/v1/anomalies and /api/v1/report-summary with plant_id & custom period
        r_anom = client.get("/api/v1/anomalies", params={
            "plant_id": "P02",
            "analysis_period": "2025-01-01/2025-06-30",
        })
        assert r_anom.status_code == 200
        assert r_anom.json()["total"] == 2
        assert r_anom.json()["context"]["plant_id"] == "P02"

        r_rep = client.get("/api/v1/report-summary", params={
            "plant_id": "P02",
            "analysis_period": "2025-01-01/2025-06-30",
        })
        assert r_rep.status_code == 200
        assert r_rep.json()["totals"]["tce"] == 1234.56
        assert r_rep.json()["context"]["plant_id"] == "P02"


def test_mysql_unmigrated_dim_plant_graceful_fallback(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.delenv("ENERGY_DEFAULT_PLANT_ID", raising=False)
    missing_table = pymysql.err.ProgrammingError(1146, "Table 'industrial_energy.dim_plant' doesn't exist")
    monkeypatch.setattr(deps_mod, "get_assets_repo", lambda: _StubAssetsRepo([], error=missing_table))

    seen: list[tuple[str, tuple[Any, ...]]] = []

    def fake_rows(entry, sql, params=()):
        seen.append((sql, tuple(params)))
        return [{
            "统计天数": "731", "车间数": "8", "能源品种数": "6",
            "综合能耗_tce": "63759.63", "能源费用_元": "215364002.57", "碳排放_tCO2": "156783.46",
            "日均能耗_tce": "87.22", "日均费用_元": "294615.60",
        }]

    monkeypatch.setattr(mysql_source, "analytical_rows", fake_rows)
    with TestClient(app) as client:
        r = client.get("/api/v1/semantic/queries/Q01")
        assert r.status_code == 200
        # Unmigrated Phase 1 DB must not inject plant_id column predicate.
        assert "plant_id = %s" not in seen[0][0]


# ---------------------------------------------------------------------------
# 2. Decision 1A, SQLi, Cross-Plant Scope & Auth-Before-Existence (ISO-03/04/05)
# ---------------------------------------------------------------------------

def test_decision_1a_multi_plant_rules_and_auth_before_existence(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.delenv("ENERGY_DEFAULT_PLANT_ID", raising=False)

    repo = _StubAssetsRepo(
        ["P01", "P02"],
        asset_plants={"P01-W01": "P01", "P02-W01": "P02"},
    )
    monkeypatch.setattr(deps_mod, "get_assets_repo", lambda: repo)
    monkeypatch.setattr(
        mysql_source,
        "analytical_rows",
        lambda entry, sql, params=(): [{
            "统计天数": "10", "车间数": "1", "能源品种数": "1",
            "综合能耗_tce": "10", "能源费用_元": "100", "碳排放_tCO2": "20",
            "日均能耗_tce": "1.0", "日均费用_元": "10.0",
        }],
    )

    with TestClient(app) as client:
        # ISO-03: Multi-plant DB without plant_id and without ENERGY_DEFAULT_PLANT_ID -> 422
        for path in (
            "/api/v1/metrics",
            "/api/v1/anomalies",
            "/api/v1/report-summary",
            "/api/v1/semantic/queries/Q01",
            "/api/v1/semantic/metrics/total_energy_tce",
        ):
            assert client.get(path).status_code == 422, path

        # ENERGY_DEFAULT_PLANT_ID fallback resolves cleanly
        monkeypatch.setenv("ENERGY_DEFAULT_PLANT_ID", "P02")
        assert client.get("/api/v1/semantic/queries/Q01").status_code == 200
        monkeypatch.delenv("ENERGY_DEFAULT_PLANT_ID", raising=False)

        # ISO-04: SQLi / malformed plant_id -> 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P01' OR 1=1"}).status_code == 422
        assert client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P01;DROP TABLE"}).status_code == 422

        # ISO-04: Nonexistent valid plant_id -> 404 (when auth allows)
        assert client.get("/api/v1/metrics", params={"plant_id": "P99"}).status_code == 404

        # Invalid period order / baseline without comparison -> 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P01", "analysis_period": "2025-06-01/2025-01-01"}).status_code == 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P01", "baseline_period": "2024-01-01/2024-06-30"}).status_code == 422
        assert client.get("/api/v1/metrics", params={
            "plant_id": "P01",
            "baseline_period": "2025-01-01/2025-06-30",
            "comparison_period": "2025-06-01/2025-12-31",
        }).status_code == 422

        # ISO-05: Cross-plant child asset scope (plant_id=P01 + workshop_id=P02-W01) -> 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422
        assert client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422

        # Auth-before-existence: token restricted to P01 gets identical 403 for P02 (exists) and P99 (missing)
        monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
        monkeypatch.setenv(
            "ENERGY_AUTH_TOKENS_JSON",
            json.dumps({"p01-tok": {"subject": "u1", "role": "plant_viewer", "allowed_plant_ids": ["P01"]}}),
        )
        hdr = {"Authorization": "Bearer p01-tok"}
        r_p02 = client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P02"}, headers=hdr)
        r_p99 = client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P99"}, headers=hdr)
        assert r_p02.status_code == 403 and r_p99.status_code == 403
        assert r_p02.json()["detail"] == r_p99.json()["detail"] == "无权访问目标工厂数据"

        # Single-plant P01 implicit resolution rejected with 403 if token only allows P02
        monkeypatch.setattr(deps_mod, "get_assets_repo", lambda: _StubAssetsRepo(["P01"]))
        monkeypatch.setenv(
            "ENERGY_AUTH_TOKENS_JSON",
            json.dumps({"p02-tok": {"subject": "u2", "role": "plant_viewer", "allowed_plant_ids": ["P02"]}}),
        )
        assert client.get("/api/v1/semantic/queries/Q01", headers={"Authorization": "Bearer p02-tok"}).status_code == 403


# ---------------------------------------------------------------------------
# 3. Unified Metric Center v3 Endpoints (Definitions, Physical Energy & Meter)
# ---------------------------------------------------------------------------

def test_v3_metric_definitions_and_energy_metrics_over_baseline_csv(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(BASELINE))

    with TestClient(app) as client:
        # Pure definitions endpoint
        defs_resp = client.get("/api/v1/semantic/definitions")
        assert defs_resp.status_code == 200
        defs_payload = defs_resp.json()
        assert defs_payload["total"] == 47
        for item in defs_payload["definitions"]:
            assert "value" not in item and "rows" not in item and "provenance" not in item

        # Filter definitions by data_grain & metric_codes
        filtered = client.get("/api/v1/semantic/definitions", params={
            "data_grain": "workshop_day_energy",
            "metric_codes": "electricity_kwh,water_m3",
        })
        assert filtered.status_code == 200
        assert {d["metric_code"] for d in filtered.json()["definitions"]} == {"electricity_kwh", "water_m3"}
        assert client.get("/api/v1/semantic/definitions", params={"data_grain": "bad_grain"}).status_code == 422

        # Single definition endpoint
        single = client.get("/api/v1/semantic/definitions/electricity_kwh")
        assert single.status_code == 200
        assert single.json()["unit"] == "kWh"
        assert client.get("/api/v1/semantic/definitions/does_not_exist").status_code == 404

        # Physical energy metrics (v3)
        for code in ("electricity_kwh", "natural_gas_m3", "steam_t", "water_m3", "compressed_air_m3", "diesel_kg"):
            r = client.get(f"/api/v1/semantic/metrics/{code}")
            assert r.status_code == 200, code
            body = r.json()
            assert body["value"] > 0
            assert body["definition"]["metric_code"] == code
            assert body["provenance"]["source"] == "csv"

        # Single-workshop intensity metric enforced
        assert client.get("/api/v1/semantic/metrics/electricity_intensity_kwh").status_code == 422
        r_int = client.get("/api/v1/semantic/metrics/electricity_intensity_kwh", params={"workshop_code": "W01"})
        assert r_int.status_code == 200
        assert r_int.json()["value"] > 0


def test_meter_consumption_canonical_live_mysql(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.setattr(
        deps_mod,
        "get_assets_repo",
        lambda: _StubAssetsRepo(["P01"], asset_plants={"P01-M1": "P01"}),
    )

    seen_sql: list[tuple[str, tuple[Any, ...]]] = []

    def fake_query_rows(sql, params=()):
        seen_sql.append((sql, tuple(params)))
        return [
            {
                "record_date": "2025-05-01", "plant_id": "P01", "meter_id": "P01-M1",
                "meter_code": "M1", "meter_name": "总电表", "meter_level": "plant",
                "energy_code": "E01", "canonical_consumption": 1200.5, "canonical_unit": "kWh",
                "flow_direction": "consume", "peak_kw": 250.0, "is_reliable_window": 1,
                "quality_flag": "ok", "is_submeter": 0, "include_in_plant_total": 1,
            },
            {
                "record_date": "2025-05-02", "plant_id": "P01", "meter_id": "P01-M1",
                "meter_code": "M1", "meter_name": "总电表", "meter_level": "plant",
                "energy_code": "E01", "canonical_consumption": 800.0, "canonical_unit": "kWh",
                "flow_direction": "consume", "peak_kw": 210.0, "is_reliable_window": 1,
                "quality_flag": "ok", "is_submeter": 0, "include_in_plant_total": 1,
            },
        ]

    monkeypatch.setattr(mysql_source, "query_rows", fake_query_rows)

    with TestClient(app) as client:
        r = client.get("/api/v1/semantic/metrics/meter_consumption_canonical", params={
            "plant_id": "P01",
            "meter_id": "P01-M1",
            "flow_direction": "consume",
            "analysis_period": "2025-05-01/2025-05-31",
        })
        assert r.status_code == 200
        body = r.json()
        assert body["value"] == 2000.5
        assert body["row_count"] == 2
        assert body["provenance"]["source"] == "mysql"
        assert body["provenance"]["resolved_unit"] == "kWh"
        assert "is_reliable_window = 1" in seen_sql[0][0]
        assert "P01-M1" in seen_sql[0][1]

        # Invalid flow_direction -> 422
        assert client.get(
            "/api/v1/semantic/metrics/meter_consumption_canonical",
            params={"plant_id": "P01", "flow_direction": "bogus"},
        ).status_code == 422


# ---------------------------------------------------------------------------
# 4. Cross-Plant Ranking API (MySQL, CSV & Auth Filtering)
# ---------------------------------------------------------------------------

def test_plants_ranking_mysql_metrics_and_auth_filtering(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv(
        "ENERGY_AUTH_TOKENS_JSON",
        json.dumps({
            "group-tok": {"subject": "boss", "role": "group_admin", "allowed_plant_ids": None},
            "p02-tok": {"subject": "p2", "role": "plant_viewer", "allowed_plant_ids": ["P02"]},
        }),
    )

    calls: list[tuple[str, tuple[Any, ...]]] = []

    def fake_query_rows(sql, params=()):
        calls.append((sql, tuple(params)))
        all_rows = [
            {
                "plant_id": "P01", "plant_code": "P01", "plant_name": "华东一厂",
                "region": "华东", "industry_type": "离散制造",
                "active_days": 181, "workshop_count": 8,
                "tce": 30000.0, "cost_yuan": 90000000.0, "co2_t": 70000.0, "energy_rank": 1,
            },
            {
                "plant_id": "P02", "plant_code": "P02", "plant_name": "华南二厂",
                "region": "华南", "industry_type": "离散制造",
                "active_days": 181, "workshop_count": 4,
                "tce": 20000.0, "cost_yuan": 110000000.0, "co2_t": 50000.0, "energy_rank": 2,
            },
        ]
        # Respect SQL IN (...) plant filtering just like MySQL does
        if "p.plant_id IN" in sql:
            return [r for r in all_rows if r["plant_id"] in params]
        return all_rows

    monkeypatch.setattr(plants_router_mod, "query_rows", fake_query_rows)

    with TestClient(app) as client:
        # Missing token -> 401
        assert client.get("/api/v1/plants/ranking").status_code == 401

        # Group admin ranked by cost_yuan -> P02 (#1) ahead of P01 (#2)!
        r_cost = client.get(
            "/api/v1/plants/ranking",
            params={"analysis_period": "2025-01-01/2025-06-30", "metric": "cost_yuan", "exclude_utility": "true"},
            headers={"Authorization": "Bearer group-tok"},
        )
        assert r_cost.status_code == 200
        body = r_cost.json()
        assert body["source"] == "mysql"
        assert body["period"] == "2025-01-01/2025-06-30"
        assert body["exclude_utility"] is True
        assert [row["plant_id"] for row in body["items"]] == ["P02", "P01"]
        assert body["items"][0]["rank"] == 1 and body["items"][0]["metric_value"] == 110000000.0
        assert "e.process_type <> '公用工程'" in calls[-1][0]

        # Single-plant token sees ONLY P02
        r_p02 = client.get("/api/v1/plants/ranking", headers={"Authorization": "Bearer p02-tok"})
        assert r_p02.status_code == 200
        assert [row["plant_id"] for row in r_p02.json()["items"]] == ["P02"]


def test_plants_ranking_csv_and_snapshot_mismatch_guards(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(BASELINE))

    with TestClient(app) as client:
        # CSV ranking returns baseline P01
        r_csv = client.get("/api/v1/plants/ranking")
        assert r_csv.status_code == 200
        data = r_csv.json()
        assert data["source"] == "csv"
        assert len(data["items"]) == 1
        assert data["items"][0]["plant_id"] == "P01"
        assert data["items"][0]["tce"] == 63759.63

        r_ex = client.get("/api/v1/plants/ranking", params={"exclude_utility": "true"})
        assert r_ex.status_code == 200
        assert r_ex.json()["items"][0]["tce"] == 46400.52

        # Mismatched custom period in CSV mode -> 422
        assert client.get("/api/v1/plants/ranking", params={"analysis_period": "2025-01-01/2025-06-30"}).status_code == 422

        # CSV ranking with token restricted to P02 -> empty list (no P01 leakage!)
        monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
        monkeypatch.setenv(
            "ENERGY_AUTH_TOKENS_JSON",
            json.dumps({"p02-tok": {"subject": "p2", "role": "plant_viewer", "allowed_plant_ids": ["P02"]}}),
        )
        r_empty = client.get("/api/v1/plants/ranking", headers={"Authorization": "Bearer p02-tok"})
        assert r_empty.status_code == 200
        assert r_empty.json()["items"] == []

        # Reset auth to disabled and test CSV snapshot plant/period mismatch guards -> 422
        monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
        assert client.get("/api/v1/metrics", params={"plant_id": "P02"}).status_code == 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P01"}).status_code == 200
        assert client.get("/api/v1/metrics", params={"analysis_period": "2025-01-01/2025-06-30"}).status_code == 422
        assert client.get("/api/v1/metrics", params={"plant_id": "P01", "workshop_id": "P02-W01"}).status_code == 422
        assert client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P02"}).status_code == 422
        assert client.get("/api/v1/report-summary", params={"plant_id": "P02"}).status_code == 422

    # Dedicated P02 CSV snapshot manifest: requires explicit plant_id=P02; rejects P01 or missing plant_id
    q01_entry = next(q for q in catalog_mod.catalog()["queries"] if q["id"] == "Q01")
    q01_bytes = (
        "统计天数,车间数,能源品种数,综合能耗_tce,能源费用_元,碳排放_tCO2,日均能耗_tce,日均费用_元\n"
        "30,2,6,500.0,150000.0,1200.0,16.67,5000.0\n"
    ).encode("utf-8-sig")
    (tmp_path / q01_entry["artifact"]).write_bytes(q01_bytes)
    p02_ctx = catalog_mod.AnalysisContext(plant_id="P02")
    p02_cat = catalog_mod.catalog(context=p02_ctx)
    p02_q01 = next(q for q in p02_cat["queries"] if q["id"] == "Q01")
    manifest = {
        "success": True,
        "semantic_version": p02_cat["version"],
        "plant_id": "P02",
        "analysis_context": p02_ctx.to_manifest_dict(),
        "queries": {
            "Q01": {
                "artifact": p02_q01["artifact"],
                "sha256": hashlib.sha256(q01_bytes).hexdigest(),
                "sql_sha256": p02_q01["sql_sha256"],
            }
        },
    }
    (tmp_path / "semantic_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path))

    with TestClient(app) as client:
        assert client.get("/api/v1/semantic/queries/Q01").status_code == 422
        assert client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P01"}).status_code == 422
        r_ok = client.get("/api/v1/semantic/queries/Q01", params={"plant_id": "P02"})
        assert r_ok.status_code == 200
        assert r_ok.json()["rows"][0]["综合能耗_tce"] == "500.0"
