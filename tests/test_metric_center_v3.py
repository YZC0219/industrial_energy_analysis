"""Phase 2 Unified Metric Center v3 and Pre-Aggregation Scope SQL Pushdown tests."""
from __future__ import annotations

from contextlib import closing
import csv
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, Period, UnsupportedScope
from governance.semantic import catalog as catalog_mod
from governance.semantic import mysql_source
from governance.semantic.catalog import (
    INTENSITY_METRICS,
    REQUIRED_DEFINITION_FIELDS,
    RESULT_ONLY_FIELDS,
    UnsupportedFilter,
    canonical_sql,
    catalog,
    metric,
    metric_definition,
    metric_definitions,
    query,
    snapshot_context,
    snapshot_manifest,
)
from governance.semantic.consumers import energy_type_totals
from governance.metrics.period_sql import bind_query, view_bodies
from governance.metrics.scope_sql import (
    bind_scoped_query,
    meter_consumption_sql,
    plant_ranking_sql,
    validate_flow_direction,
    validate_identifier,
)
from pipelines.warehouse.import_mysql import split_sql

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tests" / "baseline"


def _load_views() -> dict[str, str]:
    script = (ROOT / "infrastructure" / "mysql" / "create_table.sql").read_text(encoding="utf-8")
    return view_bodies(split_sql(script))


def _load_raw_sql() -> dict[str, str]:
    return catalog_mod._raw_sql_templates()


# ---------------------------------------------------------------------------
# 1. Unified Metric Registry & Definition vs Result Separation
# ---------------------------------------------------------------------------

def test_all_metric_definitions_have_standardized_v3_fields():
    defs = metric_definitions()
    # 7 legacy Q28 scalar + 29 analysis_Q01..Q29 + 11 Phase 2 extended metrics = 47
    assert len(defs) == 47
    codes = [d["metric_code"] for d in defs]
    assert len(set(codes)) == len(defs)

    expected_phase2 = {
        "electricity_kwh",
        "natural_gas_m3",
        "steam_t",
        "water_m3",
        "compressed_air_m3",
        "diesel_kg",
        "electricity_intensity_kwh",
        "unit_cost_yuan",
        "carbon_intensity_tco2_per_tce",
        "energy_unit_price_actual",
        "meter_consumption_canonical",
    }
    assert expected_phase2 <= set(codes)

    for defn in defs:
        for field in REQUIRED_DEFINITION_FIELDS:
            assert isinstance(defn.get(field), str) and defn[field].strip(), (
                f"{defn.get('id')} missing {field}"
            )
        assert defn["metric_code"] == defn["id"]
        assert defn["metric_name"] == defn["name"]
        assert defn["aggregation_method"] == defn["aggregation"]
        assert isinstance(defn.get("additive_rules"), dict)
        # Strict Definition vs Result separation: definitions must never hold runtime values.
        assert not (RESULT_ONLY_FIELDS & defn.keys()), (
            f"Definition {defn['metric_code']} leaked result fields"
        )

    for intensity_code in INTENSITY_METRICS:
        defn = metric_definition(intensity_code)
        basis = defn["production_basis"]
        assert basis["source_table"] == "fact_production"
        assert basis["valid_condition"] == "output_qty > 0"
        assert basis["exclude_process"] == "公用工程"
        assert basis["scope"] == "single_workshop_only"
        assert defn["exclude_process"] == "公用工程"
        assert defn["scope"] == "single_workshop_only"


def test_definition_vs_result_separation_and_catalog_backward_compat():
    cfg = catalog()
    # Legacy Phase 1 consumers expect version=2 and 36 entries in catalog()['metrics'].
    assert cfg["version"] == 2
    assert cfg["schema_version"] == "3.0"
    assert cfg["metric_registry_version"] == "3.0.0"
    assert len(cfg["metrics"]) == 36
    assert len(cfg["extended_metrics"]) == 11
    assert len(cfg["metric_definitions"]) == 47

    defn = metric_definition("electricity_kwh")
    assert defn["metric_code"] == "electricity_kwh"
    assert defn["unit"] == "kWh"
    assert "value" not in defn
    assert "provenance" not in defn

    with pytest.raises(KeyError):
        metric_definition("nonexistent_metric_xyz")

    result = metric("electricity_kwh", BASELINE)
    assert result["definition"] == defn
    assert isinstance(result["value"], float)
    assert result["row_count"] == 5848
    assert result["semantic_version"] == 2
    assert "context" in result
    assert result["context"]["energy_code"] == "E01"
    assert result["context"]["analysis_period"] == "2024-01-01/2025-12-31"
    assert "provenance" in result
    assert result["provenance"]["source"] == "csv"
    assert result["provenance"]["definition_version"] == "3.0.0"
    assert result["provenance"]["data_grain"] == "workshop_day_energy"
    assert result["provenance"]["computed_at"]
    assert len(result["provenance"]["sql_sha256"]) == 64


