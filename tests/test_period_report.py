"""Small, independently specified snapshots for non-legacy calendar periods."""
import argparse
import csv
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.report.compatibility import UnsupportedScope, intensity_row
from domain.energy.analysis_context import (
    AnalysisContext, DEFAULT_CONTEXT, Period, add_period_arguments, context_from_args,
)
from domain.energy import report_metrics
from governance.semantic import mysql_source
from governance.semantic.catalog import catalog, metric, query
from apps.report import cli as make_report
from apps.api.app import app


FEB = AnalysisContext(Period.parse("2028-02-01/2028-02-10"), Period.parse("2028-02-20/2028-02-29"),
                      Period.parse("2028-02-01/2028-02-29"))


def snapshot(directory, context=FEB, baseline=100, comparison=60, *, carbon_intensity=2):
    """The large middle day belongs to neither comparison interval."""
    ws = {"车间编码": "A", "车间": "压制车间"}
    totals = {"综合能耗_tce": 72, "能源费用_元": 720, "碳排放_tCO2": 144}
    rows = {
        "Q01": [dict(totals, 统计天数=3)], "Q02": [totals],
        "Q03": [{**ws, **totals, "工序": "压制", "能耗占比_pct": 100, "费用占比_pct": 100}],
        "Q04": [dict(能源编码="E01", 能源="电力", 单位="kWh", 实物消耗量=123,
                     折标煤_tce=72, 折标煤占比_pct=100, 费用_元=720, 费用占比_pct=100,
                     碳排放_tCO2=144, 实际均价=1)],
        "Q05": [dict(totals, 年月="2028-02")],
        "Q07": [dict(ws, 年月="2028-02", 产量=10300, 产量单位="吨")],
        "Q08": [dict(ws, 基准期单耗=baseline, 对比期单耗=comparison,
                     单耗变化_pct=-40 if baseline else None)],
        "Q12": [dict(样本天数=0)],
        "Q21": [dict(年月="2028-02", 碳排强度_tCO2每tce=carbon_intensity)],
        "Q28": [], "Q29": [],
    }
    for d, qty, tce in [(1, 100, 10), (15, 10000, 50), (29, 200, 12)]:
        day = f"2028-02-{d:02d}"
        rows["Q28"].append(dict(ws, 日期=day, 日型="工作日", 工序="压制", 是否生产日=1, 产量=qty,
                                综合能耗_tce=tce, 能源费用_元=tce * 10, 碳排放_tCO2=tce * 2))
        rows["Q29"].append(dict(日期=day, 车间编码="A", 能源编码="E01", 实物消耗量=41,
                                折标煤_tce=tce, 费用_元=tce * 10, 碳排放_tCO2=tce * 2))
    config = catalog(context=context)
    manifest = {"success": True, "analysis_context": context.periods(), "queries": {},
                "semantic_version": config["version"]}
    for entry in config["queries"]:
        path = directory / entry["artifact"]
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, [c["name"] for c in entry["columns"]])
            writer.writeheader()
            writer.writerows(rows.get(entry["id"], []))
        manifest["queries"][entry["id"]] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                                              "sql_sha256": entry["sql_sha256"]}
    (directory / "semantic_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.fixture(autouse=True)
def csv_backend(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setattr(make_report, "OUT_DIR", str(tmp_path))


def embedded(html, key):
    return json.JSONDecoder().raw_decode(html.split(key, 1)[1].lstrip())[0]


def test_cli_defaults_and_single_year_have_unambiguous_roles():
    parser = argparse.ArgumentParser()
    add_period_arguments(parser)
    options = []
    for key, value in DEFAULT_CONTEXT.periods().items():
        option = ["--" + key.replace("_", "-"), value]
        assert context_from_args(parser.parse_args(option)) == DEFAULT_CONTEXT
        options.extend(option)
    assert context_from_args(parser.parse_args(options)) == DEFAULT_CONTEXT
    year = "2025-01-01/2025-12-31"
    single = context_from_args(parser.parse_args(["--analysis-period", year]))
    assert single == AnalysisContext(None, Period.parse(year), Period.parse(year))
    with pytest.raises(ValueError, match="同时指定对比期"):
        context_from_args(parser.parse_args(["--baseline-period", year]))


def test_same_month_intervals_cli_and_offline_contracts(tmp_path, monkeypatch):
    snapshot(tmp_path)
    monkeypatch.setattr(make_report, "_clean_volumes", pytest.fail)
    monkeypatch.setattr(make_report, "_recent_evidence", pytest.fail)
    target = tmp_path / "report.html"
    make_report.main(["--input-dir", str(tmp_path), "--output", str(target),
                      "--baseline-period", str(FEB.baseline_period),
                      "--comparison-period", str(FEB.comparison_period)])
    html = target.read_text(encoding="utf-8")
    assert not any(s in html for s in ("y2024", "y2025", "2024 年", "2025 年", "731 天",
                                        "两年综合能耗", "{{period.", "单耗同比"))
    data = embedded(html, "window.REPORT = /*__DATA__*/")
    assert data["analysis_context"] == FEB.periods()
    assert data["totals"]["days"] == 3 and data["totals"]["tce"] == 72
    assert data["deco"] == [{"name": "压制车间", "a": 100, "b": -40}]
    assert data["unit_yoy"] == [{"code": "A", "name": "压制车间", "baseline": 100,
                                 "comparison": 60, "pct": -40}]
    assert data["save_total"] == 8 and data["save_pct"] == 66.67
    assert data["save_cost"] == 80 and data["save_co2"] == 16
    assert data["derived"]["dt_weekend_pct"] is data["derived"]["dt_holiday_pct"] is None
    assert embedded(html, "window.ENERGY_SEMANTIC_CONTRACT = ")["analysis_context"] == FEB.periods()
    scenario = embedded(html, "window.ENERGY_ANALYSIS_CONTRACT=")["formulas"]["proportional_energy_scenario"]
    assert "report_year" not in scenario
    assert scenario["report_period"] == {"start": "2028-02-20", "end": "2028-02-29",
                                         "label": "2028-02-20 至 2028-02-29"}
    assert metric("total_energy_tce", tmp_path, context=FEB)["value"] == 72
    assert metric("analysis_Q08", tmp_path, context=FEB)["rows"][0]["对比期单耗"] == "60"


def test_missing_baseline_is_not_zero_and_zero_is_not_missing(tmp_path):
    single = AnalysisContext(None, FEB.analysis_period, FEB.analysis_period)
    snapshot(tmp_path, single, baseline=None)
    data = make_report.build(context=single)
    assert not data["savings"] and not data["deco"]
    assert all(data[k] is None for k in ("save_total", "save_co2", "save_cost", "save_pct"))
    assert data["unit_yoy"][0]["baseline"] is data["unit_yoy"][0]["pct"] is None
    assert "基准期为 未指定" in make_report.render(data)
    snapshot(tmp_path, baseline=0)
    data = make_report.build(context=FEB)
    assert data["unit_yoy"][0]["baseline"] == 0 and data["unit_yoy"][0]["pct"] is None
    assert data["deco"] == [] and data["save_total"] == -12


def test_mixed_dates_schema_and_tampered_artifact_fail_closed(tmp_path):
    snapshot(tmp_path)
    with pytest.raises(UnsupportedScope, match="不一致"):
        make_report.build()
    with pytest.raises(UnsupportedScope, match="不一致"):
        query("Q08", tmp_path, context=replace(FEB, comparison_period=Period.parse("2028-02-21/2028-02-29")))
    with pytest.raises(UnsupportedScope, match="Q08"):
        intensity_row({"车间": "A", "车间编码": "A", "单耗2024": 2, "单耗2025": 3, "单耗同比_pct": 50}, FEB)
    (tmp_path / make_report.Q["totals"]).write_bytes(b"stale")
    target = tmp_path / "accepted.html"
    target.write_bytes(b"accepted")
    with pytest.raises(SystemExit) as exc:
        make_report.main(["--input-dir", str(tmp_path), "--output", str(target),
                          "--baseline-period", str(FEB.baseline_period),
                          "--comparison-period", str(FEB.comparison_period)])
    assert exc.value.code == 2 and target.read_bytes() == b"accepted"


def test_live_scope_uses_period_sql_without_touching_csv(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")

    def rows(entry, sql):
        assert entry["id"] == "Q08"
        assert "2028-02-29" in sql and "2028-02-10" in sql
        assert "period_v_daily_workshop" in sql and "2024" not in sql
        return [{"车间编码": "A", "车间": "压制", "基准期单耗": "2", "对比期单耗": "1", "单耗变化_pct": "-50"}]

    monkeypatch.setattr(mysql_source, "analytical_rows", rows)
    assert query("Q08", tmp_path, context=FEB)["rows"][0]["单耗变化_pct"] == "-50"


def test_live_default_cannot_accumulate_unrelated_years(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")

    def rows(entry, sql):
        assert "record_date BETWEEN '2024-01-01' AND '2025-12-31'" in sql
        assert entry["sql_sha256"] == hashlib.sha256(sql.encode()).hexdigest()
        return [{"日期": "2028-02-29"}]

    monkeypatch.setattr(mysql_source, "analytical_rows", rows)
    with pytest.raises(UnsupportedScope, match="Q28"):
        query("Q28", tmp_path)


@pytest.mark.parametrize("data", [
    {"monthly": [{"ym": "2026-03"}]},
    {"ws_daily": [{"d": "2028-02-29"}]},
    {"analysis_context": FEB.periods(), "filter_meta": {"max_date": "2028-03-01"}},
    {"analysis_context": FEB.periods(), "energy_daily": [{"d": "2028-02-30"}]},
    {"analysis_context": FEB.periods(), "unit_yoy": [{"y2024": 1, "y2025": 2}]},
    {"unit_yoy": [{"baseline": 1, "comparison": 2}]},
])
def test_standalone_render_rejects_mislabelled_or_unbound_data(data):
    with pytest.raises(UnsupportedScope):
        make_report.render(data)


@pytest.mark.parametrize("section", ["unit_series", "baseline", "cusum"])
@pytest.mark.parametrize("context,wrong_day", [(None, "2028-02-29"), (FEB, "2025-12-31")])
def test_standalone_render_checks_every_chart_series(section, context, wrong_day):
    valid_day = "2028-02-29" if context else "2024-02-29"
    data = {section: [{"points": [{"d": valid_day}]}, {"points": [{"d": wrong_day}]}]}
    if context:
        data["analysis_context"] = context.periods()
    with pytest.raises(UnsupportedScope, match=section):
        make_report.render(data)


@pytest.mark.parametrize("baseline,pct", [(0, None), (None, 0)])
def test_standalone_render_rejects_baseline_values_without_a_period(baseline, pct):
    single = AnalysisContext(None, FEB.analysis_period, FEB.analysis_period)
    data = {"analysis_context": single.periods(),
            "unit_yoy": [{"baseline": baseline, "comparison": 1, "pct": pct}]}
    with pytest.raises(UnsupportedScope, match="基准期"):
        make_report.render(data)


@pytest.mark.parametrize("name", ["totals", "totals_ex", "temp_corr"])
@pytest.mark.parametrize("count", [0, 2])
def test_cli_rejects_incomplete_or_mixed_period_summaries(tmp_path, name, count, capsys):
    snapshot(tmp_path)
    path = tmp_path / make_report.Q[name]
    header, row = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(header + row * count)
    manifest = tmp_path / "semantic_manifest.json"
    evidence = json.loads(manifest.read_text(encoding="utf-8"))
    evidence["queries"][path.name[:3]].update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                             rows=count)
    manifest.write_text(json.dumps(evidence), encoding="utf-8")
    target = tmp_path / "report.html"
    target.write_bytes(b"accepted")
    with pytest.raises(SystemExit) as exc:
        make_report.main(["--input-dir", str(tmp_path), "--output", str(target),
                          "--baseline-period", str(FEB.baseline_period),
                          "--comparison-period", str(FEB.comparison_period)])
    assert exc.value.code == 2 and path.name[:3] in capsys.readouterr().err
    assert target.read_bytes() == b"accepted"


def test_scoped_snapshot_checks_dates_even_when_file_digest_matches(tmp_path):
    snapshot(tmp_path)
    path = tmp_path / make_report.Q["daily_ws"]
    path.write_bytes(path.read_bytes().replace(b"2028-02-29", b"2028-03-01"))
    manifest = tmp_path / "semantic_manifest.json"
    evidence = json.loads(manifest.read_text(encoding="utf-8"))
    evidence["queries"]["Q28"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(evidence), encoding="utf-8")
    with pytest.raises(UnsupportedScope, match="Q28"):
        metric("total_energy_tce", tmp_path, context=FEB)
    with pytest.raises(UnsupportedScope, match="Q28"):
        make_report.build(context=FEB)


def test_unavailable_statistics_do_not_become_observed_zeroes(tmp_path):
    snapshot(tmp_path, carbon_intensity=None)
    data = make_report.build(context=FEB)
    assert data["monthly"][0]["ci"] is None
    for key in ("ci_min", "ci_max", "bl_noise_pct", "cs_per_seg", "cs_compress"):
        assert data["derived"][key] is None
    with pytest.raises(UnsupportedScope, match="Q28"):
        report_metrics.production_growth([{"年月": "2028-02", "产量": 100}], context=FEB)


def test_http_semantics_follow_the_current_snapshot_without_scope_leaks(tmp_path, monkeypatch):
    snapshot(tmp_path)
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path))
    with TestClient(app) as client:
        for url in ("catalog", "queries/Q08", "metrics/analysis_Q08", "metrics/total_energy_tce"):
            response = client.get("/api/v1/semantic/" + url)
            assert response.status_code == 200
            assert response.json()["analysis_context"] == FEB.periods()
            assert "单耗2024" not in response.text
        assert response.json()["value"] == 72
        assert client.get("/api/v1/semantic/metrics/analysis_Q08?date_from=2028-02-10").status_code == 422
        (tmp_path / make_report.Q["unit_yoy"]).write_bytes(b"stale")
        assert client.get("/api/v1/semantic/queries/Q08").status_code == 503
        monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(Path(__file__).parent / "baseline"))
        legacy = client.get("/api/v1/semantic/queries/Q08").json()
        assert "analysis_context" not in legacy
        assert "单耗2024" in legacy["rows"][0]


