"""Multi-day comparisons on synthetic loads with a known counterfactual."""
from copy import deepcopy
from datetime import date
from decimal import Decimal

import pytest

from domain.energy import grid_readings as inputs, grid_window
from tools.verify_opsd_periods_browser import SITE, readings

TODAY = date(2026, 1, 1)
CHANGE = date(2025, 2, 4)


def baseline(**kw):
    return inputs.freeze(inputs.measured_window(SITE, readings(**kw), TODAY))


def observed(days=7, **kw):
    return inputs.measured_window(SITE, readings(after=True, days=days, **kw), TODAY, period=days)


@pytest.mark.parametrize("training", [28, 56, 84])
@pytest.mark.parametrize("window", [7, 14, 28])
def test_exact_law_conserves_energy_and_money(training, window):
    first = baseline(days=training, start=date(2024, 10, 1))
    frozen = deepcopy(first)
    model = first["model"]
    assert model["issues"] == []
    assert model["coefficients"] == pytest.approx({"production": 48, "heating": 24, "cooling": 72})
    assert model["holdout_wape_pct"] == 0 < model["weekday_wape_pct"]
    assert model["holdout_mae_kwh"] == 0
    result = grid_window.compare(first, observed(window), CHANGE)
    assert result["adjusted_difference_kwh"] == 24 * window
    assert result["adjusted_difference_yuan"] == 30 * window
    assert result["mean_gap_kwh"] == 24 and result["within_error"] is False
    assert result["actual_saving_yuan"] is result["actual_saved_kwh"] is None
    assert result["before"]["days"] == training and len(result["daily"]) == window
    for row in [*result["daily"], result]:
        assert row["adjusted_difference_kwh"] + row["production_effect_kwh"] + row[
            "weather_effect_kwh"] == pytest.approx(row["difference_kwh"])
        assert sum(Decimal(str(row[k + "_yuan"])) for k in (
            "adjusted_difference", "price_effect", "production_effect", "weather_effect"
        )) == Decimal(str(row["bill_difference_yuan"]))
    assert first == frozen


@pytest.mark.parametrize("production,temp", [(5, 18), (21, 26), (11, 10)])
def test_operating_changes_and_tariff_do_not_count_as_savings(production, temp):
    result = grid_window.compare(baseline(), observed(production=production, temp=temp, saving=0), CHANGE)
    assert result["difference_kwh"] != 0
    assert result["price_effect_yuan"] != 0
    assert result["adjusted_difference_kwh"] == result["adjusted_difference_yuan"] == 0


def test_shift_preserves_kwh_and_uses_each_days_own_rates():
    after = observed(saving=0)
    for i, day in enumerate(after["days"]):
        day["prices_yuan_per_kwh"] = [i+1, 0.5] + [1] * 22
        day["hourly_kwh"][0] -= 1
        day["hourly_kwh"][1] += 1
    result = grid_window.compare(baseline(), after, CHANGE)
    assert result["adjusted_difference_kwh"] == 0
    assert [d["adjusted_difference_yuan"] for d in result["daily"]] == [i + 0.5 for i in range(7)]
    assert result["adjusted_difference_yuan"] == 24.5


def test_error_band_flags_small_gap_without_hiding_pure_shift():
    prior = baseline()
    # Add deterministic holdout noise (~12 kWh/day) so holdout MAE > 0 while WAPE stays well under 20%.
    for i, day in enumerate(prior["days"]):
        if i >= 21:
            bump = 0.5 if i % 2 == 0 else -0.5
            day["hourly_kwh"] = [v + bump for v in day["hourly_kwh"]]
    frozen = inputs.freeze(prior)
    mae = frozen["model"]["holdout_mae_kwh"]
    assert frozen["model"]["issues"] == [] and mae == pytest.approx(12.0, abs=0.5)

    small = grid_window.compare(frozen, observed(saving=0.25), CHANGE)
    assert small["mean_gap_kwh"] <= mae and small["within_error"] is True

    large = grid_window.compare(frozen, observed(saving=2.0), CHANGE)
    assert large["mean_gap_kwh"] > mae and large["within_error"] is False

    unshifted = grid_window.compare(frozen, observed(saving=0, price=1.0), CHANGE)
    shifted = observed(saving=0)
    for day in shifted["days"]:
        day["prices_yuan_per_kwh"] = [2.0, 0.5] + [1.0] * 22
        day["hourly_kwh"][0] -= 2
        day["hourly_kwh"][1] += 2
    unshifted_tou = observed(saving=0)
    for day in unshifted_tou["days"]:
        day["prices_yuan_per_kwh"] = [2.0, 0.5] + [1.0] * 22
    base_tou = grid_window.compare(frozen, unshifted_tou, CHANGE)
    pure_shift = grid_window.compare(frozen, shifted, CHANGE)
    assert pure_shift["within_error"] is True
    assert pure_shift["adjusted_difference_kwh"] == base_tou["adjusted_difference_kwh"]
    assert round(pure_shift["adjusted_difference_yuan"] - base_tou["adjusted_difference_yuan"], 2) == 21.0


