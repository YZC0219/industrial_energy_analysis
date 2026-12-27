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
