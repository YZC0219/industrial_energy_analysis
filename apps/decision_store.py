"""Local decision ledger. Warehouse tables and diagnostic feedback are never written here."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from domain.energy.remediation import Conflict, advance


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Ledger:
    def __init__(self, path: Path, scope: str):
        self.path = path
        self.scope = scope

    @staticmethod
    def ensure_schema(db):
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS decision_tasks (
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, case_key TEXT NOT NULL,
            status TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL)""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS decision_once
            ON decision_tasks(scope, case_key) WHERE status <> 'cancelled'""")
        db.execute("""CREATE TABLE IF NOT EXISTS decision_events (
            task_id TEXT NOT NULL REFERENCES decision_tasks(id), revision INTEGER NOT NULL,
            recorded_at TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(task_id,revision))""")

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=8)
        try:
            db.row_factory = sqlite3.Row
            self.ensure_schema(db)
            with db:
                yield db
        finally:
            db.close()

    def list(self, *, summarize=None):
        if not self.path.is_file():
            return []
        with self.connection() as db:
            rows = db.execute("""
                SELECT t.*, e.payload AS latest
                FROM decision_tasks AS t
                JOIN decision_events AS e ON t.id=e.task_id AND t.revision=e.revision
                WHERE t.scope=? ORDER BY t.rowid DESC""", (self.scope,))
            items = []
            for row in rows:
                data = json.loads(row["payload"])
                detail = (summarize(data, json.loads(row["latest"])) if summarize else
                          {"incident": data["snapshot"]["incident"]})
                items.append({**{k: row[k] for k in ("id", "case_key", "status", "revision")},
                              **{k: data[k] for k in ("owner", "action", "due_date")}, **detail})
            return items

    def portfolio_rows(self, scopes):
        """Read current events across authorized meters from one SQLite snapshot."""
        if not self.path.is_file() or not scopes:
            return
        keys = ",".join("?" for _ in scopes)
        with self.connection() as db:
            rows = db.execute(f"""
                SELECT t.id, t.scope, t.status, t.payload, e.payload AS latest
                FROM decision_tasks AS t
                JOIN decision_events AS e ON t.id=e.task_id AND t.revision=e.revision
                WHERE t.scope IN ({keys}) ORDER BY t.rowid DESC""", tuple(scopes))
            for row in rows:
                yield (scopes[row["scope"]], row["id"], row["status"],
                       json.loads(row["payload"]), json.loads(row["latest"]))

    def _read(self, db, task_id):
        row = db.execute("SELECT * FROM decision_tasks WHERE scope=? AND id=?",
                         (self.scope, task_id)).fetchone()
        if not row:
            raise LookupError("当前数据源中没有这项任务")
        events = db.execute("""SELECT * FROM decision_events WHERE task_id=? ORDER BY revision""",
                            (task_id,))
        return {"id": task_id, "case_key": row["case_key"], "status": row["status"],
                "revision": row["revision"], **json.loads(row["payload"]),
                "events": [{"revision": e["revision"], "recorded_at": e["recorded_at"],
                            **json.loads(e["payload"])} for e in events]}

    def get(self, task_id):
        if not self.path.is_file():
            raise LookupError("当前数据源中没有这项任务")
        with self.connection() as db:
            db.execute("BEGIN")
            return self._read(db, task_id)

    @staticmethod
    def _record(db, task_id, revision, event):
        db.execute("INSERT INTO decision_events VALUES (?,?,?,?)",
                   (task_id, revision, datetime.now(timezone.utc).isoformat(), _encode(event)))

    @classmethod
    def create_in_tx(cls, db, scope: str, case_key: str, data: dict, actor: str, *,
                     duplicate_error: str = "同一车间、同一预警已有任务，请查看任务记录") -> str:
        task_id = uuid4().hex
        try:
            db.execute("INSERT INTO decision_tasks VALUES (?,?,?,'assigned',1,?)",
                       (task_id, scope, case_key, _encode(data)))
        except sqlite3.IntegrityError as exc:
            raise Conflict(duplicate_error) from exc
        cls._record(db, task_id, 1, {"operation": "assign", "actor": actor, "note": data["reason"]})
        return task_id

    def create(self, case_key, data, actor):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            task_id = self.create_in_tx(db, self.scope, case_key, data, actor)
            return self._read(db, task_id)

    def append(self, task_id, revision, event, *, review_day=None, review_days=()):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            task = self._read(db, task_id)
            status = advance(task, event["operation"], revision)
            claims = (review_day,) if review_day is not None else review_days
            if claims:
                # One observed day can support at most one savings claim on this meter.
                db.execute("""CREATE TABLE IF NOT EXISTS decision_review_days (
                    scope TEXT, day TEXT, task_id TEXT NOT NULL REFERENCES decision_tasks(id),
                    PRIMARY KEY(scope,day))""")
                try:
                    db.executemany("INSERT INTO decision_review_days VALUES (?,?,?)",
                                   [(self.scope, day, task_id) for day in claims])
                except sqlite3.IntegrityError as exc:
                    raise Conflict("review_day_used") from exc
            db.execute("UPDATE decision_tasks SET revision=?,status=? WHERE id=? AND scope=?",
                       (revision + 1, status, task_id, self.scope))
            self._record(db, task_id, revision + 1, event)
            return self._read(db, task_id)
