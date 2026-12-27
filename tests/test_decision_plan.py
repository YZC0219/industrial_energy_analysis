"""Use explicit kW samples. No conversion from daily tce or illustrative tariff by default."""
from datetime import date

import pytest

from intelligence.optimization.decision_plan import solve, template


KEYS = ("A12", date(2032, 2, 29), "件")


def inputs():
    return {"source": "isolated test", "csv": template(*KEYS, demo=True),
            "kwh_per_unit": 20, "site_limit_kw": 400}


def test_example_preserves_production_energy_and_site_limit():
    result = solve(*KEYS, inputs())
    assert result["base_kw"] == [100] * 24
    assert sum(result["proposed_units"]) == pytest.approx(120)
    assert sum(result["proposed_kw"]) == pytest.approx(sum(result["baseline_kw"]))
    assert max(result["proposed_kw"]) <= 400
    # Eight cheapest slots at max output, no production in the other sixteen.
    assert result["baseline_cost_yuan"] == 3610
    assert result["optimized_cost_yuan"] == 2750
    assert result["scenario_difference_yuan"] == 860
    assert "scenario_monthly_saving_yuan" not in result


def test_flat_price_does_not_shuffle_jobs_or_claim_savings():
    data = inputs()
    rows = [r.split(",") for r in data["csv"].splitlines()]
    for row in rows[1:]:
        row[4] = "0.63"
    data["csv"] = "\n".join(",".join(row) for row in rows)
    r = solve(*KEYS, data)
    assert r["scenario_difference_yuan"] == 0
    assert r["baseline_units"] == r["proposed_units"]


@pytest.mark.parametrize("change", [
    lambda text: text.replace("A12", "A13", 1),
    lambda text: text.replace("2032-02-29", "2032-02-28", 1),
    lambda text: text.replace("件", "箱", 1),
    lambda text: text.replace("件,1,", "件,0,", 1),
    lambda text: text.replace(",102", ",nan", 1),
    lambda text: text.replace("0.35", "-1.2", 1),
    lambda text: text.replace(",15,", ",3,", 1),
    lambda text: text[:text.rfind("A12")],
    lambda text: text + text.splitlines()[-1],
    lambda text: template(*KEYS, demo=False),
])
def test_mixed_identity_missing_or_invalid_values_do_not_enter_plan(change):
    data = inputs()
    with pytest.raises(ValueError):
        solve(*KEYS, {**data, "csv": change(data["csv"])})


def test_infeasible_original_plan_is_not_an_inflated_comparison():
    with pytest.raises(ValueError, match="原计划"):
        solve(*KEYS, {**inputs(), "site_limit_kw": 150})
