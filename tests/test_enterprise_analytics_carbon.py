"""Tests for Scope 2 carbon accounting and the Enterprise Telemetry -> Decision Closed Loop."""
from __future__ import annotations

import json
import pytest
from fastapi.testclient import TestClient

from apps.enterprise_analytics import (
    DEFAULT_TOU_TARIFF_24H,
    analyze_enterprise_plant,
    build_portfolio_candidates,
)
from apps.platform import app
from domain.carbon.emissions import (
    compute_marginal_abatement_cost,
    compute_scope2_emissions,
    compute_shift_carbon_delta,
    list_carbon_factors,
    resolve_carbon_factor,
)
from pipelines.ingestion.enterprise_ingest import EnterpriseDataStore, csv_template


def test_carbon_factor_registry_and_custom_override():
    factors = list_carbon_factors()
    regions = {item["region"] for item in factors}
    assert {"CN_NATIONAL", "CN_EAST", "CN_NORTH", "CN_SOUTH", "DE_GRID", "EU_AVG"} <= regions

    cn = resolve_carbon_factor("cn_east")
    assert cn["region"] == "CN_EAST"
    assert cn["factor_kg_per_kwh"] == pytest.approx(0.5580)

    custom = resolve_carbon_factor("CN_NATIONAL", custom_factor_kg_per_kwh=0.425)
    assert custom["region"] == "CUSTOM"
    assert custom["factor_kg_per_kwh"] == pytest.approx(0.425)

    with pytest.raises(ValueError, match="Unsupported carbon region"):
        resolve_carbon_factor("MARS_GRID")

    with pytest.raises(ValueError, match="custom_factor_kg_per_kwh"):
        resolve_carbon_factor("CN_NATIONAL", custom_factor_kg_per_kwh=-0.1)


def test_shift_carbon_delta_separates_location_vs_marginal():
    # Move 100 kWh from peak hour 9 (tariff 1.18) to valley hour 2 (tariff 0.38): energy-conserving.
    base = [100.0] * 24
    shifted = list(base)
    shifted[9] -= 100.0
    shifted[2] += 100.0

    delta_tou = compute_shift_carbon_delta(
        base, shifted, list(DEFAULT_TOU_TARIFF_24H), region="CN_NATIONAL", runs_per_year=260
    )
    assert delta_tou["is_energy_conserving"] is True
    assert delta_tou["location_based_reduction_kg"] == 0.0
    assert delta_tou["annual_location_based_reduction_tco2"] == 0.0
    # 100 kWh moved from 1.12x to 0.88x -> 100 * 0.24 * 0.5703 = 13.6872 kg CO2 marginal avoidance
    assert delta_tou["marginal_grid_reduction_kg"] == pytest.approx(13.687, abs=0.01)
    assert delta_tou["annual_marginal_grid_reduction_tco2"] > 0

    # Under flat tariff, marginal reduction must also be strictly 0.0 (no fabricated savings).
    delta_flat = compute_shift_carbon_delta(
        base, shifted, [0.80] * 24, region="CN_NATIONAL", runs_per_year=260
    )
    assert delta_flat["location_based_reduction_kg"] == 0.0
    assert delta_flat["marginal_grid_reduction_kg"] == 0.0

    # Direct kWh curtailment credits location-based Scope 2 reduction directly.
    curtailed = list(base)
    curtailed[9] -= 50.0
    delta_curtail = compute_shift_carbon_delta(
        base, curtailed, list(DEFAULT_TOU_TARIFF_24H), region="CN_NATIONAL", runs_per_year=260
    )
    assert delta_curtail["is_energy_conserving"] is False
    assert delta_curtail["location_based_reduction_kg"] == pytest.approx(50.0 * 0.5703, abs=0.01)
    assert compute_marginal_abatement_cost(5000.0, 12000.0, 10.0) == -700.0
    assert compute_marginal_abatement_cost(5000.0, 12000.0, 0.0) is None