# ---------------------------------------------------------------------------
# 2. All 6 Energy-Type Physical Consumption Metrics Against tests/baseline
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("metric_code,energy_code,expected_unit,expected_rows", [
    ("electricity_kwh", "E01", "kWh", 5848),
    ("natural_gas_m3", "E02", "m³", 3655),
    ("steam_t", "E03", "t", 2193),
    ("water_m3", "E04", "m³", 3655),
    ("compressed_air_m3", "E05", "m³", 2924),
    ("diesel_kg", "E06", "kg", 731),
])
def test_six_physical_energy_metrics_match_baseline_q29_and_q04(
    metric_code, energy_code, expected_unit, expected_rows,
):
    with (BASELINE / "Q29_各车间日度能耗结构.csv").open(encoding="utf-8-sig", newline="") as f:
        q29_rows = list(csv.DictReader(f))
    expected_exact = math.fsum(
        float(r["实物消耗量"]) for r in q29_rows if r["能源编码"] == energy_code
    )
    with (BASELINE / "Q04_能源结构_折标煤与费用双口径.csv").open(encoding="utf-8-sig", newline="") as f:
        q04_by_code = {r["能源编码"]: float(r["实物消耗量"]) for r in csv.DictReader(f)}

    res = metric(metric_code, BASELINE)
    assert res["definition"]["unit"] == expected_unit
    assert res["row_count"] == expected_rows
    assert res["value"] == pytest.approx(expected_exact, rel=1e-12, abs=1e-9)
    assert res["value"] == pytest.approx(q04_by_code[energy_code], abs=0.02)

    # Also verify consumers.energy_type_totals agrees identically.
    totals = energy_type_totals(q29_rows)
    assert totals[metric_code] == pytest.approx(expected_exact, rel=1e-12, abs=1e-9)


def test_physical_energy_metric_filters_and_conflict_guard():
    w01_jan = metric(
        "electricity_kwh",
        BASELINE,
        date_from=date(2025, 1, 1),
        date_to=date(2025, 1, 31),
        workshop_code="W01",
    )
    assert w01_jan["row_count"] == 31
    assert w01_jan["value"] > 0
    assert w01_jan["context"]["workshop_code"] == "W01"
    assert w01_jan["context"]["date_from"] == "2025-01-01"

    # Matching energy_code is accepted; conflicting energy_code is rejected.
    same = metric("electricity_kwh", BASELINE, workshop_code="W01", energy_code="E01")
    assert same["value"] == metric("electricity_kwh", BASELINE, workshop_code="W01")["value"]
    with pytest.raises(UnsupportedFilter, match="E01"):
        metric("electricity_kwh", BASELINE, energy_code="E02")


# ---------------------------------------------------------------------------
# 3. Efficiency / Carbon / Cost Ratio Metrics & Guardrails
# ---------------------------------------------------------------------------

def test_electricity_intensity_unit_cost_carbon_intensity_and_unit_price_baseline():
    with (BASELINE / "Q28_各车间日度能耗与产量.csv").open(encoding="utf-8-sig", newline="") as f:
        q28_rows = list(csv.DictReader(f))
    with (BASELINE / "Q29_各车间日度能耗结构.csv").open(encoding="utf-8-sig", newline="") as f:
        q29_rows = list(csv.DictReader(f))

    w01_q28 = [r for r in q28_rows if r["车间编码"] == "W01"]
    w01_qty = math.fsum(float(r["产量"]) for r in w01_q28)
    w01_cost = math.fsum(float(r["能源费用_元"]) for r in w01_q28)
    w01_kwh = math.fsum(
        float(r["实物消耗量"]) for r in q29_rows
        if r["车间编码"] == "W01" and r["能源编码"] == "E01"
    )

    elec_int = metric("electricity_intensity_kwh", BASELINE, workshop_code="W01")
    assert elec_int["row_count"] == 731
    assert elec_int["value"] == pytest.approx(w01_kwh / w01_qty, rel=1e-12)

    unit_cost = metric("unit_cost_yuan", BASELINE, workshop_code="W01")
    assert unit_cost["row_count"] == 731
    assert unit_cost["value"] == pytest.approx(w01_cost / w01_qty, rel=1e-12)

    # Utility workshop (W07) must be excluded from production-basis intensity metrics.
    assert metric("electricity_intensity_kwh", BASELINE, workshop_code="W07")["value"] is None
    assert metric("unit_cost_yuan", BASELINE, workshop_code="W07")["value"] is None

    # Carbon intensity is valid across both whole-plant and single-workshop scopes.
    total_co2 = math.fsum(float(r["碳排放_tCO2"]) for r in q28_rows)
    total_tce = math.fsum(float(r["综合能耗_tce"]) for r in q28_rows)
    ci_plant = metric("carbon_intensity_tco2_per_tce", BASELINE)
    assert ci_plant["row_count"] == 5848
    assert ci_plant["value"] == pytest.approx(total_co2 / total_tce, rel=1e-12)

    ci_w01 = metric("carbon_intensity_tco2_per_tce", BASELINE, workshop_code="W01")
    assert ci_w01["row_count"] == 731
    assert ci_w01["value"] > 0

    # Actual energy unit price for a single energy_code matches Q04.
    e01_cost = math.fsum(float(r["费用_元"]) for r in q29_rows if r["能源编码"] == "E01")
    e01_qty = math.fsum(float(r["实物消耗量"]) for r in q29_rows if r["能源编码"] == "E01")
    price_e01 = metric("energy_unit_price_actual", BASELINE, energy_code="E01")
    assert price_e01["value"] == pytest.approx(e01_cost / e01_qty, rel=1e-12)
    assert round(price_e01["value"], 4) == 0.6799


