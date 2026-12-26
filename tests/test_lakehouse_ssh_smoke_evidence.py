"""Check the report writer offline and the original SSH record on explicit replay."""

import json
import re
import sys

import pytest

from tools import run_remote_lakehouse


def test_pinned_ssh_adapter_smoke_report_is_non_secret_and_successful(tmp_path, monkeypatch, phase1_archive):
    if phase1_archive is None:
        path = tmp_path / "result.json"
        host, user = "test.invalid", "tester"
        monkeypatch.setenv("LAKEHOUSE_SSH_HOST", host)
        monkeypatch.setenv("LAKEHOUSE_SSH_USER", user)
        monkeypatch.setattr(sys, "argv", ["probe", "--command", "password", "--report", str(path)])
        monkeypatch.setattr(run_remote_lakehouse, "run", lambda command, source: 0)
        monkeypatch.setattr(run_remote_lakehouse, "checkout_sha", lambda: "a" * 40)
        with pytest.raises(SystemExit) as exc:
            run_remote_lakehouse.main()
        assert exc.value.code == 0
    else:
        path = phase1_archive / "warehouse/lakehouse_ssh_smoke_20260927.json"
        host, user = "192.168.21.131", "yzc"
    raw = path.read_text(encoding="utf-8")
    report = json.loads(raw)
    assert report["success"] is True
    assert report["exit_code"] == 0
    assert report["ssh_host"] == host
    assert report["ssh_user"] == user
    assert re.fullmatch(r"[0-9a-f]{40}", report["expected_sha"])
    assert "password" not in raw.lower()
