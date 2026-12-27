"""Bridge public industrial data to the existing report and dashboard."""
from collections import defaultdict
from datetime import date
from math import fsum
from statistics import correlation, fmean

from apps.report.renderer import render
from domain.energy.analysis_context import AnalysisContext, Period
from domain.energy.report_metrics import derived
from apps.diagnostics.real_plant import get_real_bundle

# One source and explicit measurement / estimate boundaries for each public report.
SOURCES = {
    "OPSD_DE": ("10.25832/household_data/2020-04-15", "German industrial meters",
                "按 UTC 日汇总通过校验的小时购电量。仅对有参考电价的记录估算电费，碳排按 0.5703 kgCO₂/kWh 估算。"),
    "REAL_STEEL_KR": ("10.24432/C52G8C", "Korean steel mill",
                      "每天 96 个采样点。碳排取数据集报告值，电费按样本参考电价估算。"),
    "REAL_FACTORY_25": ("10.5281/zenodo.19180972", "Irish manufacturing facility",
                        "爱尔兰车间用电取自分表的有效读数，剔除全天没有有效采样的记录。总表和光伏不重复计入。电费为情景估算，碳排沿用样本的英国参考因子 0.2174 kgCO₂/kWh。"),
    "REAL_HYBRID_24": ("10.5281/zenodo.15462750", "European steam demand (model input)",
                       "公开研究的模型输入。仅统计 24 小时齐全的用汽日。费用为参考电锅炉成本，碳排按 0.26 tCO₂/t 蒸汽估算。"),
}


