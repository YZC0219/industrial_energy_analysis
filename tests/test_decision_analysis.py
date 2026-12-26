"""Independent numerical checks for a one-workshop decision, including counterexamples."""
from datetime import date

import pytest

from domain.energy.analysis_context import Period
from domain.energy.decision_analysis import (DAY, EvidenceGap, Series, event_period, explain,
                                             outlook, total, trailing)
from domain.energy.remediation import verify, window_after


def series(start, end, *, code="A"):
    days = {}
    units = {}
    while start <= end:
        units[start.isoformat()[:7]] = "件"
        days[start] = {"车间编码": code, "综合能耗_tce": "1", "产量": "100",
                       "是否生产日": "1", "能源费用_元": "3000", "工序": "装配"}
        start += DAY
    return Series(code, days, units)


def monthly_event(day, before, after):
    return {"period": "month", "event_date": day, "workshop_code": "A",
            "上月能耗_tce": str(before), "当月能耗_tce": str(after),
            "value": round((after / before - 1) * 100, 2)}


@pytest.mark.parametrize("first,last,days", [("2027-01-01", "2027-01-31", 31),
                                              ("2028-02-01", "2028-02-29", 29)])
def test_volume_and_intensity_have_separate_signs(first, last, days):
    # 31 tce for 3,100 units, then 2 tce for 250 units each day.
    event = monthly_event(first, 31, days * 2)
    period = event_period(event)
    assert str(period) == f"{first}/{last}"
    data = series((period.start - DAY).replace(day=1), period.end)
    for day, row in data.days.items():
        if day >= period.start:
            row.update({"综合能耗_tce": "2", "产量": "250"})
    result = explain(event, data)
    assert result["before"]["days"] == 31
    assert result["after"]["days"] == days
    assert result["quantity_effect_tce"] == pytest.approx(2.5 * days - 31)
    assert result["intensity_effect_tce"] == pytest.approx(-0.5 * days)
    assert result["delta_tce"] == 2 * days - 31
    assert "没有上升" in result["advice"]


def test_daily_reference_is_a_daily_average_and_not_the_q16_detection_threshold():
    end = date(2028, 3, 1)
    data = series(end - 28 * DAY, end)
    data.days[end].update({"综合能耗_tce": "3", "是否生产日": "0"})
    event = {"period": "day", "workshop_code": "A", "event_date": end.isoformat(),
             "value": 30, "expected": 3.4, "z_score": 2.55}
    r = explain(event, data)
    assert r["before"]["energy_tce"] == 28
    assert r["delta_tce"] == r["intensity_effect_tce"] == 2
    assert r["quantity_effect_tce"] == 0
    assert "停产" in r["advice"] and r["after"]["shutdown_days"] == 1
    with pytest.raises(EvidenceGap, match="Q16"):
        explain({**event, "value": 40}, data)
    with pytest.raises(EvidenceGap, match="编码"):
        explain({**event, "workshop_code": "B"}, data)


def test_daily_ratios_are_not_averaged_and_zero_production_is_not_inferred_shutdown():
    p = Period.parse("2028-02-28/2028-02-29")
    data = series(p.start, p.end)
    data.days[p.start]["产量"] = "0"
    data.days[p.end]["是否生产日"] = "0"
    r = total(data.observations(p))
    assert (r["quantity"], r["intensity_kgce"], r["shutdown_days"]) == (100, 20, 1)
    data.days[p.end]["产量"] = "0"
    with pytest.raises(EvidenceGap, match="产量为零"):
        total(data.observations(p))
    data.days[p.end]["产量"] = ""
    with pytest.raises(EvidenceGap, match="产量缺失"):
        total(data.observations(p))


def test_mismatched_absolute_values_fail_even_if_percentage_is_identical():
    data = series(date(2026, 12, 1), date(2027, 1, 31))
    for day, row in data.days.items():
        if day.year == 2027:
            row["综合能耗_tce"] = "2"
    with pytest.raises(EvidenceGap, match="月能耗"):
        explain(monthly_event("2027-01-01", 310, 620), data)
    with pytest.raises(EvidenceGap, match="环比"):
        explain(monthly_event("2027-01-01", 31, 63), data)


