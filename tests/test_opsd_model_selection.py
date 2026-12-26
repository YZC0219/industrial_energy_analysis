"""Forecast origin, fair scoring and model-selection counterexamples."""
from datetime import date, timedelta
from statistics import mean, median
import json

import numpy as np
import pytest

from apps.opsd import site_json
from domain.energy.meter_forecast import backtest, MODELS


def series(values, start=date(2024, 1, 1)):
    return [{"date_utc": (start + timedelta(days=i)).isoformat(),
             "actual_kwh": v, "estimated": [0] * 24} for i, v in enumerate(values)]


def test_whole_week_is_frozen_even_when_target_readings_or_quality_change():
    data = series([round(120 + 4*(i % 9) + i/2, 3) for i in range(200)])
    before = backtest(data)
    prefix = backtest(data[:160])  # Saturday
    assert prefix["days"] == before["days"][:160]
    assert all(v == before["issues"][k] for k, v in prefix["issues"].items())
    # March onward includes leap day. Day 154 is a Monday.
    for i in range(154, len(data)):
        data[i]["actual_kwh"] = None if i % 2 else 40000
        data[i]["estimated"][3] = 30
    after = backtest(data)
    assert after["days"][:154] == before["days"][:154]
    for i in range(154, 161):
        a, b = after["days"][i], before["days"][i]
        assert a["predictions"] == b["predictions"] and a["forecast_kwh"] == b["forecast_kwh"]
        assert after["issues"][a["as_of"]] == before["issues"][b["as_of"]]
    assert after["days"][154]["limit_kwh"] == before["days"][154]["limit_kwh"]


def test_ties_cold_start_and_zero_denominator():
    result = backtest(series([0] * 98))
    issue = result["issues"]
    assert all(day["model"] == "median4" for day in result["days"])
    assert not issue["2024-03-17"]["ready"] and issue["2024-03-17"]["validation_days"] == 21
    assert issue["2024-03-24"]["ready"] and issue["2024-03-24"]["validation_days"] == 28
    assert result["summary"]["scored_days"] == 14
    assert result["summary"]["auto_mae_change_pct"] is None
    assert result["summary"]["best_fixed"] == "median4"
    for metrics in result["summary"]["metrics"].values():
        assert metrics == {"mae_kwh": 0, "wape_pct": None}
    assert result["days"][84]["status"] == "normal"
    assert result["days"][84]["limit_kwh"] == 0
    assert not backtest(series([1]))["summary"]["scored_days"]


def test_meter_gaps_and_upstream_estimates_cannot_win_validation():
    data = series([100 + i % 15 for i in range(190)])
    data[92]["actual_kwh"] = None
    data[93]["estimated"][0] = 1
    result = backtest(data)
    for delta in (0, 7, 14, 21, 28):
        missing, marked = result["days"][92 + delta:94 + delta]
        assert not missing["evaluated"] and not marked["evaluated"]
        assert not marked["clean"] and marked["forecast_kwh"] is not None
        assert missing["status"] == ("insufficient_history" if delta else "unavailable")
        if delta:
            assert missing["forecast_kwh"] is None
    # Missing rows are never compressed into neighbouring dates.
    with pytest.raises(ValueError, match="consecutive"):
        backtest(data[:40] + data[41:])
    with pytest.raises(ValueError):
        backtest([data[1], data[1]])
    with pytest.raises(ValueError):
        backtest(series([-1]))


def test_ridge_model_matches_independent_sunday_fit():
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    data = series([round(340 + i % 7 * 26 + 20*np.cos(i/5), 3)
                   for i in range(500)], start=date(2023, 12, 29))
    out = backtest(data)
    first = next(i for i, row in enumerate(data) if i > 420 and date.fromisoformat(
        row["date_utc"]).weekday() == 0)
    train = range(first - 364, first)
    def features(i):
        weekday = date.fromisoformat(data[i]["date_utc"]).weekday()
        return [data[i-lag]["actual_kwh"] for lag in (7, 14, 21, 28)] + [
            int(weekday == j) for j in range(7)]
    scale = StandardScaler()
    model = Ridge(alpha=10).fit(scale.fit_transform([features(i) for i in train]),
                                [data[i]["actual_kwh"] for i in train])
    for i in range(first, first + 7):
        value = max(0, model.predict(scale.transform([features(i)]))[0])
        assert out["days"][i]["predictions"]["ridge"] == pytest.approx(value, abs=0.000001)


