"""Exercise real CLI parsers without starting services or loading databases."""
import importlib
from pathlib import Path
import re
import subprocess
import sys

import pytest
from fastapi import FastAPI


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("command,options", [
    ("pipelines/ingestion/generate_data.py", "--since-updated-at --out"),
    ("pipelines/cleaning/clean_data.py", "--batch-since --batch-until --batch-all --batch-out"),
    ("pipelines/warehouse/import_mysql.py", "--host --port --user --password --db --init --run-analysis "
                            "--truncate --full --incremental --batch-dir"),
    ("apps/report/cli.py", "--input-dir --output"),
    ("src/make_report.py", "--input-dir --output"),
    ("src/clean_data.py", "--batch-since --batch-until --batch-all --batch-out"),
    ("src/import_mysql.py", "--host --port --user --password --db --init --run-analysis --full"),
    ("src/generate_data.py", "--since-updated-at --out"),
    ("-m tools.start_diagnostics", "--env-file --mode --port"),
])
def test_cli_help(command, options):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", *command.split(), "--help"],
        cwd=ROOT, capture_output=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stderr
    flags = set(re.findall(r"--[a-z][a-z-]*", result.stdout))
    assert set(options.split()) | {"--help"} <= flags


def test_legacy_imports():
    from apps.api.app import app
    from uvicorn.importer import import_from_string

    assert isinstance(app, FastAPI)
    assert import_from_string("apps.api.app:app") is app
    for mod in (
        "pipelines.ingestion.generate_data",
        "pipelines.cleaning.clean_data",
        "pipelines.warehouse.import_mysql",
        "apps.report.cli",
    ):
        assert callable(importlib.import_module(mod).main)
    report = importlib.import_module("apps.report.cli")
    for function in ("read", "build", "render", "main"):
        assert callable(getattr(report, function))
    assert Path(report.TARGET) == ROOT / "output" / "report.html"


@pytest.mark.parametrize("old,new", [
    ("src.api", "apps.api.app"),
    ("src.make_report", "apps.report.cli"),
    ("src.clean_data", "pipelines.cleaning.clean_data"),
    ("src.import_mysql", "pipelines.warehouse.import_mysql"),
    ("src.generate_data", "pipelines.ingestion.generate_data"),
    ("src.diagnostics", "apps.diagnostics.service"),
    ("src.document_store", "apps.diagnostics.document_store"),
    ("src.pipeline_dashboard", "apps.diagnostics.pipeline_dashboard"),
    ("src.real_plant_diagnostics", "apps.diagnostics.real_plant"),
])
def test_old_modules_share_state(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


def test_legacy_server_and_report_globals(monkeypatch):
    from uvicorn.importer import import_from_string
    from src import make_report
    from apps.report import cli

    assert import_from_string("src.api:app") is import_from_string("apps.api.app:app")
    monkeypatch.setattr(make_report, "OUT_DIR", str(ROOT / "tests/baseline"))
    assert cli.OUT_DIR == make_report.OUT_DIR
    assert float(make_report.read(make_report.Q["totals"])[0]["综合能耗_tce"]) == 63759.63


def test_shortcuts_delegate_to_one_implementation():
    for path in (ROOT / "tools/launchers").glob("*.cmd"):
        shortcut = (ROOT / path.name).read_text(encoding="utf-8")
        assert path.name in shortcut and "%*" in shortcut
    for path in (ROOT / "configs").glob("requirements*.txt"):
        assert (ROOT / path.name).read_text().strip() == "-r configs/" + path.name
