"""Tests for Monte Carlo portfolio uncertainty analysis engine, service, and API router."""
from __future__ import annotations

import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps import opsd_portfolio_plan, portfolio_ledger
from apps.api.routers.portfolio_uncertainty import router as uncertainty_router
from intelligence.optimization.portfolio_uncertainty import analyze_portfolio_uncertainty

BASE = "/api/v2/decisions/opsd/portfolio/uncertainty"

SAMPLE_ITEMS = [
    {
        "id": "P01:vfd",
        "site": "P01",
        "title": "Plant 1 Compressor VFD",
        "upfront_yuan": 28000.0,
        "net_yuan": 42000.0,
        "saving_yuan": 70000.0,
    },
    {
        "id": "P02:chiller",
        "site": "P02",
        "title": "Plant 2 Chiller Reset",
        "upfront_yuan": 22000.0,
        "net_yuan": 36000.0,
        "saving_yuan": 58000.0,
    },
    {
        "id": "P03:pump",
        "site": "P03",
        "title": "Plant 3 Pump VFD",
        "upfront_yuan": 18000.0,
        "net_yuan": 31000.0,
        "saving_yuan": 49000.0,
    },
]


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    ledger = tmp_path / "decisions.sqlite3"
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(ledger))
    test_app = FastAPI()
    test_app.include_router(uncertainty_router)
    with TestClient(test_app) as session:
        yield session


def test_zero_volatility_and_zero_error_converges_exactly_to_deterministic():
    res = analyze_portfolio_uncertainty(
        SAMPLE_ITEMS,
        tariff_volatility=0.0,
        forecast_error_std=0.0,
        forecast_bias=0.0,
        simulations=500,
        seed=7,
    )
    expected_net = 42000.0 + 36000.0 + 31000.0
    expected_upfront = 28000.0 + 22000.0 + 18000.0

    assert res["deterministic_net_yuan"] == pytest.approx(expected_net)
    assert res["total_upfront_yuan"] == pytest.approx(expected_upfront)
    assert res["mean_net_yuan"] == pytest.approx(expected_net)
    assert res["std_net_yuan"] == 0.0
    for key in ("p05_net_yuan", "p10_net_yuan", "p50_net_yuan", "p90_net_yuan", "p95_net_yuan", "cvar90_net_yuan"):
        assert res[key] == pytest.approx(expected_net)
    assert res["prob_positive_net"] == 1.0
    assert res["prob_beat_deterministic"] == 1.0
    assert res["downside_risk_yuan"] == 0.0
    assert res["risk_grade"] == "low"
    assert res["is_simulation"] is True
    assert res["is_actual"] is False
    assert len(res["histogram"]) == 12
    assert sum(b["count"] for b in res["histogram"]) == 500


def test_seed_reproducibility_and_distinct_seeds():
    r1 = analyze_portfolio_uncertainty(SAMPLE_ITEMS, simulations=1000, seed=12345)
    r2 = analyze_portfolio_uncertainty(SAMPLE_ITEMS, simulations=1000, seed=12345)
    r3 = analyze_portfolio_uncertainty(SAMPLE_ITEMS, simulations=1000, seed=99999)

    assert r1 == r2
    assert r1["seed"] == 12345
    assert r3["seed"] == 99999
    assert r1["mean_net_yuan"] != r3["mean_net_yuan"] or r1["p10_net_yuan"] != r3["p10_net_yuan"]


