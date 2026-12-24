"""Regenerate the root pip inputs from pyproject.toml using only the stdlib."""
from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[1]


def render(project):
    extras = project["optional-dependencies"]
    # Airflow copies only requirements.txt. Keep it standalone, including pytest
    # for legacy CI. Only the historical deep entry includes the base file.
    entries = {"requirements.txt": project["dependencies"] + extras["dev"]}
    for group in ("extensions", "asset", "itac", "ui", "deep"):
        prefix = ["-r requirements.txt"] if group == "deep" else []
        entries[f"requirements-{group}.txt"] = prefix + extras[group]
    header = "# Generated from pyproject.toml by python tests/export_requirements.py\n"
    return {name: header + "\n".join(lines) + "\n" for name, lines in entries.items()}


if __name__ == "__main__":
    with (ROOT / "pyproject.toml").open("rb") as source:
        project = tomllib.load(source)["project"]
    for name, text in render(project).items():
        (ROOT / name).write_text(text, encoding="utf-8", newline="\n")
