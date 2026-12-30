"""Cross-plant portfolio risk-aversion & resource-stress benchmark (read-only; CLI: python -m experiments.portfolio_robustness_benchmark [--out DIR])."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from apps.opsd_portfolio_plan import DEFAULT_OPSD_POLICY, ENTERPRISE_DEMO, optimize_opsd
from intelligence.optimization.portfolio_optimizer import optimize_portfolio

WATERMARK = "离线模拟与参考口径（非实测收益）：德国三厂基于 2016-11-29 冻结预测与奥地利日前参考电价及示例成本参数，10 万元多厂演练采用示意项目参数；本基准只读运行，不写入审批台账、不控制现场设备。"
POLICY_KEYS = ("budget_yuan", "staff_limit", "max_lead_days", "max_risk_hours", "max_total_risk_hours", "max_projects", "max_payback_runs", "risk_penalty_yuan")
SWEEP_GRIDS = {
    "opsd_de_2016_11_29": {
        "risk_penalty_yuan": [0.0, 0.25, 0.5, 1.0, 2.0, 5.0],
        "staff_limit": [0, 1, 2, 3, 4],
        "budget_yuan": [0.0, 6.0, 12.0, 15.0, 20.0, 30.0],
        "confirm_idle": [False, True],
    },
    "enterprise_100k": {
        "risk_penalty_yuan": [0.0, 1000.0, 2000.0, 4500.0, 6000.0, 8000.0],
        "staff_limit": [0, 2, 4, 6, 8, 10],
        "budget_yuan": [0.0, 25000.0, 50000.0, 75000.0, 100000.0, 150000.0],
        "confirm_idle": [False, True],
    },
}


def _cents(val: int | float | Decimal) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"invalid_money_type: {type(val).__name__}")
    try:
        dec = val if isinstance(val, Decimal) else Decimal(str(val))
    except InvalidOperation as exc:
        raise ValueError(f"invalid_money: {val}") from exc
    if not dec.is_finite() or dec * 100 != (dec * 100).to_integral_value():
        raise ValueError(f"invalid_cents: {val}")
    return int(dec * 100)


def _verify_point(solved: dict, cands: list[dict], policy: dict, *, confirm_idle: bool) -> bool:
    sm, sel, by_id = solved["summary"], solved["selected"], {c["id"]: c for c in cands}
    if not (sm.get("reconciled") and sm.get("primary_optimal") and sm.get("secondary_optimal")):
        return False
    lam, bud = _cents(policy["risk_penalty_yuan"]), _cents(policy["budget_yuan"])
    if len(sel) != sm["selected_count"] or len({r["id"] for r in sel}) != len(sel) or len({r["group"] for r in sel}) != len(sel):
        return False
    if any(r["id"] not in by_id or r.get("error") or r.get("available") is False for r in sel):
        return False
    upf, net = sum(_cents(r["upfront_yuan"]) for r in sel), sum(_cents(r["net_yuan"]) for r in sel)
    risk, staff = sum(r["risk_hours"] for r in sel), sum(r["staff"] for r in sel)
    if upf != _cents(sm["total_upfront_yuan"]) or upf > bud or upf + _cents(sm["remaining_budget_yuan"]) != bud:
        return False
    if net != _cents(sm["total_net_yuan"]) or net - lam * risk < 0 or any(_cents(r["net_yuan"]) - lam * r["risk_hours"] <= 0 for r in sel):
        return False
    if staff != sm["total_staff"] or staff > policy["staff_limit"] or staff + sm["remaining_staff"] != policy["staff_limit"] or risk != sm["total_risk_hours"]:
        return False
    mtr, mp, mpb = policy.get("max_total_risk_hours"), policy.get("max_projects"), policy.get("max_payback_runs")
    if (mtr is not None and (risk > mtr or risk + sm["remaining_risk_hours"] != mtr)) or (mp is not None and len(sel) > mp):
        return False
    for r in sel:
        if r["lead_days"] > policy["max_lead_days"] or r["risk_hours"] > policy["max_risk_hours"]:
            return False
        if mpb is not None and ((r.get("payback_runs") is None and _cents(r["upfront_yuan"]) > 0) or (r.get("payback_runs") is not None and r["payback_runs"] > mpb)):
            return False
        if r.get("requires_idle_confirm") and (not confirm_idle or r.get("confirm_idle") is not True):
            return False
    return True


def _solve_point(cands: list[dict], policy: dict, value, *, confirm_idle: bool) -> dict:
    t0 = time.perf_counter()
    solved = optimize_portfolio(cands, **policy)
    dt_ms, sm = round((time.perf_counter() - t0) * 1000.0, 3), solved["summary"]
    util_cents = _cents(sm["total_net_yuan"]) - _cents(policy["risk_penalty_yuan"]) * sm["total_risk_hours"]
    return {
        "value": value, "selected_count": sm["selected_count"], "selected_ids": [r["id"] for r in solved["selected"]],
        "total_upfront_yuan": sm["total_upfront_yuan"], "total_net_yuan": sm["total_net_yuan"],
        "risk_adjusted_utility_yuan": util_cents / 100, "total_staff": sm["total_staff"],
        "total_risk_hours": sm["total_risk_hours"], "total_lead_days": sm["total_lead_days"],
        "binding_constraints": list(sm["binding_constraints"]), "reconciled": bool(sm["reconciled"]),
        "primary_optimal": bool(sm["primary_optimal"]), "secondary_optimal": bool(sm["secondary_optimal"]),
        "cents_verified": _verify_point(solved, cands, policy, confirm_idle=confirm_idle), "solve_time_ms": dt_ms,
    }


def _evaluate_checks(sweeps: dict[str, list[dict]], base_policy: dict) -> list[dict]:
    pts, lam0 = [r for rows in sweeps.values() for r in rows], _cents(base_policy["risk_penalty_yuan"]) == 0
    rp, st, bg, ci = sweeps["risk_penalty_yuan"], sweeps["staff_limit"], sweeps["budget_yuan"], sweeps["confirm_idle"]
    return [
        {"name": "all_points_cents_reconciled", "passed": all(r["cents_verified"] and r["reconciled"] for r in pts), "detail": f"{sum(r['cents_verified'] for r in pts)}/{len(pts)} verified"},
        {"name": "risk_penalty_risk_nonincreasing", "passed": all(b["total_risk_hours"] <= a["total_risk_hours"] for a, b in zip(rp, rp[1:])), "detail": " -> ".join(f"{r['value']}:{r['total_risk_hours']}h" for r in rp)},
        {"name": "risk_penalty_net_nonincreasing", "passed": all(_cents(b["total_net_yuan"]) <= _cents(a["total_net_yuan"]) for a, b in zip(rp, rp[1:])), "detail": " -> ".join(f"{r['value']}:{r['total_net_yuan']:.2f}" for r in rp)},
        {"name": "risk_penalty_utility_nonincreasing", "passed": all(_cents(b["risk_adjusted_utility_yuan"]) <= _cents(a["risk_adjusted_utility_yuan"]) for a, b in zip(rp, rp[1:])), "detail": " -> ".join(f"{r['value']}:{r['risk_adjusted_utility_yuan']:.2f}" for r in rp)},
        {"name": "staff_limit_utility_and_net_nondecreasing", "passed": all(_cents(b["risk_adjusted_utility_yuan"]) >= _cents(a["risk_adjusted_utility_yuan"]) and (not lam0 or _cents(b["total_net_yuan"]) >= _cents(a["total_net_yuan"])) for a, b in zip(st, st[1:])), "detail": " -> ".join(f"{r['value']}:{r['total_net_yuan']:.2f}" for r in st)},
        {"name": "budget_yuan_utility_and_net_nondecreasing", "passed": all(_cents(b["risk_adjusted_utility_yuan"]) >= _cents(a["risk_adjusted_utility_yuan"]) and (not lam0 or _cents(b["total_net_yuan"]) >= _cents(a["total_net_yuan"])) for a, b in zip(bg, bg[1:])), "detail": " -> ".join(f"{r['value']}:{r['total_net_yuan']:.2f}" for r in bg)},
        {"name": "confirm_idle_utility_nondecreasing_and_safe", "passed": len(ci) == 2 and _cents(ci[1]["risk_adjusted_utility_yuan"]) >= _cents(ci[0]["risk_adjusted_utility_yuan"]) and all(r["cents_verified"] for r in ci), "detail": f"false:{ci[0]['total_net_yuan']:.2f} -> true:{ci[1]['total_net_yuan']:.2f}"},
    ]


def _run_baseline(bid: str, label: str, source: str, assumption_source: str,
                  cands_f: list[dict], cands_t: list[dict], base_policy: dict) -> dict:
    grids = SWEEP_GRIDS[bid]
    sweeps = {d: [_solve_point(cands_f, {**base_policy, d: v}, v, confirm_idle=False) for v in grids[d]] for d in ("risk_penalty_yuan", "staff_limit", "budget_yuan")}
    sweeps["confirm_idle"] = [_solve_point(cands_t if v else cands_f, base_policy, v, confirm_idle=v) for v in grids["confirm_idle"]]
    return {"id": bid, "label": label, "source": source, "assumption_source": assumption_source,
            "base_policy": dict(base_policy), "sweeps": sweeps, "checks": _evaluate_checks(sweeps, base_policy)}


def run_benchmark() -> dict:
    opsd_f, opsd_t = optimize_opsd({**DEFAULT_OPSD_POLICY, "confirm_idle": False}), optimize_opsd({**DEFAULT_OPSD_POLICY, "confirm_idle": True})
    if opsd_f["site_errors"] or opsd_t["site_errors"] or set(opsd_f["site_meta"]) != set(opsd_f["sites"]):
        raise RuntimeError(f"incomplete_opsd_baseline: {opsd_f['site_errors'] or opsd_t['site_errors']}")
    base_p1, base_p2 = {k: opsd_f["policy"][k] for k in POLICY_KEYS}, dict(ENTERPRISE_DEMO["policy"])
    ent_f = [{**p, "confirm_idle": False} if p.get("requires_idle_confirm") else dict(p) for p in ENTERPRISE_DEMO["projects"]]
    ent_t = [{**p, "confirm_idle": True} if p.get("requires_idle_confirm") else dict(p) for p in ENTERPRISE_DEMO["projects"]]
    baselines = [
        _run_baseline("opsd_de_2016_11_29", "德国三厂 2016-11-29 冻结预测", "opsd", "example", opsd_f["candidates"], opsd_t["candidates"], base_p1),
        _run_baseline("enterprise_100k", "10 万元多厂投资演练", "custom", "entered", ent_f, ent_t, base_p2),
    ]
    return {"meta": {"benchmark": "portfolio_robustness_benchmark", "version": "portfolio-robustness-v1", "device_control": False,
                     "is_estimate": True, "ledger_written": False, "warning": WATERMARK, "generated_at": datetime.now(timezone.utc).isoformat()},
            "all_passed": all(c["passed"] for b in baselines for c in b["checks"]), "baselines": baselines}


def render_markdown(report: dict) -> str:
    lines, tot, ok = ["# 跨厂投资组合风险厌恶与资源压力鲁棒性基准实验", f"> 警告：{report['meta']['warning']}", ""], 0, 0
    for b in report["baselines"]:
        lines += [f"## {b['label']} ({b['id']})", ""]
        for dim, rows in b["sweeps"].items():
            lines += [f"### {dim}", "| 取值 | 入选数 | 总投入(元) | 净收益(元) | 风险效用(元) | 人力 | 风险(h) | 瓶颈 | 核验 | 耗时(ms) | 入选 |",
                      "|---|---:|---:|---:|---:|---:|---:|---|---|---:|---|"]
            lines += [f"| {r['value']} | {r['selected_count']} | {r['total_upfront_yuan']:.2f} | {r['total_net_yuan']:.2f} | {r['risk_adjusted_utility_yuan']:.2f} | {r['total_staff']} | {r['total_risk_hours']} | {','.join(r['binding_constraints']) or '-'} | {r['cents_verified']} | {r['solve_time_ms']} | {', '.join(r['selected_ids']) or '-'} |" for r in rows] + [""]
        for c in b["checks"]:
            tot += 1; ok += int(c["passed"]); lines.append(f"- [{'PASS' if c['passed'] else 'FAIL'}] `{c['name']}`: {c['detail']}")
        lines.append("")
    return "\n".join(lines + [f"结论：{'ALL PASS' if report['all_passed'] else 'FAILED'} ({ok}/{tot})"]) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="Cross-plant portfolio robustness benchmark (read-only).")
    ap.add_argument("--out", type=Path, default=None, help="Directory to write results.json and results.md")
    args, report = ap.parse_args(), run_benchmark()
    md = render_markdown(report)
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.out / "results.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__": main()