@pytest.mark.parametrize("bad", ["", None, -1, "nan", "inf", True])
def test_invalid_energy_is_not_filled_as_zero(bad):
    end = date(2027, 3, 1)
    data = series(end - 35 * DAY, end)
    data.days[end]["综合能耗_tce"] = bad
    with pytest.raises(EvidenceGap, match="能耗"):
        outlook(data, end)


def test_outlook_is_as_of_and_backtest_uses_only_earlier_observations():
    cutoff = date(2027, 12, 31)
    data = series(cutoff - 34 * DAY, cutoff + 7 * DAY)
    for i, row in enumerate(data.days.values()):
        # Historical weekly levels 1, 2, 3, 4, 5. A huge subsequent jump must not leak.
        level = (1 + i // 7) if i < 35 else 10000
        row.update({"综合能耗_tce": level, "能源费用_元": 100 * level})
    forecast = outlook(data, cutoff)
    assert forecast["validation_mae"] == {"energy_tce": 2.5, "cost_yuan": 250}
    assert forecast["energy_tce"] == 7 * 3.5
    assert forecast["cost_yuan"] == 7 * 350
    assert [p["day"] for p in forecast["days"]] == [f"2028-01-0{i}" for i in range(1, 8)]
    del data.days[cutoff - 10 * DAY]
    with pytest.raises(EvidenceGap, match="日记录"):
        outlook(data, cutoff)


@pytest.fixture
def review_inputs():
    day = date(2028, 2, 15)
    data = series(day - 28 * DAY, day + 28 * DAY)
    frozen = data.observations(trailing(day - DAY))
    return data, frozen, day, day + 29 * DAY


@pytest.mark.parametrize("energy,difference,result", [(1, 0, "unchanged"), (0.75, 7, "lower"), (2, -28, "higher")])
def test_verification_is_signed_and_excludes_changeover_day(review_inputs, energy, difference, result):
    data, frozen, day, today = review_inputs
    data.days[day]["综合能耗_tce"] = "50000"
    for d in data.days:
        if d > day:
            data.days[d]["综合能耗_tce"] = energy
    assert str(window_after(day)) == "2028-02-16/2028-03-14"
    r = verify(data, frozen, day, today)
    assert r["adjusted_difference_tce"] == difference
    assert r["result"] == result
    assert len(r["observed"]) == 28
    assert not any("saving" in key for key in r)


def test_production_adjustment_is_not_a_raw_total_difference(review_inputs):
    data, frozen, day, today = review_inputs
    for d in data.days:
        if d > day:
            data.days[d].update({"产量": 200, "综合能耗_tce": 1.5})
    result = verify(data, frozen, day, today)
    assert result["after"]["energy_tce"] > result["before"]["energy_tce"]
    assert result["adjusted_difference_tce"] == 14


@pytest.mark.parametrize("field,value", [("产量", ""), ("工序", "锻造"), ("车间编码", "B")])
def test_missing_production_and_scope_changes_cannot_pass_review(review_inputs, field, value):
    data, frozen, day, today = review_inputs
    data.days[day + DAY][field] = value
    with pytest.raises(EvidenceGap):
        verify(data, frozen, day, today)


def test_revised_baseline_changed_units_and_open_days_reject_review(review_inputs):
    data, frozen, day, today = review_inputs
    with pytest.raises(EvidenceGap, match="观察期"):
        verify(data, frozen, day, today - DAY)
    with pytest.raises(EvidenceGap, match="实施日"):
        verify(data, frozen, day - DAY, today)
    data.units["2028-03"] = "吨"
    with pytest.raises(EvidenceGap, match="单位"):
        verify(data, frozen, day, today)
    data.days[day - DAY]["综合能耗_tce"] = 0.5
    with pytest.raises(EvidenceGap, match="已改变"):
        verify(data, frozen, day, today)
