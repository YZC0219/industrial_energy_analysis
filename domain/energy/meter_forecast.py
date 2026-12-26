"""Site-local weekly forecasts. Sunday decisions are frozen before the first target day."""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from domain.energy.meter_replay import screen

MODELS = ("median4", "last_week", "weighted4", "ridge")
TRAIN_DAYS, WINDOW_DAYS, MIN_DAYS = 364, 84, 28
RIDGE_PENALTY = 10.0


def _ridge(train: np.ndarray, y: np.ndarray, future: np.ndarray) -> np.ndarray:
    """Standardize on this fold only. An unpenalized intercept and a nonnegative output."""
    center, scale = train.mean(axis=0), train.std(axis=0)
    scale[scale < 1e-9] = 1.0
    z = (train - center) / scale
    beta = np.linalg.solve(z.T @ z + RIDGE_PENALTY * np.eye(z.shape[1]), z.T @ (y - y.mean()))
    return np.maximum(0.0, y.mean() + ((future - center) / scale) @ beta)


def _metrics(y: np.ndarray, pred: np.ndarray) -> dict:
    if not len(y):
        return {"mae_kwh": None, "wape_pct": None}
    ae = np.abs(y - pred)
    return {"mae_kwh": round(float(ae.mean()), 6),
            "wape_pct": round(float(100 * ae.sum() / y.sum()), 3) if y.sum() > 0 else None}


def _number(value: float) -> float | None:
    return float(value) if np.isfinite(value) else None


def _select(y, forecasts, clean, first):
    """Compare prior *issued* forecasts on identical, observed dates. No in-sample refit."""
    start = max(0, first - WINDOW_DAYS)
    ix = np.flatnonzero(clean[start:first] & np.isfinite(forecasts[start:first]).all(axis=1)) + start
    if not len(ix):
        return 0, 0, dict.fromkeys(MODELS)
    # Integer micro-kWh keep ties deterministic. In a tie, prefer the earlier model in MODELS.
    total = np.rint(np.abs(forecasts[ix] - y[ix, None]) * 1e6).astype(np.int64).sum(axis=0)
    mae = dict(zip(MODELS, (total / (len(ix) * 1e6)).round(6).tolist(), strict=True))
    return (int(total.argmin()) if len(ix) >= MIN_DAYS else 0), len(ix), mae


def backtest(rows: list[dict]) -> dict:
    """One contiguous UTC calendar from a single audited grid meter, with explicit gaps."""
    if not rows:
        raise ValueError("Expected at least one meter day")
    dates = pd.DatetimeIndex([row["date_utc"] for row in rows])
    if (dates.tz is not None or not dates.equals(dates.normalize()) or dates.hasnans
            or not dates.equals(pd.date_range(dates[0], periods=len(rows)))):
        raise ValueError("Expected consecutive UTC dates, including excluded days")
    y = np.array([row["actual_kwh"] for row in rows], dtype=float)
    if np.isinf(y).any() or (y < 0).any():
        raise ValueError("Invalid grid imports")
    observed = np.isfinite(y) & np.array([not any(row["estimated"]) for row in rows])
    prior = np.arange(len(y))[:, None] - np.array([7, 14, 21, 28])
    lags = np.where(prior >= 0, y[prior.clip(min=0)], np.nan)
    complete = np.isfinite(lags).all(axis=1)
    clean = observed & complete & observed[prior.clip(min=0)].all(axis=1)
    features = np.column_stack((lags, np.eye(7)[dates.weekday]))
    forecasts = np.full((len(rows), len(MODELS)), np.nan)
    forecasts[:, 0] = np.median(lags, axis=1).round(6)
    forecasts[:, 1] = lags[:, 0]
    forecasts[:, 2] = (lags @ np.array([.4, .3, .2, .1])).round(6)

    issues, daily = {}, []
    auto = np.full(len(rows), np.nan)
    evaluated = np.zeros(len(rows), dtype=bool)
    first = 0
    while first < len(y):
        cutoff = dates[first].date() - timedelta(days=dates[first].weekday() + 1)
        stop = min(len(y), first + 7 - dates[first].weekday())
        start = max(0, first - TRAIN_DAYS)
        train = np.flatnonzero(clean[start:first]) + start
        # Lag 7 for a Sunday is the previous Sunday, so every feature is known at cutoff.
        if len(train) >= MIN_DAYS:
            forecasts[first:stop, 3] = _ridge(features[train], y[train], features[first:stop]).round(6)
        winner, n, scores = _select(y, forecasts, clean, first)
        ready = n >= MIN_DAYS
        stamp = cutoff.isoformat()
        issues[stamp] = {
            "model": MODELS[winner], "ready": ready, "train_days": len(train),
            "window_start": (cutoff - timedelta(days=WINDOW_DAYS-1)).isoformat(),
            "validation_days": n, "mae_kwh": scores,
        }
        for i in range(first, stop):
            # Apply the same four-lag availability rule to every deployed forecast.
            if complete[i]:
                auto[i] = forecasts[i, winner]
            evaluated[i] = ready and clean[i] and np.isfinite(forecasts[i]).all()
            daily.append({
                "as_of": stamp, "model": MODELS[winner], "forecast_kwh": _number(auto[i]),
                "predictions": {name: _number(v) for name, v in zip(MODELS, forecasts[i], strict=True)},
                "clean": bool(clean[i]), "evaluated": bool(evaluated[i]),
            })
        first = stop

    errors, limits, states = screen(pd.Series(y), pd.Series(auto))
    for row, error, limit, state in zip(daily, errors, limits, states, strict=True):
        row.update(error_kwh=_number(error), limit_kwh=_number(limit), status=state)

    scores = {name: _metrics(y[evaluated], forecasts[evaluated, i])
              for i, name in enumerate(MODELS)}
    scores["auto"] = _metrics(y[evaluated], auto[evaluated])
    # Retrospective scores are computed after the replay and never enter a weekly decision.
    best = min(MODELS, key=lambda key: scores[key]["mae_kwh"]) if evaluated.any() else None
    base_loss = np.abs(y[evaluated] - forecasts[evaluated, 0]).sum()
    auto_loss = np.abs(y[evaluated] - auto[evaluated]).sum()
    summary = {
        "scored_days": int(evaluated.sum()), "metrics": scores, "best_fixed": best,
        "auto_mae_change_pct": round(float(100*(auto_loss/base_loss - 1)), 4) if base_loss else None,
        "selection_days": {name: sum(row["evaluated"] and row["model"] == name
                                     for row in daily) for name in MODELS},
        "high_days": int(states.eq("high").sum()), "low_days": int(states.eq("low").sum()),
        "screened_days": int(states.isin(["normal", "high", "low"]).sum()),
        "window_days": WINDOW_DAYS, "minimum_days": MIN_DAYS, "training_window_days": TRAIN_DAYS,
    }
    return {"summary": summary, "issues": issues, "days": daily}
