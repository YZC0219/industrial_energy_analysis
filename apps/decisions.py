"""Coordinate read-only diagnostic evidence, optional scheduling and the local task ledger."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from apps.api.dependencies import ROOT, output_dir, read_csv, resolve_request_context
from domain.assets.models import DEFAULT_PLANT_ID
from apps.decision_store import Ledger
from apps.report.workshops import Workshops
from domain.energy.decision_analysis import DAY, EvidenceGap, Series, event_period, explain, outlook, total, trailing
from domain.energy.remediation import Conflict, advance, verify
from governance.semantic.mysql_source import enabled as mysql_enabled
from intelligence.optimization import decision_plan
from apps.diagnostics import service as diagnostics


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_demo():
    return not mysql_enabled() and output_dir() == (ROOT / "tests/baseline").resolve()


def ledger():
    source = (["mysql", os.getenv("MYSQL_HOST", "127.0.0.1"), os.getenv("MYSQL_PORT", "3307"),
               os.getenv("MYSQL_DB", "industrial_energy")] if mysql_enabled()
              else ["csv", os.path.normcase(str(output_dir()))])
    scope = fingerprint([source, os.getenv("ENERGY_DECISIONS_SITE", "")])
    return Ledger(Path(os.getenv("ENERGY_DECISIONS_DB", ROOT / "var/decisions.sqlite3")), scope)


def case_key(event):
    # Display names can change between exports. Never use a name to identify an existing task.
    return fingerprint([event["workshop_code"], event["event_date"], event["alert_type"]])


def queue(*, principal=None):
    events, stamp = diagnostics.incidents(principal=principal)
    for event in events:
        event["case_key"] = case_key(event)
    return {"items": events, "generated_at": stamp, "demo": is_demo(), "today": today(),
            "backend": "mysql" if mysql_enabled() else "csv"}


def _series(event: dict, *, match_name: bool, context=None) -> Series:
    daily = read_csv("Q28_各车间日度能耗与产量.csv", context=context)
    roster = Workshops(read_csv("Q03_各车间综合能耗排名.csv", context=context), daily)
    code = event["workshop_code"]
    if not code or code not in roster.names:
        raise EvidenceGap("缺少有效的车间编码，暂停关联")
    # The legacy alerts have only names. Reject ambiguity even if the old API chose one match.
    if match_name and roster.aliases.get(event["workshop"]) != {code}:
        raise EvidenceGap("预警车间名称无法唯一关联，请核对车间编码")
    rows = {}
    for row in daily:
        if row.get("车间编码") != code:
            continue
        day = date.fromisoformat(row["日期"])
        if day in rows or day.isoformat() != row["日期"]:
            raise EvidenceGap("Q28 有重复或不规范的车间日期")
        rows[day] = row
    units = {}
    filename = "Q07_各车间单位产品能耗月度趋势.csv"
    if mysql_enabled() or (output_dir() / filename).is_file():
        for row in read_csv(filename, context=context):
            if code not in roster.aliases.get(row["车间"], ()):
                continue
            if roster.resolve(row)["车间编码"] != code:
                continue
            month = row["年月"]
            if month in units:
                raise EvidenceGap("Q07 车间月份重复，无法判断产量单位")
            units[month] = row.get("产量单位", "").strip()
    return Series(code, rows, units)


def _feedback(incident_id):
    path = Path(os.getenv("ENERGY_DIAGNOSTICS_DB", ROOT / "output/diagnostics/feedback.sqlite3"))
    if not path.is_file():
        return None
    # diagnostics.history also bootstraps its schema. A decision read must not do that.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM feedback WHERE incident_id=? ORDER BY id DESC LIMIT 1",
                         (incident_id,)).fetchone()
        return dict(row) if row else None


def _monthly_source(event, *, context=None):
    rows = [row for row in read_csv(event["evidence_source"], context=context)
            if row["年月"] == event["event_date"][:7] and row["车间"] == event["workshop"]]
    if len(rows) != 1:
        raise EvidenceGap("月度证据已变化，请刷新后重新核对")
    return {k: rows[0].get(k) for k in ("上月能耗_tce", "当月能耗_tce")}


def assessment(incident_id: str, *, principal=None) -> dict:
    events, _ = diagnostics.incidents(principal=principal)
    matches = [e for e in events if e["id"] == incident_id]
    if not matches:
        raise LookupError("当前批次中没有这条预警")
    if len(matches) > 1:
        raise EvidenceGap("预警标识重复，无法唯一匹配证据")
    event = matches[0]
    end = event_period(event).end
    feedback = _feedback(incident_id)
    result = {
        "incident": event, "case_key": case_key(event), "cutoff": end.isoformat(),
        "feedback": feedback, "analysis": None, "forecast": None, "baseline": None,
        "blockers": [], "demo": is_demo(),
    }
    try:
        context = resolve_request_context(plant_id=DEFAULT_PLANT_ID, principal=principal)
        series = _series(event, match_name=True, context=context)
        try:
            result["forecast"] = outlook(series, end)
        except EvidenceGap as exc:
            result["forecast_gap"] = str(exc)
        source = _monthly_source(event, context=context) if event["period"] == "month" else {}
        result["analysis"] = explain({**event, **source}, series)
        points = series.observations(trailing(end))
        total(points)
        result["baseline"] = points
    except EvidenceGap as exc:
        result["blockers"].append(str(exc))
    if end >= today():
        result["blockers"].append("预警期尚未结束")
    if feedback and feedback["status"] in ("false_positive", "resolved"):
        result["blockers"].append("诊断已标记为误报或已解决，请先复查诊断反馈")
    # Identical CSV content at another site is still a different decision.
    result["token"] = fingerprint([ledger().scope, result])
    return result


def checked(incident_id: str, token: str, *, principal=None):
    snapshot = assessment(incident_id, principal=principal)
    if snapshot["token"] != token:
        raise Conflict("预警证据已变化，请刷新后重新核对")
    if snapshot["blockers"]:
        raise Conflict("；".join(snapshot["blockers"]))
    return snapshot


def plan_keys(snapshot):
    return (snapshot["incident"]["workshop_code"], date.fromisoformat(snapshot["cutoff"]) + DAY,
            snapshot["analysis"]["after"]["unit"])


def scenario(snapshot, inputs):
    outcome = decision_plan.solve(*plan_keys(snapshot), inputs)
    return {"outcome": outcome, "token": fingerprint([snapshot["token"], inputs, outcome])}


def assign(incident_id: str, body: dict, *, principal=None):
    snapshot = checked(incident_id, body["token"], principal=principal)
    if body["due_date"] <= snapshot["cutoff"]:
        raise ValueError("计划完成日必须晚于预警期")
    plan = None
    if body.get("plan") is not None:
        plan = scenario(snapshot, body["plan"])
        if plan["token"] != body.get("plan_token"):
            raise Conflict("排程输入或结果已变化，请重新试算并确认")
        plan["inputs"] = body["plan"]
    elif body.get("plan_token"):
        raise ValueError("缺少排程输入")
    data = {key: body[key] for key in ("reason", "action", "owner", "due_date")}
    data.update(snapshot=snapshot, plan=plan)
    return ledger().create(snapshot["case_key"], data, body["actor"])


def preview(task, *, principal=None):
    if task["status"] != "implemented":
        raise Conflict("请先记录实施情况")
    snapshot = task["snapshot"]
    feedback = _feedback(snapshot["incident"]["id"])
    if feedback and feedback["status"] == "false_positive":
        raise Conflict("诊断已改判为误报，暂停复核。请核对诊断反馈或取消任务。")
    context = resolve_request_context(plant_id=DEFAULT_PLANT_ID, principal=principal)
    series = _series(snapshot["incident"], match_name=False, context=context)
    implemented = date.fromisoformat(task["events"][-1]["implemented_on"])
    review = verify(series, snapshot["baseline"], implemented, today())
    return {"review": review, "token": fingerprint([task["id"], task["revision"], feedback, review])}


def record(task_id: str, body: dict, *, principal=None):
    store = ledger()
    task = store.get(task_id)
    op = body["operation"]
    advance(task, op, body["revision"])
    if op in ("start", "implement"):
        feedback = _feedback(task["snapshot"]["incident"]["id"])
        if feedback and feedback["status"] == "false_positive":
            raise Conflict("诊断已改判为误报，暂停执行。请核对诊断反馈或取消任务。")
    event = {"operation": op, "actor": body["actor"], "note": body["note"]}
    if op == "implement":
        day = body.get("implemented_on")
        if not day or not task["snapshot"]["cutoff"] < day <= today().isoformat():
            raise ValueError("实施日必须晚于预警期且不能晚于今天")
        event["implemented_on"] = day
    elif body.get("implemented_on"):
        raise ValueError("仅记录实施时可指定实施日")
    if op == "review":
        result = preview(task, principal=principal)
        if result["token"] != body.get("review_token"):
            raise Conflict("请先查看最新的复核结果再确认")
        event["review"] = result["review"]
    elif body.get("review_token"):
        raise ValueError("仅确认复核时可提交复核凭据")
    return store.append(task_id, body["revision"], event)
