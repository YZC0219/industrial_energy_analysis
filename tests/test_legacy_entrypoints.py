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
    ("src/generate_data.py", "--since-updated-at --out"),
    ("src/clean_data.py", "--batch-since --batch-until --batch-all --batch-out"),
    ("src/import_mysql.py", "--host --port --user --password --db --init --run-analysis "
                            "--truncate --full --incremental --batch-dir"),
    ("src/make_report.py", "--input-dir --output"),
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
    from src.api import app
    from uvicorn.importer import import_from_string

    assert isinstance(app, FastAPI)
    assert import_from_string("src.api:app") is app
    for name in ("generate_data", "clean_data", "import_mysql", "make_report"):
        assert callable(importlib.import_module(f"src.{name}").main)
    for name in ("make_report", "src.make_report"):
        report = importlib.import_module(name)
        for function in ("read", "build", "render", "main"):
            assert callable(getattr(report, function))
        assert Path(report.TARGET) == ROOT / "output" / "report.html"
