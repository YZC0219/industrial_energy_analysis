"""Independent exhaustive Decimal auditor for cross-plant portfolio optimization and approval ledger.

Enumerates every feasible combination without calling SciPy HiGHS to prove global optimality
across both the German 3-site OPSD portfolio and the CNY 100,000 enterprise demo, plus CSV
round-trip and SQLite approval ledger tamper resistance.
"""
from __future__ import annotations

from decimal import Decimal
import itertools
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps import opsd_portfolio_plan, portfolio_ledger
from domain.energy.remediation import Conflict


def _dec(v) -> Decimal:
    return Decimal(str(v))


def _crew_fits(picked: list[dict], policy: dict) -> bool:
    """Small-fixture oracle: try each integer day, independent of MILP and event search."""
    cap, horizon = policy["staff_limit"], policy["max_lead_days"]
    work = sorted(((r.get("staff", 0), max(r.get("lead_days", 0), int(r.get("staff", 0) > 0)))
                   for r in picked), reverse=True)
    if any(n > cap or d > horizon for n, d in work):
        return False
    if sum(n for n, _ in work) <= cap:
        return True
    if policy.get("schedule_mode") != "staggered" or sum(n * d for n, d in work) > horizon * cap:
        return False

    def fits(i, loads):
        if i == len(work):
            return True
        n, days = work[i]
        for start in range(horizon - days + 1):
            updated = loads.copy()
            for d in range(start, start + days):
                updated[d] += n
            if max(updated) <= cap and fits(i + 1, updated):
                return True
        return False

    return fits(0, [0] * horizon)


def _brute_force_best(candidates: list[dict], policy: dict) -> tuple[Decimal, int, Decimal, int]:
    """Return exact (best_net_yuan, min_risk_hours, min_upfront_yuan, min_lead_sum) over all subsets."""
    eligible = []
    for c in candidates:
        if c.get("error") or c.get("available") is False:
            continue
        if c.get("upfront_yuan") is None or c.get("net_yuan") is None:
            continue
        if _dec(c["net_yuan"]) <= 0:
            continue
        if policy.get("max_payback_runs") is not None:
            pb = c.get("payback_runs")
            if pb is None and _dec(c["upfront_yuan"]) > 0:
                continue
            if pb is not None and pb > policy["max_payback_runs"]:
                continue
        if c.get("lead_days", 0) > policy["max_lead_days"]:
            continue
        if c.get("risk_hours", 0) > policy["max_risk_hours"]:
            continue
        if c.get("requires_idle_confirm") and not c.get("confirm_idle"):
            continue
        eligible.append(c)

    # Group mutually exclusive options: at most 1 choice per group.
    by_group: dict[str, list[dict | None]] = {}
    for c in eligible:
        grp = c.get("group") or c["site"]
        by_group.setdefault(grp, [None]).append(c)

    budget = _dec(policy["budget_yuan"])
    total_risk_cap = policy.get("max_total_risk_hours")
    max_projects = policy.get("max_projects")
    penalty = _dec(policy.get("risk_penalty_yuan", 0))

    best_key = (Decimal("0"), 0, Decimal("0"), 0)
    best_net = Decimal("0")
    for combo in itertools.product(*by_group.values()):
        picked = [c for c in combo if c is not None]
        if max_projects is not None and len(picked) > max_projects:
            continue
        upfront = sum((_dec(c["upfront_yuan"]) for c in picked), Decimal("0"))
        if upfront > budget:
            continue
        risk = sum(c.get("risk_hours", 0) for c in picked)
        if total_risk_cap is not None and risk > total_risk_cap:
            continue
        net = sum((_dec(c["net_yuan"]) for c in picked), Decimal("0"))
        util = net - penalty * risk
        lead_sum = sum(c.get("lead_days", 0) for c in picked)
        # Higher utility, then lower risk, then lower upfront, then lower lead sum.
        key = (util, -risk, -upfront, -lead_sum)
        if key > best_key and _crew_fits(picked, policy):
            best_key = key
            best_net = net
    return best_net, -best_key[1], -best_key[2], -best_key[3]


def _audit_points(result):
    candidates = result["candidates"]
    by_id = {r["id"]: r for r in candidates}
    for pt in result["frontier"]:
        pol = {**result["policy"], "budget_yuan": pt["budget_yuan"]}
        net, risk, upfront, lead = _brute_force_best(candidates, pol)
        rows = [by_id[key] for key in pt["selected_ids"]]
        assert _crew_fits(rows, pol)
        assert _dec(pt["total_net_yuan"]) == net == sum(_dec(r["net_yuan"]) for r in rows)
        assert pt["total_risk_hours"] == risk == sum(r["risk_hours"] for r in rows)
        assert _dec(pt["total_upfront_yuan"]) == upfront == sum(_dec(r["upfront_yuan"]) for r in rows)
        assert pt["total_lead_days"] == lead == sum(r["lead_days"] for r in rows)
        assert _dec(pt["risk_adjusted_utility_yuan"]) == net - risk * _dec(pol["risk_penalty_yuan"])
    if result["selected"]:
        usage = [0] * result["policy"]["max_lead_days"]
        for r in result["selected"]:
            assert 1 <= r["start_day"] <= r["end_day"] <= len(usage)
            assert r["end_day"] - r["start_day"] + 1 == r["lead_days"]
            for d in range(r["start_day"] - 1, r["end_day"]):
                usage[d] += r["staff"]
        assert max(usage) == result["summary"]["peak_staff"] <= result["policy"]["staff_limit"]
        assert sum(usage) == result["summary"]["staff_days"]


