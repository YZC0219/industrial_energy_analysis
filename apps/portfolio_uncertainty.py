"""Application service for cross-plant portfolio uncertainty & stress-test analysis."""
from __future__ import annotations

from apps import opsd_portfolio_plan, portfolio_ledger
from intelligence.optimization.portfolio_uncertainty import analyze_portfolio_uncertainty

_PARAM_KEYS = (
    "tariff_volatility",
    "forecast_error_std",
    "forecast_bias",
    "tariff_correlation",
    "simulations",
    "seed",
    "stress_shocks",
)


def _extract_params(params: dict | None) -> dict:
    if not params:
        return {}
    return {k: params[k] for k in _PARAM_KEYS if k in params and params[k] is not None}


def _items_from_snapshot(snapshot: dict) -> list[dict]:
    selected = snapshot.get("selected") or []
    if not selected:
        raise ValueError("empty_portfolio_selection")
    runs = snapshot.get("runs")
    is_multi_run = isinstance(runs, int) and not isinstance(runs, bool) and runs > 0

    items: list[dict] = []
    for raw in selected:
        upfront = float(raw["upfront_yuan"])
        net = float(raw["net_yuan"])
        saving_raw = raw.get("saving_yuan")
        if saving_raw is not None:
            saving_val = float(saving_raw)
            if is_multi_run:
                # OPSD snapshots store single-run saving_yuan alongside multi-run net_yuan.
                gross_saving: float | None = round(saving_val * runs, 2)
            elif saving_val >= net:
                gross_saving = saving_val
            else:
                # Custom projects may supply single-run saving without runs count; fall back to net + upfront.
                gross_saving = None
        else:
            gross_saving = None

        items.append({
            "id": raw["id"],
            "site": raw["site"],
            "title": raw.get("title") or raw["id"],
            "upfront_yuan": upfront,
            "net_yuan": net,
            "saving_yuan": gross_saving,
        })
    return items


def analyze_items(items: list[dict], params: dict | None = None) -> dict:
    """Run Monte Carlo uncertainty analysis directly on caller-supplied portfolio items."""
    return analyze_portfolio_uncertainty(items, **_extract_params(params))


def analyze_proposal(proposal_id: str, params: dict | None = None) -> dict:
    """Load a saved portfolio proposal from the SQLite ledger and analyze its selected items."""
    prop = portfolio_ledger.store().get(proposal_id)
    snapshot = prop["snapshot"]
    items = _items_from_snapshot(snapshot)
    result = analyze_items(items, params)
    return {
        "proposal_id": prop["id"],
        "title": prop["title"],
        "status": prop["status"],
        "revision": prop["revision"],
        "source": snapshot.get("source"),
        "portfolio_token": snapshot.get("portfolio_token"),
        **result,
    }


def analyze_demo(params: dict | None = None) -> dict:
    """Run uncertainty analysis on the default OPSD optimal portfolio for immediate UI preview."""
    plan = opsd_portfolio_plan.optimize_opsd(dict(opsd_portfolio_plan.DEFAULT_OPSD_POLICY))
    items = _items_from_snapshot(plan)
    result = analyze_items(items, params)
    return {
        "source": "opsd_demo",
        "date_utc": plan.get("date_utc"),
        "runs": plan.get("runs"),
        "portfolio_token": plan.get("portfolio_token"),
        **result,
    }
