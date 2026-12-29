"""Unit tests for exact 0-1 MILP cross-plant energy investment portfolio optimization."""
import pytest

from apps.opsd_portfolio_plan import ENTERPRISE_DEMO
from intelligence.optimization.portfolio_optimizer import optimize_portfolio, portfolio_frontier


def test_knapsack_global_optimum_beats_greedy_and_enforces_mutual_exclusivity():
    candidates = [
        # Group A: high-ROI small option vs larger exclusive option
        {"id": "A:small", "site": "P01", "group": "A", "upfront_yuan": 40, "net_yuan": 70, "staff": 1, "lead_days": 5, "risk_hours": 4},
        {"id": "A:big", "site": "P01", "group": "A", "upfront_yuan": 60, "net_yuan": 110, "staff": 2, "lead_days": 10, "risk_hours": 6},
        # Group B & C: together (50+50=100) beat A:big (60) + nothing if budget=100: B+C net=130 vs A:big+none=110 vs A:small+B=135!
        {"id": "B:1", "site": "P02", "group": "B", "upfront_yuan": 50, "net_yuan": 65, "staff": 1, "lead_days": 7, "risk_hours": 5},
        {"id": "C:1", "site": "P03", "group": "C", "upfront_yuan": 50, "net_yuan": 65, "staff": 1, "lead_days": 7, "risk_hours": 5},
    ]
    res = optimize_portfolio(candidates, budget_yuan=100, staff_limit=3, max_lead_days=20, max_risk_hours=20)
    chosen = {r["id"] for r in res["selected"]}
    # A:small (40, net 70) + B:1 or C:1 (50, net 65) = upfront 90, net 135 (global optimum!)
    assert res["summary"]["total_net_yuan"] == pytest.approx(135.0)
    assert res["summary"]["total_upfront_yuan"] == pytest.approx(90.0)
    assert "A:small" in chosen and "A:big" not in chosen
    assert len(chosen) == 2
    by_id = {r["id"]: r for r in res["candidates"]}
    assert by_id["A:big"]["status"] == "replaced_by_group"
    assert "group_exclusivity" in by_id["A:big"]["reasons"]


def test_enterprise_100k_budget_respects_budget_staff_lead_risk_and_idle():
    policy = ENTERPRISE_DEMO["policy"]
    res = optimize_portfolio(ENTERPRISE_DEMO["projects"], **policy)
    s = res["summary"]
    assert s["reconciled"] is True
    assert s["total_upfront_yuan"] <= policy["budget_yuan"]
    assert s["total_staff"] <= policy["staff_limit"]
    assert s["max_lead_days"] <= policy["max_lead_days"]
    assert s["total_risk_hours"] <= policy["max_total_risk_hours"]
    assert s["selected_count"] <= policy["max_projects"]
    by_id = {r["id"]: r for r in res["candidates"]}
    # Long-lead kiln (60d > 45d) and unconfirmed high-risk idle shutdown (32h > 24h, idle unconfirmed) must be excluded.
    assert by_id["P03-kiln-insul"]["status"] == "review" and "lead_time" in by_id["P03-kiln-insul"]["reasons"]
    assert by_id["P03-idle-stop"]["status"] == "review" and {"risk", "idle"} <= set(by_id["P03-idle-stop"]["reasons"])
    # P01:air group cannot select both basic and full.
    assert not (by_id["P01-vfd-basic"]["selected"] and by_id["P01-vfd-full"]["selected"])
    # Exact optimal selection: P01-vfd-full (52k, 78k, 3s) + P02-shift-buf (12k, 26.5k, 1s)
    # + P02-chiller (22k, 36k, 2s) + P03-pump-vfd (18k -> 104k > 100k!) vs
    # P01-vfd-basic (28k, 42k, 2s) + P02-shift-buf (12k, 26.5k, 1s) + P02-chiller (22k, 36k, 2s) + P03-pump-vfd (18k, 31k, 2s) = 80k, net 135.5k, 7s
    # vs P01-vfd-full (52k, 78k, 3s) + P02-shift-buf (12k, 26.5k, 1s) + P02-chiller (22k, 36k, 2s) = 86k, net 140.5k, 6s
    # vs P01-vfd-full (52k, 78k, 3s) + P01-waste-heat (45k, 61k, 3s) = 97k, net 139k, 6s
    # vs P01-waste-heat (45k, 61k, 3s) + P02-shift-buf (12k, 26.5k, 1s) + P02-chiller (22k, 36k, 2s) + P03-pump-vfd (18k, 31k, 2s) = 97k, net 154.5k, 8s!
    assert s["total_net_yuan"] == pytest.approx(154500.0)
    assert s["total_upfront_yuan"] == pytest.approx(97000.0)
    assert s["total_staff"] == 8
    assert {r["id"] for r in res["selected"]} == {
        "P01-waste-heat", "P02-shift-buf", "P02-chiller", "P03-pump-vfd"
    }


def test_two_pass_tie_breaking_prefers_lower_risk_and_upfront():
    candidates = [
        {"id": "high-risk", "site": "P01", "group": "G", "upfront_yuan": 100, "net_yuan": 200, "staff": 1, "lead_days": 5, "risk_hours": 15},
        {"id": "low-risk", "site": "P01", "group": "G", "upfront_yuan": 100, "net_yuan": 200, "staff": 1, "lead_days": 5, "risk_hours": 3},
    ]
    res = optimize_portfolio(candidates, budget_yuan=100, staff_limit=1, max_lead_days=10, max_risk_hours=20)
    assert [r["id"] for r in res["selected"]] == ["low-risk"]


