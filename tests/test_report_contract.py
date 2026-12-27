"""Freeze the CSV baseline and the payload actually delivered to the browser."""
import json
import re
from pathlib import Path

from apps.report import cli as make_report


BASELINE = Path(__file__).parent / "baseline"


def _normalize(value):
    """Ignore only run metadata, preserving business dates and numeric precision."""
    if isinstance(value, dict):
        return {
            key: "<run>" if key in {"generated_at", "source_path", "output_path"}
            else _normalize(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    return value


def _check_business_data(data):
    assert data["totals"] == {
        "days": 731, "tce": 63759.63, "tce_ex": 46400.52,
        "cost": 215364002.57, "co2": 156783.46,
    }
    expected = {
        "utility_ratio": 72.8, "us_pts": 5117, "us_total": 258,
        "bl_fixed": 258, "bl_base": 59, "bl_both": 35,
        "cs_days": 79, "cs_segs": 12,
    }
    assert {key: data["derived"][key] for key in expected} == expected
    sizes = {
        "workshops": 8, "energy_mix": 6, "alerts": 5, "temp_bins": 5,
        "standby": 4, "unit_series": 7, "baseline": 7, "cusum": 7,
        "ws_daily": 5848, "energy_daily": 19006,
    }
    for key, count in sizes.items():
        assert isinstance(data[key], list) and len(data[key]) == count, key
    assert [row["ym"] for row in data["monthly"]] == [
        f"{year}-{month:02d}" for year in (2024, 2025) for month in range(1, 13)
    ]
    for row in data["workshops"]:
        assert {"code", "name", "process", "utility", "tce", "cost", "co2"} <= row.keys()
    assert len({row["code"] for row in data["workshops"]}) == 8


def test_report_html_and_business_contract(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setattr(make_report, "OUT_DIR", str(BASELINE))
    data = make_report.build()
    _check_business_data(data)
    expected = _normalize(data)
    html = make_report.render(data)
    marker = "window.REPORT = /*__DATA__*/"
    assert html.count(marker) == 1
    tail = html.split(marker, 1)[1].lstrip()
    payload, end = json.JSONDecoder().raw_decode(tail)
    assert tail[end:].lstrip().startswith(";")
    assert _normalize(payload) == expected
    assert not re.findall(r"/\*__\w+__\*/|<!--__\w+__-->", html.replace(marker, ""))
    for name in ("ENERGY_SEMANTIC_CONTRACT", "ENERGY_ANALYSIS_CONTRACT"):
        matches = re.split(rf"window\.{name}\s*=\s*", html)
        assert len(matches) == 2
        contract, _ = json.JSONDecoder().raw_decode(matches[1])
        assert isinstance(contract, dict) and contract
