"""Bundle the verified demo and public industrial reports for static hosting."""
from __future__ import annotations

import argparse
from html import escape
from pathlib import Path

from apps.report.industrial import build
from apps.report.renderer import render

# Fixed destinations only. Never enumerate the input, output, or evidence directories.
REPORTS = {
    "OPSD_DE": "德国购电 · 四周基线",
    "OPSD_DE-auto": "德国购电 · 自动选模",
    "REAL_STEEL_KR": "韩国钢厂 · 2018",
    "REAL_FACTORY_25": "爱尔兰制造 · 2025",
    "REAL_HYBRID_24": "蒸汽研究 · 2024",
}
EDITION = '<span class="edition">工业能源分析工作台</span>'


def _navigation(html: str, current: str) -> str:
    if html.count(EDITION) != 1 or html.count("window.REPORT = /*__DATA__*/") != 1:
        raise ValueError("Expected one self-contained EnergyTrace report")
    prefix = "../" if current else "./"
    links = {"": ("index.html", "模拟工厂"),
             **{key: (f"plants/{key}.html", label) for key, label in REPORTS.items()},
             "replay": ("opsd/", "德国电表回放 ↗")}
    options = "".join(
        f'<option value="{prefix}{href}"{" selected" if key == current else ""}>{escape(label)}</option>'
        for key, (href, label) in links.items()
    )
    return html.replace(EDITION, f'<select id="published-reports" aria-label="切换报告或电表回放">{options}</select>')


def export(demo: Path, target: Path) -> None:
    """Build a new tree only after every report has passed its source and scope checks."""
    if target.exists():
        raise FileExistsError(target)
    pages = {"index.html": _navigation(demo.read_text(encoding="utf-8"), "")}
    for key in REPORTS:
        plant = key.removesuffix("-auto")
        policy = "auto" if key.endswith("-auto") else "baseline"
        payload = build(plant, policy)
        source = payload["source_info"]
        if payload["scope"]["plant_id"] != plant or not source["doi"] or not payload["energy_daily"]:
            raise ValueError(f"Missing public evidence for {key}")
        if plant == "OPSD_DE" and (source["forecast"] != policy or not payload["totals"]["priced"]):
            raise ValueError(f"Check forecast and reference price coverage for {key}")
        pages[f"plants/{key}.html"] = _navigation(render(payload), key)
    target.mkdir(parents=True, exist_ok=False)
    (target / "plants").mkdir()
    for name, html in pages.items():
        (target / name).write_text(html, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    export(args.demo, args.output_dir)
