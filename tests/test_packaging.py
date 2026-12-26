"""PR-02 packaging contract, also runnable before installing the project."""
from importlib import import_module
from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[1]
CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_build_metadata():
    build = CONFIG["build-system"]
    assert build["build-backend"] == "setuptools.build_meta"
    assert "setuptools>=68" in build["requires"]
    project = CONFIG["project"]
    assert project["name"] == "industrial-energy-analysis"
    assert project["requires-python"] == ">=3.12"
    assert project["version"]


def test_explicit_package_discovery():
    # A literal allowlist also rejects future data directories and globs.
    # Keep this check usable when setuptools exists only in build isolation.
    settings = CONFIG["tool"]["setuptools"]
    assert settings["py-modules"] == []
    find = settings["packages"]["find"]
    assert find["where"] == ["."]
    assert find["namespaces"] is True
    assert not find.get("exclude")
    assert set(find["include"]) == {
        "apps", "apps.api", "apps.api.repositories", "apps.api.routers", "apps.report",
        "domain", "domain.assets", "domain.energy", "src", "governance", "ml", "optimization", "streaming", "tools",
    }
    for package in find["include"]:
        assert any(ROOT.joinpath(*package.split(".")).glob("*.py")), package


def test_core_imports_resolve_to_project():
    for name in (
        "apps.report.renderer", "apps.report.assembler", "domain.energy.report_metrics",
        "src.api", "src.make_report", "governance.catalog",
        "ml.attribution_assistant", "optimization", "streaming.alert_outbox",
        "tools.start_diagnostics",
    ):
        module = import_module(name)
        assert Path(module.__file__).resolve().is_relative_to(ROOT), name
