"""Publish one verified simulated report and the allowlisted public views only."""
import json
from pathlib import Path

import pytest

from apps.report.renderer import render
from tools.export_plant_reports import export


def test_pages_export_binds_each_view_to_the_right_source(tmp_path):
    demo = tmp_path / "demo.html"
    demo.write_text(render({"totals": {}}), encoding="utf-8")
    (tmp_path / "feedback.sqlite3").write_bytes(b"NOT_PUBLIC")
    target = tmp_path / "pages"
    export(demo, target)
    expected = {
        "OPSD_DE": ("OPSD_DE", "baseline", 107),
        "OPSD_DE-auto": ("OPSD_DE", "auto", 98),
        "REAL_STEEL_KR": ("REAL_STEEL_KR", None, 25),
        "REAL_FACTORY_25": ("REAL_FACTORY_25", None, 57),
        "REAL_HYBRID_24": ("REAL_HYBRID_24", None, 15),
    }
    assert {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} == {
        "index.html", *(f"plants/{key}.html" for key in expected)}
    home = (target / "index.html").read_text(encoding="utf-8")
    assert '<option value="./index.html" selected>' in home and 'value="./opsd/"' in home
    for key, identity in expected.items():
        path = Path("plants") / f"{key}.html"
        assert f'value="./{path.as_posix()}"' in home
        html = (target / path).read_text(encoding="utf-8")
        assert f'value="../{path.as_posix()}" selected>' in html and 'value="../index.html"' in html
        data = json.JSONDecoder().raw_decode(html.split("window.REPORT = /*__DATA__*/", 1)[1])[0]
        source = data["source_info"]
        assert (data["scope"]["plant_id"], source["forecast"], source["anomalies"]) == identity
        assert source["doi"] and "NOT_PUBLIC" not in html
    with pytest.raises(FileExistsError):
        export(demo, target)


def test_unrecognized_home_is_not_published(tmp_path):
    demo = tmp_path / "not-a-report.html"
    demo.write_text("<html></html>", encoding="utf-8")
    target = tmp_path / "pages"
    with pytest.raises(ValueError, match="EnergyTrace"):
        export(demo, target)
    assert not target.exists()
