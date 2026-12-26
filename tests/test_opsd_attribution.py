"""Time alignment, evidence quality and counterexamples for industrial meter attribution."""
from collections import Counter
from datetime import date, timedelta
import csv
import json

import pandas as pd
import pytest

from apps import opsd
from domain.energy.meter_attribution import CHANNELS, HEADER, Reading, attribute, read_channels
from tools.opsd_context_audit import channel_days
from tools.opsd_model_backtest import export


def _day(when, hours):
    return {"date_utc": when, "hours": hours, "actual_kwh": sum(hours), "estimated": [0]*24}


def _policy(error=30):
    return {"forecast_kwh": 270-error, "error_kwh": error, "status": "high" if error > 0 else "low",
            "limit_kwh": 2}


def _sample(name="compressor", site="industrial3", increases=(1000, 1000, 1000)):
    prior = _day("2024-02-22", [10]*24)
    now = _day("2024-02-29", [10]*7 + [20]*3 + [10]*14)
    base = [5000]*24
    current = base.copy()
    for hour, increase in enumerate(increases, 7):
        current[hour] += increase
    meters = {(site, now["date_utc"], name): Reading(0, tuple(current)),
              (site, prior["date_utc"], name): Reading(0, tuple(base))}
    return now, prior, meters


def test_observed_grid_window_is_separate_from_forecast_error():
    now, prior, meters = _sample()
    result = attribute("industrial3", now, prior, _policy(24), meters, estimated_history=False)
    assert result["grid_delta_kwh"] == 30 and result["reference_gap_kwh"] == -6
    assert result["window"] == {"start_hour": 7, "end_hour": 10, "today_kwh": 60,
                                "prior_kwh": 30, "delta_kwh": 30, "hourly_delta_kwh": [10, 10, 10]}
    lead = result["channels"]["lead"]
    assert lead["meter"] == "DE_KN_industrial3_compressor"
    assert lead["delta_kwh"] == 3 and lead["matching_hours"] == 3
    assert result["channels"]["checked"] == 1
    assert result["channels"]["missing"] == len(CHANNELS["industrial3"]) - 1
    with pytest.raises(ValueError, match="reconcile"):
        attribute("industrial3", now, prior, {**_policy(), "forecast_kwh": 50}, meters,
                  estimated_history=False)


@pytest.mark.parametrize(("name", "sign"), [("pv", -1), ("storage_charge", 1), ("storage_decharge", -1)])
def test_generation_and_battery_directions(name, sign):
    for change in (-1, 1):
        now, prior, meters = _sample(name, "industrial2", (change*2000,)*3)
        outcome = attribute("industrial2", now, prior, _policy(), meters, estimated_history=False)
        assert bool(outcome["channels"]["lead"]) == (sign == change)


@pytest.mark.parametrize("changes", [
    (9000, 0, 0), (999, 999, 999), (-4000, -4000, -4000), (3000, 3000, -3000, -4000),
])
def test_one_hour_tiny_opposite_or_daily_reversal_is_not_a_lead(changes):
    now, prior, meters = _sample(increases=changes)
    claim = attribute("industrial3", now, prior, _policy(), meters, estimated_history=False)
    assert claim["reason"] == "grid_only" and claim["channels"]["lead"] is None


def test_no_cross_site_date_or_interpolation_fallthrough():
    now, prior, meters = _sample()
    def why(site="industrial3", day=prior, series=meters, policy=None, marked=False):
        return attribute(site, now, day, policy or _policy(), series, estimated_history=marked)
    assert why(site="industrial2")["channels"]["checked"] == 0
    assert why(day=None) == {"reason": "no_pair"}
    assert why(day={**prior, "date_utc": "2024-02-21"}) == {"reason": "no_pair"}
    assert why(policy={**_policy(), "status": "normal"}) is None
    assert why(series=None)["reason"] == "missing_context"
    assert why(policy={**_policy(), "limit_kwh": 0})["reason"] == "zero_limit"
    for error in (-70, 80):
        assert why(policy=_policy(error))["reason"] == "reference"
    assert why(marked=True)["reason"] == "estimates"
    key = next(iter(meters))
    meters[key] = meters[key]._replace(estimated=1)
    assert why()["channels"]["estimated"] == 1 and why()["channels"]["lead"] is None
    prior["estimated"][19] = 1
    assert why()["reason"] == "estimates"


def test_channel_ingestion_keeps_wh_and_excludes_bad_days():
    name = "DE_KN_industrial1_pv_1"
    frame = pd.DataFrame({name: list(range(2881)), "interpolated": ""},
                         index=pd.date_range("2024-02-28", periods=2881, freq="min", tz="UTC"))
    frame.iloc[3, 0] = -1
    frame.iloc[1460, 1] = "DE_KN_industrial1_pv_11"
    frame.iloc[1500, 1] = name + " | DE_KN_industrial2_pv"
    clean = channel_days(frame, "industrial1", "pv_1")
    assert clean.columns.to_list() == HEADER and len(clean) == 1
    assert clean.iloc[0].date_utc == "2024-02-29"
    assert clean.iloc[0].estimated_intervals == 2
    raw = clean.to_csv(index=False).encode()
    parsed = read_channels(raw)
    assert parsed["industrial1", "2024-02-29", "pv_1"] == Reading(2, (60000,)*24)
    with pytest.raises(ValueError):
        read_channels(raw + raw.splitlines(keepends=True)[1])
    with pytest.raises(ValueError):
        read_channels(raw.replace(b"pv_1", b"ev"))


