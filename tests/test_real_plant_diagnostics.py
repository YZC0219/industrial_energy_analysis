"""End-to-end tests for real industrial plant diagnostics, unified OPSD source, and dynamic reports."""
import csv
import json
import statistics
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps import opsd
from apps.platform import app as platform_app
from apps.report import industrial
from apps.api.app import app
import apps.diagnostics.service as diag_mod
from apps.diagnostics.real_plant import REAL_DATA_DIR, get_real_bundle


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(Path(__file__).parent / "baseline"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_DB", str(tmp_path / "feedback.sqlite3"))
    monkeypatch.setenv("ENERGY_DIAGNOSTICS_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("LLM_API_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with TestClient(app) as session:
        yield session


def test_list_plants_and_default_p01_compatibility(client):
    res = client.get("/api/v1/diagnostics")
    assert res.status_code == 200
    data = res.json()
    assert data["plant_id"] == "P01"
    assert data["plant"]["is_real"] is False
    assert data["total"] == 55
    plant_ids = [p["plant_id"] for p in data["plants"]]
    assert plant_ids == ["OPSD_DE", "REAL_STEEL_KR", "REAL_FACTORY_25", "REAL_HYBRID_24", "P01"]
    assert all(p["incident_count"] > 0 for p in data["plants"])

    bad = client.get("/api/v1/diagnostics?plant_id=NO_SUCH_PLANT")
    assert bad.status_code == 422


def test_opsd_single_hourly_source_dual_forecast_and_missing_price_honesty(client):
    # Issue 1: Both forecast policies read from apps.opsd pinned hourly meters (107 vs 98).
    base_res = client.get("/api/v1/diagnostics?plant_id=OPSD_DE&forecast=baseline&limit=200")
    auto_res = client.get("/api/v1/diagnostics?plant_id=OPSD_DE&forecast=auto&limit=200")
    assert base_res.status_code == 200 and auto_res.status_code == 200
    base_body, auto_body = base_res.json(), auto_res.json()
    assert base_body["total"] == 107
    assert auto_body["total"] == 98
    assert base_body["plant"]["forecast"] == "baseline"
    assert auto_body["plant"]["forecast"] == "auto"

    # Independent check: report total kWh equals exact sum of valid UTC 24h OPSD days.
    sites = opsd.sites_json()
    expected_kwh = sum(
        float(day["actual_kwh"])
        for raw in sites.values()
        for day in json.loads(raw)["days"]
        if day.get("actual_kwh") is not None and day.get("hours") and len(day["hours"]) == 24
    )
    built = industrial.build("OPSD_DE", "auto")
    assert abs(built["energy_mix"][0]["qty"] - expected_kwh) < 1e-2
    assert built["source_info"]["forecast"] == "auto"
    assert built["source_info"]["anomalies"] == 98

    # Issue 2: Unpriced OPSD days must stay None (never silently counted as 0 yuan).
    assert built["totals"]["priced"] < built["totals"]["observations"]
    unpriced_rows = [r for r in built["ws_daily"] if r["cost"] is None]
    assert len(unpriced_rows) > 0
    unpriced_dates = {(r["code"], r["d"]) for r in unpriced_rows}
    unpriced_incident = next(
        it for it in base_body["items"] if (it["workshop_code"], it["event_date"]) in unpriced_dates
    )
    draft = client.post(f"/api/v1/diagnostics/{unpriced_incident['id']}/draft?plant_id=OPSD_DE")
    assert draft.status_code == 200
    assert "参考电价缺失" in draft.json()["reason"]
    assert "参考成本 0.00 元" not in draft.json()["reason"]


def test_european_steam_incomplete_13h_day_isolated_and_recomputed(client):
    # Issue 3: 2024-01-01 has only 13 sampled hours -> excluded into quality_issues, not Z-score baseline.
    res = client.get("/api/v1/diagnostics?plant_id=REAL_HYBRID_24&limit=100")
    assert res.status_code == 200
    body = res.json()
    issues = body["plant"]["quality_issues"]
    assert len(issues) == 1
    assert issues[0]["date"] == "2024-01-01"
    assert issues[0]["observed"] == 13.0 and issues[0]["expected"] == 24
    assert body["total"] == 15

    # Independent pure-Python recomputation from raw CSV verifies exact 15 anomalies.
    csv_path = REAL_DATA_DIR / "06_欧洲电热蒸汽系统_日度蒸汽与电价_2024闰年.csv"
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if float(r["小时数"]) == 24.0]
    assert len(rows) == 365
    daily_flags = set()
    for wk in ("0", "1"):
        grp = [(r["日期"], float(r["蒸汽需求_t"])) for r in rows if r["是否周末"] == wk]
        mu = statistics.fmean(v for _, v in grp)
        sd = statistics.pstdev(v for _, v in grp)
        for d, v in grp:
            if abs((v - mu) / sd) >= 2.0:
                daily_flags.add(d)
    by_ym = {}
    for r in rows:
        by_ym.setdefault(r["日期"][:7], []).append(float(r["蒸汽需求_t"]))
    months = sorted(ym for ym, vals in by_ym.items() if len(vals) >= 18)
    mom_flags = {
        f"{months[i]}-01"
        for i in range(1, len(months))
        if (sum(by_ym[months[i]]) - sum(by_ym[months[i - 1]])) / sum(by_ym[months[i - 1]]) * 100.0 > 25.0
    }
    assert len(daily_flags) + len(mom_flags) == 15
    assert {it["event_date"] for it in body["items"]} == daily_flags | mom_flags

    # Report shares the exact same quality_issues & valid records (365 days, excluding 2024-01-01).
    built = industrial.build("REAL_HYBRID_24")
    assert built["totals"]["days"] == 365
    assert "2024-01-01" not in {r["d"] for r in built["ws_daily"]}
    assert built["source_info"]["quality"][0]["date"] == "2024-01-01"


@pytest.mark.parametrize("plant_id,min_items", [
    ("OPSD_DE", 100),
    ("REAL_STEEL_KR", 15),
    ("REAL_FACTORY_25", 40),
    ("REAL_HYBRID_24", 15),
])
def test_real_plants_list_detail_ask_draft_and_feedback(client, plant_id, min_items):
    res = client.get(f"/api/v1/diagnostics?plant_id={plant_id}")
    assert res.status_code == 200
    body = res.json()
    assert body["plant_id"] == plant_id
    assert body["plant"]["is_real"] is True
    assert body["total"] >= min_items
    assert len(body["workshops"]) >= 1

    first = body["items"][0]
    assert first["plant_id"] == plant_id
    assert first["is_real"] is True

    # Detail works even without passing plant_id explicitly
    det = client.get(f"/api/v1/diagnostics/{first['id']}")
    assert det.status_code == 200
    dbody = det.json()
    assert dbody["incident"]["id"] == first["id"]
    assert len(dbody["evidence"]) >= 1
    assert len(dbody["trend"]) >= 1
    assert dbody["trend_meta"]["unit"] in ("kWh", "t")
    if plant_id == "OPSD_DE":
        assert dbody["hourly"] is not None and len(dbody["hourly"]["hours"]) == 24
    if plant_id == "REAL_FACTORY_25":
        assert len(dbody["meters"]) >= 1

    # Grounded local Q&A returns real evidence & refuses causal fault invention
    q_ev = client.post("/api/v1/diagnostics/ask", json={
        "question": "本次异常有哪些实测证据？",
        "incident_id": first["id"],
        "plant_id": plant_id,
        "prefer_local": True,
    })
    assert q_ev.status_code == 200
    assert q_ev.json()["insufficient_evidence"] is False
    assert len(q_ev.json()["claims"]) >= 1

    q_causal = client.post("/api/v1/diagnostics/ask", json={
        "question": "是不是压缩机电机轴承故障导致的？",
        "incident_id": first["id"],
        "plant_id": plant_id,
        "prefer_local": True,
    })
    assert q_causal.status_code == 200
    assert q_causal.json()["insufficient_evidence"] is True

    # Offline grounded feedback draft never auto-closes to resolved
    draft = client.post(f"/api/v1/diagnostics/{first['id']}/draft")
    assert draft.status_code == 200
    dr = draft.json()
    assert dr["suggested_status"] == "pending"
    assert first["event_date"][:7] in dr["reason"]
    assert "1." in dr["action"]

    # Feedback persists to SQLite and reflects in plant summary
    fb = client.post(f"/api/v1/diagnostics/{first['id']}/feedback", json={
        "status": "confirmed",
        "operator": "值班工程师",
        "reason": "已对照真实表计曲线确认异常偏高。",
        "action": "已安排班次核查。",
        "expected_revision": 0,
    })
    assert fb.status_code == 200
    assert fb.json()["history"][0]["status"] == "confirmed"

    after = client.get(f"/api/v1/diagnostics?plant_id={plant_id}").json()
    assert after["summary"]["confirmed"] == 1


def test_real_plant_online_draft_never_autocloses(client, monkeypatch):
    monkeypatch.setenv("LLM_API_URL", "https://example.invalid/v1/chat/completions")
    monkeypatch.setenv("LLM_MODEL", "mock-model")
    monkeypatch.setattr(diag_mod, "openai_compatible_llm", lambda prompt: {
        "suggested_status": "resolved",
        "reason": "实测购电量高于预测基线，待核实现场排产变化。",
        "action": "1. 核对表计原始读数；2. 核对峰值时段产线运行；3. 复核电价与气温影响。",
    })
    first = client.get("/api/v1/diagnostics?plant_id=OPSD_DE").json()["items"][0]
    res = client.post(f"/api/v1/diagnostics/{first['id']}/draft")
    assert res.status_code == 200
    assert res.json()["suggested_status"] == "pending"
    assert res.json()["mode"] == "configured_llm"


def test_dynamic_real_reports_and_platform_mount(client):
    # Issue 4: Dynamic reports replace stale pre-baked HTMLs while keeping 3D scene & embed rules.
    assert not (REAL_DATA_DIR / "reports").exists()
    paths = client.get("/openapi.json").json()["paths"]
    assert "/real-report/{plant_id}" not in paths
    for pid in ("OPSD_DE", "REAL_STEEL_KR", "REAL_FACTORY_25", "REAL_HYBRID_24"):
        res = client.get(f"/real-report/{pid}")
        assert res.status_code == 200
        assert "html.embed" in res.text
        assert 'id="dashboard"' in res.text
        assert "Offline isometric 3D energy twin" in res.text
        assert '"source_info":' in res.text
    auto_rpt = client.get("/real-report/OPSD_DE?forecast=auto")
    assert auto_rpt.status_code == 200 and '"forecast":"auto"' in auto_rpt.text
    assert client.get("/real-report/UNKNOWN").status_code == 404

    # Unified /opsd/ workspace works on both legacy apps.api.app and modular apps.platform.
    opsd_legacy = client.get("/opsd/")
    assert opsd_legacy.status_code == 200 and "__APPS__" not in opsd_legacy.text
    with TestClient(platform_app) as pclient:
        opsd_plat = pclient.get("/opsd/")
        assert opsd_plat.status_code == 200 and "__APPS__" not in opsd_plat.text
        assert pclient.get("/opsd/industrial1.json").status_code == 200
        assert pclient.get("/real-report/OPSD_DE").status_code == 200


def test_demo_report_override_serves_report_without_touching_baseline(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from apps.platform import _ensure_demo_report, app as platform_app

    empty_out = tmp_path / "empty_out"
    empty_out.mkdir()
    monkeypatch.setenv("ENERGY_OUTPUT_DIR", str(empty_out))
    monkeypatch.delenv("ENERGY_REPORT_HTML", raising=False)

    with TestClient(platform_app) as client:
        # Without report.html or ENERGY_REPORT_HTML, contract 503 is preserved.
        assert client.get("/report").status_code == 503

        built = _ensure_demo_report(tmp_path / "demo-report.html")
        assert built.is_file() and "63759.63" in built.read_text(encoding="utf-8")
        assert not (empty_out / "report.html").exists()

        monkeypatch.setenv("ENERGY_REPORT_HTML", str(built))
        ok = client.get("/report")
        assert ok.status_code == 200 and 'id="dashboard"' in ok.text
        assert client.get("/report?view=dash").status_code == 200
        apps_html = client.get("/applications").text
        assert "已生成" in apps_html
        assert 'href="/decisions"' in apps_html
        assert 'href="/decisions/docs"' in apps_html
        assert 'href="/docs"' in apps_html
