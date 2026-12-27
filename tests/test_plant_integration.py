"""Cross-check the workspace against inputs, not against another computed snapshot."""
import csv
from decimal import Decimal
import json
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient
import pytest

from apps.platform import _ensure_demo_report, app
from apps.report import industrial
from apps.report import cli as make_report
from apps.diagnostics.real_plant import get_real_bundle

ROOT = Path(__file__).resolve().parents[1]
DIAG = "/api/v1/diagnostics"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(ROOT / "tests/baseline"))
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_DB", str(tmp_path / "feedback.db"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_AUDIT_DIR", str(tmp_path / "audit"))
    for name in ("LLM_API_URL", "LLM_API_KEY", "LLM_MODEL", "ENERGY_REPORT_HTML"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as session:
        yield session


def test_both_policies_reconcile_every_site_day_from_utc_hours():
    expected = {}
    excluded = set()
    with (ROOT / "examples/opsd/grid_import_utc.csv").open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            site = row["meter"].split("_")[2].removeprefix("industrial")
            key = ("DE_IND" + site, row["date_utc"])
            if row["reconciled"] == "False":
                excluded.add(key)
                continue
            total = sum(Decimal(row[f"h{i:02d}_kwh"]) for i in range(24))
            assert total == Decimal(row["daily_kwh"])
            assert key not in expected
            expected[key] = total
    assert len(expected) == 1629 and len(excluded) == 7
    assert expected["DE_IND3", "2016-11-29"] == Decimal("2663.75")
    ids = set()
    for policy, count in (("baseline", 107), ("auto", 98)):
        report = industrial.build("OPSD_DE", policy)
        rows = report["energy_daily"]
        assert {(r["code"], r["d"]): Decimal(str(r["qty"])) for r in rows} == expected
        assert {(r["workshop_code"], r["date"]) for r in report["source_info"]["quality"]} == excluded
        assert sum(r["cost"] is None for r in rows) == 356
        assert report["totals"]["priced"] == 1273
        events = get_real_bundle("OPSD_DE", policy)["items"]
        assert len(events) == count
        for item in events:
            assert item["id"] not in ids
            ids.add(item["id"])
            key = (item["workshop_code"], item["event_date"])
            assert Decimal(str(item["value"])) == expected[key]


@pytest.mark.parametrize("plant,count,kind", [
    ("OPSD_DE", 107, "meter"), ("REAL_FACTORY_25", 57, "meter"),
    ("REAL_HYBRID_24", 15, "research_input"), ("REAL_STEEL_KR", 25, "meter"),
])
def test_report_provenance_and_precision(plant, count, kind):
    html = industrial.report(plant)
    data = json.JSONDecoder().raw_decode(html.split("window.REPORT = /*__DATA__*/", 1)[1])[0]
    info = data["source_info"]
    assert info["anomalies"] == count and info["data_kind"] == kind
    assert f'href="https://doi.org/{info["doi"]}"' in html
    assert "raw_energy_data.csv" not in html
    bundle = get_real_bundle(plant)
    if plant == "REAL_FACTORY_25":
        assert bundle["plant"]["country"] == "爱尔兰"
        assert "0.2174" in info["note"]
    if plant == "REAL_HYBRID_24":
        assert "研究输入" in html and "模型输入" in info["note"]
    lookup = {(r["code"], r["d"]): r["qty"] for r in data["energy_daily"]}
    for event in bundle["items"]:
        if event["period"] == "day":
            assert event["value"] == lookup[event["workshop_code"], event["event_date"]]


def test_forecast_context_and_missing_evidence(client):
    item = get_real_bundle("OPSD_DE")["items"][0]
    assert item["event_date"] == "2017-10-02"
    detail = f'{DIAG}/{item["id"]}'
    assert client.get(detail).status_code == 200
    assert client.get(detail + "?plant_id=OPSD_DE&forecast=auto").status_code == 404
    assert client.get(detail + "?plant_id=REAL_FACTORY_25").status_code == 404
    payload = {"plant_id": "OPSD_DE", "question": "当日电费是多少？"}
    assert client.post(DIAG + "/ask", json=payload).status_code == 422
    for q in ("电费是多少？", "参考电价是多少？", "DE_IND2 的用电量", "2029年1月1日用电量", "P01 同期购电量"):
        result = client.post(DIAG + "/ask", json={**payload, "incident_id": item["id"], "question": q}).json()
        assert result["insufficient_evidence"] and not result["claims"] and not result["answer_metrics"]


def test_monthly_question_uses_only_requested_day(client):
    event = next(e for e in get_real_bundle("REAL_STEEL_KR")["items"] if e["period"] == "month")
    payload = {"plant_id": "REAL_STEEL_KR", "incident_id": event["id"]}
    for q in ("其他时段小时曲线", "2018-11-02 用电量", "2018-10-32 能源费用"):
        response = client.post(DIAG + "/ask", json={**payload, "question": q})
        assert response.json()["insufficient_evidence"]
    response = client.post(DIAG + "/ask", json={**payload, "question": "2018年10月2日的用电量是多少？"})
    result = response.json()
    assert result["answer_metrics"][0]["record_days"] == len(result["claims"]) == 1
    assert result["claims"][0]["citations"][0]["evidence_value"]["日期"] == "2018-10-02"


def test_demo_refresh_is_atomic_and_never_uses_a_stale_report(client, tmp_path, monkeypatch):
    target = tmp_path / "demo.html"
    target.write_text("stale", encoding="utf-8")
    (tmp_path / "report.html").write_text("other", encoding="utf-8")
    monkeypatch.setenv("ENERGY_REPORT_HTML", str(target))
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(tmp_path))
    before = make_report.OUT_DIR
    assert _ensure_demo_report(target) == target
    page = client.get("/report")
    assert page.status_code == 200 and "63759.63" in page.text
    assert make_report.OUT_DIR == before
    with pytest.raises(subprocess.CalledProcessError):
        _ensure_demo_report(target, tmp_path / "missing-input")
    assert client.get("/report").content == page.content
    monkeypatch.setenv("ENERGY_REPORT_HTML", str(tmp_path / "missing.html"))
    assert client.get("/report").status_code == 503


def test_irish_report_distinguishes_checked_zero_from_missing_measurements():
    path = next((Path(__file__).resolve().parents[1] / "data/real_diagnostics").glob("03_*.csv"))
    with path.open(encoding="utf-8-sig", newline="") as f:
        raw = {(r["车间编码"], r["日期"]): r for r in csv.DictReader(f)}
    excluded = {key for key, r in raw.items() if int(r["有效窗口数"]) == 0}
    measured = {key for key, r in raw.items() if key not in excluded and float(r["用电量_kWh"]) == 0}
    assert len(raw) == 1451 and len(excluded) == 68 and len(measured) == 28
    assert ("F25_PRS", "2025-01-01") in excluded
    assert ("F25_AUT", "2025-01-01") in measured
    report = industrial.build("REAL_FACTORY_25")
    points = {(row["code"], row["d"]): row["qty"] for row in report["energy_daily"]}
    assert points.keys() == raw.keys() - excluded
    assert all(points[key] == 0 for key in measured)
    issues = report["source_info"]["quality"]
    assert {(r["workshop_code"], r["date"]) for r in issues} == excluded
    assert all(r["observed"] == 0 and r["expected"] > 0 for r in issues)
    assert report["totals"]["observations"] == 1383
    assert report["totals"]["cost"] == 1830135.02