def test_risk_penalty_and_empty_portfolio_and_validation():
    candidates = [
        {"id": "risky", "site": "P01", "group": "P01", "upfront_yuan": 10, "net_yuan": 20, "staff": 1, "lead_days": 5, "risk_hours": 15},
        {"id": "safe", "site": "P02", "group": "P02", "upfront_yuan": 10, "net_yuan": 15, "staff": 1, "lead_days": 5, "risk_hours": 1},
    ]
    # With risk_penalty_yuan = 2.0/h: risky utility = 20 - 30 = -10 (dropped!), safe utility = 15 - 2 = +13 (selected!).
    res = optimize_portfolio(candidates, budget_yuan=50, staff_limit=2, max_lead_days=10, max_risk_hours=20, risk_penalty_yuan=2.0)
    assert [r["id"] for r in res["selected"]] == ["safe"]
    # Zero budget -> empty selection, never negative net.
    empty = optimize_portfolio(candidates, budget_yuan=0, staff_limit=2, max_lead_days=10, max_risk_hours=20)
    assert empty["summary"]["selected_count"] == 0 and empty["summary"]["total_net_yuan"] == 0.0

    with pytest.raises(ValueError, match="duplicate"):
        optimize_portfolio([candidates[0], candidates[0]], budget_yuan=50, staff_limit=2, max_lead_days=10, max_risk_hours=20)
    with pytest.raises(ValueError):
        optimize_portfolio(candidates, budget_yuan=-1, staff_limit=2, max_lead_days=10, max_risk_hours=20)
    with pytest.raises(ValueError):
        optimize_portfolio(candidates, budget_yuan=50, staff_limit=True, max_lead_days=10, max_risk_hours=20)


def test_exact_boundary_caps_and_custom_idle_gate():
    candidates = [
        {"id": "exact-a", "site": "P01", "group": "G1", "upfront_yuan": 49999.99, "net_yuan": 60000.01,
         "staff": 2, "lead_days": 15, "risk_hours": 10},
        {"id": "exact-b", "site": "P02", "group": "G2", "upfront_yuan": 50000.01, "net_yuan": 70000.02,
         "staff": 3, "lead_days": 15, "risk_hours": 15},
        {"id": "idle-locked", "site": "P03", "group": "G3", "upfront_yuan": 100.0, "net_yuan": 99999.0,
         "staff": 0, "lead_days": 1, "risk_hours": 0, "requires_idle_confirm": True, "confirm_idle": False},
    ]
    res = optimize_portfolio(
        candidates, budget_yuan=100000.0, staff_limit=5,
        max_lead_days=15, max_risk_hours=15, max_total_risk_hours=25,
    )
    assert {r["id"] for r in res["selected"]} == {"exact-a", "exact-b"}
    assert res["summary"]["total_upfront_yuan"] == pytest.approx(100000.0)
    assert res["summary"]["remaining_budget_yuan"] == pytest.approx(0.0)
    assert res["summary"]["total_risk_hours"] == 25
    assert res["summary"]["remaining_risk_hours"] == 0
    by_id = {r["id"]: r for r in res["candidates"]}
    assert by_id["idle-locked"]["status"] == "review" and "idle" in by_id["idle-locked"]["reasons"]

    # Confirming idle unlocks idle-locked when budget allows.
    unlocked = [dict(c, confirm_idle=True) if c["id"] == "idle-locked" else c for c in candidates]
    res2 = optimize_portfolio(
        unlocked, budget_yuan=100100.0, staff_limit=5,
        max_lead_days=15, max_risk_hours=15, max_total_risk_hours=25,
    )
    assert "idle-locked" in {r["id"] for r in res2["selected"]}


def test_portfolio_frontier_is_monotonic_and_marks_current_budget():
    policy = ENTERPRISE_DEMO["policy"]
    pts = portfolio_frontier(ENTERPRISE_DEMO["projects"], **policy)
    assert len(pts) == 7
    assert pts[0]["budget_yuan"] == 0.0 and pts[0]["total_net_yuan"] == 0.0
    assert sum(1 for p in pts if p["is_current"]) == 1
    current = next(p for p in pts if p["is_current"])
    assert current["budget_yuan"] == pytest.approx(100000.0)
    assert current["total_net_yuan"] == pytest.approx(154500.0)
    nets = [p["total_net_yuan"] for p in pts]
    assert all(nets[i] <= nets[i + 1] + 1e-6 for i in range(len(nets) - 1))
    # Budget 125k & 150k unlock higher-net combination than 100k (or remain monotonic under staff=8).
    assert pts[-1]["total_net_yuan"] >= current["total_net_yuan"]
    with pytest.raises(ValueError, match="budget_points"):
        portfolio_frontier(ENTERPRISE_DEMO["projects"], **policy, budget_points=[])


def test_independent_exhaustive_decimal_audit_passes():
    from tools.verify_portfolio_runtime import audit

    report = audit()
    assert report["success"] is True
    assert report["opsd_frontier_points_verified"] == 7
    assert report["enterprise_frontier_points_verified"] == 7
    assert report["csv_round_trip_verified"] is True
    assert report["ledger_tamper_and_transition_verified"] is True
