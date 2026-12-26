"""Separate connections simulate operators saving the same record at the same time."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest

from apps.decision_store import Ledger
from domain.energy.remediation import Conflict


def assignment():
    return {"snapshot": {"incident": {"workshop_code": "W05"}}, "reason": "核对",
            "owner": "李", "action": "检查", "due_date": "2031-06-01"}


def test_concurrent_assignment_and_state_transitions_are_serialized(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    store = Ledger(path, "site a")

    def attempt(index):
        try:
            return Ledger(path, "site a").create("same", assignment(), f"operator {index}")
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        created = [t for t in pool.map(attempt, range(4)) if t]
    assert len(created) == 1
    task_id = created[0]["id"]

    def start(index):
        try:
            return Ledger(path, "site a").append(task_id, 1, {"operation": "start", "actor": str(index)})
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(bool(t) for t in pool.map(start, range(4))) == 1
    saved = store.get(task_id)
    assert saved["status"] == "in_progress"
    assert [e["revision"] for e in saved["events"]] == [1, 2]
    assert len(store.list()) == 1


def test_ledger_isolated_by_site_and_cancel_preserves_history(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    a, b = Ledger(path, "1"), Ledger(path, "2")
    task_id = a.create("x", assignment(), "韩")["id"]
    assert not b.list()
    with pytest.raises(LookupError):
        b.get(task_id)
    with pytest.raises(LookupError):
        b.append(task_id, 1, {"operation": "start"})
    b.create("x", assignment(), "李")
    a.append(task_id, 1, {"operation": "cancel", "actor": "韩", "note": "检测误报"})
    with pytest.raises(Conflict):
        a.append(task_id, 2, {"operation": "start"})
    a.create("x", assignment(), "韩")
    assert [r["status"] for r in a.list()] == ["assigned", "cancelled"]
    assert len(b.list()) == 1


def test_failure_during_audit_insert_rolls_back_state(tmp_path):
    store = Ledger(tmp_path / "test.sqlite3", "scope")
    task_id = store.create("x", assignment(), "李")["id"]
    with store.connection() as db:
        db.execute("""CREATE TRIGGER test_block BEFORE INSERT ON decision_events
                   BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        store.append(task_id, 1, {"operation": "start"})
    result = store.get(task_id)
    assert result["status"] == "assigned" and result["revision"] == 1
    assert len(result["events"]) == 1