def test_every_claim_in_both_modes_matches_the_two_audited_meter_days():
    context = read_channels(opsd.CONTEXT.read_bytes())
    counts = Counter()
    for site in CHANNELS:
        data = json.loads(opsd.site_json(site))
        assert data["context_available"]
        for i, day in enumerate(data["days"]):
            for mode, policy in (("auto", day["auto"]), ("baseline", day)):
                detail = policy["attribution"]
                assert bool(detail) == (policy["status"] in ("high", "low"))
                if not detail:
                    continue
                counts[mode, detail["reason"]] += 1
                prior = data["days"][i-7]
                assert (date.fromisoformat(detail["prior_date"]) + timedelta(days=7)).isoformat() == day["date_utc"]
                assert detail["grid_delta_kwh"] == pytest.approx(day["actual_kwh"] - prior["actual_kwh"])
                assert detail["grid_delta_kwh"] + detail["reference_gap_kwh"] == pytest.approx(policy["error_kwh"])
                if detail["reason"] != "coincidence":
                    assert not detail.get("channels", {}).get("lead")
                    continue
                assert day["auto"]["clean"] and policy["limit_kwh"] > 0
                cover = detail["channels"]
                assert sum(cover[k] for k in ("checked", "estimated", "missing")) == len(CHANNELS[site])
                window, clue = detail["window"], cover["lead"]
                shift = [a-b for a,b in zip(day["hours"], prior["hours"])]
                lo, hi = window["start_hour"], window["end_hour"]
                assert hi-lo == 3 and 0 <= lo < hi <= 24
                assert window["delta_kwh"] == pytest.approx(sum(shift[lo:hi]))
                sense = 1 if policy["error_kwh"] > 0 else -1
                assert sense * window["delta_kwh"] == pytest.approx(
                    max(sense*sum(shift[j:j+3]) for j in range(22)))
                readings = []
                for reading, field in ((day, "today_kwh"), (prior, "prior_kwh")):
                    channel = context[site, reading["date_utc"], clue["channel"]]
                    assert not channel.estimated
                    assert sum(channel.wh[lo:hi]) / 1000 == clue[field]
                    readings.append(channel.wh)
                a,b = readings
                assert window["hourly_delta_kwh"] == pytest.approx(shift[lo:hi])
                assert clue["hourly_delta_kwh"] == [(a[j]-b[j])/1000 for j in range(lo, hi)]
                assert sum(clue["aligned"]) == clue["matching_hours"]
                assert (sum(a)-sum(b))/1000 == clue["daily_delta_kwh"]
                assert clue["delta_kwh"] == pytest.approx(clue["today_kwh"] - clue["prior_kwh"])
                relation = -1 if clue["inverse"] else 1
                assert relation * clue["daily_delta_kwh"] * sense > 0
                assert sum(shift[j]*sense > 0 and (a[j]-b[j])*sense*relation > 0
                           for j in range(lo, hi)) == clue["matching_hours"] >= 2
    assert counts["auto", "coincidence"] == 47
    assert counts["auto", "grid_only"] == 30
    assert counts["auto", "reference"] == 7
    assert counts["auto", "estimates"] == 14
    assert sum(counts.values()) == 205


def test_bad_optional_file_cannot_leave_a_stale_explanation(monkeypatch, tmp_path):
    full = json.loads(opsd.site_json("industrial3"))
    source = tmp_path / "bad.csv"
    monkeypatch.setattr(opsd, "CONTEXT", source)
    for present in [False, True]:
        if present:
            source.write_text("mismatched", encoding="utf8")
        limited = json.loads(opsd.site_json("industrial3"))
        assert not limited["context_available"] and limited["backtest"] == full["backtest"]
        assert not any((d["auto"]["attribution"] or {}).get("channels") for d in limited["days"])
    with pytest.raises(ValueError, match="channel"):
        export(tmp_path / "incomplete")
    assert not (tmp_path / "incomplete").exists()


def test_export_is_auditable_and_never_overwrites(tmp_path):
    out = tmp_path / "replay"
    export(out)
    for key, count in {"scores": 15, "issues": 236, "predictions": 1636, "flags": 205}.items():
        with (out / f"{key}.csv").open(encoding="utf-8-sig", newline="") as stream:
            records = list(csv.DictReader(stream))
        assert len(records) == count
        if key == "flags":
            assert sum(r["mode"] == "auto" for r in records) == 98
            target = next(r for r in records if r["mode"] == "auto" and r["site"] == "industrial3"
                          and r["date_utc"] == "2016-12-28")
            assert target["channel"] == "DE_KN_industrial3_ventilation"
            assert float(target["channel_window_kwh"]) == 25.25
    with pytest.raises(FileExistsError):
        export(out)