def test_enterprise_analytics_profile_carbon_and_shift(tmp_path):
    store = EnterpriseDataStore(db_path=tmp_path / "enterprise.db")
    store.ingest_csv(
        "cn_east_01",
        csv_template(sample=True),
        plant_name="华东精加工厂",
        industry="machining",
    )

    report = analyze_enterprise_plant(
        "cn_east_01",
        region="CN_EAST",
        carbon_price_yuan_per_tco2=95.0,
        block_hours=6,
        runs_per_year=260,
        store=store,
    )
    assert report["version"] == "enterprise-analytics-v1"
    assert report["device_control"] is False
    assert report["summary"]["profile_complete_24h"] is True
    assert report["summary"]["active_meters"] == 2
    assert report["summary"]["tariff_source"] == "ingested"
    assert report["summary"]["best_shift_daily_saving_yuan"] > 0
    assert len(report["hourly_profile"]) == 24
    assert len(report["meter_breakdown"]) == 2
    assert sum(m["share_pct"] for m in report["meter_breakdown"]) == pytest.approx(100.0, abs=0.1)

    tou = report["tou_breakdown"]
    assert tou["peak"]["kwh"] > 0 and tou["valley"]["kwh"] > 0
    assert tou["peak"]["cost_share_pct"] > tou["peak"]["kwh_share_pct"]

    by_key = {s["key"]: s for s in report["shift_scenarios"]}
    assert {"shift_5pct", "shift_10pct", "shift_20pct", "shift_10pct_24h", "peak_curtail_10pct"} <= set(by_key)
    # Pure shifts conserve energy and have strictly 0 location-based CO2 delta.
    for key in ("shift_5pct", "shift_10pct", "shift_20pct", "shift_10pct_24h"):
        assert by_key[key]["saved_kwh"] == 0.0
        assert by_key[key]["carbon"]["location_based_reduction_kg"] == 0.0
        assert by_key[key]["carbon"]["marginal_grid_reduction_kg"] >= 0.0
        assert by_key[key]["daily_saving_yuan"] > 0.0
    # 24h window shift saves at least as much as 6h window at same 10% flexibility.
    assert by_key["shift_10pct_24h"]["daily_saving_yuan"] >= by_key["shift_10pct"]["daily_saving_yuan"]
    # Direct peak curtailment saves kWh and positive location-based Scope 2 emissions.
    assert by_key["peak_curtail_10pct"]["saved_kwh"] > 0.0
    assert by_key["peak_curtail_10pct"]["carbon"]["location_based_reduction_kg"] > 0.0

    # Baseline Scope 2 math matches direct call.
    expected_c = compute_scope2_emissions(
        [h["kwh"] for h in report["hourly_profile"]],
        [h["tariff_yuan_per_kwh"] for h in report["hourly_profile"]],
        region="CN_EAST",
        carbon_price_yuan_per_tco2=95.0,
    )
    assert report["carbon"]["location_based_tco2"] == expected_c["location_based_tco2"]


def test_enterprise_analytics_tariff_fallback_and_anomaly_hours(tmp_path):
    store = EnterpriseDataStore(db_path=tmp_path / "fallback.db")
    records = []
    for hour in range(24):
        # Inject an extreme spike at hour 15 (> mean + 2*stdev) and omit tariff_yuan_per_kwh
        kwh = 900.0 if hour == 15 else 100.0
        records.append({
            "meter_id": "MTR-MAIN",
            "timestamp_utc": f"2026-02-01T{hour:02d}:00:00Z",
            "kwh": kwh,
        })
    store.ingest_records("plant_fallback", records, plant_name="无电价样本厂")
    report = analyze_enterprise_plant("plant_fallback", store=store)
    assert report["summary"]["tariff_source"] == "default_tou_fallback"
    assert len(report["anomaly_hours"]) >= 1
    assert report["anomaly_hours"][0]["timestamp_utc"] == "2026-02-01T15:00:00Z"
    assert report["anomaly_hours"][0]["z_score"] > 2.0


