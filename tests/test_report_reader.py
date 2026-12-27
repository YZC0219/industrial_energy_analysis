"""Report input isolation and the legacy make_report entry points."""
import csv
import json
from pathlib import Path

import pytest

from apps.report import evidence, reader
from governance.semantic import mysql_source
from apps.report import cli as report


TOTALS = report.Q["totals"]


@pytest.fixture(autouse=True)
def csv_backend(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")


def test_interleaved_snapshots_and_legacy_directory(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    for folder, days in ((a, "31"), (b, "28")):
        folder.mkdir()
        (folder / TOTALS).write_text(f"统计天数\n{days}\n", encoding="utf-8-sig")
    name = "ml_model_metrics.json"
    (a / name).write_text(json.dumps({"models": [{"model": "A"}]}), encoding="utf-8")
    for folder, other, days in ((a, b, "31"), (b, a, "28"), (a, b, "31")):
        monkeypatch.setattr(report, "OUT_DIR", str(folder))
        assert report.read(TOTALS) == [{"统计天数": days}]
        assert reader.read(other, TOTALS, report.Q) != report.read(TOTALS)
        assert evidence.json_soft(other, name) != report._json_soft(name)
        snapshot = report._recent_evidence()
        assert [m["name"] for m in snapshot["models"]] == (["A"] if folder == a else [])
        assert snapshot["available"] is False


def test_plain_csv_and_absolute_path(tmp_path):
    path = tmp_path / "ledger.csv"
    path.write_text(' 车间 , 备注 \n 熔炼 ," A,B "\n', encoding="utf-8-sig")
    assert reader.read(tmp_path / "other", str(path), report.Q) == [
        {"车间": "熔炼", "备注": "A,B"}
    ]


def test_missing_required_and_optional_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "OUT_DIR", str(tmp_path))
    with pytest.raises(SystemExit, match="找不到 .*--run-analysis"):
        report.read(TOTALS)
    assert report._read_soft("clean_fixed.csv") == []
    assert report._json_soft("missing.json") == {}
    (tmp_path / "ml_model_metrics.json").write_text("{", encoding="utf-8")
    assert report._recent_evidence()["models"] == []
    assert report._recent_evidence()["available"] is False


def test_optional_csv_does_not_swallow_validation_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "OUT_DIR", str(tmp_path))
    (tmp_path / TOTALS).write_text("unknown\n1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="semantic artifact column"):
        report._read_soft(TOTALS)


def test_mysql_queries_without_export_keep_local_ledgers(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "mysql")
    monkeypatch.setattr(report, "OUT_DIR", str(tmp_path))
    with (Path(__file__).parent / "baseline" / TOTALS).open(encoding="utf-8-sig") as fh:
        row = next(csv.DictReader(fh))

    def analytical_rows(entry, sql):
        assert entry["artifact"] == TOTALS and sql
        return [row]

    monkeypatch.setattr(mysql_source, "analytical_rows", analytical_rows)
    assert report.read(TOTALS) == [row]
    with pytest.raises(SystemExit, match="找不到"):
        report.read("ledger.csv")
    (tmp_path / "ledger.csv").write_text("value\n local \n", encoding="utf-8")
    assert report.read("ledger.csv") == [{"value": "local"}]
