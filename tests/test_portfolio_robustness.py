"""Regression tests for cross-plant portfolio robustness benchmark and Codex audit hardening."""
from __future__ import annotations

import copy
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys

import pytest

from apps import opsd_portfolio_plan, portfolio_ledger
from apps.opsd_portfolio_plan import DEFAULT_OPSD_POLICY, ENTERPRISE_DEMO, optimize_opsd
from experiments.portfolio_robustness_benchmark import (
    SWEEP_GRIDS, _cents, render_markdown, run_benchmark,
)
from intelligence.optimization.portfolio_optimizer import optimize_portfolio
from tools.verify_portfolio_runtime import _brute_force_best

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_benchmark_line_budget_invariants_and_immutability() -> None:
    src_lines = (REPO_ROOT / "experiments/portfolio_robustness_benchmark.py").read_text(encoding="utf-8").splitlines()
    assert len(src_lines) <= 160, f"Exceeded 160 lines: {len(src_lines)}"

    snap_opsd = copy.deepcopy(DEFAULT_OPSD_POLICY)
    snap_demo = copy.deepcopy(ENTERPRISE_DEMO)
    report = run_benchmark()
    assert DEFAULT_OPSD_POLICY == snap_opsd
    assert ENTERPRISE_DEMO == snap_demo

    meta = report["meta"]
    assert meta["device_control"] is False and meta["is_estimate"] is True and meta["ledger_written"] is False
    assert "非实测收益" in meta["warning"] and "不控制现场设备" in meta["warning"]
    assert [b["id"] for b in report["baselines"]] == ["opsd_de_2016_11_29", "enterprise_100k"]

    total_pts = 0
    for b in report["baselines"]:
        expected = SWEEP_GRIDS[b["id"]]
        assert set(b["sweeps"]) == set(expected)
        for dim, rows in b["sweeps"].items():
            assert [r["value"] for r in rows] == expected[dim]
            assert all(r["solve_time_ms"] > 0 for r in rows)
            total_pts += len(rows)
        assert len(b["checks"]) == 7
        assert all(c["passed"] for c in b["checks"]), b["checks"]
    assert total_pts == 39
    assert report["all_passed"] is True


def test_enterprise_breakpoints_and_dual_idle_gate() -> None:
    report = run_benchmark()
    ent = next(b for b in report["baselines"] if b["id"] == "enterprise_100k")
    rp = {r["value"]: r for r in ent["sweeps"]["risk_penalty_yuan"]}
    assert rp[0.0]["total_net_yuan"] == pytest.approx(154500.0) and rp[0.0]["total_risk_hours"] == 32
    assert rp[1000.0]["total_net_yuan"] == pytest.approx(154500.0)
    assert rp[2000.0]["total_net_yuan"] == pytest.approx(139000.0) and rp[2000.0]["total_risk_hours"] == 22
    assert rp[6000.0]["total_net_yuan"] == pytest.approx(78000.0) and rp[6000.0]["total_risk_hours"] == 10
    assert rp[8000.0]["total_net_yuan"] == pytest.approx(0.0) and rp[8000.0]["total_risk_hours"] == 0

    ci = {r["value"]: r for r in ent["sweeps"]["confirm_idle"]}
    assert all("P03-idle-stop" not in r["selected_ids"] for r in ci.values())
    # Verify exact exclusion reasons for P03-idle-stop: ["risk", "idle"] when False, ["risk"] when True.
    projs_t = [{**p, "confirm_idle": True} if p.get("requires_idle_confirm") else dict(p) for p in ENTERPRISE_DEMO["projects"]]
    res_f = optimize_portfolio(ENTERPRISE_DEMO["projects"], **ENTERPRISE_DEMO["policy"])
    res_t = optimize_portfolio(projs_t, **ENTERPRISE_DEMO["policy"])
    assert set(next(c for c in res_f["candidates"] if c["id"] == "P03-idle-stop")["reasons"]) == {"risk", "idle"}
    assert next(c for c in res_t["candidates"] if c["id"] == "P03-idle-stop")["reasons"] == ["risk"]