@pytest.mark.parametrize("key,old,new,issue", [
    ("drivers", ",t,", ",kg,", "production_unit"),
    ("drivers", ",t,10,", ",t,-91,", "bad_temperature"),
    ("drivers", ",t,10,", ",t,nan,", "bad_temperature"),
    ("drivers", ",5,t,", ",-1,t,", "invalid_measurement"),
    ("drivers", "measured", "estimated", "bad_driver_days"),
    ("drivers", "2025-01-06", "2025-01-07", "bad_driver_days"),
    ("drivers", "2025-01-06", "2025-01-05", "bad_driver_days"),
    ("drivers", "industrial3", "industrial2", "wrong_meter"),
    ("meter", "measured", "estimated", "unmeasured"),
    ("meter", "2025-01-06,1,", "2025-01-06,0,", "mixed_intervals"),
    ("meter", "industrial3", "industrial1", "wrong_meter"),
])
def test_partial_or_mismatched_evidence(key, old, new, issue):
    evidence = readings()
    data = evidence["drivers"] if key == "drivers" else evidence
    assert old in data["csv"]
    data["csv"] = data["csv"].replace(old, new, 1)
    with pytest.raises(ValueError, match=issue):
        inputs.measured_window(SITE, evidence, TODAY)


def test_gaps_order_future_dates_and_units():
    evidence = readings()
    for source in [evidence, evidence["drivers"]]:
        header, *rows = source["csv"].splitlines()
        source["csv"] = "\n".join([header, *reversed(rows)])
    assert inputs.freeze(inputs.measured_window(SITE, evidence, TODAY)) == baseline()
    with pytest.raises(ValueError, match="invalid_meter_date"):
        inputs.measured_window(SITE, evidence, date(2025, 2, 2))
    for source in [evidence, evidence["drivers"]]:
        source["csv"] = source["csv"].replace("2025-02-02", "2025-02-03")
    with pytest.raises(ValueError, match="window_gap"):
        inputs.measured_window(SITE, evidence, TODAY)
    for n in (7, 27, 29):
        with pytest.raises(ValueError, match="baseline_length"):
            baseline(days=n)
    with pytest.raises(ValueError, match="production_unit"):
        grid_window.compare(baseline(), observed(unit="kg"), CHANGE)
    for boundary in (date(2025, 2, 2), date(2025, 2, 10)):
        with pytest.raises(ValueError, match="changeover_in_window"):
            grid_window.compare(baseline(), observed(), boundary)


@pytest.mark.parametrize("field,value,issue", [("production", 22, "production_range"),
                                                ("temp_c", 9.9, "temperature_range")])
def test_one_extrapolation_blocks_every_corrected_day(field, value, issue):
    later = observed()
    later["days"][-1][field] = value
    result = grid_window.compare(baseline(), later, CHANGE)
    assert result["issues"] == [issue]
    assert result["adjusted_difference_yuan"] is None and result["after"]["cost_yuan"] > 0
    assert all("adjusted_difference_yuan" not in day for day in result["daily"])


@pytest.mark.parametrize("issue", ["confounded", "empty_holdout", "weak_holdout", "negative_production",
                                    "untested_driver", "unsupported_driver"])
def test_fail_closed_on_unreliable_models(issue):
    prior = baseline()
    for i, d in enumerate(prior["days"]):
        if issue == "confounded":
            d["production"] = max(d["temp_c"] - 18, 0)
        if issue == "empty_holdout" and i >= 21:
            d["hourly_kwh"] = [0]*24
        if issue == "weak_holdout" and i >= 21:
            d["hourly_kwh"] = [100]*24
        if issue == "negative_production":
            d["hourly_kwh"] = [100 - d["production"]]*24
        if (issue == "untested_driver" and i < 21) or issue == "unsupported_driver":
            d["production"] = 10 + i % 7
            d["hourly_kwh"] = [20 + max(18-d["temp_c"], 0)] * 24
    result = grid_window.compare(inputs.freeze(prior), observed(), CHANGE)
    assert issue in result["issues"]
    assert result["adjusted_difference_yuan"] is None
