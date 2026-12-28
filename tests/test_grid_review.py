"""Evidence quality and independent arithmetic checks for UTC meter comparisons."""
from datetime import date

import pytest

from domain.energy.grid_review import compare, measured_day, template

SITE = "industrial3"
METER = "DE_KN_industrial3_grid_import"
TODAY = date(2026, 3, 1)
CHANGE = date(2026, 2, 12)


def lines(day="2026-02-10", load=10, price=1):
    rows = template(SITE).splitlines()
    rows[1:] = [f"{SITE},{METER},{day},{hour},{load},{price},measured" for hour in range(24)]
    return rows


def parse(rows):
    return measured_day(SITE, {"csv": "\ufeff" + "\r\n".join(rows), "source": "M-001"}, TODAY)


def test_accepts_reordered_hours_bom_and_rounds_once_per_bill():
    rows = lines(load="0.004999", price=1)
    rows[1] = rows[1].replace("0.004999", "0.005001")
    before = parse(rows[:1] + rows[:0:-1])
    assert before["hourly_kwh"][0] == .005001
    assert before["source"] == "M-001"
    report = compare(before, parse(lines("2026-02-17", 0)), CHANGE)
    assert report["before"]["cost_yuan"] == .12
    assert report["difference_kwh"] == .119978
    assert report["after"]["peak_kw"] == 0
    assert report["actual_saving_yuan"] is report["actual_saved_kwh"] is None


@pytest.mark.parametrize("old,new,code", [
    (METER, "DE_KN_industrial2_grid_import", "wrong_meter"),
    ("industrial3,", "industrial1,", "wrong_meter"),
    ("2026-02-10", "2026-02-11", "mixed_intervals"),
    (",2,10,", ",1,10,", "mixed_intervals"),
    (",2,10,", ",24,10,", "mixed_intervals"),
    ("measured", "estimated", "unmeasured"),
    (",10,1,", ",,1,", "invalid_measurement"),
    (",10,1,", ",NaN,1,", "invalid_measurement"),
    (",10,1,", ",10,inf,", "invalid_measurement"),
    (",10,1,", ",-1,1,", "invalid_measurement"),
    (",10,1,", ",1000000001,1,", "invalid_measurement"),
    (",10,1,", ",10,1001,", "invalid_measurement"),
    (",10,1,", ",1.0000001,1,", "invalid_measurement"),
    (",10,1,", ",10,1.00001,", "invalid_measurement"),
])
def test_never_fills_gaps_or_changes_meter(old, new, code):
    rows = lines()
    rows[3] = rows[3].replace(old, new)
    with pytest.raises(ValueError, match=code):
        parse(rows)


@pytest.mark.parametrize("rows", [lines()[:-1], lines() + [lines()[-1]], lines()[1:],
                                   template(SITE).splitlines(), lines("2026-03-01"),
                                   lines("2026-03-02"), lines("2026-02-29"), lines("20260210")])
def test_incomplete_and_future_days_rejected(rows):
    with pytest.raises(ValueError):
        parse(rows)


@pytest.mark.parametrize("after,error", [("2026-02-10", "changeover_in_window"),
                                         ("2026-02-12", "changeover_in_window"),
                                         ("2026-02-18", "wrong_weekday")])
def test_excludes_implementation_day_and_mismatched_weekday(after, error):
    with pytest.raises(ValueError, match=error):
        compare(parse(lines()), parse(lines(after)), CHANGE)


def test_load_shift_can_reduce_cost_without_saving_energy():
    first, last = lines(load=0), lines("2026-02-17", 0)
    first[1] = first[1].replace(",0,1,measured", ",4,3,measured")
    last[1] = last[1].replace(",0,1,measured", ",0,2,measured")
    last[2] = last[2].replace(",0,1,measured", ",4,1,measured")
    result = compare(parse(first), parse(last), CHANGE)
    assert result["difference_kwh"] == 0
    assert result["bill_difference_yuan"] == 8
    assert result["price_effect_yuan"] == 4
    assert result["constant_price_difference_yuan"] == 4
    with pytest.raises(ValueError, match="wrong_meter"):
        compare(parse(first), {**parse(last), "kind": "replay"}, CHANGE)
