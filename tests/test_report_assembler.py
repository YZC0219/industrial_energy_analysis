"""Assembly seams and the plain Python import path outside pytest."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from apps.report import assembler
from apps.report import cli as make_report


def test_legacy_build_passes_current_inputs(monkeypatch):
    sentinel = {"totals": {}}
    read = object()
    monkeypatch.setattr(make_report, "read", read)

    def assemble(*args):
        assert args == (read, make_report.Q, make_report._recent_evidence,
                        make_report._clean_volumes)
        return sentinel

    monkeypatch.setattr(assembler, "assemble", assemble)
    assert make_report.build() is sentinel


def test_missing_first_query_stops_assembly():
    def missing(name):
        assert name == "first.csv"
        raise SystemExit("missing input")

    with pytest.raises(SystemExit, match="missing input"):
        assembler.assemble(missing, {"totals": "first.csv"}, pytest.fail, pytest.fail)


def test_build_from_repo_root_without_src_on_pythonpath():
    # tests/conftest.py puts src on sys.path in the pytest process.
    subprocess.run(
        [sys.executable, "-c", """
from apps.report import cli as make_report
make_report.OUT_DIR = 'tests/baseline'
data = make_report.build()
assert data['totals']['tce'] == 63759.63
assert data['en_meta']
assert list(data)[-1] == 'derived'
"""],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "PYTHONPATH": "", "ENERGY_DATA_BACKEND": "csv"},
        check=True, timeout=120,
    )
