"""Check legacy pip inputs without installing any optional dependency."""
from pathlib import Path
import re
import tomllib

import pytest

from export_requirements import render


ROOT = Path(__file__).resolve().parents[1]
CONFIGS = ROOT / "configs"
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
EXTRAS = PROJECT["optional-dependencies"]


def _lines(name):
    return [
        line for line in (CONFIGS / name).read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]


def _names(requirements):
    return {re.match(r"[\w.-]+", item).group().lower() for item in requirements}


def test_generated_files_are_current():
    expected = render(PROJECT)
    assert set(expected) == {p.name for p in CONFIGS.glob("requirements*.txt")}
    for name, content in expected.items():
        assert (CONFIGS / name).read_text(encoding="utf-8") == content, (
            f"configs/{name} is stale. Run python tests/export_requirements.py"
        )


def test_base_remains_standalone_and_includes_legacy_test_runner():
    base = _lines("requirements.txt")
    assert base == PROJECT["dependencies"] + EXTRAS["dev"]
    assert all(not line.startswith(("-", ".")) for line in base)
    assert _names(EXTRAS["dev"]) == {"pytest"}
    assert {"pyyaml", "fastapi", "pymysql", "uvicorn"} <= _names(PROJECT["dependencies"])
    assert len(_names(base)) == len(base)
    assert "torch" not in _names(base)


@pytest.mark.parametrize("group,names", [
    ("extensions", {"scipy", "redis"}),
    ("asset", {"duckdb"}),
    ("itac", {"openpyxl"}),
    ("ui", {"playwright"}),
    ("deep", {"torch"}),
])
def test_optional_dependency_boundaries(group, names):
    assert _names(EXTRAS[group]) == names
    assert not names.intersection(_names(_lines("requirements.txt")))
    prefix = ["-r requirements.txt"] if group == "deep" else []
    assert _lines(f"requirements-{group}.txt") == prefix + EXTRAS[group]