def test_zero_denominators_and_partial_november():
    units = [dict(name="甲", baseline=10, comparison=0, pct=-100)]
    result = report_metrics.savings(units, {("甲", "comparison"): 1000},
                                    {"tce": 0, "co2": 0, "cost": 0}, [],
                                    context=FEB, comparison_tce=0)
    assert result["save_total"] == 10
    assert result["save_co2"] is result["save_cost"] is result["save_pct"] is None
    monthly = [{"ym": "2028-10", "tce": 10}, {"ym": "2028-11", "tce": 6}]
    assert report_metrics._mom_daily_nov(monthly, {"2028-10": 5, "2028-11": 2}) == {"2028-11": 50}
    monthly[0]["tce"] = 0
    assert report_metrics._mom_daily_nov(monthly) == {}


def test_explicit_default_preserves_published_payload(monkeypatch):
    monkeypatch.setattr(make_report, "OUT_DIR", str(Path(__file__).parent / "baseline"))
    data = make_report.build(context=DEFAULT_CONTEXT)
    assert "analysis_context" not in data
    assert data["unit_yoy"][0] == {"name": "熔炼车间", "y2024": 70.0795, "y2025": 67.359, "pct": -3.88}
    assert (data["save_total"], data["save_pct"]) == (731, 2.28)
    html = make_report.render(data)
    assert "2024.01 — 2025.12" in html
    assert embedded(html, "window.ENERGY_ANALYSIS_CONTRACT=")["formulas"]["proportional_energy_scenario"]["report_year"] == 2025


