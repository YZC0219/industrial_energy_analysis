"""Calendar bounds and the fixed-year report compatibility boundary."""
from dataclasses import replace

import pytest

from apps.report.compatibility import LEGACY, UnsupportedScope, checked_reader
from domain.energy.analysis_context import AnalysisContext, Period
from apps.report import cli as make_report


def test_closed_periods_and_leap_day():
    leap = Period.parse("2024-02-29/2024-02-29")
    assert leap.start == leap.end
    rows = [{"日期": "2024-01-01"}, {"日期": "2025-12-31"}, {"年月": "2024-02"}]
    assert checked_reader(lambda _: rows, AnalysisContext())("daily") is rows


@pytest.mark.parametrize("value", ["2025-02-29/2025-03-01", "2025-01-02/2025-01-01",
                                   "20240101/20241231", "2025"])
def test_invalid_periods(value):
    with pytest.raises(ValueError):
        Period.parse(value)


def test_overlapping_and_uncovered_periods():
    with pytest.raises(ValueError, match="重叠"):
        replace(LEGACY, comparison_period=Period.parse("2024-12-31/2025-12-31"))
    with pytest.raises(ValueError, match="覆盖"):
        replace(LEGACY, analysis_period=LEGACY.baseline_period)


def test_valid_new_years_rejected_before_reading(monkeypatch):
    context = AnalysisContext(LEGACY.comparison_period, Period.parse("2026-01-01/2026-12-31"),
                              Period.parse("2025-01-01/2026-12-31"))
    monkeypatch.setattr(make_report, "read", pytest.fail)
    with pytest.raises(UnsupportedScope, match="2024"):
        make_report.build(context=context)


@pytest.mark.parametrize("key", ["plant_id", "workshop_id", "equipment_id"])
def test_filters_cannot_silently_return_factory_totals(key, tmp_path, capsys):
    with pytest.raises(ValueError):
        replace(LEGACY, **{key: " "})
    target = tmp_path / "report.html"
    target.write_bytes(b"accepted")
    original = make_report.OUT_DIR
    with pytest.raises(SystemExit) as error:
        make_report.main(["--" + key.replace("_", "-"), "X", "--input-dir", str(tmp_path),
                          "--output", str(target)])
    assert error.value.code == 2 and key in capsys.readouterr().err
    assert make_report.OUT_DIR == original
    assert target.read_bytes() == b"accepted"


@pytest.mark.parametrize("row", [{"日期": "2023-12-31"}, {"年月": "2026-01"},
                                 {"日期": "2025-02-29"}, {"年月": "2024-13"}])
def test_mixed_snapshot_rejected(row):
    read = checked_reader(lambda _: [{"日期": "2025-01-01"}, row], LEGACY)
    with pytest.raises(UnsupportedScope, match="Q"):
        read("Q")
