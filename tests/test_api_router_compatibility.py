"""Compatibility of the public ASGI entry point after extracting domain routers."""
from pathlib import Path

from fastapi.testclient import TestClient
from uvicorn.importer import import_from_string

from apps.api.routers import anomalies, metrics, reports, semantic
from src import api


def test_handler_exports_and_reverse_routes():
    assert import_from_string("src.api:app") is api.app
    routers = (semantic.router, metrics.router, anomalies.router,
               reports.router, reports.page_router)
    routes = [route for router in routers for route in router.routes]
    assert len(routes) == len({route.path for route in routes}) == 7
    for route in routes:
        assert getattr(api, route.name) is route.endpoint
        params = {name: "sample" for name in route.param_convertors}
        assert str(api.app.url_path_for(route.name, **params)) == route.path.format(**params)
    for name, path in (("index", "/"), ("data_explorer", "/data-explorer"),
                       ("report_page", "/report")):
        assert str(api.app.url_path_for(name)) == path
        assert path not in api.app.openapi()["paths"]


def test_operation_ids_order_and_paging_contract():
    paths = api.app.openapi()["paths"]
    ids = [op["operationId"] for methods in paths.values() for op in methods.values()]
    assert len(set(ids)) == len(ids) == 15
    assert ids[6:13] == [
        "get_semantic_catalog_api_v1_semantic_catalog_get",
        "get_semantic_query_api_v1_semantic_queries__query_id__get",
        "get_semantic_metric_api_v1_semantic_metrics__metric_id__get",
        "health_health_get",
        "metrics_api_v1_metrics_get",
        "anomalies_api_v1_anomalies_get",
        "report_summary_api_v1_report_summary_get",
    ]
    params = paths["/api/v1/anomalies"]["get"]["parameters"]
    assert [p["name"] for p in params] == ["date_from", "date_to", "workshop_code", "limit", "offset"]
    assert all(p["in"] == "query" and not p["required"] for p in params)
    limit, offset = (p["schema"] for p in params[-2:])
    assert (limit["minimum"], limit["maximum"], limit["default"]) == (1, 1000, 100)
    assert (offset["minimum"], offset["default"]) == (0, 0)


def test_routers_follow_output_directory_per_request(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    baseline = Path(__file__).parent / "baseline"
    with TestClient(api.app) as client:
        for folder in (baseline, tmp_path, baseline):
            monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(folder))
            expected = 200 if folder == baseline else 503
            for path in ("metrics", "anomalies", "report-summary"):
                response = client.get(f"/api/v1/{path}")
                assert response.status_code == expected, path
                if expected == 503:
                    assert response.json()["detail"].startswith("分析产物缺失")
        for query in ("limit=0", "limit=1001", "offset=-1", "workshop_code="):
            assert client.get(f"/api/v1/anomalies?{query}").status_code == 422
