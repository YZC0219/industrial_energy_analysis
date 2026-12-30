"""Local SQLite approval ledger for cross-plant energy investment portfolio proposals.

Stores tamper-checked portfolio snapshots (verified against SHA-256 portfolio_token),
optimistic concurrency revisions, and append-only approval audit events.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from apps import decisions, opsd_periods, opsd_plans, opsd_portfolio, opsd_portfolio_plan, opsd_tasks
from apps.decision_store import Ledger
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


def _check_plan(snapshot: dict) -> None:
    # Older approvals predate schedule-bound fingerprints. Read them as saved.
    if "schedule_mode" in snapshot.get("policy", {}) or "schedule" in snapshot:
        if opsd_portfolio_plan._portfolio_token(snapshot) != snapshot["portfolio_token"]:
            raise Conflict("changed_portfolio")


def _schedule_summary(snapshot: dict) -> dict:
    summary = snapshot["summary"]
    return {
        "schedule_mode": snapshot.get("policy", {}).get("schedule_mode", "parallel"),
        "peak_staff": summary.get("peak_staff", summary["total_staff"]),
        "completion_days": summary.get("completion_days", summary.get("max_lead_days")),
        "staff_days": summary.get("staff_days"),
        "risk_adjusted_utility_yuan": summary.get("risk_adjusted_utility_yuan"),
    }


def _work_window(item: dict) -> dict:
    if "start_day" not in item:
        return {}
    return {key: item[key] for key in ("start_day", "end_day", "staff")}


def replan_history(prop: dict) -> list[dict]:
    if [e["revision"] for e in prop["events"]] != list(range(1, prop["revision"] + 1)):
        raise Conflict("changed_replan")
    decisions_log = [e["operation"] for e in prop["events"] if e["operation"] != "replan"]
    expected = ["submit", "approve"] + (["dispatch"] if prop["status"] == "dispatched" else [])
    if decisions_log != expected:
        raise Conflict("changed_replan")
    history = [event for event in prop["events"] if event["operation"] == "replan"]
    for event in history:
        plan = event.get("plan") or {}
        if (plan.get("proposal_id") != prop["id"]
                or plan.get("portfolio_token") != prop["snapshot"]["portfolio_token"]
                or plan.get("revision") != event["revision"] - 1
                or decisions.fingerprint(plan) != event.get("plan_token")):
            raise Conflict("changed_replan")
    return history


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
                """SELECT p.*,
                    (SELECT COUNT(*) FROM portfolio_proposal_events e WHERE e.proposal_id=p.id
                        AND e.revision>=3 AND json_extract(e.payload,'$.operation')='replan') AS replan_count
                    FROM portfolio_proposals p WHERE p.scope=? ORDER BY p.rowid DESC""",
                (self.scope,),
            ).fetchall()
        items = []
        for row in rows:
            data = json.loads(row["payload"])
            snap = data["snapshot"]
            s = snap["summary"]
            disp = data.get("dispatch") or {}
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
                **_schedule_summary(snap),
                "total_risk_hours": s["total_risk_hours"],
                "dispatched": row["status"] == "dispatched",
                "replan_count": row["replan_count"],
                "dispatched_at": disp.get("dispatched_at"),
                "dispatch_kind": disp.get("kind"),
                "dispatch_window_days": disp.get("window_days"),
                "dispatched_task_count": len(disp.get("tasks") or []),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            })
        return items

    def get(self, proposal_id: str) -> dict:
        if not self.path.is_file():
            raise LookupError("proposal_not_found")
        with self.connection() as db:
            db.execute("BEGIN")
            return self.read_in_tx(db, proposal_id)

    def read_in_tx(self, db, proposal_id: str) -> dict:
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
            "dispatch": data.get("dispatch"),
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
                "SELECT status, revision, payload FROM portfolio_proposals WHERE id=? AND scope=?",
                (proposal_id, self.scope),
            ).fetchone()
            if not row:
                raise LookupError("proposal_not_found")
            if row["revision"] != revision:
                raise Conflict("stale_revision")
            next_status = TRANSITIONS.get((row["status"], operation))
            if not next_status:
                raise Conflict("invalid_transition")
            if operation == "approve":
                _check_plan(json.loads(row["payload"])["snapshot"])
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


def _sum_decimal(rows: list[dict], key: str) -> float | None:
    vals = [Decimal(str(r[key])) for r in rows if r.get(key) is not None]
    return float(sum(vals, Decimal("0"))) if vals else None


def _rate_pct(num: int, den: int) -> float | None:
    return round(100.0 * num / den, 2) if den > 0 else None


def dispatch_proposal(proposal_id: str, body: dict, actor: str) -> dict:
    """Atomically dispatch an approved OPSD portfolio proposal into per-site remediation tasks."""
    repo = store()
    prop = repo.get(proposal_id)
    expected_rev = body["revision"]
    if prop["revision"] != expected_rev:
        raise Conflict("stale_revision")
    if prop["status"] == "dispatched":
        raise Conflict("already_dispatched")
    if prop["status"] != "approved":
        raise Conflict("invalid_transition")

    snapshot = prop["snapshot"]
    _check_plan(snapshot)
    if snapshot.get("source") != "opsd":
        raise Conflict("custom_portfolio_not_dispatchable")
    selected = snapshot.get("selected") or []
    if not selected:
        raise Conflict("empty_portfolio")

    kind = body.get("kind", "replay")
    if kind != "replay":
        raise ValueError("unsupported_dispatch_kind")
    window_days = body.get("window_days", 7)
    if window_days not in (1, 7, 14, 28):
        raise ValueError("invalid_window_days")
    owner = body["owner"]
    note = body.get("note") or "按已批准跨厂投资组合一键下发各厂历史对比演练任务"
    date_utc = snapshot["date_utc"]
    mode = snapshot.get("mode", "auto")

    # Phase 1 (outside write lock): resolve every selected site's real OPSD scenario & baseline window.
    staged = []
    base_dates = []
    for item in selected:
        site = item.get("site")
        option_key = item.get("option_key")
        if site not in opsd_portfolio_plan.SITES or option_key not in opsd_plans.PRESETS:
            raise Conflict("unsupported_option_preset")
        limits = opsd_plans.PRESETS[option_key]
        scenario = {"date_utc": date_utc, "mode": mode, **asdict(limits)}
        plan_prop = opsd_tasks.proposal(site, scenario)
        pair = opsd_periods.pair(plan_prop, window_days) if window_days > 1 else opsd_plans.comparison_days(plan_prop)
        if window_days > 1 and not pair:
            raise Conflict("no_window")
        if not pair:
            raise Conflict("no_pair")
        base_dates.append(pair[0]["date_utc"])
        staged.append((site, item, option_key, scenario, plan_prop))

    if body.get("due_date") is not None:
        effective_due = str(body["due_date"])
        due_date_source = "entered"
    else:
        anchor = max([date_utc, *base_dates])
        effective_due = (date.fromisoformat(anchor) + timedelta(days=max(window_days, 7))).isoformat()
        due_date_source = "auto_replay_timeline"

    prepared = []
    history = replan_history(prop)
    current = {r["id"]: r["after"] for r in history[-1]["plan"]["items"]} if history else {}
    short_tok = snapshot["portfolio_token"][:12]
    for site, item, option_key, scenario, plan_prop in staged:
        title_text = item.get("title") or item["id"]
        task_body = {
            "scenario": scenario,
            "plan_token": plan_prop["plan_token"],
            "kind": kind,
            "window_days": window_days,
            "owner": owner,
            "due_date": effective_due,
            "action": f"[{prop['title']}] {title_text}"[:1200],
            "reason": f"{note}（组合指纹 {short_tok}）"[:1200],
        }
        portfolio_ref = {
            "proposal_id": proposal_id,
            "portfolio_token": snapshot["portfolio_token"],
            "item_id": item["id"],
            "option_key": option_key,
            **_work_window(item),
        }
        case_key, task_data = opsd_tasks.prepare_assignment(site, task_body, portfolio_ref=portfolio_ref)
        if history:
            task_data["execution_plan"] = current[item["id"]]
        prepared.append((site, item, option_key, case_key, task_data))

    # Phase 2 (single BEGIN IMMEDIATE transaction on shared SQLite database; zero nested write locks).
    stamp = _now()
    with repo.connection(write=True) as db:
        Ledger.ensure_schema(db)
        row = db.execute(
            "SELECT status, revision, payload FROM portfolio_proposals WHERE id=? AND scope=?",
            (proposal_id, repo.scope),
        ).fetchone()
        if not row:
            raise LookupError("proposal_not_found")
        if row["revision"] != expected_rev:
            raise Conflict("stale_revision")
        if row["status"] == "dispatched":
            raise Conflict("already_dispatched")
        if row["status"] != "approved":
            raise Conflict("invalid_transition")
        cur_payload = json.loads(row["payload"])
        cur_snap = cur_payload["snapshot"]
        if cur_snap.get("source") != "opsd":
            raise Conflict("custom_portfolio_not_dispatchable")
        _check_plan(cur_snap)
        if cur_snap.get("portfolio_token") != snapshot["portfolio_token"]:
            raise Conflict("changed_portfolio")

        if history and replan_history(repo.read_in_tx(db, proposal_id)) != history:
            raise Conflict("changed_replan")

        dispatched_tasks = []
        for site, item, option_key, case_key, task_data in prepared:
            site_scope = opsd_tasks.ledger(site).scope
            task_id = Ledger.create_in_tx(
                db, site_scope, case_key, task_data, actor, duplicate_error="already_assigned",
            )
            dispatched_tasks.append({
                "item_id": item["id"],
                "site": site,
                "option_key": option_key,
                "title": item.get("title") or item["id"],
                "title_en": item.get("title_en") or item.get("title") or item["id"],
                "task_id": task_id,
                "case_key": case_key,
                "kind": kind,
                "window_days": window_days,
                "baseline_date": task_data["snapshot"]["baseline"]["date_utc"],
                "expected_saving_yuan": item.get("saving_yuan"),
                "expected_net_yuan": item.get("net_yuan"),
                "expected_upfront_yuan": item.get("upfront_yuan"),
                **_work_window(item),
            })

        dispatch_block = {
            "version": "portfolio-dispatch-v1",
            "kind": kind,
            "window_days": window_days,
            "owner": owner,
            "due_date": effective_due,
            "due_date_source": due_date_source,
            "note": note,
            "actor": actor,
            "dispatched_at": stamp,
            "device_control": False,
            "tasks": dispatched_tasks,
        }
        new_payload = {**cur_payload, "dispatch": dispatch_block}
        next_rev = expected_rev + 1
        event = {
            "operation": "dispatch",
            "actor": actor,
            "note": note,
            "status": "dispatched",
            "kind": kind,
            "window_days": window_days,
            "task_count": len(dispatched_tasks),
        }
        db.execute(
            "UPDATE portfolio_proposals SET status=?, revision=?, updated_at=?, payload=? WHERE id=? AND scope=?",
            ("dispatched", next_rev, stamp, _encode(new_payload), proposal_id, repo.scope),
        )
        db.execute(
            "INSERT INTO portfolio_proposal_events(proposal_id, revision, recorded_at, payload) "
            "VALUES(?,?,?,?)",
            (proposal_id, next_rev, stamp, _encode(event)),
        )

    updated = repo.get(proposal_id)
    return {**updated, "device_control": False, "execution": execution_status(proposal_id)}


def execution_status(proposal_id: str) -> dict:
    """Read-only live execution progress linking a portfolio proposal to its site remediation tasks."""
    repo = store()
    prop = repo.get(proposal_id)
    snap = prop["snapshot"]
    summary = snap["summary"]
    dispatch = prop.get("dispatch") or {}
    links = dispatch.get("tasks") or []

    expected = {
        "is_estimate": True,
        "credited_to_portfolio_actuals": False,
        "runs": snap.get("runs"),
        "selected_count": summary["selected_count"],
        "total_upfront_yuan": summary["total_upfront_yuan"],
        "total_net_yuan": summary["total_net_yuan"],
        "total_staff": summary["total_staff"],
        "total_risk_hours": summary["total_risk_hours"],
        **_schedule_summary(snap),
    }

    task_rows: dict[str, sqlite3.Row] = {}
    if links and repo.path.is_file():
        task_ids = [item["task_id"] for item in links if item.get("task_id")]
        if task_ids:
            with repo.connection(write=False) as db:
                has_tasks = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='decision_tasks'"
                ).fetchone()
                if has_tasks:
                    placeholders = ",".join("?" for _ in task_ids)
                    rows = db.execute(
                        f"""
                        SELECT t.id, t.scope, t.case_key, t.status, t.revision, t.payload, e.payload AS latest
                        FROM decision_tasks AS t
                        LEFT JOIN decision_events AS e
                          ON e.task_id = t.id AND e.revision = t.revision
                        WHERE t.id IN ({placeholders})
                        """,
                        tuple(task_ids),
                    ).fetchall()
                    task_rows = {r["id"]: r for r in rows}

    counts = {
        "assigned": 0, "in_progress": 0, "implemented": 0,
        "reviewed": 0, "cancelled": 0, "missing": 0, "mismatch": 0,
    }
    replay_items: list[dict] = []
    field_task_count = 0
    verified_field_rows: list[dict] = []
    verified_field_task_ids: set[str] = set()
    items_out: list[dict] = []

    if not links:
        for sel in snap.get("selected") or []:
            items_out.append({
                "item_id": sel["id"],
                "site": sel["site"],
                "option_key": sel.get("option_key"),
                "title": sel.get("title") or sel["id"],
                "title_en": sel.get("title_en") or sel.get("title") or sel["id"],
                "tracking_stage": "not_dispatched",
                "task_id": None,
                "task_status": None,
                "kind": None,
                "window_days": None,
                "owner": None,
                "due_date": None,
                **_work_window(sel),
                "expected_net_yuan": sel.get("net_yuan"),
                "expected_saving_yuan": sel.get("saving_yuan"),
                "replay_outcome": None,
                "verified_outcome": None,
            })
    else:
        for link in links:
            site = link["site"]
            task_id = link["task_id"]
            row = task_rows.get(task_id)
            base_item = {
                "item_id": link["item_id"],
                "site": site,
                "option_key": link.get("option_key"),
                "title": link.get("title") or link["item_id"],
                "title_en": link.get("title_en") or link.get("title") or link["item_id"],
                "task_id": task_id,
                "kind": link.get("kind"),
                "window_days": link.get("window_days"),
                "baseline_date": link.get("baseline_date"),
                **_work_window(link),
                "expected_net_yuan": link.get("expected_net_yuan"),
                "expected_saving_yuan": link.get("expected_saving_yuan"),
                "replay_outcome": None,
                "verified_outcome": None,
            }
            if not row or row["latest"] is None:
                counts["missing"] += 1
                items_out.append({
                    **base_item,
                    "tracking_stage": "missing",
                    "task_status": None,
                    "owner": dispatch.get("owner"),
                    "due_date": dispatch.get("due_date"),
                })
                continue

            task_data = json.loads(row["payload"])
            latest = json.loads(row["latest"])
            expected_scope = opsd_tasks.ledger(site).scope
            plan_site = (task_data.get("snapshot") or {}).get("plan", {}).get("site")
            ref = task_data.get("portfolio_ref") or {}
            if (row["scope"] != expected_scope or row["case_key"] != link.get("case_key")
                    or plan_site != site or ref.get("proposal_id") != proposal_id
                    or ref.get("item_id") != link["item_id"]
                    or ref.get("portfolio_token") != snap["portfolio_token"]
                    or _work_window(ref) != _work_window(link)):
                counts["mismatch"] += 1
                items_out.append({
                    **base_item,
                    "tracking_stage": "mismatch",
                    "task_status": None,
                    "owner": None,
                    "due_date": None,
                })
                continue

            status = row["status"]
            task_kind = task_data.get("kind")
            if status in counts:
                counts[status] += 1
            review = latest.get("review") or {}
            replay_outcome = None
            verified_outcome = None

            if task_kind == "replay" and status == "reviewed":
                if "daily" in review:
                    replay_outcome = {
                        "is_actual": False,
                        "credited_to_portfolio_actuals": False,
                        "window_days": review.get("window_days", task_data.get("window_days", 1)),
                        "constant_price_difference_yuan": None,
                        "adjusted_difference_yuan": review.get("adjusted_difference_yuan"),
                        "bill_difference_yuan": review.get("bill_difference_yuan"),
                        "difference_kwh": review.get("adjusted_difference_kwh"),
                        "raw_difference_kwh": review.get("raw_difference_kwh"),
                        "issues": list(review.get("issues") or []),
                    }
                else:
                    replay_outcome = {
                        "is_actual": False,
                        "credited_to_portfolio_actuals": False,
                        "window_days": 1,
                        "constant_price_difference_yuan": review.get("constant_price_difference_yuan"),
                        "adjusted_difference_yuan": None,
                        "bill_difference_yuan": review.get("bill_difference_yuan"),
                        "difference_kwh": review.get("difference_kwh"),
                        "raw_difference_kwh": review.get("difference_kwh"),
                        "issues": list(review.get("issues") or []),
                    }
                replay_items.append(replay_outcome)
            elif task_kind == "field":
                field_task_count += 1
                obs = opsd_portfolio.verified_field_observations(task_id, site, status, task_data, latest)
                if obs:
                    verified_field_task_ids.add(task_id)
                    verified_field_rows.extend(obs)
                    verified_outcome = {
                        "is_actual": True,
                        "credited_to_portfolio_actuals": True,
                        "comparable": True,
                        "meter_days": len(obs),
                        "actual_saving_yuan": _sum_decimal(obs, "actual_saving_yuan"),
                        "actual_saved_kwh": _sum_decimal(obs, "actual_saved_kwh"),
                    }

            items_out.append({
                **base_item,
                "tracking_stage": status,
                "task_status": status,
                "task_revision": row["revision"],
                **({"execution_plan": task_data["execution_plan"]} if "execution_plan" in task_data else {}),
                "kind": task_kind,
                "window_days": task_data.get("window_days", 1),
                "owner": task_data.get("owner"),
                "due_date": task_data.get("due_date"),
                "comparable": latest.get("comparable"),
                "replay_outcome": replay_outcome,
                "verified_outcome": verified_outcome,
            })

    selected_count = summary["selected_count"]
    dispatched_count = len(links)
    replay_dispatched = sum(1 for item in items_out if item.get("task_id") and item.get("kind") == "replay"
                            and item["tracking_stage"] not in ("missing", "mismatch"))
    replay_cancelled = sum(1 for item in items_out if item.get("kind") == "replay"
                           and item["tracking_stage"] == "cancelled")
    replay_pending = sum(1 for item in items_out if item.get("kind") == "replay"
                         and item["tracking_stage"] in ("assigned", "in_progress", "implemented"))

    return {
        "proposal_id": prop["id"],
        "title": prop["title"],
        "status": prop["status"],
        "revision": prop["revision"],
        "source": snap["source"],
        "date_utc": snap.get("date_utc"),
        "mode": snap.get("mode"),
        "portfolio_token": snap["portfolio_token"],
        "device_control": False,
        "dispatch": prop.get("dispatch"),
        "progress": {
            "selected_count": selected_count,
            "dispatched_count": dispatched_count,
            "assigned_count": counts["assigned"],
            "in_progress_count": counts["in_progress"],
            "implemented_count": counts["implemented"],
            "reviewed_count": counts["reviewed"],
            "cancelled_count": counts["cancelled"],
            "missing_count": counts["missing"],
            "mismatch_count": counts["mismatch"],
            "dispatch_rate_pct": _rate_pct(dispatched_count, selected_count),
            "review_rate_pct": _rate_pct(counts["reviewed"], dispatched_count),
            "close_rate_pct": _rate_pct(counts["reviewed"] + counts["cancelled"], dispatched_count),
            "cancel_rate_pct": _rate_pct(counts["cancelled"], dispatched_count),
        },
        "expected": expected,
        "replay": {
            "is_actual": False,
            "credited_to_portfolio_actuals": False,
            "dispatched_count": replay_dispatched,
            "pending_count": replay_pending,
            "reviewed_count": len(replay_items),
            "cancelled_count": replay_cancelled,
            "constant_price_difference_yuan": _sum_decimal(replay_items, "constant_price_difference_yuan"),
            "adjusted_difference_yuan": _sum_decimal(replay_items, "adjusted_difference_yuan"),
            "bill_difference_yuan": _sum_decimal(replay_items, "bill_difference_yuan"),
            "difference_kwh": _sum_decimal(replay_items, "difference_kwh"),
        },
        "verified_actual": {
            "is_actual": True,
            "credited_to_portfolio_actuals": True,
            "field_task_count": field_task_count,
            "verified_task_count": len(verified_field_task_ids),
            "verified_rate_pct": _rate_pct(len(verified_field_task_ids), field_task_count),
            "meter_days": len(verified_field_rows),
            "actual_saving_yuan": _sum_decimal(verified_field_rows, "actual_saving_yuan"),
            "actual_saved_kwh": _sum_decimal(verified_field_rows, "actual_saved_kwh"),
            "realization_pct": None,
            "comparison_basis": "not_aligned",
        },
        "items": items_out,
    }
