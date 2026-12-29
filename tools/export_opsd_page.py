"""Publish only the public, read-only view and its pinned meter and scenario datasets."""
import argparse
import json
from pathlib import Path
import shutil

from apps.opsd import site_json
from apps.opsd_periods import public_json
from apps.opsd_plans import monthly_plans
from apps.opsd_priorities import public_month

UI = Path(__file__).resolve().parents[1] / "apps/web/decision_ui"
ASSETS = (
    "boot.js", "locale.js", "curves.js", "electricity.js", "evidence.js",
    "priority.js", "priority_view.js", "priority.css",
    "shift.js", "shift_view.js", "period_view.js", "shift.css", "model_review.js", "electricity.css", "workspace.css", "mark.svg",
)


def export(target: Path) -> None:
    records = {site: site_json(site) for site in ("industrial1", "industrial2", "industrial3")}
    if not all(json.loads(raw)["context_available"] for raw in records.values()):
        raise ValueError("Check OPSD channel file before publishing")
    plans = {site: monthly_plans(site) for site in records}
    reviews = {site: public_json(site) for site in records}
    target.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(UI / "public.html", target / "index.html")
    for filename in ASSETS:
        shutil.copyfile(UI / filename, target / filename)
    for site, raw in records.items():
        (target / f"{site}.json").write_bytes(raw)
        (target / f"{site}.reviews.json").write_bytes(reviews[site])
        for month, data in plans[site].items():
            (target / f"{site}.{month}.plans.json").write_bytes(data)
            (target / f"{site}.{month}.priorities.json").write_bytes(public_month(site, month))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    export(parser.parse_args().output_dir)
