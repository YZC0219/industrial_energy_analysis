"""Boundary cases for the historical report's numeric and ordering rules."""
import pytest

from domain.energy import report_metrics as metrics


def test_missing_values_and_zero_are_distinct():
    for value in ("", None, "invalid"):
        assert metrics.opt(value) is None
        assert metrics.f(value, -1) == -1
    assert metrics.opt("0") == metrics.f("0", -1) == 0


def test_growth_aggregates_within_workshop_and_skips_zero_baseline():
    rows = [
        {"车间": name, "年月": ym, "产量": qty}
        for name, ym, qty in (
            ("A", "2024-01", "1"), ("A", "2024-02", "2"), ("A", "2025-01", "4"),
            ("B", "2024-01", "0"), ("B", "2025-01", "9"), ("C", "2024-01", "1"),
        )
    ]
    production, growth = metrics.production_growth(rows)
    assert production["A", "2024"] == 3
    assert growth == {"A": 33.33, "C": -100.0}


def test_savings_round_before_summing_keep_ties_and_adverse_changes():
    units = [
        {"name": name, "y2024": 10, "y2025": value, "pct": 0}
        for name, value in (("B", 8.86), ("A", 8.86), ("C", 11), ("D", 1))
    ]
    data = metrics.savings(units, {(k, "2025"): 1000 for k in "ABC"},
                           {"tce": 100, "co2": 200, "cost": 1000},
                           [{"ym": "2024-12", "tce": 10}, {"ym": "2025-01", "tce": 50}])
    assert [(r["name"], r["save"]) for r in data["savings"]] == [
        ("B", 1.1), ("A", 1.1), ("C", -1.0),
    ]
    assert data["save_total"] == 1.2
    assert data["save_co2"] == 2.4
    assert data["save_cost"] == 12
    assert data["save_pct"] == 2.4


def test_empty_series_and_unavailable_conversion_factors():
    assert metrics.unit_series([]) == metrics.baseline([]) == metrics.cusum([]) == []
    result = metrics.savings([], {}, {"tce": 0, "cost": 0, "co2": 0}, [])
    assert result["save_co2"] is result["save_cost"] is None
    assert result["save_pct"] == result["save_top2_pct"] == 0


def test_cusum_rejects_threshold_drift_before_summary():
    row = dict.fromkeys(("白化残差Z值", "上侧累积和", "下侧累积和", "上侧累积和_未白化",
                         "下侧累积和_未白化", "是否报警"), "0")
    row.update(车间编码="W01", 车间="A", 日期="2025-01-01", 判定限="5", 报警方向="")
    with pytest.raises(ValueError, match="stable within each workshop"):
        metrics.cusum([row, dict(row, 日期="2025-01-02", 判定限="6")])
