"""Equipment simulations share decision access rules and never control devices."""
import json

import pytest
from fastapi.testclient import TestClient

from apps.api.app import app as legacy
from apps.platform import app
from intelligence.optimization.equipment_schedule import demo_inputs

ROOT = "/api/v2/decisions/equipment-schedule"
DEMO = ROOT + "/demo"
SIM = ROOT + "/simulate"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "disabled")
    ledger = tmp_path / "decisions.sqlite3"
    monkeypatch.setenv("ENERGY_DECISIONS_DB", str(ledger))
    with TestClient(app) as session:
        yield session
    assert not ledger.exists()


def test_equipment_assets(client):
    page = client.get("/decisions")
    assert page.status_code == 200 and "/decisions/equipment_schedule.css" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    for ext, mime in (("js", "text/javascript"), ("css", "text/css")):
        asset = client.get(f"/decisions/equipment_schedule.{ext}")
        assert asset.status_code == 200 and asset.content
        assert asset.headers["content-type"].split(";")[0] == mime
        assert asset.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("omit", [False, True])
def test_demo_round_trip(client, omit):
    response = client.get(DEMO)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    demo = response.json()
    assert demo["device_control"] is False
    assert {"min_rate", "min_down", "maintenance_hours"} <= demo["field_descriptions"]["equipment"].keys()
    body = demo["inputs"]
    assert body == json.loads(json.dumps(demo_inputs()))
    if omit:
        body.pop("precedence")
    response = client.post(SIM, json=body)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["device_control"] is False
    assert result["constraints_reconciled"]
    assert result["baseline_peak_kw"] == pytest.approx(275)
    assert result["optimized_cost_yuan"] < result["baseline_cost_yuan"]


def test_joint_constraints_and_peak(client):
    body = demo_inputs()
    for spec in body["equipment"]:
        spec.update(min_rate=5, min_down=4, maintenance_hours=[0, 1, 5])
    response = client.post(SIM, json=body)
    assert response.status_code == 200
    result = response.json()
    schedules = {s["id"]: s for s in result["schedules"]}
    heat, machine = schedules["heat"], schedules["machine"]
    for schedule in (heat, machine):
        on = schedule["on"]
        assert all(on[t] == 0 for t in (0, 1, 5))
        for t, units in enumerate(schedule["units"]):
            assert units >= 5 * on[t] - 1e-6
            if t and on[t-1] and not on[t]:
                assert not any(on[t:t+4])
    loads = []
    for t in range(24):
        assert sum(machine["units"][:t+1]) <= sum(heat["units"][:t]) + 1e-6
        loads.append(80 + 20 * heat["units"][t] + 40 * heat["on"][t]
                     + 8 * machine["units"][t] + 15 * machine["on"][t])
    assert result["optimized_peak_kw"] == pytest.approx(max(loads))
    assert max(loads) <= body["site_limit_kw"] + 1e-6


@pytest.mark.parametrize("field,value", [
    ("extra", 1), ("site_limit_kw", True), ("site_limit_kw", "320"),
    ("prices", [0]*23), ("base_kw", [0]*25), ("base_kw", [True]*24),
    ("equipment", []), ("precedence", [["heat"]]), ("precedence", [["heat", "unknown"]]),
    ("precedence", [["heat", "heat"]]), ("site_limit_kw", 274),
    ("device.extra", 1), ("device.id", "machine"), ("device.rate", True),
    ("device.min_rate", True), ("device.min_rate", 6), ("device.min_rate", 11),
    ("device.min_down", False), ("device.min_down", 1.0), ("device.min_down", 24),
    ("device.maintenance_hours", [True]), ("device.maintenance_hours", [24]),
    ("device.maintenance_hours", [8]), ("device.baseline_on", [False]*24),
    ("device.baseline_on", [0]*23), ("device.baseline_units", [0]*25),
])
def test_invalid(client, field, value):
    body = demo_inputs()
    if field.startswith("device."):
        body["equipment"][0][field.split(".")[1]] = value
    else:
        body[field] = value
    response = client.post(SIM, json=body)
    assert response.status_code == 422
    assert response.json()["detail"]


def test_equipment_limit(client):
    body = demo_inputs()
    body["equipment"].extend(dict(body["equipment"][0], id=str(i)) for i in range(19))
    response = client.post(SIM, json=body)
    assert response.status_code == 422
    assert "equipment" in response.json()["detail"]


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite(client, number):
    body = demo_inputs()
    body["prices"][0] = number
    response = client.post(SIM, content=json.dumps(body), headers={"Content-Type": "application/json"})
    assert response.status_code == 422


def test_transport(client):
    assert client.post(SIM, json=demo_inputs(), headers={"Origin": "https://evil.invalid"}).status_code == 403
    assert client.post(SIM, content="{}", headers={"Content-Type": "text/plain"}).status_code == 415


@pytest.mark.parametrize("token,status", [(None, 401), ("foreign", 403), ("local", 200)])
def test_reader(client, monkeypatch, token, status):
    monkeypatch.setenv("ENERGY_AUTH_MODE", "token")
    monkeypatch.setenv("ENERGY_AUTH_TOKENS_JSON", json.dumps({
        key: {"subject": key, "role": "plant_viewer", "allowed_plant_ids": [plant]}
        for key, plant in [("foreign", "REAL_OPSD_DE"), ("local", "P01")]
    }))
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    assert client.get(DEMO, headers=headers).status_code == status
    assert client.post(SIM, json=demo_inputs(), headers=headers).status_code == status


def test_openapi(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert len(paths) == 33
    assert paths == legacy.openapi()["paths"]
    decisions = client.get("/decisions/openapi.json").json()["paths"]
    assert all(path.startswith("/api/v2/decisions/") for path in decisions)
    assert set(decisions[DEMO]) == {"get"}
    assert set(decisions[SIM]) == {"post"}
