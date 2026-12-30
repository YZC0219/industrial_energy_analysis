"""Local SQLite approval ledger for cross-plant energy investment portfolio proposals.

Stores tamper-checked portfolio snapshots (verified against SHA-256 portfolio_token),
optimistic concurrency revisions, and append-only approval audit events.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from apps import decisions, opsd_portfolio_plan
from domain.energy.remediation import Conflict

TRANSITIONS = {
    ("proposed", "approve"): "approved",
    ("proposed", "reject"): "rejected",
    ("proposed", "withdraw"): "withdrawn",
    ("approved", "withdraw"): "withdrawn",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _scope() -> str:
    return decisions.fingerprint([
        "opsd-portfolio-proposals-v1",
        "REAL_OPSD_DE",
        os.getenv("ENERGY_DECISIONS_SITE", ""),
    ])


class PortfolioLedger:
    def __init__(self, path: Path, scope: str):
        self.path = path
        self.scope = scope

    @contextmanager
    def connection(self, *, write: bool = False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS portfolio_proposals (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                status TEXT NOT NULL,
                revision INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                payload TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS portfolio_proposal_events (
                proposal_id TEXT NOT NULL REFERENCES portfolio_proposals(id),
                revision INTEGER NOT NULL,
                recorded_at TEXT NOT NULL,
                payload TEXT NOT NULL,
                PRIMARY KEY (proposal_id, revision)
            )""")
            try:
                yield db
                if write:
                    db.execute("COMMIT")
            except Exception:
                if write:
                    db.execute("ROLLBACK")
                raise
        finally:
            db.close()

    def list(self) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.connection() as db:
            rows = db.execute(
                "SELECT id, status, revision, created_at, updated_at, payload "
                "FROM portfolio_proposals WHERE scope=? ORDER BY rowid DESC",
                (self.scope,),
            ).fetchall()
        items = []
        for row in rows:
            data = json.loads(row["payload"])
            snap = data["snapshot"]
            s = snap["summary"]
            items.append({
                "id": row["id"],
                "title": data["title"],
                "actor": data["actor"],
                "status": row["status"],
                "revision": row["revision"],
                "source": snap["source"],
                "date_utc": snap.get("date_utc"),
                "portfolio_token": snap["portfolio_token"],
                "selected_count": s["selected_count"],
                "total_upfront_yuan": s["total_upfront_yuan"],
                "total_net_yuan": s["total_net_yuan"],
                "total_staff": s["total_staff"],
                "total_risk_hours": s["total_risk_hours"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            })
        return items

    def get(self, proposal_id: str) -> dict:
        if not self.path.is_file():
            raise LookupError("proposal_not_found")
        with self.connection() as db:
            row = db.execute(
                "SELECT id, status, revision, created_at, updated_at, payload "
                "FROM portfolio_proposals WHERE id=? AND scope=?",
                (proposal_id, self.scope),
            ).fetchone()
            if not row:
                raise LookupError("proposal_not_found")
            ev_rows = db.execute(
                "SELECT revision, recorded_at, payload "
                "FROM portfolio_proposal_events WHERE proposal_id=? ORDER BY revision ASC",
                (proposal_id,),
            ).fetchall()
        data = json.loads(row["payload"])
        events = [
            {"revision": e["revision"], "recorded_at": e["recorded_at"], **json.loads(e["payload"])}
            for e in ev_rows
        ]
        return {
            "id": row["id"],
            "title": data["title"],
            "actor": data["actor"],
            "rationale": data["rationale"],
            "status": row["status"],
            "revision": row["revision"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "snapshot": data["snapshot"],
            "events": events,
        }

    def create(self, *, title: str, actor: str, rationale: str, snapshot: dict) -> dict:
        proposal_id = uuid4().hex[:12]
        stamp = _now()
        payload = {"title": title, "actor": actor, "rationale": rationale, "snapshot": snapshot}
        event = {"operation": "submit", "actor": actor, "note": rationale, "status": "proposed"}
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO portfolio_proposals(id, scope, status, revision, created_at, updated_at, payload) "
                "VALUES(?,?,?,?,?,?,?)",
                (proposal_id, self.scope, "proposed", 1, stamp, stamp, _encode(payload)),
            )
            db.execute(
                "INSERT INTO portfolio_proposal_events(proposal_id, revision, recorded_at, payload) "
                "VALUES(?,?,?,?)",
                (proposal_id, 1, stamp, _encode(event)),
            )
        return self.get(proposal_id)

    def transition(self, proposal_id: str, *, operation: str, revision: int, actor: str, note: str) -> dict:
        if not self.path.is_file():
            raise LookupError("proposal_not_found")
        stamp = _now()
        with self.connection(write=True) as db:
            row = db.execute(
                "SELECT status, revision FROM portfolio_proposals WHERE id=? AND scope=?",
                (proposal_id, self.scope),
            ).fetchone()
            if not row:
                raise LookupError("proposal_not_found")
            if row["revision"] != revision:
                raise Conflict("stale_revision")
            next_status = TRANSITIONS.get((row["status"], operation))
            if not next_status:
                raise Conflict("invalid_transition")
            next_rev = revision + 1
            event = {"operation": operation, "actor": actor, "note": note, "status": next_status}
            db.execute(
                "UPDATE portfolio_proposals SET status=?, revision=?, updated_at=? WHERE id=? AND scope=?",
                (next_status, next_rev, stamp, proposal_id, self.scope),
            )
            db.execute(
                "INSERT INTO portfolio_proposal_events(proposal_id, revision, recorded_at, payload) "
                "VALUES(?,?,?,?)",
                (proposal_id, next_rev, stamp, _encode(event)),
            )
        return self.get(proposal_id)


def store() -> PortfolioLedger:
    return PortfolioLedger(decisions.ledger().path, _scope())


def submit_proposal(body: dict, actor: str) -> dict:
    """Recompute the portfolio from request, verify SHA-256 portfolio_token, and persist."""
    req = body["request"]
    if req.get("source", "opsd") == "custom":
        if not req.get("projects"):
            raise ValueError("missing_projects")
        if req.get("max_risk_hours") is None:
            if req.get("max_review_hours") is None:
                raise ValueError("missing_max_risk_hours")
            req = {**req, "max_risk_hours": req["max_review_hours"]}
        fresh = opsd_portfolio_plan.optimize_custom(req)
    else:
        if req.get("projects") is not None:
            raise ValueError("unexpected_projects")
        if req.get("sites") is not None and len(set(req["sites"])) != len(req["sites"]):
            raise ValueError("duplicate_site")
        fresh = opsd_portfolio_plan.optimize_opsd(req)

    if fresh["portfolio_token"] != body["portfolio_token"]:
        raise Conflict("changed_portfolio")
    if fresh["summary"]["selected_count"] < 1:
        raise Conflict("empty_portfolio")
    return store().create(
        title=body["title"],
        actor=actor,
        rationale=body["rationale"],
        snapshot=fresh,
    )