def test_monotonicity_volatility_forecast_error_and_bias():
    low_vol = analyze_portfolio_uncertainty(
        SAMPLE_ITEMS, tariff_volatility=0.05, forecast_error_std=0.05, simulations=3000, seed=42,
    )
    high_vol = analyze_portfolio_uncertainty(
        SAMPLE_ITEMS, tariff_volatility=0.35, forecast_error_std=0.05, simulations=3000, seed=42,
    )
    assert (high_vol["p90_net_yuan"] - high_vol["p10_net_yuan"]) > (low_vol["p90_net_yuan"] - low_vol["p10_net_yuan"])
    assert high_vol["std_net_yuan"] > low_vol["std_net_yuan"]

    low_err = analyze_portfolio_uncertainty(
        SAMPLE_ITEMS, tariff_volatility=0.05, forecast_error_std=0.02, simulations=3000, seed=42,
    )
    high_err = analyze_portfolio_uncertainty(
        SAMPLE_ITEMS, tariff_volatility=0.05, forecast_error_std=0.30, simulations=3000, seed=42,
    )
    assert (high_err["p90_net_yuan"] - high_err["p10_net_yuan"]) > (low_err["p90_net_yuan"] - low_err["p10_net_yuan"])
    assert high_err["std_net_yuan"] > low_err["std_net_yuan"]

    neutral = analyze_portfolio_uncertainty(SAMPLE_ITEMS, forecast_bias=0.0, simulations=3000, seed=42)
    neg_bias = analyze_portfolio_uncertainty(SAMPLE_ITEMS, forecast_bias=-0.15, simulations=3000, seed=42)
    pos_bias = analyze_portfolio_uncertainty(SAMPLE_ITEMS, forecast_bias=0.15, simulations=3000, seed=42)
    assert neg_bias["mean_net_yuan"] < neutral["mean_net_yuan"] < pos_bias["mean_net_yuan"]


def test_break_even_tariff_shock_mathematical_accuracy():
    # Explicit saving_yuan: total_gross = 70k + 58k + 49k = 177k; deterministic_net = 109k
    res = analyze_portfolio_uncertainty(SAMPLE_ITEMS, simulations=200, seed=42)
    expected_shock = -109000.0 / 177000.0
    assert res["break_even_tariff_shock"] == pytest.approx(expected_shock, abs=1e-6)
    assert res["break_even_tariff_shock_pct"] == pytest.approx(expected_shock * 100.0, abs=0.01)

    # Verify plugging break_even_tariff_shock back into the analytical formula yields 0 net benefit
    implied_cost = 177000.0 - 109000.0
    assert 177000.0 * (1.0 + res["break_even_tariff_shock"]) - implied_cost == pytest.approx(0.0, abs=0.5)

    # Fallback when saving_yuan is omitted: base_gross_saving = max(0, net + upfront) = 100.0
    no_saving = [{"id": "A", "site": "S1", "title": "A", "upfront_yuan": 40.0, "net_yuan": 60.0}]
    res_fb = analyze_portfolio_uncertainty(no_saving, simulations=200, seed=42)
    assert res_fb["break_even_tariff_shock"] == pytest.approx(-0.6, abs=1e-6)

    # Zero gross saving -> break_even_tariff_shock is None
    zero_gross = [{"id": "Z", "site": "S1", "title": "Z", "upfront_yuan": 10.0, "net_yuan": -20.0}]
    res_zero = analyze_portfolio_uncertainty(zero_gross, simulations=200, seed=42)
    assert res_zero["break_even_tariff_shock"] is None
    assert res_zero["break_even_tariff_shock_pct"] is None


def test_stress_scenarios_project_contributions_and_histogram():
    res = analyze_portfolio_uncertainty(SAMPLE_ITEMS, simulations=1500, seed=42)

    # 7 default tariff shocks * 3 forecast shocks (-0.15, 0.0, 0.15) = 21 stress points
    assert len(res["stress_scenarios"]) == 21
    base_pt = [s for s in res["stress_scenarios"] if s["tariff_shock"] == 0.0 and s["forecast_shock"] == 0.0]
    assert len(base_pt) == 1
    assert base_pt[0]["net_yuan"] == pytest.approx(res["deterministic_net_yuan"])
    assert base_pt[0]["roi_pct"] == pytest.approx(round(100.0 * 109000.0 / 68000.0, 2))

    # Project contributions sorted descending by variance_share_pct and Euler shares sum to ~100%
    contribs = res["project_contributions"]
    assert len(contribs) == 3
    shares = [c["variance_share_pct"] for c in contribs]
    assert shares == sorted(shares, reverse=True)
    assert sum(shares) == pytest.approx(100.0, abs=0.1)

    # Histogram has 12 bins summing to total simulations
    hist = res["histogram"]
    assert len(hist) == 12
    assert sum(b["count"] for b in hist) == 1500
    assert sum(b["share"] for b in hist) == pytest.approx(1.0, abs=0.01)


