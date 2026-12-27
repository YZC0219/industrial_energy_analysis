"""Cross-check warehouse inputs without a database or the downloaded source files."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from tools import ingest_real_plants as ingest
from tools.opsd_meter_audit import complete_meter_days


@pytest.mark.parametrize("chunksize", [719, 1440, 1441, 2000, 9000])
def test_midnight_increment_belongs_to_day_ending_at_midnight(tmp_path, chunksize):
    raw = tmp_path / "minute.csv"
    times = pd.date_range("2016-02-28", periods=2881, freq="min", tz="UTC")
    # Both meters stop on leap day. A gap on the first meter invalidates only its first day.
    values = np.zeros(len(times))
    values[1440:] = 30.25
    other = values.copy()
    values[718] = np.nan
    pd.DataFrame({"utc_timestamp": times, "a": values, "b": other}).to_csv(raw, index=False)
    rows = list(complete_meter_days(raw, ["a", "b"], chunksize=chunksize))
    assert sorted(rows) == [
        ("a", "2016-02-29", 0, 0),
        ("b", "2016-02-28", 30.25, 1815),
        ("b", "2016-02-29", 0, 0),
    ]


def test_price_window_missing_quotes_and_snapshot_rounding(tmp_path):
    path = tmp_path / "prices.csv"
    quotes = pd.DataFrame({
        "utc_timestamp": pd.to_datetime(["2015-12-31", "2016-01-01", "2016-01-02", "2017-04-01"], utc=True),
        "AT_price_day_ahead": [30, 25.375, np.nan, 24],
    })
    quotes.to_csv(path, index=False)
    assert ingest._opsd_prices(path) == {"2016-01-01": .9779}
    pd.concat([quotes, quotes.iloc[[1]]]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="Duplicate"):
        ingest._opsd_prices(path)


@pytest.mark.parametrize("bad", ["partial", "duplicate", "missing_tariff", "negative", "infinite"])
def test_steam_only_full_days_in_year_with_hourly_costs(tmp_path, bad):
    times = pd.date_range("2024-02-28", periods=48, freq="h").append(
        pd.date_range("2025-01-01", periods=24, freq="h"))
    sample = pd.DataFrame({
        "date": times, "Steam demand (kg/h)": 1000.0,
        "Spot price DE (EUR/kWh)": .1, "Grid tariff DE (EUR/kWh)": .01,
    })
    if bad == "partial":
        sample = sample.iloc[11:]
    elif bad == "duplicate":
        sample.loc[0, "date"] = times[1]
    elif bad == "missing_tariff":
        sample.loc[0, "Grid tariff DE (EUR/kWh)"] = np.nan
    else:
        sample.loc[0, "Steam demand (kg/h)"] = -1.0 if bad == "negative" else np.inf
    path = tmp_path / "steam.csv"
    sample.to_csv(path, index=False)
    good = ingest._steam_days(path)
    assert good.record_date.tolist() == [date(2024, 2, 29).isoformat()]
    assert good.steam_t.tolist() == [24.0]
    assert good.cost_cny.iloc[0] == pytest.approx(24 * 700 * .11 * 7.8)


def test_steel_requires_distinct_quarter_hours_and_keeps_measured_zeros():
    samples = pd.Series(pd.date_range("2018-01-01", periods=192, freq="15min"))
    samples.iloc[1] = samples.iloc[0]
    frame = pd.DataFrame({"usage": np.zeros(len(samples))})
    valid = ingest._complete_intervals(frame, samples, 96, ["usage"])
    assert len(valid) == 96 and set(valid.record_date) == {"2018-01-02"}
    frame.loc[100, "usage"] = np.nan
    with pytest.raises(ValueError, match="96 valid samples"):
        ingest._complete_intervals(frame, samples, 96, ["usage"])


def test_snapshot_coverage_is_bound_to_date_workshop_and_raw_energy(tmp_path):
    from pipelines.ingestion.factory_windows import annotate_snapshot

    source, target = tmp_path / "daily.csv", tmp_path / "annotated.csv"
    source.write_text("日期,车间编码,用电量_kWh\n2025-01-01,A,0.0\n", encoding="utf-8")
    audited = pd.DataFrame([{"record_date": "2025-01-01", "ws_code": "A", "kwh": 0.0,
                             "total_windows": 96, "flagged_windows": 96, "usable_windows": 0}])
    for changed in ({"ws_code": "B"}, {"record_date": "2025-01-02"}, {"kwh": .01}):
        with pytest.raises(ValueError, match="disagree"):
            annotate_snapshot(source, audited.assign(**changed), target)
        assert not target.exists()
    annotate_snapshot(source, audited, target)
    assert target.read_text(encoding="utf-8-sig").splitlines()[1] == "2025-01-01,A,0.0,96,0,96"
    with pytest.raises(FileExistsError):
        annotate_snapshot(source, audited, target)
