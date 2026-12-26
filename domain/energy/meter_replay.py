"""Pure OPSD replay rules shared by the command line and the workbench."""
import numpy as np
import pandas as pd

METERS = [f"DE_KN_industrial{i}_grid_import" for i in (1, 2, 3)]
HOURS = [f"h{i:02}_kwh" for i in range(24)]
FLAGS = ["missing_intervals", "counter_drops", "spikes"]


def screen(y: pd.Series, expected: pd.Series):
    """Use the past errors of this forecast series only, never the current error."""
    residual = (y - expected).round(6)
    # The day's actual use is unknown until day close. Exclude it from calibration.
    limit = residual.abs().shift(1).rolling(56, min_periods=28).quantile(.95).round(6)
    state = pd.Series("normal", index=y.index)
    state[residual > limit] = "high"
    state[residual < -limit] = "low"
    state[limit.isna()] = "calibrating"
    state[expected.isna()] = "insufficient_history"
    state[y.isna()] = "unavailable"
    return residual, limit, state


def replay(frame):
    """Issue one Monday–Sunday forecast at the close of each Sunday."""
    if frame.empty or not frame.meter.isin(METERS).all():
        raise ValueError("Expected industrial grid import meters")
    runs = []
    for meter, group in frame.groupby("meter"):
        dates = pd.to_datetime(group.date_utc, format="%Y-%m-%d", errors="raise")
        if (dates.isna().any() or dates.duplicated().any() or dates.dt.tz is not None
                or not dates.equals(dates.dt.normalize())):
            raise ValueError("Expected one record per meter and UTC day")
        if not pd.api.types.is_bool_dtype(group.reconciled) or group.reconciled.isna().any():
            raise ValueError("Expected boolean reconciliation status")
        good = group.loc[group.reconciled]
        amounts = good[HOURS + ["daily_kwh"]].to_numpy(dtype=float)
        if (not np.isfinite(amounts).all() or (amounts < 0).any()
                or good[FLAGS].isna().any().any() or not good[FLAGS].eq(0).all().all()
                or not np.allclose(amounts[:, :-1].sum(axis=1), amounts[:, -1], rtol=0, atol=1e-7)):
            raise ValueError("Reconciled row failed hourly validation")
        # Preserve gaps, including rows physically omitted from the input.
        y = pd.Series(group.daily_kwh.where(group.reconciled).to_numpy(dtype=float),
                      index=dates).sort_index().asfreq("D")
        lags = pd.concat([y.shift(n) for n in (7, 14, 21, 28)], axis=1)
        expected = lags.median(axis=1, skipna=False)
        residual, limit, state = screen(y, expected)
        runs.append(pd.DataFrame({
            "meter": meter, "date_utc": y.index,
            "forecast_as_of": y.index - pd.to_timedelta(y.index.weekday + 1, unit="D"),
            "actual_kwh": y, "forecast_kwh": expected, "last_week_kwh": y.shift(7),
            "error_kwh": residual, "limit_kwh": limit, "status": state,
        }))
    return pd.concat(runs, ignore_index=True)


def summarize(days):
    rows = []
    for meter, group in days.groupby("meter"):
        scored = group.dropna(subset=["error_kwh"])
        naive = (scored.actual_kwh - scored.last_week_kwh).abs()
        rows.append({
            "meter": meter, "valid_days": int(group.actual_kwh.count()),
            "scored_days": len(scored), "mae_kwh": scored.error_kwh.abs().mean(),
            "last_week_mae_kwh": naive.mean(),
            "screened_days": int(group.status.isin(["normal", "high", "low"]).sum()),
            "high_days": int(group.status.eq("high").sum()),
            "low_days": int(group.status.eq("low").sum()),
        })
    return pd.DataFrame(rows).round(3)


def hour_change(today: dict, previous: dict | None) -> dict | None:
    """Largest hourly change vs the same weekday, never an allocation of forecast error."""
    if previous is None or today["hours"] is None or previous["hours"] is None:
        return None
    shifts = [round(now - then, 3)
              for now, then in zip(today["hours"], previous["hours"], strict=True)]
    hour = max(range(24), key=lambda h: abs(shifts[h]))
    return {
        "hour": hour,
        "delta_kwh": shifts[hour],
        "daily_delta_kwh": round(sum(shifts), 3),
        "uses_estimates": bool(today["estimated"][hour] or previous["estimated"][hour]),
    }