def test_closed_loop_api_ingest_analytics_portfolio_and_uncertainty(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(tmp_path / "closed_loop.db"))
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(tmp_path / "decisions.sqlite3"))
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")

    client = TestClient(app)

    # 1. List carbon factors
    cf = client.get("/api/v2/decisions/data/carbon-factors")
    assert cf.status_code == 200
    assert cf.json()["default_region"] == "CN_NATIONAL"

    # 2. Ingest 24h sample CSV
    ingest = client.post(
        "/api/v2/decisions/data/ingest",
        json={
            "plant_id": "cn_loop_01",
            "plant_name": "闭环示范厂",
            "industry": "electronics",
            "mode": "incremental",
            "dry_run": False,
            "csv": csv_template(sample=True),
        },
    )
    assert ingest.status_code == 200
    assert ingest.json()["inserted_rows"] == 48

    # 3. Fetch 24h load, carbon & peak-shift analytics
    analytics = client.get(
        "/api/v2/decisions/data/analytics/cn_loop_01",
        params={"region": "CN_EAST", "carbon_price_yuan_per_tco2": 100.0, "block_hours": 6},
    )
    assert analytics.status_code == 200
    a_body = analytics.json()
    assert a_body["carbon"]["region"] == "CN_EAST"
    assert a_body["summary"]["best_shift_annual_saving_yuan"] > 0

    # 4. Export portfolio candidates
    exported = client.post(
        "/api/v2/decisions/data/portfolio-candidates/cn_loop_01",
        json={"region": "CN_EAST", "carbon_price_yuan_per_tco2": 100.0, "runs_per_year": 260, "block_hours": 6},
    )
    assert exported.status_code == 200
    bridge = exported.json()
    assert len(bridge["projects"]) >= 4
    assert len(bridge["uncertainty_items"]) >= 3

    # 5. Feed exported candidates directly into Cross-Plant 0-1 MILP Portfolio Optimizer!
    opt = client.post(
        "/api/v2/decisions/opsd/portfolio/optimize",
        json={
            "source": "custom",
            **bridge["policy"],
            "projects": bridge["projects"],
        },
    )
    assert opt.status_code == 200, opt.text
    opt_body = opt.json()
    assert opt_body["summary"]["selected_count"] >= 1
    assert opt_body["summary"]["total_net_yuan"] > 0
    # Mutual exclusivity: at most one project from cn_loop_01:shift can be selected.
    shift_selected = [item for item in opt_body["selected"] if item["group"] == "cn_loop_01:shift"]
    assert len(shift_selected) <= 1

    # 6. Feed exported uncertainty_items directly into Monte Carlo Uncertainty Stress-Test!
    unc = client.post(
        "/api/v2/decisions/opsd/portfolio/uncertainty/analyze",
        json={
            "items": bridge["uncertainty_items"],
            "tariff_volatility": 0.15,
            "forecast_error_std": 0.10,
            "forecast_bias": 0.0,
            "tariff_correlation": 0.65,
            "simulations": 500,
            "seed": 42,
        },
    )
    assert unc.status_code == 200, unc.text
    unc_body = unc.json()
    assert unc_body["simulations"] == 500
    assert unc_body["p50_net_yuan"] is not None
    assert unc_body["cvar90_net_yuan"] is not None
    assert len(unc_body["stress_scenarios"]) >= 4


def test_enterprise_analytics_plant_auth_isolation(tmp_path, monkeypatch):
    db_file = tmp_path / "iso.db"
    store = EnterpriseDataStore(db_path=db_file)
    store.ingest_csv("plant_a", csv_template(sample=True), plant_name="Plant A")
    store.ingest_csv("plant_b", csv_template(sample=True), plant_name="Plant B")

    tokens = {
        "tok-plant-a": {
            "subject": "reader_a",
            "role": "plant_viewer",
            "allowed_plant_ids": ["plant_a"],
        }
    }
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(db_file))
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps(tokens))

    client = TestClient(app)
    headers = {"Authorization": "Bearer tok-plant-a"}

    assert client.get("/api/v2/decisions/data/analytics/plant_a", headers=headers).status_code == 200
    assert client.get("/api/v2/decisions/data/analytics/plant_b", headers=headers).status_code == 403
    assert (
        client.post(
            "/api/v2/decisions/data/portfolio-candidates/plant_b",
            json={"region": "CN_NATIONAL"},
            headers=headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v2/decisions/data/portfolio-candidates/plant_a",
            json={"region": "CN_NATIONAL"},
            headers=headers,
        ).status_code
        == 200
    )


def test_enterprise_analytics_missing_plant_returns_404(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_ENTERPRISE_DB", str(tmp_path / "absent.db"))
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    client = TestClient(app)
    res = client.get("/api/v2/decisions/data/analytics/nonexistent_plant")
    assert res.status_code == 404
    assert not (tmp_path / "absent.db").exists()
