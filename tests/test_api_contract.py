"""Public OpenAPI surface and same-origin pages used by the workbench."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.api.app import app


GET = {
    "/health", "/api/v1/metrics", "/api/v1/anomalies", "/api/v1/report-summary",
    "/api/v1/semantic/catalog", "/api/v1/semantic/queries/{query_id}",
    "/api/v1/semantic/metrics/{metric_id}", "/api/v1/pipeline",
    "/api/v1/diagnostics-model", "/api/v1/diagnostics",
    "/api/v1/diagnostics/{incident_id}", "/api/v1/documents/{document_id}",
}
POST = {
    "/api/v1/diagnostics/{incident_id}/feedback", "/api/v1/diagnostics/ask",
    "/api/v1/documents",
}
PHASE2_METHODS = {
    "/api/v1/semantic/definitions": {"get"},
    "/api/v1/semantic/definitions/{metric_code}": {"get"},
    "/api/v1/assets/tree": {"get"},
    "/api/v1/assets/groups": {"get", "post"},
    "/api/v1/assets/plants": {"get", "post"},
    "/api/v1/assets/plants/{plant_id}": {"patch"},
    "/api/v1/assets/workshops": {"get", "post"},
    "/api/v1/assets/workshops/{workshop_id}": {"patch"},
    "/api/v1/assets/lines": {"get", "post"},
    "/api/v1/assets/lines/{line_id}": {"patch"},
    "/api/v1/assets/equipment": {"get", "post"},
    "/api/v1/assets/equipment/{equipment_id}": {"patch"},
    "/api/v1/assets/equipment/{equipment_id}/assignments": {"get", "post"},
    "/api/v1/assets/meters": {"get", "post"},
    "/api/v1/assets/meters/{meter_id}": {"patch"},
    "/api/v1/assets/meters/{meter_id}/bindings": {"get", "post"},
    "/api/v1/assets/meters/{meter_id}/bindings/{binding_id}": {"delete"},
    "/api/v1/plants/ranking": {"get"},
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(Path(__file__).parent / "baseline"))
    with TestClient(app) as session:
        yield session


def test_openapi_paths_and_methods(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    # All 15 legacy Phase 1 paths remain present with unchanged HTTP methods.
    assert (GET | POST) <= set(paths)
    assert set(paths) == GET | POST | set(PHASE2_METHODS)
    for path in GET:
        assert set(paths[path]) == {"get"}, path
    for path in POST:
        assert set(paths[path]) == {"post"}, path
    for path, expected_methods in PHASE2_METHODS.items():
        assert set(paths[path]) == expected_methods, path

    params = paths["/api/v1/metrics"]["get"]["parameters"]
    param_names = [p["name"] for p in params]
    assert param_names[:3] == ["date_from", "date_to", "workshop_code"]
    assert set(param_names) == {
        "date_from", "date_to", "workshop_code",
        "plant_id", "workshop_id",
        "analysis_period", "baseline_period", "comparison_period",
    }
    assert all(p["in"] == "query" and not p["required"] for p in params)


def test_hidden_pages_and_report_availability(client, tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path))
    assert client.get("/report").status_code == 503
    (tmp_path / "report.html").write_text("<html>PR01</html>", encoding="utf-8")
    for path in ("/", "/report", "/diagnostics", "/pipeline", "/data-explorer",
                 "/diagnostics.js", "/pipeline.js", "/pipeline.css"):
        assert path not in app.openapi()["paths"]
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 200 and response.content, path
        if "." not in path:
            assert "text/html" in response.headers["content-type"]
        if path == "/report":
            assert response.text == "<html>PR01</html>"


def test_core_responses(client):
    fields = {
        "/health": "status missing_artifacts",
        "/api/v1/metrics": "filters record_days workshop_days workshops tce cost_yuan co2_t data_as_of generated_at",
        "/api/v1/anomalies": "total offset limit items generated_at",
        "/api/v1/report-summary": "totals top_workshops anomaly_count monthly_spike_count data_range generated_at",
        "/api/v1/semantic/catalog": "version source_of_truth metrics queries",
        "/api/v1/semantic/definitions": "metric_registry_version total definitions",
    }
    results = {}
    for path, names in fields.items():
        response = client.get(path)
        assert response.status_code == 200, path
        results[path] = response.json()
        assert set(names.split()) <= results[path].keys(), path
    assert results["/health"] == {"status": "ok", "missing_artifacts": []}
    assert results["/api/v1/metrics"]["data_as_of"] == "2025-12-31"
    assert results["/api/v1/anomalies"]["total"] == 55
    assert results["/api/v1/report-summary"]["totals"] == {
        "days": 731, "workshops": 8, "energy_types": 6,
        "tce": 63759.63, "tce_excluding_utility": 46400.52,
        "cost_yuan": 215364002.57, "co2_t": 156783.46,
    }
    assert results["/api/v1/semantic/definitions"]["total"] == 47


@pytest.mark.parametrize("path,status", [
    ("/api/v1/metrics?date_from=invalid", 422),
    ("/api/v1/metrics?date_from=2025-02-01&date_to=2025-01-01", 422),
    ("/api/v1/semantic/queries/unknown", 404),
])
def test_error_contract(client, path, status):
    response = client.get(path)
    assert response.status_code == status
    assert response.json()["detail"]
