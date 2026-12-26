import numpy as np
import pandas as pd
import pytest

from tools.opsd_meter_replay import HOURS, METERS, replay, summarize


def sample(n=100, meter=0, kwh=100):
    return pd.DataFrame({
        "date_utc": pd.date_range("2024-01-01", periods=n),
        "meter": METERS[meter], "daily_kwh": float(kwh), "reconciled": True,
        "missing_intervals": 0, "counter_drops": 0, "spikes": 0,
        **{h: float(kwh) if i == 0 else 0. for i, h in enumerate(HOURS)},
    })


def test_forecast_uses_four_matching_weekdays_and_sunday_cutoff():
    data = sample()
    for i, n in enumerate([1, 5, 7, 100]):
        data.loc[7 * i, ["daily_kwh", HOURS[0]]] = n
    days = replay(data.sample(frac=1, random_state=4))
    assert days.forecast_kwh.iloc[28] == 6
    assert days.forecast_as_of.iloc[28:35].eq(pd.Timestamp("2024-01-28")).all()
    assert days.forecast_kwh.iloc[:28].isna().all()


def test_future_readings_cannot_change_forecast_or_prior_threshold():
    data = sample()
    before = replay(data)
    data.loc[63:, ["daily_kwh", HOURS[0]]] = 1000
    after = replay(data)
    pd.testing.assert_frame_equal(before.iloc[:63], after.iloc[:63])
    assert after.forecast_kwh.iloc[63:70].eq(100).all()
    assert after.loc[63, "limit_kwh"] == before.loc[63, "limit_kwh"] == 0
    assert after.loc[63, "status"] == "high"


def test_zero_is_real_missing_is_not_and_meters_are_isolated():
    a = sample()
    a.loc[60, "reconciled"] = False
    a.loc[61, ["daily_kwh", HOURS[0]]] = 0
    days = replay(pd.concat([a, sample(meter=1, kwh=900)]))
    assert days.loc[60, "status"] == "unavailable"
    assert np.isnan(days.loc[60, "actual_kwh"])
    assert days.loc[61, "status"] == "low"
    assert days.loc[67, "status"] == "insufficient_history"
    assert days.loc[167, "forecast_kwh"] == 900
    pd.testing.assert_frame_equal(days.iloc[:100], replay(a.drop(60)))
    assert summarize(days).scored_days.tolist() == [67, 72]


@pytest.mark.parametrize("column,value", [
    ("h03_kwh", 1), ("counter_drops", 1), ("daily_kwh", np.inf),
    ("meter", "DE_KN_industrial1_pv_1"), ("daily_kwh", -1),
])
def test_reject_bad_evidence(column, value):
    frame = sample()
    frame.loc[6, column] = value
    with pytest.raises(ValueError):
        replay(frame)


def test_duplicate_date_and_empty_history():
    data = sample(7)
    with pytest.raises(ValueError):
        replay(pd.concat([data, data]))
    row = summarize(replay(data)).iloc[0]
    assert row.scored_days == 0 and pd.isna(row.mae_kwh)
