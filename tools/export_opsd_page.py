"""Publish only the public, read-only view and its three pinned datasets."""
import argparse
from pathlib import Path
import shutil

from apps.opsd import site_json

UI = Path(__file__).resolve().parents[1] / "apps/decision_ui"
ASSETS = (
    "boot.js", "locale.js", "curves.js", "electricity.js", "evidence.js",
    "electricity.css", "workspace.css", "mark.svg",
)


def export(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(UI / "public.html", target / "index.html")
    for filename in ASSETS:
        shutil.copyfile(UI / filename, target / filename)
    for site in ("industrial1", "industrial2", "industrial3"):
        (target / f"{site}.json").write_bytes(site_json(site))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    export(parser.parse_args().output_dir)
