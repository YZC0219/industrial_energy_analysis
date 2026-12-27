"""Publish only the public, read-only view and its three pinned datasets."""
import argparse
import json
from pathlib import Path
import shutil

from apps.opsd import site_json

UI = Path(__file__).resolve().parents[1] / "apps/web/decision_ui"
ASSETS = (
    "boot.js", "locale.js", "curves.js", "electricity.js", "evidence.js",
    "model_review.js", "electricity.css", "workspace.css", "mark.svg",
)


def export(target: Path) -> None:
    records = {site: site_json(site) for site in ("industrial1", "industrial2", "industrial3")}
    if not all(json.loads(raw)["context_available"] for raw in records.values()):
        raise ValueError("Check OPSD channel file before publishing")
    target.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(UI / "public.html", target / "index.html")
    for filename in ASSETS:
        shutil.copyfile(UI / filename, target / filename)
    for site, raw in records.items():
        (target / f"{site}.json").write_bytes(raw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    export(parser.parse_args().output_dir)
