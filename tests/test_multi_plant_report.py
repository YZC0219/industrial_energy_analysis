"""Multi-plant (--plant-id) report generation, isolation, and Phase 1 compatibility tests."""
from __future__ import annotations

import csv
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
import shutil

import pytest

from apps.report import reader
from apps.report.compatibility import UnsupportedScope
from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, Period
from governance.semantic import mysql_source
from governance.semantic.catalog import catalog
from apps.report import cli as make_report


BASELINE = Path(__file__).parent / "baseline"
FEB = AnalysisContext(
    Period.parse("2028-02-01/2028-02-10"),
    Period.parse("2028-02-20/2028-02-29"),
    Period.parse("2028-02-01/2028-02-29"),
)


def _embedded(html: str, marker: str):
    assert html.count(marker) == 1
    tail = html.split(marker, 1)[1].lstrip()
    payload, _ = json.JSONDecoder().raw_decode(tail)
    return payload


def _write_p02_snapshot(
    directory: Path,
    *,
    context: AnalysisContext,
    tce_total: float = 120.0,
    include_full_manifest: bool = True,
) -> dict[str, list[dict[str, object]]]:
    """Build a self-consistent, independently specified P02 snapshot directory."""
    is_custom = context.periods() != DEFAULT_CONTEXT.periods()
    ws = {"车间编码": "W01", "车间": "熔炼车间"}
    totals = {
        "综合能耗_tce": tce_total,
        "能源费用_元": round(tce_total * 100.0, 2),
        "碳排放_tCO2": round(tce_total * 2.5, 2),
    }

    if is_custom:
        days_spec = [
            ("2028-02-01", 100.0, 40.0),
            ("2028-02-15", 200.0, 30.0),
            ("2028-02-29", 250.0, 50.0),
        ]
        ym = "2028-02"
        monthly_rows = [dict(totals, 年月=ym)]
        carbon_rows = [dict(年月=ym, 碳排强度_tCO2每tce=2.5)]
        unit_month_rows = [dict(ws, 年月=ym, 产量=550.0, 产量单位="吨")]
        unit_yoy_rows = [dict(ws, 基准期单耗=400.0, 对比期单耗=200.0, 单耗变化_pct=-50.0)]
    else:
        days_spec = [
            ("2024-06-15", 100.0, 50.0),
            ("2025-06-15", 200.0, 70.0),
        ]
        monthly_rows = [
            {"年月": "2024-06", "综合能耗_tce": 50.0, "能源费用_元": 5000.0, "碳排放_tCO2": 125.0, "环比_pct": ""},
            {"年月": "2025-06", "综合能耗_tce": 70.0, "能源费用_元": 7000.0, "碳排放_tCO2": 175.0, "环比_pct": ""},
        ]
        carbon_rows = [
            {"年月": "2024-06", "碳排强度_tCO2每tce": 2.5},
            {"年月": "2025-06", "碳排强度_tCO2每tce": 2.5},
        ]
        unit_month_rows = [
            {"年月": "2024-06", "车间": "熔炼车间", "产量": 100.0, "产量单位": "吨"},
            {"年月": "2025-06", "车间": "熔炼车间", "产量": 200.0, "产量单位": "吨"},
        ]
        unit_yoy_rows = [
            {"车间": "熔炼车间", "单耗2024": 500.0, "单耗2025": 350.0, "单耗同比_pct": -30.0},
        ]

    rows: dict[str, list[dict[str, object]]] = {
        "Q01": [dict(totals, 统计天数=len(days_spec), 车间数=1, 能源品种数=1)],
        "Q02": [dict(totals)],
        "Q03": [{**ws, **totals, "工序": "熔炼", "能耗占比_pct": 100.0, "费用占比_pct": 100.0, "排名": 1}],
        "Q04": [{
            "能源编码": "E01",
            "能源": "电力",
            "单位": "kWh",
            "实物消耗量": 976400.0,
            "折标煤_tce": tce_total,
            "折标煤占比_pct": 100.0,
            "费用_元": totals["能源费用_元"],
            "费用占比_pct": 100.0,
            "碳排放_tCO2": totals["碳排放_tCO2"],
            "实际均价": 0.68,
        }],
        "Q05": monthly_rows,
        "Q07": unit_month_rows,
        "Q08": unit_yoy_rows,
        "Q12": [{"样本天数": 0, "电力_r": "", "天然气_r": "", "蒸汽_r": ""}],
        "Q21": carbon_rows,
        "Q28": [],
        "Q29": [],
    }
    for day, qty, tce in days_spec:
        rows["Q28"].append({
            **ws,
            "日期": day,
            "日型": "工作日",
            "工序": "熔炼",
            "是否生产日": 1,
            "产量": qty,
            "综合能耗_tce": tce,
            "能源费用_元": round(tce * 100.0, 2),
            "碳排放_tCO2": round(tce * 2.5, 2),
            "单位产品能耗_kgce": round(tce * 1000.0 / qty, 4),
        })
        rows["Q29"].append({
            "日期": day,
            "车间编码": "W01",
            "能源编码": "E01",
            "实物消耗量": round(tce / 0.0001229, 2),
            "折标煤_tce": tce,
            "费用_元": round(tce * 100.0, 2),
            "碳排放_tCO2": round(tce * 2.5, 2),
        })

    config = catalog(context=context)
    manifest: dict[str, object] = {
        "success": True,
        "semantic_version": config["version"],
        "plant_id": context.plant_id,
        "analysis_context": context.to_manifest_dict(),
        "queries": {},
    }
    for entry in config["queries"]:
        col_names = [c["name"] for c in entry["columns"]]
        path = directory / entry["artifact"]
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, col_names, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows.get(entry["id"], []))
        manifest["queries"][entry["id"]] = {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "sql_sha256": entry["sql_sha256"],
        }

    if include_full_manifest:
        (directory / "semantic_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )
    else:
        (directory / "semantic_manifest.json").write_text(
            json.dumps({"plant_id": context.plant_id}, ensure_ascii=False), encoding="utf-8"
        )
    return rows


def _plant_p01_evidence_decoys(directory: Path, *, tce: float, cost: float, co2: float, days: int) -> None:
    """Place decoy P01 evidence files whose totals match Q01 so leakage would be obvious."""
    (directory / "pandas_daily.csv").write_text(
        "record_date,workshop_code,tce,cost_yuan,co2_t\n"
        f"2025-06-15,W01,{tce:.2f},{cost:.2f},{co2:.2f}\n",
        encoding="utf-8",
    )
    decoys = {
        "ml_model_metrics.json": {
            "models": [{"model": "p01_lightgbm", "samples": 100, "mae": 1.2, "rmse": 2.3, "fold_metrics": []}],
        },
        "ml_deep_metrics.json": {
            "models": [{"model": "p01_transformer", "samples": 100, "mae": 1.5, "rmse": 2.8, "fold_metrics": []}],
        },
        "engine_comparison.json": {
            "rows": {"pandas": 1},
            "comparisons": {"mysql": {"passed": True}, "spark": {"passed": True}},
            "atol": 0.01,
        },
        "lakehouse_validation.json": {
            "full_load": {"energy_dwd_rows": 19006, "workshop_day_rows": 1, "factory_day_rows": days},
            "scope": "P01_cluster_only",
        },
        "attribution_eval.json": {
            "passed": 1,
            "total": 1,
            "cases": [{"passed": True, "insufficient_evidence": False}],
        },
    }
    for filename, payload in decoys.items():
        (directory / filename).write_text(json.dumps(payload), encoding="utf-8")
    (directory / "clean_energy.csv").write_text(
        "record_date,workshop_code,energy_code,consumption\n2025-06-15,W01,E01,100\n",
        encoding="utf-8",
    )


@pytest.fixture(autouse=True)
def csv_backend(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")


def test_default_report_without_plant_id_matches_phase1_byte_for_byte(tmp_path, monkeypatch):
    monkeypatch.setattr(make_report, "OUT_DIR", str(BASELINE))
    expected_data = make_report.build()
    expected_html = make_report.render(expected_data)

    assert "scope" not in expected_data
    assert "analysis_context" not in expected_data
    assert list(expected_data)[-1] == "derived"
    assert expected_data["totals"] == {
        "days": 731,
        "tce": 63759.63,
        "tce_ex": 46400.52,
        "cost": 215364002.57,
        "co2": 156783.46,
    }
    assert make_report.build(context=DEFAULT_CONTEXT) == expected_data

    target = tmp_path / "default_report.html"
    make_report.main(["--input-dir", str(BASELINE), "--output", str(target)])
    assert target.read_text(encoding="utf-8") == expected_html


def test_plant_id_p01_works_on_baseline_csvs_without_and_with_manifest(tmp_path, monkeypatch):
    # 1) Without semantic_manifest.json (directly against Phase 1 tests/baseline)
    target = tmp_path / "p01_baseline.html"
    make_report.main([
        "--plant-id", "P01",
        "--input-dir", str(BASELINE),
        "--output", str(target),
    ])
    html = target.read_text(encoding="utf-8")
    assert not re.findall(r"/\*__\w+__\*/|<!--__\w+__-->|\{\{period\.", html.replace("/*__DATA__*/", ""))
    data = _embedded(html, "window.REPORT = /*__DATA__*/")
    assert data["scope"] == {"plant_id": "P01"}
    assert "analysis_context" not in data
    assert list(data)[-1] == "derived"
    assert data["totals"] == {
        "days": 731,
        "tce": 63759.63,
        "tce_ex": 46400.52,
        "cost": 215364002.57,
        "co2": 156783.46,
    }
    assert (data["save_total"], data["save_pct"]) == (731, 2.28)
    assert data["unit_yoy"][0] == {"name": "熔炼车间", "y2024": 70.0795, "y2025": 67.359, "pct": -3.88}

    # 2) With explicit Phase 2 P01 semantic_manifest.json
    p01_manifest_dir = tmp_path / "p01_manifested"
    shutil.copytree(BASELINE, p01_manifest_dir)
    ctx_p01 = AnalysisContext(plant_id="P01")
    cfg = catalog(context=ctx_p01)
    manifest = {
        "success": True,
        "semantic_version": cfg["version"],
        "plant_id": "P01",
        "analysis_context": ctx_p01.to_manifest_dict(),
        "queries": {
            entry["id"]: {
                "sha256": hashlib.sha256((p01_manifest_dir / entry["artifact"]).read_bytes()).hexdigest(),
                "sql_sha256": entry["sql_sha256"],
            }
            for entry in cfg["queries"]
        },
    }
    (p01_manifest_dir / "semantic_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    target_manifested = tmp_path / "p01_manifested.html"
    make_report.main([
        "--plant-id", "P01",
        "--input-dir", str(p01_manifest_dir),
        "--output", str(target_manifested),
    ])
    data_manifested = _embedded(target_manifested.read_text(encoding="utf-8"), "window.REPORT = /*__DATA__*/")
    assert data_manifested["scope"] == {"plant_id": "P01"}
    assert data_manifested["totals"] == data["totals"]

    # 3) With legacy Phase 1 manifest (no plant_id field)
    legacy_manifest_dir = tmp_path / "p01_legacy_manifest"
    shutil.copytree(BASELINE, legacy_manifest_dir)
    legacy_cfg = catalog(context=DEFAULT_CONTEXT)
    legacy_manifest = {
        "success": True,
        "semantic_version": legacy_cfg["version"],
        "analysis_context": DEFAULT_CONTEXT.periods(),
        "queries": {
            entry["id"]: {
                "sha256": hashlib.sha256((legacy_manifest_dir / entry["artifact"]).read_bytes()).hexdigest(),
                "sql_sha256": entry["sql_sha256"],
            }
            for entry in legacy_cfg["queries"]
        },
    }
    (legacy_manifest_dir / "semantic_manifest.json").write_text(json.dumps(legacy_manifest), encoding="utf-8")
    monkeypatch.setattr(make_report, "OUT_DIR", str(legacy_manifest_dir))
    built_legacy = make_report.build(context=ctx_p01)
    assert built_legacy["scope"] == {"plant_id": "P01"}
    assert built_legacy["totals"]["tce"] == 63759.63


def test_plant_id_p02_rejected_against_p01_baseline_and_preserves_output(tmp_path, monkeypatch, capsys):
    original_out = make_report.OUT_DIR
    monkeypatch.setattr(make_report, "OUT_DIR", str(BASELINE))
    with pytest.raises(UnsupportedScope, match="P02"):
        make_report.build(context=AnalysisContext(plant_id="P02"))

    monkeypatch.setattr(make_report, "OUT_DIR", original_out)
    target = tmp_path / "existing_report.html"
    sentinel = b"<!doctype html><p>existing accepted P01 report</p>"
    target.write_bytes(sentinel)

    with pytest.raises(SystemExit) as exc:
        make_report.main([
            "--plant-id", "P02",
            "--input-dir", str(BASELINE),
            "--output", str(target),
        ])
    assert exc.value.code == 2
    stderr = capsys.readouterr().err
    assert "P02" in stderr and "plant_id" in stderr
    assert target.read_bytes() == sentinel
    assert make_report.OUT_DIR == original_out


def test_p02_snapshot_succeeds_renders_valid_html_and_blocks_p01_evidence_leakage(
    tmp_path, monkeypatch,
):
    p02_dir = tmp_path / "p02_snapshot"
    p02_dir.mkdir()
    ctx_p02 = AnalysisContext(plant_id="P02")
    _write_p02_snapshot(p02_dir, context=ctx_p02, tce_total=120.0, include_full_manifest=True)
    # Plant P01 historical evidence decoys inside p02_dir; none may leak into P02!
    _plant_p01_evidence_decoys(p02_dir, tce=120.0, cost=12000.0, co2=300.0, days=2)

    monkeypatch.setattr(make_report, "_recent_evidence", pytest.fail)
    monkeypatch.setattr(make_report, "_clean_volumes", pytest.fail)

    target = tmp_path / "p02_report.html"
    make_report.main([
        "--plant-id", "P02",
        "--input-dir", str(p02_dir),
        "--output", str(target),
    ])

    html = target.read_text(encoding="utf-8")
    assert not re.findall(r"/\*__\w+__\*/|<!--__\w+__-->|\{\{period\.", html.replace("/*__DATA__*/", ""))
    data = _embedded(html, "window.REPORT = /*__DATA__*/")
    assert data["scope"] == {"plant_id": "P02"}
    assert "analysis_context" not in data
    assert data["totals"] == {
        "days": 2,
        "tce": 120.0,
        "tce_ex": 120.0,
        "cost": 12000.0,
        "co2": 300.0,
    }
    assert data["recent_evidence"] == {"available": False}
    assert data["derived"]["clean_ledgers_present"] is False
    assert "p01_transformer" not in html
    assert "p01_lightgbm" not in html
    assert "P01_cluster_only" not in html
    assert list(data)[-1] == "derived"

    # Unscoped (default) read against a P02 snapshot MUST fail closed (never mislabel P02 as P01).
    monkeypatch.setattr(make_report, "OUT_DIR", str(p02_dir))
    with pytest.raises(UnsupportedScope, match="P02"):
        make_report.build()
    with pytest.raises(UnsupportedScope, match="P02"):
        make_report.build(context=AnalysisContext(plant_id="P01"))


def test_p02_custom_period_snapshot_records_both_periods_and_plant_scope(tmp_path, monkeypatch):
    p02_dir = tmp_path / "p02_feb"
    p02_dir.mkdir()
    ctx_p02_feb = replace(FEB, plant_id="P02")
    _write_p02_snapshot(p02_dir, context=ctx_p02_feb, tce_total=120.0, include_full_manifest=True)
    _plant_p01_evidence_decoys(p02_dir, tce=120.0, cost=12000.0, co2=300.0, days=3)

    monkeypatch.setattr(make_report, "_recent_evidence", pytest.fail)
    monkeypatch.setattr(make_report, "_clean_volumes", pytest.fail)

    target = tmp_path / "p02_feb_report.html"
    make_report.main([
        "--plant-id", "P02",
        "--input-dir", str(p02_dir),
        "--output", str(target),
        "--baseline-period", str(FEB.baseline_period),
        "--comparison-period", str(FEB.comparison_period),
    ])

    html = target.read_text(encoding="utf-8")
    data = _embedded(html, "window.REPORT = /*__DATA__*/")
    assert data["scope"] == {"plant_id": "P02"}
    assert data["analysis_context"] == FEB.periods()
    assert data["totals"]["days"] == 3 and data["totals"]["tce"] == 120.0
    assert data["recent_evidence"] == {"available": False}
    assert data["derived"]["clean_ledgers_present"] is False
    assert data["unit_yoy"] == [{
        "code": "W01",
        "name": "熔炼车间",
        "baseline": 400.0,
        "comparison": 200.0,
        "pct": -50.0,
    }]


@pytest.mark.parametrize("bad_plant_id", [
    "P01' OR 1=1",
    "P01; DROP TABLE dim_plant;--",
    "../P01",
    "P01 P02",
    "",
    "   ",
    "-P01",
])
def test_invalid_or_sqli_plant_id_rejected_without_overwriting_output(
    bad_plant_id, tmp_path, capsys,
):
    target = tmp_path / "keep.html"
    sentinel = b"existing-html-content"
    target.write_bytes(sentinel)
    original_out = make_report.OUT_DIR

    argv_variants = [[
        f"--plant-id={bad_plant_id}",
        "--input-dir", str(BASELINE),
        "--output", str(target),
    ]]
    if not bad_plant_id.startswith("-"):
        argv_variants.append([
            "--plant-id", bad_plant_id,
            "--input-dir", str(BASELINE),
            "--output", str(target),
        ])
    for argv in argv_variants:
        with pytest.raises(SystemExit) as exc:
            make_report.main(argv)
        assert exc.value.code == 2
        assert "plant_id" in capsys.readouterr().err
        assert target.read_bytes() == sentinel
        assert make_report.OUT_DIR == original_out


def test_standalone_render_rejects_malformed_scope():
    with pytest.raises(UnsupportedScope, match="plant_id"):
        make_report.render({"scope": {"plant_id": "P01' OR 1=1"}})
    with pytest.raises(UnsupportedScope, match="workshop_id"):
        make_report.render({"scope": {"workshop_id": "P01-W01"}})


@pytest.mark.parametrize("field", ["group_id", "workshop_id", "line_id", "equipment_id", "meter_id"])
def test_unsupported_finer_grained_filters_raise_unsupported_scope(field, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(make_report, "OUT_DIR", str(BASELINE))
    with pytest.raises(UnsupportedScope, match=field):
        make_report.build(context=AnalysisContext(**{field: "P01-X01"}))
    with pytest.raises(UnsupportedScope, match=field):
        make_report.build(context=AnalysisContext(plant_id="P01", **{field: "P01-X01"}))
    with pytest.raises(UnsupportedScope, match=field):
        reader.read(
            BASELINE,
            make_report.Q["totals"],
            make_report.Q,
            context=AnalysisContext(plant_id="P01", **{field: "P01-X01"}),
        )

    target = tmp_path / "keep.html"
    target.write_bytes(b"keep")
    original_out = make_report.OUT_DIR
    with pytest.raises(SystemExit) as exc:
        make_report.main([
            "--plant-id", "P01",
            "--" + field.replace("_", "-"), "P01-X01",
            "--input-dir", str(BASELINE),
            "--output", str(target),
        ])
    assert exc.value.code == 2
    assert field in capsys.readouterr().err
    assert target.read_bytes() == b"keep"
    assert make_report.OUT_DIR == original_out


def test_mysql_mode_threads_plant_id_into_parameterized_scoped_sql(tmp_path, monkeypatch):
    # Prepare P02 rows from a scratch directory solely as mock MySQL return data.
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    ctx_p02 = AnalysisContext(plant_id="P02")
    _write_p02_snapshot(seed_dir, context=ctx_p02, tce_total=120.0, include_full_manifest=True)
    canned_rows: dict[str, list[dict[str, str]]] = {}
    for entry in catalog(context=ctx_p02)["queries"]:
        with (seed_dir / entry["artifact"]).open(encoding="utf-8-sig", newline="") as stream:
            canned_rows[entry["id"]] = list(csv.DictReader(stream))

    empty_dir = tmp_path / "empty_mysql_out"
    empty_dir.mkdir()
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setattr(make_report, "OUT_DIR", str(empty_dir))
    monkeypatch.setattr(make_report, "_recent_evidence", pytest.fail)
    monkeypatch.setattr(make_report, "_clean_volumes", pytest.fail)

    observed_calls: list[tuple[str, str, tuple]] = []

    def fake_analytical_rows(entry, sql, params=()):
        observed_calls.append((entry["id"], sql, tuple(params)))
        assert "plant_id = %s" in sql
        assert "'P02'" not in sql
        assert "P02" in params
        return canned_rows[entry["id"]]

    monkeypatch.setattr(mysql_source, "analytical_rows", fake_analytical_rows)

    data = make_report.build(context=ctx_p02)
    assert len(observed_calls) == 19
    assert {"Q01", "Q02", "Q03", "Q04", "Q05", "Q08", "Q28", "Q29"} <= {
        qid for qid, _, _ in observed_calls
    }
    assert data["scope"] == {"plant_id": "P02"}
    assert data["totals"]["tce"] == 120.0
    assert data["recent_evidence"] == {"available": False}
    assert data["derived"]["clean_ledgers_present"] is False

    html = make_report.render(data)
    embedded = _embedded(html, "window.REPORT = /*__DATA__*/")
    assert embedded["scope"] == {"plant_id": "P02"}
    assert embedded["totals"]["tce"] == 120.0