def test_exhaustive_decimal_crosscheck_all_39_points() -> None:
    report = run_benchmark()
    opsd_f = optimize_opsd({**DEFAULT_OPSD_POLICY, "confirm_idle": False})["candidates"]
    opsd_t = optimize_opsd({**DEFAULT_OPSD_POLICY, "confirm_idle": True})["candidates"]
    ent_f = [{**p, "confirm_idle": False} if p.get("requires_idle_confirm") else dict(p) for p in ENTERPRISE_DEMO["projects"]]
    ent_t = [{**p, "confirm_idle": True} if p.get("requires_idle_confirm") else dict(p) for p in ENTERPRISE_DEMO["projects"]]

    for b in report["baselines"]:
        cf, ct = (opsd_f, opsd_t) if b["id"] == "opsd_de_2016_11_29" else (ent_f, ent_t)
        for dim, rows in b["sweeps"].items():
            for row in rows:
                policy = dict(b["base_policy"])
                cands = cf
                if dim == "confirm_idle":
                    cands = ct if row["value"] else cf
                else:
                    policy[dim] = row["value"]
                bf_net, bf_risk, bf_upf, bf_lead = _brute_force_best(cands, policy)
                assert _cents(bf_net) == _cents(row["total_net_yuan"])
                assert bf_risk == row["total_risk_hours"]
                assert _cents(bf_upf) == _cents(row["total_upfront_yuan"])
                assert bf_lead == row["total_lead_days"]


def test_strict_cents_and_codex_mainline_hardening() -> None:
    # Strict _cents accepts int, float, Decimal and rejects >2 decimals / bool / NaN.
    assert _cents(Decimal("154500.00")) == 15450000
    assert _cents(-3.14) == -314
    for bad in (1.234, Decimal("0.001"), True, float("nan")):
        with pytest.raises(ValueError):
            _cents(bad)

    # Sequential exact tie-breaking on large scale (no float64 scaling overflow).
    big_cands = [
        {"id": "A", "site": "P1", "group": "G", "upfront_yuan": 500000000.0, "net_yuan": 900000000.0, "staff": 1, "lead_days": 30, "risk_hours": 5},
        {"id": "B", "site": "P1", "group": "G", "upfront_yuan": 500000000.0, "net_yuan": 900000000.0, "staff": 1, "lead_days": 10, "risk_hours": 5},
    ]
    res = optimize_portfolio(big_cands, budget_yuan=600000000.0, staff_limit=2, max_lead_days=60, max_risk_hours=10)
    assert [r["id"] for r in res["selected"]] == ["B"]
    assert res["summary"]["primary_optimal"] is True and res["summary"]["secondary_optimal"] is True

    # _portfolio_token binds site_errors so partial-site changes invalidate stale fingerprints.
    base = optimize_opsd(DEFAULT_OPSD_POLICY)
    tok1 = opsd_portfolio_plan._portfolio_token(base)
    tok2 = opsd_portfolio_plan._portfolio_token({**base, "site_errors": {"industrial2": "missing"}})
    assert tok1 != tok2

    # Direct submit_proposal with custom source lacking both max_risk_hours and max_review_hours raises ValueError.
    with pytest.raises(ValueError, match="missing_max_risk_hours"):
        portfolio_ledger.submit_proposal({
            "title": "missing cap", "actor": "test", "rationale": "check",
            "portfolio_token": "0" * 64,
            "request": {"source": "custom", "budget_yuan": 100.0, "staff_limit": 1, "max_lead_days": 10,
                        "projects": [ENTERPRISE_DEMO["projects"][0]]},
        }, "test")


def test_cli_out_writes_artifacts(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "experiments.portfolio_robustness_benchmark", "--out", str(tmp_path)],
        cwd=str(REPO_ROOT), capture_output=True, text=True, check=True,
    )
    assert "ALL PASS (14/14)" in proc.stdout
    data = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert data["all_passed"] is True
    assert "非实测收益" in (tmp_path / "results.md").read_text(encoding="utf-8")
    assert render_markdown(data).startswith("# 跨厂投资组合风险厌恶与资源压力鲁棒性基准实验\n")