@pytest.mark.parametrize("has_base", [True, False])
def test_assessment_uses_only_comparison_days_and_keeps_zero_denominator_null(tmp_path, has_base):
    from tools.phase5_energy_assessment import build_assessment
    energy = tmp_path / "energy.csv"
    production = tmp_path / "production.csv"
    energy.write_text("record_date,workshop_code,energy_code,consumption,cost\n"
                      "2028-02-01,W01,E01,0,0\n2028-02-15,W01,E01,10000,9999\n"
                      "2028-02-29,W01,E01,100,10\n", encoding="utf-8")
    production.write_text("record_date,workshop_code,output_qty,output_unit\n"
                          "2028-02-01,W01,5,吨\n2028-02-15,W01,1000,吨\n"
                          "2028-02-29,W01,10,吨\n", encoding="utf-8")
    destination = tmp_path / "assessment"
    ctx = FEB if has_base else replace(FEB, baseline_period=None)
    build_assessment(energy, production, destination, context=ctx)
    with (destination / "workshop_intensity_comparison.csv").open(encoding="utf-8-sig") as stream:
        row, = csv.DictReader(stream)
    assert float(row["comparison_output_qty"]) == 10
    assert row["intensity_change_pct"] == ""
    if has_base:
        assert float(row["baseline_gap_tce"]) == pytest.approx(-0.01229)
    else:
        assert row["baseline_gap_tce"] == ""
    with (destination / "energy_savings_scenarios.csv").open(encoding="utf-8-sig") as stream:
        assert float(next(csv.DictReader(stream))["scenario_cost_saving_yuan"]) == pytest.approx(0.3)
    summary = (destination / "assessment.md").read_text(encoding="utf-8")
    assert "2028-02-20 至 2028-02-29" in summary and "2024" not in summary and "2025" not in summary