@pytest.mark.parametrize(
    "kwargs,match",
    [
        ({"tariff_volatility": float("nan")}, "invalid_tariff_volatility"),
        ({"tariff_volatility": float("inf")}, "invalid_tariff_volatility"),
        ({"tariff_volatility": -0.01}, "invalid_tariff_volatility"),
        ({"tariff_volatility": 1.01}, "invalid_tariff_volatility"),
        ({"forecast_error_std": -0.1}, "invalid_forecast_error_std"),
        ({"forecast_error_std": 1.5}, "invalid_forecast_error_std"),
        ({"forecast_bias": -0.6}, "invalid_forecast_bias"),
        ({"forecast_bias": 0.6}, "invalid_forecast_bias"),
        ({"tariff_correlation": -0.1}, "invalid_tariff_correlation"),
        ({"tariff_correlation": 1.1}, "invalid_tariff_correlation"),
        ({"simulations": 99}, "invalid_simulations"),
        ({"simulations": 10001}, "invalid_simulations"),
        ({"simulations": True}, "invalid_simulations"),
        ({"simulations": 500.0}, "invalid_simulations"),
        ({"seed": "42"}, "invalid_seed"),
        ({"seed": True}, "invalid_seed"),
        ({"stress_shocks": ()}, "invalid_stress_shocks"),
    ],
)
def test_validation_rejects_invalid_parameters(kwargs, match):
    with pytest.raises(ValueError, match=match):
        analyze_portfolio_uncertainty(SAMPLE_ITEMS, **kwargs)


def test_validation_rejects_empty_and_duplicate_items():
    with pytest.raises(ValueError, match="invalid_items"):
        analyze_portfolio_uncertainty([])

    dup = [SAMPLE_ITEMS[0], dict(SAMPLE_ITEMS[0])]
    with pytest.raises(ValueError, match="duplicate_item_id"):
        analyze_portfolio_uncertainty(dup)

    bad_nan_item = [{**SAMPLE_ITEMS[0], "net_yuan": math.nan}]
    with pytest.raises(ValueError, match="invalid_net_yuan"):
        analyze_portfolio_uncertainty(bad_nan_item)


def test_api_demo_endpoint(client):
    res = client.get(f"{BASE}/demo")
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "opsd_demo"
    assert body["is_simulation"] is True
    assert body["deterministic_net_yuan"] == pytest.approx(37.8)
    assert body["total_upfront_yuan"] == pytest.approx(12.0)
    assert len(body["histogram"]) == 12
    assert len(body["project_contributions"]) == 2
    assert body["break_even_tariff_shock"] is not None and body["break_even_tariff_shock"] < 0

    # Custom query params
    res2 = client.get(
        f"{BASE}/demo",
        params={"tariff_volatility": 0.0, "forecast_error_std": 0.0, "simulations": 200, "seed": 9},
    )
    assert res2.status_code == 200
    assert res2.json()["std_net_yuan"] == 0.0
    assert res2.json()["mean_net_yuan"] == pytest.approx(37.8)

    # Out-of-range query param -> 422 via FastAPI Query validation
    bad = client.get(f"{BASE}/demo", params={"tariff_volatility": 2.5})
    assert bad.status_code == 422


@pytest.mark.parametrize(
    "params",
    [
        {"simulations": 999999},
        {"simulations": 10},
        {"tariff_volatility": 2.5},
        {"tariff_volatility": -0.01},
        {"forecast_error_std": 1.2},
        {"forecast_bias": 0.9},
        {"forecast_bias": -0.6},
        {"tariff_correlation": 1.1},
        {"tariff_volatility": "nan"},
        {"forecast_error_std": "inf"},
        {"forecast_bias": "-inf"},
        {"tariff_correlation": "nan"},
    ],
)
def test_api_demo_rejects_out_of_range_and_non_finite_query_params(client, params):
    resp = client.get(f"{BASE}/demo", params=params)
    assert resp.status_code == 422