def test_ratio_metric_guardrails_reject_invalid_scopes():
    # Cross-workshop aggregation MUST be rejected for all intensity metrics.
    for code in ("energy_intensity_kgce", "electricity_intensity_kwh", "unit_cost_yuan"):
        with pytest.raises(UnsupportedFilter, match="one workshop"):
            metric(code, BASELINE)

    # energy_unit_price_actual MUST require a single valid energy_code.
    with pytest.raises(UnsupportedFilter, match="energy_code"):
        metric("energy_unit_price_actual", BASELINE)
    with pytest.raises(UnsupportedFilter, match="energy_code"):
        metric("energy_unit_price_actual", BASELINE, energy_code="E01,E02")
    with pytest.raises(UnsupportedFilter, match="energy_code"):
        metric("energy_unit_price_actual", BASELINE, energy_code="E01' OR 1=1")

    # Unsupported cross-grain filters are rejected cleanly.
    with pytest.raises(UnsupportedFilter, match="energy_code"):
        metric("total_energy_tce", BASELINE, energy_code="E01")
    with pytest.raises(UnsupportedFilter, match="meter_id"):
        metric("total_energy_tce", BASELINE, meter_id="P01-M-001")
    with pytest.raises(UnsupportedFilter, match="flow_direction"):
        metric("total_energy_tce", BASELINE, flow_direction="consume")


def test_production_basis_handles_empty_and_zero_output(tmp_path):
    q28_name = next(q["artifact"] for q in catalog()["queries"] if q["id"] == "Q28")
    q29_name = next(q["artifact"] for q in catalog()["queries"] if q["id"] == "Q29")
    (tmp_path / q28_name).write_text(
        "日期,车间编码,工序,综合能耗_tce,能源费用_元,碳排放_tCO2,产量\n"
        "2025-01-01,W01,熔炼,2,100,4,0\n"
        "2025-01-02,W01,熔炼,5,250,10,\n"
        "2025-01-01,W07,公用工程,99,999,50,100\n",
        encoding="utf-8",
    )
    (tmp_path / q29_name).write_text(
        "日期,车间编码,能源编码,实物消耗量,折标煤_tce,费用_元,碳排放_tCO2\n"
        "2025-01-01,W01,E01,500,0.06,340,0.28\n"
        "2025-01-02,W01,E01,600,0.07,408,0.34\n",
        encoding="utf-8",
    )
    # Day 2 has NULL production (skipped); Day 1 has output_qty=0 -> denominator=0 -> None.
    assert metric("energy_intensity_kgce", tmp_path, workshop_code="W01")["value"] is None
    assert metric("unit_cost_yuan", tmp_path, workshop_code="W01")["value"] is None
    assert metric("electricity_intensity_kwh", tmp_path, workshop_code="W01")["value"] is None


# ---------------------------------------------------------------------------
# 4. Meter-Grain Metric & Anti-Double-Count Guardrails
# ---------------------------------------------------------------------------