@pytest.mark.parametrize(("site", "n", "expected", "high", "low"), [
    ("industrial1", 418, (95.628166, 93.611876, 88.564052, 98.804686, 88.327627), 27, 13),
    ("industrial2", 379, (9.501976, 9.924810, 9.356670, 10.286663, 9.560481), 18, 9),
    ("industrial3", 358, (298.068384, 322.970369, 290.838236, 281.581219, 291.176580), 13, 18),
])
def test_each_sunday_uses_only_previously_issued_common_date_errors(site, n, expected, high, low):
    data = json.loads(site_json(site))
    summary, issues = data["backtest"]["summary"], data["backtest"]["issues"]
    assert (summary["high_days"], summary["low_days"]) == (high, low)
    assert n == sum(summary["selection_days"].values()) == summary["scored_days"]
    history = []
    evaluated = []
    residuals = []
    seen = set()
    for i, row in enumerate(data["days"]):
        entry = row["auto"]
        assert entry["as_of"] == row["forecast_as_of"]
        issue = issues[entry["as_of"]]
        cutoff = date.fromisoformat(entry["as_of"])
        if cutoff not in seen:
            seen.add(cutoff)
            sample = [e for d, e in history if 0 <= (cutoff-d).days < 84]
            assert len(sample) == issue["validation_days"]
            assert issue["ready"] == (len(sample) >= 28)
            if sample:
                totals = [sum(e[j] for e in sample) for j in range(4)]
                mae = [v / len(sample) / 1e6 for v in totals]
                assert [issue["mae_kwh"][m] for m in MODELS] == pytest.approx(mae, abs=1e-6)
                assert issue["model"] == (MODELS[totals.index(min(totals))] if len(sample) >= 28
                                          else "median4")
        preds = entry["predictions"]
        assert entry["model"] == issue["model"]
        assert preds["median4"] == row["forecast_kwh"]
        assert preds["last_week"] == row["last_week_kwh"]
        if row["forecast_kwh"] is not None:
            points = [data["days"][i-k]["actual_kwh"] for k in (7, 14, 21, 28)]
            assert preds["median4"] == pytest.approx(median(points))
            assert preds["weighted4"] == pytest.approx(sum((4-j)*v/10 for j,v in enumerate(points)))
            assert entry["forecast_kwh"] == preds[entry["model"]]
        valid = (i >= 28 and all(data["days"][i-k]["actual_kwh"] is not None
                 and not any(data["days"][i-k]["estimated"]) for k in (0, 7, 14, 21, 28)))
        assert entry["clean"] == valid
        comparable = valid and all(v is not None for v in preds.values())
        assert entry["evaluated"] == (comparable and issue["ready"])
        if comparable:
            errs = [round(abs(row["actual_kwh"] - preds[m]) * 1e6) for m in MODELS]
            history.append((date.fromisoformat(row["date_utc"]), errs))
            if entry["evaluated"]:
                evaluated.append(errs + [round(abs(entry["error_kwh"])*1e6)])
        prev = sorted(abs(v) for v in residuals[-56:] if v is not None)
        if len(prev) >= 28:
            assert entry["limit_kwh"] == pytest.approx(np.percentile(prev, 95), abs=1e-6)
        else:
            assert entry["limit_kwh"] is None
        residuals.append(entry["error_kwh"])
    assert len(evaluated) == n and len(seen) == len(issues)
    assert summary["best_fixed"] == MODELS[expected.index(min(expected[:-1]))]
    assert summary["auto_mae_change_pct"] == pytest.approx((expected[-1]/expected[0] - 1)*100, abs=.0001)
    for j, name in enumerate((*MODELS, "auto")):
        actual = summary["metrics"][name]["mae_kwh"]
        assert actual == pytest.approx(mean(e[j] for e in evaluated)/1e6, abs=1e-6)
        assert actual == pytest.approx(expected[j], abs=1e-6)
