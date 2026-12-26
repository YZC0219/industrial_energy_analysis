import numpy as np
import pandas as pd
import pytest

from tools.opsd_meter_audit import audit


def readings():
    return pd.Series(np.arange(1441) / 1000, index=pd.date_range(
        "2024-02-29", periods=1441, freq="min", tz="UTC"), name="meter")


def test_midnight_and_leap_day():
    row = audit(readings()).iloc[0]
    assert row.date_utc == "2024-02-29" and row.reconciled
    assert row.daily_kwh == 1.44 and row.h23_kwh == .06


@pytest.mark.parametrize("kind", ["gap", "drop", "spike", "partial"])
def test_withhold_incomplete_day(kind):
    data = readings()
    if kind == "gap":
        data = data.drop(data.index[10])
    elif kind == "drop":
        data.iloc[10] = 0
    elif kind == "spike":
        data.iloc[10:] += 51
    else:
        data = data.iloc[:-1]
    row = audit(data).iloc[0]
    assert not row.reconciled
    assert pd.isna(row.daily_kwh) and pd.isna(row.h00_kwh)


def test_duplicate_timestamp():
    data = readings()
    with pytest.raises(ValueError, match="unique"):
        audit(pd.concat([data, data.tail(1)]))


def test_interpolation_marks_both_endpoints_across_an_hour():
    values = readings()
    marks = pd.Series(False, index=values.index)
    marks.iloc[60] = True
    row = audit(values, marks).iloc[0]
    assert row.h00_estimated == 1 and row.h01_estimated == 1
    assert row.reconciled and row.daily_kwh == 1.44
    with pytest.raises(ValueError, match="timeline"):
        audit(values, marks.iloc[1:])