def _group(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return groups


def _total(rows, field):
    return round(fsum(r[field] for r in rows if r[field] is not None), 6)


def _summary(rows):
    priced = sum(r["cost"] is not None for r in rows)
    return {"tce": _total(rows, "tce"), "co2": _total(rows, "co2"),
            "cost": _total(rows, "cost") if priced else None,
            "priced": priced, "observations": len(rows)}


def _weather(rows):
    days = []
    for group in _group(rows, lambda r: r["d"]).values():
        temps = [r["temp"] for r in group if r["temp"] is not None]
        if temps and len(temps) == len(group):
            days.append({"t": fmean(temps), "kwh": _total(group, "qty")})
    labels = ["1_≤0℃", "2_0~10℃", "3_10~20℃", "4_20~28℃", "5_28℃以上"]
    bands = _group(days, lambda r: sum(r["t"] > cut for cut in (0, 10, 20, 28)))
    bins = [{"label": labels[i], "days": len(g), "avg_t": round(fmean(d["t"] for d in g), 1),
             "elec": round(fmean(d["kwh"] for d in g), 2), "gas": 0, "steam": 0}
            for i, g in sorted(bands.items())]
    coef = None
    temperatures = [d["t"] for d in days]
    load = [d["kwh"] for d in days]
    if len(set(temperatures)) > 1 and len(set(load)) > 1:
        coef = round(correlation(temperatures, load), 4)
    return bins, {"n": len(days), "elec": coef, "gas": None, "steam": None}


def build(plant_id, forecast="baseline"):
    bundle = get_real_bundle(plant_id, forecast)
    plant = bundle["plant"]
    steam = bundle["trend_unit"] == "t"
    energy, name = ("E03", "蒸汽") if steam else ("E01", "电力")
    rows = []
    for code, group in bundle["daily_by_ws"].items():
        for r in group:
            qty = float(r[bundle["trend_field"]])
            cost = r["能源费用_元"]
            day = date.fromisoformat(r["日期"])
            temp = r.get("日均气温_C")
            rows.append({
                "code": code, "d": day.isoformat(), "day": "周末" if day.weekday() >= 5 else "工作日",
                "qty": qty, "tce": float(r["综合能耗_tce"]),
                "cost": float(cost) if cost not in ("", None) else None,
                "co2": float(r["碳排放_tCO2"]), "temp": float(temp) if temp not in ("", None) else None,
            })
    if not rows:
        raise ValueError("No valid observations")
    rows.sort(key=lambda r: (r["d"], r["code"]))
    days = {r["d"] for r in rows}
    if len({(r["d"], r["code"]) for r in rows}) != len(rows):
        raise ValueError("Duplicate daily meter observation")
    period = Period(date.fromisoformat(min(days)), date.fromisoformat(max(days)))
    context = AnalysisContext(None, period, period)
    totals = _summary(rows)
    totals.update(days=len(days), tce_ex=totals["tce"])
    workshops = []
    groups = _group(rows, lambda r: r["code"])
    for ws in bundle["workshops"]:
        code = ws["code"]
        group = groups.get(code, [])
        if not group:
            continue
        values = _summary(group)
        # These are disjoint meter groups, with no internal steam transfer to subtract.
        workshops.append({
            **ws, **values, "process": "用汽" if steam else "用电", "utility": False,
            "tce_pct": values["tce"] * 100 / totals["tce"] if totals["tce"] else 0,
            "cost_pct": values["cost"] * 100 / totals["cost"] if values["priced"] and totals["cost"] else None,
        })
    workshops.sort(key=lambda w: -w["tce"])
    priced_qty = _total([r for r in rows if r["cost"] is not None], "qty")
    mix = {"name": name, "unit": bundle["trend_unit"], "qty": _total(rows, "qty"),
           "tce": totals["tce"], "cost": totals["cost"], "co2": totals["co2"],
           "price": totals["cost"] / priced_qty if priced_qty else None,
           "tce_pct": 100, "cost_pct": 100 if totals["cost"] else None}
    monthly = []
    for month, group in sorted(_group(rows, lambda r: r["d"][:7]).items()):
        prev = monthly[-1] if monthly else None
        values = _summary(group)
        adjacent = prev and (int(month[:4]) - int(prev["ym"][:4])) * 12 + int(month[5:]) - int(prev["ym"][5:]) == 1
        monthly.append({"ym": month, **values,
                        "mom": (values["tce"] / prev["tce"] - 1) * 100 if adjacent and prev["tce"] else None,
                        "ci": values["co2"] / values["tce"] if values["tce"] else None})
    daytype = []
    for label, group in _group(rows, lambda r: r["day"]).items():
        n = len({r["d"] for r in group})
        priced_days = len({r["d"] for r in group if r["cost"] is not None})
        daytype.append({"name": label, "days": n, "tce": _total(group, "tce") / n,
                        "co2": _total(group, "co2") / n,
                        "cost": _total(group, "cost") / priced_days if priced_days else None})
    bins, corr = _weather(rows)
    alerts = []
    for event in bundle["items"]:
        if event["period"] != "month":
            continue
        rec = event["event_record"]
        monthly_tce = _group(groups[event["workshop_code"]], lambda r: r["d"][:7])
        alerts.append({"ws": event["workshop"], "ym": rec["年月"],
                       "cur": _total(monthly_tce[rec["年月"]], "tce"),
                       "prev": _total(monthly_tce[rec["上月"]], "tce"), "mom": event["value"]})

    doi, title, note = SOURCES[plant_id]
    out = {
        "scope": {"plant_id": plant_id}, "analysis_context": context.periods(),
        "source_info": {"name": plant["short_name"], "data_kind": plant["data_kind"], "title": title, "citation": plant["source"],
                        "doi": doi, "note": note, "quality": bundle.get("quality_issues", []),
                        "forecast": bundle.get("forecast"), "anomalies": len(bundle["items"])},
        "totals": totals, "workshops": workshops, "energy_mix": [mix], "monthly": monthly,
        "daytype": daytype, "temp_bins": bins, "temp_corr": corr, "alerts": alerts,
        "filter_meta": {"min_date": min(days), "max_date": max(days)},
        "ws_meta": {w["code"]: {"name": w["name"], "proc": w["process"]} for w in workshops},
        "en_meta": {energy: {"name": name, "unit": mix["unit"]}},
        "recent_evidence": {"available": False},
        # No production, maintenance or measured savings were supplied.
        "unit_yoy": [], "savings": [], "standby": [], "unit_series": [], "deco": [],
        "baseline": [], "cmp": [], "cusum": [], "save_total": None, "save_cost": None,
        "save_co2": None, "save_pct": None, "save_top2_pct": None,
        "energy_daily": [], "ws_daily": [],
    }
    for r in rows:
        row = {k: r[k] for k in ("d", "code", "tce", "co2", "cost")}
        out["energy_daily"].append({**row, "e": energy, "qty": r["qty"]})
        # qty on the workshop axis is product output, not meter consumption.
        out["ws_daily"].append({**row, "day": r["day"], "qty": 0, "prod": None, "ue": None})
    out["derived"] = {**derived(out), "clean_ledgers_present": False}
    return out


def report(plant_id, forecast="baseline"):
    return render(build(plant_id, forecast))