def test_api_demo_accepts_valid_boundary_query_params(client):
    low = client.get(
        f"{BASE}/demo",
        params={
            "tariff_volatility": 0.0,
            "forecast_error_std": 0.0,
            "forecast_bias": -0.5,
            "tariff_correlation": 0.0,
            "simulations": 100,
            "seed": 1,
        },
    )
    assert low.status_code == 200
    assert low.json()["simulations"] == 100

    high = client.get(
        f"{BASE}/demo",
        params={
            "tariff_volatility": 1.0,
            "forecast_error_std": 1.0,
            "forecast_bias": 0.5,
            "tariff_correlation": 1.0,
            "simulations": 10000,
            "seed": 42,
        },
    )
    assert high.status_code == 200
    assert high.json()["simulations"] == 10000


def test_api_analyze_endpoint(client):
    res = client.post(
        f"{BASE}/analyze",
        json={
            "items": SAMPLE_ITEMS,
            "tariff_volatility": 0.2,
            "forecast_error_std": 0.1,
            "forecast_bias": -0.05,
            "tariff_correlation": 0.5,
            "simulations": 500,
            "seed": 77,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["deterministic_net_yuan"] == pytest.approx(109000.0)
    assert body["simulations"] == 500
    assert body["seed"] == 77
    assert body["is_simulation"] is True

    # Reject empty items and extra fields (Input has extra="forbid")
    assert client.post(f"{BASE}/analyze", json={"items": []}).status_code == 422
    assert client.post(f"{BASE}/analyze", json={"items": SAMPLE_ITEMS, "unknown": 1}).status_code == 422


def test_api_proposal_endpoint_and_404(client):
    # Unknown proposal -> 404
    missing = client.post(f"{BASE}/proposals/nonexistent999", json={})
    assert missing.status_code == 404

    # Create a real OPSD proposal in the temp SQLite ledger
    policy = dict(opsd_portfolio_plan.DEFAULT_OPSD_POLICY)
    plan = opsd_portfolio_plan.optimize_opsd(policy)
    created = portfolio_ledger.submit_proposal(
        {
            "title": "Uncertainty Test Proposal",
            "rationale": "Verify uncertainty analysis on saved ledger proposal",
            "request": policy,
            "portfolio_token": plan["portfolio_token"],
        },
        actor="tester",
    )
    pid = created["id"]

    res = client.post(
        f"{BASE}/proposals/{pid}",
        json={"tariff_volatility": 0.15, "forecast_error_std": 0.10, "simulations": 500, "seed": 42},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["proposal_id"] == pid
    assert body["title"] == "Uncertainty Test Proposal"
    assert body["status"] == "proposed"
    assert body["revision"] == 1
    assert body["deterministic_net_yuan"] == pytest.approx(37.8)
    assert body["is_simulation"] is True
    assert len(body["project_contributions"]) == 2


def test_unreachable_or_tiny_break_even_and_platform_mounted(monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient
    from apps.platform import app as platform_app

    # V-04: implied_cost < 0 (saving=1, net=10) -> shock < -100% is unreachable -> None
    r_unreach = analyze_portfolio_uncertainty(
        [{"id": "p1", "site": "S1", "title": "T1", "upfront_yuan": 0.0, "saving_yuan": 1.0, "net_yuan": 10.0}],
        simulations=200,
        seed=7,
    )
    assert r_unreach["break_even_tariff_shock"] is None
    assert r_unreach["break_even_tariff_shock_pct"] is None

    # V-05: tiny saving_yuan=1e-310 must not yield -inf
    r_tiny = analyze_portfolio_uncertainty(
        [{"id": "p2", "site": "S1", "title": "T2", "upfront_yuan": 10.0, "saving_yuan": 1e-310, "net_yuan": 5.0}],
        simulations=200,
        seed=7,
    )
    assert r_tiny["break_even_tariff_shock"] is None

    # V-01: mounted on main platform app
    monkeypatch.delenv("ENERGY_AUTH_MODE", raising=False)
    client = TestClient(platform_app)
    resp = client.get("/api/v2/decisions/opsd/portfolio/uncertainty/demo?simulations=200&seed=42")
    assert resp.status_code == 200
    assert resp.json()["is_simulation"] is True
