"""Compatibility checks for standalone report rendering."""
import json
from pathlib import Path
import re

import pytest

from apps.report import renderer
from governance.semantic import browser
from apps.report import cli as make_report


def test_standalone_html_from_another_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = {"totals": {}, "label": '车间 "A" & B\\C\n用电\t<峰值>', "values": [0, None, True]}
    html = renderer.render(data)
    assert make_report.render(data) == html
    marker = "window.REPORT = /*__DATA__*/"
    assert html.count(marker) == 1
    payload = html.split(marker, 1)[1]
    decoded, end = json.JSONDecoder().raw_decode(payload)
    assert decoded == data
    assert payload[:end] == json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    assert not re.findall(r"/\*__\w+__\*/|<!--__\w+__-->", html.replace(marker, ""))
    assert "window.ENERGY_ANALYSIS_CONTRACT=" in html
    sources = Path(__file__).resolve().parents[1] / "apps" / "web"
    for asset in ("semantic_metrics.js", "report_layout.css", "report_layout.js",
                  "energy_scene.css", "energy_scene.js"):
        assert (sources / asset).read_text(encoding="utf-8") in html, asset


def test_semantic_json_escapes_tag_delimiter(monkeypatch):
    contract = {"label": "中文</script>"}
    monkeypatch.setattr(browser, "contract", lambda: contract)
    html = renderer.render({"totals": {}})
    tail = html.split("window.ENERGY_SEMANTIC_CONTRACT = ", 1)[1]
    value, end = json.JSONDecoder().raw_decode(tail)
    assert value == contract
    assert r"\u003c/script>" in tail[:end]


def test_missing_template_preserves_filename(tmp_path, monkeypatch):
    missing = tmp_path / "missing.html"
    monkeypatch.setattr(make_report, "TEMPLATE", str(missing))
    with pytest.raises(FileNotFoundError) as error:
        make_report.render({})
    assert Path(error.value.filename) == missing


@pytest.mark.parametrize("marker,error,message", [
    ("/*__DATA__*/", SystemExit, "缺少"),
    ("/*__END__*/", SystemExit, "缺少"),
    ("/*__SEMANTIC_ENGINE__*/", ValueError, "Semantic engine placeholder"),
    ("<!--__REPORT_LAYOUT_STYLES__-->", ValueError, "Report experience placeholder"),
])
def test_missing_marker(tmp_path, marker, error, message):
    template = tmp_path / "invalid.html"
    original = Path(renderer.DEFAULT_TEMPLATE).read_text(encoding="utf-8")
    template.write_text(original.replace(marker, ""), encoding="utf-8")
    with pytest.raises(error, match=message):
        renderer.render({}, template=template)
