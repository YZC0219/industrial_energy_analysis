"""Offline integrity checks for the dated phase-four runtime archive."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BROWSER_FILES = (
    ("metabase_runtime_20260928.json", "metabase_browser_20260928.json",
     "metabase_dashboard_filtered_20260928.png", "metabase_drillthrough_20260928.png"),
    ("phase4_runtime_verification_20260928.json", "phase4_browser_verification_20260928.json",
     "phase4_browser_dashboard_20260928.png", "phase4_browser_drill_20260928.png"),
)


def test_phase4_api_and_browser_archive_agree(contract_record, phase1_archive) -> None:
    # The documentation and the original validation used two distinct captures.
    captures = BROWSER_FILES if phase1_archive else BROWSER_FILES[:1]
    for runtime_name, browser_name, *_ in captures:
        runtime = contract_record("metabase_runtime", f"bi/{runtime_name}")
        browser = contract_record("metabase_browser", f"bi/{browser_name}")
        _check_pair(runtime, browser)


def _check_pair(runtime, browser):
    assert runtime["result"] == browser["result"] == "pass"
    assert runtime["view_rows"] == 19006
    assert runtime["visible_tables"] == ["v_energy_enriched"]
    assert runtime["sample_filter"] == browser["filter"] == {
        "workshop_code": "W04", "date_from": "2025-01-01",
        "date_to": "2025-01-31", "rows": 93, "cost_yuan": "375635.34",
    }
    assert browser["drillthrough_rows"] == runtime["sample_filter"]["rows"]
    assert Decimal(runtime["metabase_cost_yuan"]) == Decimal(
        runtime["sample_filter"]["cost_yuan"]
    ) == Decimal(browser["api_verified_cost_yuan"])
    assert runtime["dashboard_cards_with_both_filters"] == 2
    assert runtime["native_sql_http_status"] == 403
    assert runtime["dashboard_edit_http_status"] == 403
    assert runtime["fact_table_read_denied"] is True
    assert runtime["mysql_write_denied"] is True

    api_time = datetime.fromisoformat(runtime["checked_at_utc"])
    browser_time = datetime.fromisoformat(browser["checked_at_utc"])
    assert timedelta(0) <= browser_time - api_time <= timedelta(hours=1)


def _check_png(path):
    assert path.is_file() and path.stat().st_size > 10000, path.name
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", path.name


def test_phase4_archive_screenshots_are_real_pngs(phase1_archive, tmp_path) -> None:
    if phase1_archive is None:
        # Exercise the verifier with a known PNG and two corrupt files. These
        # inputs are format tests only and make no claims about a BI session.
        _check_png(ROOT / "docs/assets/energytrace-icon.png")
        damaged = tmp_path / "broken.png"
        for content in (b"not a PNG" * 2000, b"\x89PNG\r\n\x1a\n"):
            damaged.write_bytes(content)
            with pytest.raises(AssertionError, match="broken.png"):
                _check_png(damaged)
        return
    directory = phase1_archive / "bi"
    for _, report, dashboard, drill in BROWSER_FILES:
        browser = json.loads((directory / report).read_text(encoding="utf-8"))
        assert (browser["screenshot"], browser["drill_screenshot"]) == (dashboard, drill)
        for name in (dashboard, drill):
            _check_png(directory / name)


def _check_tracked(directory, tracked):
    for group in BROWSER_FILES:
        for name in group:
            assert name in tracked, f"{name} is not tracked by git"
            assert (directory / name).is_file(), f"{name} missing from disk"


def test_phase4_document_evidence_is_tracked_by_git(phase1_archive, tmp_path) -> None:
    if phase1_archive is None:
        # The old index-only check succeeded even in an empty directory.
        names = {name for group in BROWSER_FILES for name in group}
        with pytest.raises(AssertionError, match="missing from disk"):
            _check_tracked(tmp_path, names)
        with pytest.raises(AssertionError, match="not tracked"):
            _check_tracked(tmp_path, set())
        return
    directory = phase1_archive / "bi"
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "."], cwd=directory
    ).decode("utf-8").split("\0")
    _check_tracked(directory, set(tracked))