def audit() -> dict:
    # 1. Exhaustive Decimal verification on German 3-site frozen forecasts (all 7 frontier budgets).
    opsd_res = opsd_portfolio_plan.optimize_opsd(opsd_portfolio_plan.DEFAULT_OPSD_POLICY)
    _audit_points(opsd_res)
    shared_opsd = opsd_portfolio_plan.optimize_opsd({
        **opsd_portfolio_plan.DEFAULT_OPSD_POLICY, "schedule_mode": "staggered", "staff_limit": 1,
    })
    _audit_points(shared_opsd)

    # 2. Exhaustive Decimal verification on CNY 100k multi-plant enterprise demo (all 7 frontier budgets).
    ent_req = {"source": "custom", **opsd_portfolio_plan.ENTERPRISE_DEMO["policy"],
               "projects": opsd_portfolio_plan.ENTERPRISE_DEMO["projects"]}
    ent_res = opsd_portfolio_plan.optimize_custom(ent_req)
    _audit_points(ent_res)
    shared_ent = opsd_portfolio_plan.optimize_custom({**ent_req, "schedule_mode": "staggered", "staff_limit": 5})
    _audit_points(shared_ent)

    # 3. CSV template round-trip matches the illustrative project's economics.
    sample_csv = opsd_portfolio_plan.projects_csv_template(sample=True)
    parsed = opsd_portfolio_plan.parse_projects_csv(sample_csv)
    csv_res = opsd_portfolio_plan.optimize_custom({**ent_req, "projects": parsed})
    assert csv_res["summary"]["total_net_yuan"] == ent_res["summary"]["total_net_yuan"]
    assert csv_res["summary"]["total_upfront_yuan"] == ent_res["summary"]["total_upfront_yuan"]

    # 4. Isolated SQLite ledger tamper check & state machine verification.
    prev_db = os.environ.get("ENERGY_DECISIONS_DB")
    with tempfile.TemporaryDirectory(prefix="portfolio-audit-") as tmpdir:
        os.environ["ENERGY_DECISIONS_DB"] = str(Path(tmpdir) / "audit-decisions.sqlite3")
        try:
            prop = portfolio_ledger.submit_proposal({
                "title": "Audit Proposal",
                "actor": "auditor",
                "rationale": "Independent runtime verification",
                "request": opsd_portfolio_plan.DEFAULT_OPSD_POLICY,
                "portfolio_token": opsd_res["portfolio_token"],
            }, "auditor")
            assert prop["status"] == "proposed" and prop["revision"] == 1
            approved = portfolio_ledger.store().transition(
                prop["id"], operation="approve", revision=1, actor="auditor", note="ok"
            )
            assert approved["status"] == "approved" and approved["revision"] == 2
            try:
                portfolio_ledger.submit_proposal({
                    "title": "Tampered",
                    "actor": "auditor",
                    "rationale": "Tampered budget",
                    "request": {**opsd_portfolio_plan.DEFAULT_OPSD_POLICY, "budget_yuan": 8.0},
                    "portfolio_token": opsd_res["portfolio_token"],
                }, "auditor")
                raise AssertionError("Expected tampered portfolio_token rejection")
            except Conflict as exc:
                assert str(exc) == "changed_portfolio"
        finally:
            if prev_db is None:
                os.environ.pop("ENERGY_DECISIONS_DB", None)
            else:
                os.environ["ENERGY_DECISIONS_DB"] = prev_db

    return {
        "success": True,
        "opsd_frontier_points_verified": len(opsd_res["frontier"]),
        "enterprise_frontier_points_verified": len(ent_res["frontier"]),
        "opsd_default_net_yuan": opsd_res["summary"]["total_net_yuan"],
        "enterprise_100k_net_yuan": ent_res["summary"]["total_net_yuan"],
        "staggered_frontier_points_verified": len(shared_opsd["frontier"]) + len(shared_ent["frontier"]),
        "opsd_shared_crew_net_yuan": shared_opsd["summary"]["total_net_yuan"],
        "enterprise_shared_crew_net_yuan": shared_ent["summary"]["total_net_yuan"],
        "csv_round_trip_verified": True,
        "ledger_tamper_and_transition_verified": True,
    }


if __name__ == "__main__":
    # Some HiGHS builds write native diagnostics to fd 1 even with disp=False.
    # Only this standalone command owns the streams. Keep audit() safe in the API.
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as report:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        print(json.dumps(audit(), ensure_ascii=False, indent=2), file=report)
