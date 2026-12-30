"""API, authorization, real 3-site reconciliation, and OpenAPI contract tests for portfolio optimization."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from apps.api.app import app as legacy
from apps.opsd_portfolio_plan import DEFAULT_OPSD_POLICY, ENTERPRISE_DEMO
from apps.platform import app

OPT = "/api/v2/decisions/opsd/portfolio/optimize"
DEFAULTS = OPT + "/defaults"
TEMPLATE = "/api/v2/decisions/opsd/portfolio/template.csv"
IMPORT_CSV = "/api/v2/decisions/opsd/portfolio/import-csv"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    ledger = tmp_path / "decisions.sqlite3"
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(ledger))
    with TestClient(app) as session:
        yield session
    assert not ledger.exists()


def test_real_three_site_opsd_portfolio_and_sensitivity(client):
    d = client.get(DEFAULTS)
    assert d.status_code == 200 and d.headers["cache-control"] == "no-store"
    assert d.json()["device_control"] is False and d.json()["is_estimate"] is True

    # Default policy on 2016-11-29: picks industrial1:reserve (10.44) + industrial3:reserve (27.36) = 37.80.
    r = client.post(OPT, json=DEFAULT_OPSD_POLICY)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    data = r.json()
    assert data["version"] == "opsd-portfolio-opt-v1"
    assert data["source"] == "opsd" and data["assumption_source"] == "example"
    assert data["device_control"] is False and data["is_estimate"] is True
    assert data["summary"]["reconciled"] is True
    assert {item["id"] for item in data["selected"]} == {"industrial1:reserve", "industrial3:reserve"}
    assert data["summary"]["total_upfront_yuan"] == pytest.approx(12.0)
    assert data["summary"]["total_net_yuan"] == pytest.approx(37.8)
    assert data["summary"]["total_staff"] == 2
    assert data["summary"]["total_risk_hours"] == 11
    assert len(data["frontier"]) == 7
    assert next(p for p in data["frontier"] if p["is_current"])["total_net_yuan"] == pytest.approx(37.8)

    # Tightening budget to 8 CNY forces choice of higher-net industrial3:reserve (27.36) over industrial1:reserve (10.44).
    tight_budget = {**DEFAULT_OPSD_POLICY, "budget_yuan": 8.0}
    rb = client.post(OPT, json=tight_budget).json()
    assert [item["id"] for item in rb["selected"]] == ["industrial3:reserve"]
    assert rb["summary"]["total_net_yuan"] == pytest.approx(27.36)
    by_id = {c["id"]: c for c in rb["candidates"]}
    assert by_id["industrial1:reserve"]["status"] == "resource_constrained"
    assert "budget" in by_id["industrial1:reserve"]["reasons"]

    # Tightening staff to 1 also selects industrial3:reserve and flags staff as binding.
    tight_staff = {**DEFAULT_OPSD_POLICY, "staff_limit": 1}
    rs = client.post(OPT, json=tight_staff).json()
    assert [item["id"] for item in rs["selected"]] == ["industrial3:reserve"]
    assert "staff" in rs["summary"]["binding_constraints"]

    # Relaxing risk & budget/staff unlocks industrial3:20 (102.56 net with upfront=10) + industrial1:reserve (10.44) = 113.00.
    relaxed = {
        **DEFAULT_OPSD_POLICY,
        "budget_yuan": 20.0, "staff_limit": 3, "max_review_hours": 64, "max_total_risk_hours": 70,
    }
    rr = client.post(OPT, json=relaxed).json()
    assert {item["id"] for item in rr["selected"]} == {"industrial3:20", "industrial1:reserve"}
    rr_by_id = {c["id"]: c for c in rr["candidates"]}
    assert rr_by_id["industrial3:reserve"]["status"] == "replaced_by_group"


def test_custom_100k_enterprise_portfolio(client):
    payload = {
        "source": "custom",
        **ENTERPRISE_DEMO["policy"],
        "projects": copy.deepcopy(ENTERPRISE_DEMO["projects"]),
    }
    r = client.post(OPT, json=payload)
    assert r.status_code == 200
    data = r.json()
    assert data["source"] == "custom" and data["assumption_source"] == "entered"
    assert data["summary"]["total_net_yuan"] == pytest.approx(154500.0)
    assert data["summary"]["total_upfront_yuan"] == pytest.approx(97000.0)
    assert data["summary"]["total_staff"] == 8
    assert len(data["frontier"]) == 7
    assert [p["budget_yuan"] for p in data["frontier"]] == [0.0, 25000.0, 50000.0, 75000.0, 100000.0, 125000.0, 150000.0]
    assert len(data["portfolio_token"]) == 64
    # Deterministic SHA-256 fingerprint matches across identical calls and changes when policy changes.
    assert client.post(OPT, json=payload).json()["portfolio_token"] == data["portfolio_token"]
    assert client.post(OPT, json={**payload, "budget_yuan": 80000.0}).json()["portfolio_token"] != data["portfolio_token"]


def test_csv_template_and_batch_import_round_trip(client, monkeypatch):
    blank = client.get(TEMPLATE)
    assert blank.status_code == 200 and blank.headers["cache-control"] == "no-store"
    assert blank.content.startswith(b"\xef\xbb\xbfid,site,group,title,")

    sample = client.get(TEMPLATE + "?sample=true")
    assert sample.status_code == 200
    csv_text = sample.content.decode("utf-8-sig")
    imported = client.post(IMPORT_CSV, json={
        "csv": csv_text,
        **ENTERPRISE_DEMO["policy"],
    })
    assert imported.status_code == 200
    data = imported.json()
    assert len(data["projects"]) == 8
    assert data["summary"]["total_net_yuan"] == pytest.approx(154500.0)
    assert data["summary"]["total_upfront_yuan"] == pytest.approx(97000.0)
    assert len(data["portfolio_token"]) == 64

    # Reject bad headers, fractional cents, bad booleans, duplicate IDs, and blank CSV.
    for bad_csv in (
        "wrong,header\n1,2\n",
        "id,site,group,title,upfront_yuan,net_yuan,saving_yuan,staff,lead_days,risk_hours,payback_runs,requires_idle_confirm,confirm_idle\n",
        "id,site,group,title,upfront_yuan,net_yuan,saving_yuan,staff,lead_days,risk_hours,payback_runs,requires_idle_confirm,confirm_idle\nA,P1,G1,T,10.123,20,,1,5,1,2,false,false\n",
        "id,site,group,title,upfront_yuan,net_yuan,saving_yuan,staff,lead_days,risk_hours,payback_runs,requires_idle_confirm,confirm_idle\nA,P1,G1,T,10,20,,1,5,1,2,maybe,false\n",
        "id,site,group,title,upfront_yuan,net_yuan,saving_yuan,staff,lead_days,risk_hours,payback_runs,requires_idle_confirm,confirm_idle\nA,P1,G1,T1,10,20,,1,5,1,2,false,false\nA,P2,G2,T2,10,20,,1,5,1,2,false,false\n",
    ):
        assert client.post(IMPORT_CSV, json={"csv": bad_csv, **ENTERPRISE_DEMO["policy"]}).status_code == 422

    # Auth isolation on template & import endpoints.
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "p01_only": {"subject": "p01", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
        "opsd_reader": {"subject": "opsd", "role": "plant_viewer", "allowed_plant_ids": ["REAL_OPSD_DE"]},
    }))
    assert client.get(TEMPLATE).status_code == 401
    assert client.get(TEMPLATE, headers={"Authorization": "Bearer p01_only"}).status_code == 403
    assert client.post(IMPORT_CSV, json={"csv": csv_text, **ENTERPRISE_DEMO["policy"]},
                       headers={"Authorization": "Bearer p01_only"}).status_code == 403
    assert client.get(TEMPLATE, headers={"Authorization": "Bearer opsd_reader"}).status_code == 200
    assert client.post(IMPORT_CSV, json={"csv": csv_text, **ENTERPRISE_DEMO["policy"]},
                       headers={"Authorization": "Bearer opsd_reader"}).status_code == 200


def test_validation_transport_and_auth_isolation(client, monkeypatch):
    # Invalid transport
    assert client.post(OPT, json=DEFAULT_OPSD_POLICY, headers={"Origin": "https://evil.invalid"}).status_code == 403
    assert client.post(OPT, content="{}", headers={"Content-Type": "text/plain"}).status_code == 415
    # Invalid payloads
    assert client.post(OPT, json={**DEFAULT_OPSD_POLICY, "extra_field": 1}).status_code == 422
    assert client.post(OPT, json={"source": "custom", "budget_yuan": 100.0}).status_code == 422
    assert client.post(OPT, json={**DEFAULT_OPSD_POLICY, "budget_yuan": 10.123}).status_code == 422
    assert client.post(OPT, json={**DEFAULT_OPSD_POLICY, "sites": ["industrial1", "industrial1"]}).status_code == 422

    # Auth isolation: only OPSD plant readers may access.
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        "p01_only": {"subject": "p01", "role": "plant_viewer", "allowed_plant_ids": ["P01"]},
        "opsd_reader": {"subject": "opsd", "role": "plant_viewer", "allowed_plant_ids": ["REAL_OPSD_DE"]},
    }))
    assert client.get(DEFAULTS).status_code == 401
    assert client.post(OPT, json=DEFAULT_OPSD_POLICY).status_code == 401
    assert client.get(DEFAULTS, headers={"Authorization": "Bearer p01_only"}).status_code == 403
    assert client.post(OPT, json=DEFAULT_OPSD_POLICY, headers={"Authorization": "Bearer p01_only"}).status_code == 403
    assert client.get(DEFAULTS, headers={"Authorization": "Bearer opsd_reader"}).status_code == 200
    assert client.post(OPT, json=DEFAULT_OPSD_POLICY, headers={"Authorization": "Bearer opsd_reader"}).status_code == 200


def test_openapi_v1_frozen_and_v2_scoped(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert len(paths) == 33 and paths == legacy.openapi()["paths"]
    v2 = client.get("/decisions/openapi.json").json()["paths"]
    assert all(p.startswith("/api/v2/decisions/") for p in v2)
    assert set(v2[DEFAULTS]) == {"get"}
    assert set(v2[OPT]) == {"post"}
    assert set(v2[TEMPLATE]) == {"get"}
    assert set(v2[IMPORT_CSV]) == {"post"}
    asset = client.get("/decisions/portfolio_opt_view.js")
    assert asset.status_code == 200 and asset.headers["content-type"].split(";")[0] == "text/javascript"
    assert asset.headers["cache-control"] == "no-cache"


def test_staggered_shift_partial_overrides_and_adjusted_frontier(client):
    args = {**DEFAULT_OPSD_POLICY, "schedule_mode": "staggered", "staff_limit": 1,
            "risk_penalty_yuan": .25, "option_overrides": {"reserve": {"staff": 1}}}
    response = client.post(OPT, json=args)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["summary"]["total_net_yuan"] == 37.8
    assert data["summary"]["risk_adjusted_utility_yuan"] == 35.05
    assert data["summary"]["peak_staff"] == 1
    assert data["summary"]["staff_days"] == data["summary"]["completion_days"] == 14
    assert data["schedule"] == [
        {"project_ids": ["industrial1:reserve"], "start_day": 1, "end_day": 7, "staff": 1},
        {"project_ids": ["industrial3:reserve"], "start_day": 8, "end_day": 14, "staff": 1},
    ]
    current = next(pt for pt in data["frontier"] if pt["is_current"])
    assert current["selected_ids"] == [row["id"] for row in data["selected"]]
    assert current["risk_adjusted_utility_yuan"] == 35.05
    assert client.post(OPT, json={**args, "schedule_mode": "bad"}).status_code == 422
    assert client.post(OPT, json={**args, "max_payback_runs": None}).status_code == 200


def test_csv_and_api_share_budget_bounds_and_staff_schedule(client):
    raw = client.get(TEMPLATE + "?sample=true").content.decode("utf-8-sig")
    caps = {**ENTERPRISE_DEMO["policy"], "staff_limit": 5, "schedule_mode": "staggered"}
    response = client.post(IMPORT_CSV, json={**caps, "csv": raw.replace("id,site,", "id, site ,")})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["summary"]["peak_staff"] == 5
    assert result["summary"]["total_net_yuan"] == 154500
    assert result["summary"]["staff_days"] == 196
    req = {**caps, "source": "custom", "projects": list(reversed(result["projects"]))}
    rerun = client.post(OPT, json=req).json()
    assert rerun["portfolio_token"] == result["portfolio_token"]
    for bad in ["28000.000000000001", "1000000000.01", "1.234"]:
        assert client.post(IMPORT_CSV, json={"csv": raw.replace("28000.00", bad)}).status_code == 422
    extreme = client.post(OPT, json={**req, "budget_yuan": 1_000_000_000}).json()
    assert extreme["frontier"][-1]["is_current"]
    assert all(pt["budget_yuan"] <= 1_000_000_000 for pt in extreme["frontier"])


def test_meter_outside_its_date_range_does_not_hide_other_sites(client):
    # German meters 2 and 3 end in June 2017. Meter 1 still has a valid forecast in August.
    request = {**DEFAULT_OPSD_POLICY, "date_utc": "2017-08-02", "schedule_mode": "staggered"}
    only = client.post(OPT, json={**request, "sites": ["industrial1"]})
    all_sites = client.post(OPT, json=request)
    assert only.status_code == all_sites.status_code == 200
    data, single = all_sites.json(), only.json()
    assert data["date_utc"] == request["date_utc"]
    assert data["site_errors"] == {"industrial2": "unknown_date", "industrial3": "unknown_date"}
    assert list(data["site_meta"]) == ["industrial1"]
    assert data["summary"]["total_net_yuan"] == 8.04
    assert {r["site"] for r in data["candidates"]} == {"industrial1"}
    for key in ("summary", "selected", "schedule", "frontier"):
        assert data[key] == single[key]
    assert data["portfolio_token"] != single["portfolio_token"]

    # A recorded day with no forecast differs from a day outside every requested meter.
    unavailable = client.post(OPT, json={**request, "date_utc": "2015-11-28"})
    assert unavailable.status_code == 409 and unavailable.json()["detail"] == "no_portfolio_candidates"
    for payload in ({"date_utc": "2026-01-01"}, {"sites": ["industrial2", "industrial3"]}):
        outside = client.post(OPT, json={**request, **payload})
        assert outside.status_code == 404 and outside.json()["detail"] == "unknown_date"


def test_bad_snapshot_field_is_not_a_skipped_meter(client, monkeypatch):
    from apps import opsd_priorities

    compare = opsd_priorities.compare

    def broken(site, request):
        if site == "industrial2":
            raise KeyError("unknown_date")
        return compare(site, request)

    monkeypatch.setattr(opsd_priorities, "compare", broken)
    assert client.post(OPT, json=DEFAULT_OPSD_POLICY).status_code == 503