def _write_meter_csv(directory: Path, rows: list[dict[str, object]]) -> None:
    fields = [
        "record_date", "plant_id", "meter_id", "energy_code",
        "canonical_consumption", "canonical_unit", "flow_direction",
        "is_reliable_window", "is_submeter", "include_in_plant_total",
    ]
    with (directory / "fact_meter_reading_daily.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_meter_consumption_canonical_reliable_window_and_submeter_guards(tmp_path):
    _write_meter_csv(tmp_path, [
        # Main plant meter: reliable & plant total
        dict(record_date="2025-01-01", plant_id="P01", meter_id="P01-M-001", energy_code="E01",
             canonical_consumption=1000, canonical_unit="kWh", flow_direction="consume",
             is_reliable_window=1, is_submeter=0, include_in_plant_total=1),
        # Main plant meter: unreliable window -> MUST be excluded!
        dict(record_date="2025-01-02", plant_id="P01", meter_id="P01-M-001", energy_code="E01",
             canonical_consumption=9999, canonical_unit="kWh", flow_direction="consume",
             is_reliable_window=0, is_submeter=0, include_in_plant_total=1),
        # Submeter: reliable, but is_submeter=1 & include_in_plant_total=0
        dict(record_date="2025-01-01", plant_id="P01", meter_id="P01-M-002", energy_code="E01",
             canonical_consumption=400, canonical_unit="kWh", flow_direction="consume",
             is_reliable_window=1, is_submeter=1, include_in_plant_total=0),
    ])

    # Single meter_id works for both main meter (excluding unreliable day) and submeter.
    main_res = metric("meter_consumption_canonical", tmp_path, meter_id="P01-M-001")
    assert main_res["value"] == pytest.approx(1000.0)
    assert main_res["row_count"] == 1
    assert main_res["provenance"]["resolved_unit"] == "kWh"

    sub_res = metric("meter_consumption_canonical", tmp_path, meter_id="P01-M-002")
    assert sub_res["value"] == pytest.approx(400.0)
    assert sub_res["row_count"] == 1

    # Unscoped query that touches submeters MUST be rejected to prevent double-counting!
    with pytest.raises(UnsupportedFilter, match="Submeter"):
        metric("meter_consumption_canonical", tmp_path, energy_code="E01")

    # Passing workshop_code on meter_day grain is rejected.
    with pytest.raises(UnsupportedFilter, match="meter_day"):
        metric("meter_consumption_canonical", tmp_path, workshop_code="W01")


def test_meter_consumption_rejects_mixed_energy_or_flow_direction(tmp_path):
    _write_meter_csv(tmp_path, [
        dict(record_date="2025-01-01", plant_id="P01", meter_id="P01-M-001", energy_code="E01",
             canonical_consumption=500, canonical_unit="kWh", flow_direction="consume",
             is_reliable_window=1, is_submeter=0, include_in_plant_total=1),
        dict(record_date="2025-01-01", plant_id="P01", meter_id="P01-M-010", energy_code="E02",
             canonical_consumption=200, canonical_unit="m³", flow_direction="consume",
             is_reliable_window=1, is_submeter=0, include_in_plant_total=1),
        dict(record_date="2025-01-02", plant_id="P01", meter_id="P01-M-011", energy_code="E01",
             canonical_consumption=50, canonical_unit="kWh", flow_direction="generate",
             is_reliable_window=1, is_submeter=0, include_in_plant_total=1),
    ])

    # Mixing E01 + E02 without energy_code fails.
    with pytest.raises(UnsupportedFilter, match="energy types"):
        metric("meter_consumption_canonical", tmp_path)

    # Mixing consume + generate on E01 without flow_direction fails.
    with pytest.raises(UnsupportedFilter, match="flow_direction"):
        metric("meter_consumption_canonical", tmp_path, energy_code="E01")

    # Filtering both energy_code and flow_direction on plant-total main meters succeeds.
    ok = metric("meter_consumption_canonical", tmp_path, energy_code="E01", flow_direction="consume")
    assert ok["value"] == pytest.approx(500.0)
    assert ok["row_count"] == 1


def test_meter_consumption_live_mysql_uses_parameterized_sql(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    captured = {}

    def fake_query_rows(sql, params=()):
        captured["sql"] = sql
        captured["params"] = params
        return [
            {
                "record_date": date(2025, 1, 1),
                "plant_id": "P02",
                "meter_id": "P02-M-001",
                "energy_code": "E01",
                "canonical_consumption": 321.5,
                "canonical_unit": "kWh",
                "flow_direction": "consume",
                "is_reliable_window": 1,
                "is_submeter": 0,
                "include_in_plant_total": 1,
            }
        ]

    monkeypatch.setattr(mysql_source, "query_rows", fake_query_rows)
    ctx = AnalysisContext(plant_id="P02")
    res = metric(
        "meter_consumption_canonical",
        tmp_path,
        context=ctx,
        energy_code="E01",
        flow_direction="consume",
    )
    assert res["value"] == pytest.approx(321.5)
    assert res["provenance"]["source"] == "mysql"
    assert "r.is_reliable_window = 1" in captured["sql"]
    assert "m.include_in_plant_total = 1" in captured["sql"]
    assert "m.is_submeter = 0" in captured["sql"]
    assert "P02" not in captured["sql"]
    assert "P02" in captured["params"]


# ---------------------------------------------------------------------------
# 5. Pre-Aggregation Scope SQL Pushdown (governance/metrics/scope_sql.py)
# ---------------------------------------------------------------------------

def test_bind_scoped_query_legacy_default_matches_period_sql_exactly():
    views = _load_views()
    raw = _load_raw_sql()
    for name, sql in raw.items():
        qid = name.split("_", 1)[0]
        scoped_statement, params = bind_scoped_query(qid, sql, DEFAULT_CONTEXT, views)
        legacy_statement = bind_query(qid, sql, DEFAULT_CONTEXT, views)
        assert scoped_statement == legacy_statement
        assert params == ()

    # Custom period without plant_id also matches period_sql identically.
    custom = AnalysisContext(
        Period.parse("2025-01-01/2025-01-31"),
        Period.parse("2025-02-01/2025-02-28"),
        Period.parse("2025-01-01/2025-02-28"),
    )
    q08_raw = next(v for k, v in raw.items() if k.startswith("Q08_"))
    s_sql, s_params = bind_scoped_query("Q08", q08_raw, custom, views)
    assert s_sql == bind_query("Q08", q08_raw, custom, views)
    assert s_params == ()


def test_bind_scoped_query_pushes_plant_id_before_regression_cusum_rank_and_lag():
    views = _load_views()
    raw = _load_raw_sql()
    ctx = AnalysisContext(
        Period.parse("2024-01-01/2024-12-31"),
        Period.parse("2025-01-01/2025-12-31"),
        Period.parse("2024-01-01/2025-12-31"),
        plant_id="P02",
    )

    for qid in ("Q03", "Q05", "Q07", "Q09", "Q25", "Q26", "Q27", "Q28", "Q29"):
        statement = next(v for k, v in raw.items() if k.startswith(qid + "_"))
        bound_sql, params = bind_scoped_query(qid, statement, ctx, views)
        # Never interpolate plant_id directly into SQL text.
        assert "P02" not in bound_sql
        assert "plant_id = %s" in bound_sql
        assert "P02" in params
        assert bound_sql.count("%s") == len(params)

        if qid in ("Q25", "Q26", "Q27"):
            # plant_id pushdown must appear BEFORE baseline regression & CUSUM CTEs.
            assert bound_sql.index("plant_id = %s") < bound_sql.index("scoped_v_unit_energy_baseline")
            assert "FROM scoped_v_daily_workshop" in bound_sql
            assert "JOIN scoped_fact_production" in bound_sql
            assert "JOIN scoped_dim_workshop" in bound_sql
            assert "FROM v_unit_energy_" not in bound_sql
        if qid == "Q03":
            assert bound_sql.index("plant_id = %s") < bound_sql.index("RANK() OVER")
        if qid == "Q05":
            assert bound_sql.index("plant_id = %s") < bound_sql.index("LAG(")


def test_bind_scoped_query_workshop_and_energy_pushdown_respects_ranking_semantics():
    views = _load_views()
    raw = _load_raw_sql()
    ctx = AnalysisContext(plant_id="P01", workshop_id="P01-W01")

    # Q28 / Q29 push down workshop_id + workshop_code + energy_code safely.
    q28_sql, q28_params = bind_scoped_query(
        "Q28", next(v for k, v in raw.items() if k.startswith("Q28_")), ctx, views, workshop_code="W01"
    )
    assert "workshop_id = %s" in q28_sql
    assert "workshop_code = %s" in q28_sql
    assert "P01-W01" in q28_params and "W01" in q28_params

    q29_sql, q29_params = bind_scoped_query(
        "Q29", next(v for k, v in raw.items() if k.startswith("Q29_")), ctx, views, energy_code="E01"
    )
    assert "energy_code = %s" in q29_sql
    assert "E01" in q29_params

    # Q03 / Q09 ranking/Pareto queries must reject workshop filters unless opted in.
    for qid in ("Q03", "Q09"):
        statement = next(v for k, v in raw.items() if k.startswith(qid + "_"))
        with pytest.raises(UnsupportedFilter):
            bind_scoped_query(qid, statement, ctx, views)

        # Explicit allow_ranking_workshop_filter=True enables workshop filter when intentional.
        sql_forced, params_forced = bind_scoped_query(
            qid, statement, ctx, views, allow_ranking_workshop_filter=True
        )
        assert "plant_id = %s" in sql_forced
        assert "workshop_id = %s" in sql_forced
        assert "P01-W01" in params_forced

    # energy_code pushdown on non-Q29 is explicitly rejected.
    with pytest.raises(ValueError, match="Q29"):
        bind_scoped_query("Q28", next(v for k, v in raw.items() if k.startswith("Q28_")), ctx, views, energy_code="E01")


@pytest.mark.parametrize("payload", [
    "P01' OR '1'='1",
    "P01; DROP TABLE dim_plant;--",
    "P01 UNION SELECT * FROM dim_plant",
    "../P01",
    " P01",
    "P01 ",
    "",
    "a" * 65,
    "-P01",
])
def test_scope_sql_rejects_sql_injection_payloads(payload):
    views = _load_views()
    q01_sql = next(v for k, v in _load_raw_sql().items() if k.startswith("Q01_"))
    period = Period.parse("2025-01-01/2025-01-31")

    with pytest.raises(ValueError):
        validate_identifier(payload, "plant_id")

    # Both AnalysisContext and bind_scoped_query independently reject injection payloads.
    with pytest.raises(ValueError):
        AnalysisContext(plant_id=payload)

    unvalidated_ctx = SimpleNamespace(
        plant_id=payload,
        workshop_id=None,
        baseline_period=None,
        comparison_period=period,
        analysis_period=period,
        periods=lambda: {
            "baseline_period": None,
            "comparison_period": str(period),
            "analysis_period": str(period),
        },
    )
    with pytest.raises(ValueError):
        bind_scoped_query("Q01", q01_sql, unvalidated_ctx, views)
    with pytest.raises(ValueError):
        plant_ranking_sql(period, allowed_plant_ids=[payload])
    with pytest.raises(ValueError):
        meter_consumption_sql(period, payload)


def test_multi_plant_same_workshop_code_isolated_in_sqlite_execution():
    """Execute real scoped SQL for Q03/Q06/Q08/Q28 on two plants both having workshop_code='W01'."""
    views = _load_views()
    raw = _load_raw_sql()

    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE dim_workshop (
                plant_id TEXT, workshop_id TEXT, workshop_code TEXT,
                workshop_name TEXT, process_type TEXT, output_unit TEXT
            );
            CREATE TABLE dim_calendar (
                calendar_date TEXT PRIMARY KEY, is_holiday INTEGER, is_weekend INTEGER
            );
            CREATE TABLE v_energy_enriched (
                plant_id TEXT, workshop_id TEXT, record_date TEXT, year_month TEXT,
                workshop_code TEXT, workshop_name TEXT, process_type TEXT,
                energy_code TEXT, consumption REAL, std_coal_kgce REAL,
                cost REAL, co2_kg REAL, is_production_day INTEGER
            );
            CREATE TABLE v_daily_workshop (
                plant_id TEXT, workshop_id TEXT, record_date TEXT, year_month TEXT,
                workshop_code TEXT, workshop_name TEXT, process_type TEXT,
                tce REAL, co2_t REAL, cost_yuan REAL
            );
            CREATE TABLE fact_production (
                plant_id TEXT, workshop_id TEXT, record_date TEXT,
                workshop_code TEXT, output_qty REAL
            );
        """)
        for pid, tce_mult in (("P01", 10.0), ("P02", 500.0)):
            db.execute(
                "INSERT INTO dim_workshop VALUES (?,?, 'W01', '熔炼车间', '熔炼', '吨')",
                (pid, f"{pid}-W01"),
            )
            for day, qty in (("2024-06-01", 100.0), ("2025-06-01", 200.0)):
                db.execute(
                    "INSERT OR IGNORE INTO dim_calendar VALUES (?, 0, 0)", (day,)
                )
                db.execute(
                    "INSERT INTO v_energy_enriched VALUES (?,?,?,?, 'W01','熔炼车间','熔炼','E01', ?, ?, ?, ?, 1)",
                    (pid, f"{pid}-W01", day, day[:7], tce_mult * 100, tce_mult * 1000, tce_mult * 50, tce_mult * 2000),
                )
                db.execute(
                    "INSERT INTO v_daily_workshop VALUES (?,?,?,?, 'W01','熔炼车间','熔炼', ?, ?, ?)",
                    (pid, f"{pid}-W01", day, day[:7], tce_mult, tce_mult * 2, tce_mult * 50),
                )
                db.execute(
                    "INSERT INTO fact_production VALUES (?,?,?, 'W01', ?)",
                    (pid, f"{pid}-W01", day, qty),
                )

        def run(qid: str, plant_id: str):
            ctx = AnalysisContext(plant_id=plant_id)
            statement = next(v for k, v in raw.items() if k.startswith(qid + "_"))
            sql, params = bind_scoped_query(qid, statement, ctx, views)
            return [dict(r) for r in db.execute(sql.replace("%s", "?"), params)]

        # Q03 ranking: P01 sees 20 tce total (no fan-out from P02's dim_workshop/facts!).
        p01_q03 = run("Q03", "P01")
        p02_q03 = run("Q03", "P02")
        assert len(p01_q03) == 1 and p01_q03[0]["综合能耗_tce"] == pytest.approx(20.0)
        assert len(p02_q03) == 1 and p02_q03[0]["综合能耗_tce"] == pytest.approx(1000.0)

        # Q28 joins dim_workshop AND fact_production — zero 2x fan-out!
        p01_q28 = run("Q28", "P01")
        p02_q28 = run("Q28", "P02")
        assert len(p01_q28) == 2
        assert sum(r["综合能耗_tce"] for r in p01_q28) == pytest.approx(20.0)
        assert len(p02_q28) == 2
        assert sum(r["综合能耗_tce"] for r in p02_q28) == pytest.approx(1000.0)

        # Q06 YoY and Q08 intensity YoY stay strictly isolated per plant.
        p01_q06 = run("Q06", "P01")
        p02_q06 = run("Q06", "P02")
        assert p01_q06[0]["能耗2024_tce"] == pytest.approx(10.0)
        assert p01_q06[0]["能耗2025_tce"] == pytest.approx(10.0)
        assert p02_q06[0]["能耗2024_tce"] == pytest.approx(500.0)
        assert p02_q06[0]["能耗2025_tce"] == pytest.approx(500.0)

        p01_q08 = run("Q08", "P01")
        p02_q08 = run("Q08", "P02")
        assert p01_q08[0]["单耗2024"] == pytest.approx(100.0)
        assert p01_q08[0]["单耗2025"] == pytest.approx(50.0)
        assert p02_q08[0]["单耗2024"] == pytest.approx(5000.0)
        assert p02_q08[0]["单耗2025"] == pytest.approx(2500.0)


# ---------------------------------------------------------------------------
# 6. plant_ranking_sql & meter_consumption_sql Parameter Binding & Execution
# ---------------------------------------------------------------------------

def test_plant_ranking_sql_and_allowed_plant_ids_enforcement():
    period = Period.parse("2025-01-01/2025-06-30")

    # Empty allowed_plant_ids must produce safe 0-row filter (never IN () or leak).
    empty_sql, empty_params = plant_ranking_sql(period, allowed_plant_ids=[])
    assert "IN ()" not in empty_sql
    assert "1 = 0" in empty_sql
    assert empty_params == ("2025-01-01", "2025-06-30")

    # Restricted allowed_plant_ids binds parameters in both CTE and outer query.
    sql, params = plant_ranking_sql(period, allowed_plant_ids=["P02", "P01"], exclude_utility=True)
    assert "P01" not in sql and "P02" not in sql
    assert "e.process_type <> '公用工程'" in sql
    assert params == ("2025-01-01", "2025-06-30", "P01", "P02", "P01", "P02")

    # Execute in SQLite to verify ranking, filtering, and exclusion of inactive / unauthorized plants.
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE dim_plant (
                plant_id TEXT, plant_code TEXT, plant_name TEXT,
                region TEXT, industry_type TEXT, status TEXT
            );
            CREATE TABLE v_energy_enriched (
                plant_id TEXT, record_date TEXT, workshop_code TEXT,
                process_type TEXT, std_coal_kgce REAL, cost REAL, co2_kg REAL
            );
            INSERT INTO dim_plant VALUES
                ('P01', 'PLANT-01', '一号厂', '华东', '机械', 'active'),
                ('P02', 'PLANT-02', '二号厂', '华南', '冶金', 'active'),
                ('P03', 'PLANT-03', '停产厂', '华北', '化工', 'inactive');
            INSERT INTO v_energy_enriched VALUES
                ('P01', '2025-02-01', 'W01', '熔炼', 10000, 5000, 20000),
                ('P01', '2025-02-01', 'W07', '公用工程', 90000, 1000, 5000),
                ('P02', '2025-02-01', 'W01', '熔炼', 30000, 9000, 60000),
                ('P02', '2024-12-31', 'W01', '熔炼', 999999, 999999, 999999),
                ('P03', '2025-02-01', 'W01', '熔炼', 50000, 8000, 40000);
        """)
        rows_all = [dict(r) for r in db.execute(sql.replace("%s", "?"), params)]
        assert [r["plant_id"] for r in rows_all] == ["P02", "P01"]
        assert rows_all[0]["tce"] == pytest.approx(30.0)
        assert rows_all[0]["energy_rank"] == 1
        assert rows_all[1]["tce"] == pytest.approx(10.0)  # Utility 90 tce excluded!
        assert rows_all[1]["energy_rank"] == 2

        # Authorized ONLY for P01: P02 never appears and share is 100%.
        sql_p01, params_p01 = plant_ranking_sql(period, allowed_plant_ids=["P01"], exclude_utility=True)
        rows_p01 = [dict(r) for r in db.execute(sql_p01.replace("%s", "?"), params_p01)]
        assert [r["plant_id"] for r in rows_p01] == ["P01"]
        assert rows_p01[0]["tce_share_pct"] == pytest.approx(100.0)

        # Empty allowlist returns 0 rows.
        assert list(db.execute(empty_sql.replace("%s", "?"), empty_params)) == []


def test_meter_consumption_sql_binding_and_execution():
    period = Period.parse("2025-01-01/2025-01-31")
    with pytest.raises(ValueError, match="flow_direction"):
        validate_flow_direction("invalid_dir")
    with pytest.raises(ValueError, match="flow_direction"):
        meter_consumption_sql(period, "P01", flow_direction="hack")

    sql, params = meter_consumption_sql(
        period,
        "P01",
        energy_code="E01",
        flow_direction="consume",
        plant_total_only=True,
    )
    assert "r.is_reliable_window = 1" in sql
    assert "m.plant_id = %s" in sql
    assert "m.include_in_plant_total = 1" in sql
    assert "m.is_submeter = 0" in sql
    assert "P01" not in sql
    assert params == ("P01", "P01", "2025-01-01", "2025-01-31", "E01", "consume")

    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE dim_meter (
                meter_id TEXT, plant_id TEXT, meter_code TEXT, meter_name TEXT,
                meter_level TEXT, is_submeter INTEGER, include_in_plant_total INTEGER
            );
            CREATE TABLE fact_meter_reading_daily (
                record_date TEXT, plant_id TEXT, meter_id TEXT, energy_code TEXT,
                canonical_consumption REAL, canonical_unit TEXT, flow_direction TEXT,
                peak_kw REAL, is_reliable_window INTEGER, quality_flag TEXT
            );
            INSERT INTO dim_meter VALUES
                ('P01-M-001', 'P01', 'M01', '总电表', 'plant', 0, 1),
                ('P01-M-002', 'P01', 'M02', '分电表', 'workshop', 1, 0),
                ('P02-M-001', 'P02', 'M01', '二厂总电表', 'plant', 0, 1);
            INSERT INTO fact_meter_reading_daily VALUES
                ('2025-01-10', 'P01', 'P01-M-001', 'E01', 1200, 'kWh', 'consume', 80, 1, 'ok'),
                ('2025-01-11', 'P01', 'P01-M-001', 'E01', 9999, 'kWh', 'consume', 90, 0, 'gap'),
                ('2025-01-10', 'P01', 'P01-M-002', 'E01', 400,  'kWh', 'consume', 30, 1, 'ok'),
                ('2025-01-10', 'P02', 'P02-M-001', 'E01', 5000, 'kWh', 'consume', 200, 1, 'ok');
        """)
        rows = [dict(r) for r in db.execute(sql.replace("%s", "?"), params)]
        assert len(rows) == 1
        assert rows[0]["meter_id"] == "P01-M-001"
        assert rows[0]["canonical_consumption"] == pytest.approx(1200.0)


# ---------------------------------------------------------------------------
# 7. Live MySQL Scoped Execution & Multi-Plant Snapshot Manifest Compatibility
# ---------------------------------------------------------------------------

def test_live_query_with_plant_id_passes_parameterized_sql_to_mysql_source(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    captured = {}

    def fake_analytical_rows(entry, sql, params=()):
        captured["id"] = entry["id"]
        captured["sql"] = sql
        captured["params"] = params
        return [{c["name"]: "1" if c["type"] == "number" else "2025-01-01" for c in entry["columns"]}]

    monkeypatch.setattr(mysql_source, "analytical_rows", fake_analytical_rows)
    ctx = AnalysisContext(plant_id="P02")
    res = query("Q01", tmp_path, context=ctx)
    assert res["source"] == "mysql"
    assert captured["id"] == "Q01"
    assert "plant_id = %s" in captured["sql"]
    assert "P02" not in captured["sql"]
    assert captured["params"][0] == "P02"


def test_mysql_source_query_rows_uses_read_only_transaction(monkeypatch):
    executed = []
    fake_cursor = MagicMock()
    fake_cursor.description = [("plant_id",), ("tce",)]
    fake_cursor.fetchall.return_value = [("P01", 123.45)]
    fake_cursor.execute.side_effect = lambda sql, *args: executed.append((sql, args))
    fake_cursor.__enter__.return_value = fake_cursor

    fake_conn = MagicMock()
    fake_conn.cursor.return_value = fake_cursor
    monkeypatch.setattr(mysql_source, "connect", lambda **kwargs: fake_conn)

    rows = mysql_source.query_rows("SELECT plant_id, tce FROM t WHERE plant_id = %s", ("P01",))
    assert rows == [{"plant_id": "P01", "tce": 123.45}]
    assert executed[0] == ("START TRANSACTION READ ONLY", ())
    assert executed[1] == ("SELECT plant_id, tce FROM t WHERE plant_id = %s", (("P01",),))
    fake_conn.rollback.assert_called_once()
    fake_conn.close.assert_called_once()


def test_snapshot_manifest_and_context_multi_plant_compatibility(tmp_path):
    # 1. Legacy directory without manifest: allows None / P01, rejects P02.
    assert snapshot_context(tmp_path) is None
    assert snapshot_manifest(tmp_path, None) is None
    assert snapshot_manifest(tmp_path, AnalysisContext(plant_id="P01")) is None
    with pytest.raises(UnsupportedScope, match="P02"):
        snapshot_manifest(tmp_path, AnalysisContext(plant_id="P02"))

    # 2. Legacy manifest without plant_id: defaults compatibly to P01, rejects P02.
    feb = AnalysisContext(
        Period.parse("2028-02-01/2028-02-10"),
        Period.parse("2028-02-20/2028-02-29"),
        Period.parse("2028-02-01/2028-02-29"),
    )
    legacy_manifest = {
        "success": True,
        "semantic_version": 2,
        "analysis_context": feb.periods(),
        "queries": {},
    }
    (tmp_path / "semantic_manifest.json").write_text(json.dumps(legacy_manifest), encoding="utf-8")
    assert snapshot_context(tmp_path) == feb
    assert snapshot_manifest(tmp_path, feb) == legacy_manifest
    assert snapshot_manifest(tmp_path, AnalysisContext(**{**feb.__dict__, "plant_id": "P01"})) == legacy_manifest
    with pytest.raises(UnsupportedScope, match="P02"):
        snapshot_manifest(tmp_path, AnalysisContext(**{**feb.__dict__, "plant_id": "P02"}))

    # 3. Phase 2 manifest with plant_id='P02': restores plant_id, accepts P02, rejects P01 & None.
    p02_ctx = AnalysisContext(**{**feb.__dict__, "plant_id": "P02"})
    p02_manifest = {**legacy_manifest, "plant_id": "P02"}
    (tmp_path / "semantic_manifest.json").write_text(json.dumps(p02_manifest), encoding="utf-8")
    assert snapshot_context(tmp_path) == p02_ctx
    assert snapshot_manifest(tmp_path, p02_ctx) == p02_manifest
    with pytest.raises(UnsupportedScope, match="P01"):
        snapshot_manifest(tmp_path, AnalysisContext(**{**feb.__dict__, "plant_id": "P01"}))
    with pytest.raises(UnsupportedScope, match="P02"):
        snapshot_manifest(tmp_path, feb)
