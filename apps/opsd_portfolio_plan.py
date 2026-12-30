"""Cross-plant investment portfolio optimization over frozen OPSD forecasts or custom projects."""
from __future__ import annotations

import csv
import io
from decimal import Decimal, InvalidOperation

from apps import opsd_priorities
from apps.opsd_portfolio import SITES
from domain.energy.grid_cost import scaled
from domain.energy.remediation import Conflict
from intelligence.optimization.portfolio_optimizer import optimize_with_frontier

VERSION = "opsd-portfolio-opt-v1"
CSV_COLUMNS = (
    "id", "site", "group", "title", "upfront_yuan", "net_yuan", "saving_yuan",
    "staff", "lead_days", "risk_hours", "payback_runs", "requires_idle_confirm", "confirm_idle",
)

# Illustrative per-option implementation effort & investment assumptions for real OPSD sites.
EXAMPLE_OPTION_PARAMS: dict[str, dict] = {
    "5": {"upfront_yuan": 6.0, "per_run_yuan": 0.50, "staff": 1, "lead_days": 3},
    "10": {"upfront_yuan": 6.0, "per_run_yuan": 0.50, "staff": 1, "lead_days": 5},
    "reserve": {"upfront_yuan": 6.0, "per_run_yuan": 0.50, "staff": 1, "lead_days": 7},
    "20": {"upfront_yuan": 10.0, "per_run_yuan": 0.50, "staff": 2, "lead_days": 14},
    "idle": {"upfront_yuan": 12.0, "per_run_yuan": 0.50, "staff": 2, "lead_days": 10},
}

DEFAULT_OPSD_POLICY: dict = {
    "date_utc": "2016-11-29",
    "mode": "auto",
    "runs": 12,
    "budget_yuan": 15.0,
    "staff_limit": 2,
    "schedule_mode": "parallel",
    "max_lead_days": 14,
    "max_payback_runs": 6,
    "max_review_hours": 24,
    "max_total_risk_hours": 24,
    "max_projects": 3,
    "risk_penalty_yuan": 0.0,
    "confirm_idle": False,
}

# Enterprise-scale illustrative example (CNY 100,000 budget across 3 plants, 8 mutually-exclusive/independent projects).
ENTERPRISE_DEMO: dict = {
    "policy": {
        "budget_yuan": 100000.0,
        "staff_limit": 8,
        "schedule_mode": "parallel",
        "max_lead_days": 45,
        "max_risk_hours": 24,
        "max_total_risk_hours": 45,
        "max_projects": 5,
        "max_payback_runs": 18,
        "risk_penalty_yuan": 0.0,
    },
    "projects": [
        {"id": "P01-vfd-basic", "site": "P01", "group": "P01:air", "title": "一厂空压机变频（基础档）",
         "title_en": "Plant 1 Compressor VFD (Basic)", "upfront_yuan": 28000.0, "net_yuan": 42000.0,
         "saving_yuan": 5833.33, "staff": 2, "lead_days": 20, "risk_hours": 6, "payback_runs": 5},
        {"id": "P01-vfd-full", "site": "P01", "group": "P01:air", "title": "一厂空压集群联控改造（进阶互斥）",
         "title_en": "Plant 1 Compressor Fleet Control (Advanced)", "upfront_yuan": 52000.0, "net_yuan": 78000.0,
         "saving_yuan": 10833.33, "staff": 3, "lead_days": 35, "risk_hours": 10, "payback_runs": 5},
        {"id": "P01-waste-heat", "site": "P01", "group": "P01:heat", "title": "一厂熔炼余热预热回用",
         "title_en": "Plant 1 Furnace Waste-Heat Recovery", "upfront_yuan": 45000.0, "net_yuan": 61000.0,
         "saving_yuan": 8833.33, "staff": 3, "lead_days": 40, "risk_hours": 12, "payback_runs": 6},
        {"id": "P02-shift-buf", "site": "P02", "group": "P02:shift", "title": "二厂机加工留余量移峰",
         "title_en": "Plant 2 Machining Buffered Shift", "upfront_yuan": 12000.0, "net_yuan": 26500.0,
         "saving_yuan": 3208.33, "staff": 1, "lead_days": 10, "risk_hours": 5, "payback_runs": 4},
        {"id": "P02-chiller", "site": "P02", "group": "P02:hvac", "title": "二厂冷机出水温度自适应优化",
         "title_en": "Plant 2 Chiller Reset Optimization", "upfront_yuan": 22000.0, "net_yuan": 36000.0,
         "saving_yuan": 4833.33, "staff": 2, "lead_days": 18, "risk_hours": 8, "payback_runs": 5},
        {"id": "P03-pump-vfd", "site": "P03", "group": "P03:pump", "title": "三厂循环水泵变频与压差优化",
         "title_en": "Plant 3 Cooling Pump VFD & Pressure Control", "upfront_yuan": 18000.0, "net_yuan": 31000.0,
         "saving_yuan": 4083.33, "staff": 2, "lead_days": 15, "risk_hours": 7, "payback_runs": 5},
        {"id": "P03-kiln-insul", "site": "P03", "group": "P03:kiln", "title": "三厂烘道保温升级（长周期）",
         "title_en": "Plant 3 Oven Insulation Upgrade (Long Lead)", "upfront_yuan": 30000.0, "net_yuan": 55000.0,
         "saving_yuan": 7083.33, "staff": 2, "lead_days": 60, "risk_hours": 9, "payback_runs": 5},
        {"id": "P03-idle-stop", "site": "P03", "group": "P03:idle", "title": "三厂非生产时段强制停机（高风险待确认）",
         "title_en": "Plant 3 Forced Idle Shutdown (High Risk)", "upfront_yuan": 8000.0, "net_yuan": 48000.0,
         "saving_yuan": 4666.67, "staff": 1, "lead_days": 7, "risk_hours": 32, "payback_runs": 2,
         "requires_idle_confirm": True, "confirm_idle": False},
    ],
}

OPTION_LABELS = {
    "5": ("5% 移峰", "5% shift"),
    "10": ("10% 移峰", "10% shift"),
    "20": ("20% 移峰", "20% shift"),
    "reserve": ("10% 留余量移峰", "10% buffered shift"),
    "idle": ("10% 加停机 1 kW", "10% + 1 kW idle shutdown"),
}


def _json_numbers(value):
    """Browser JSON export writes 12.0 as 12. Give both the same fingerprint."""
    if isinstance(value, dict):
        return {k: _json_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_numbers(v) for v in value]
    return int(value) if type(value) is float and value.is_integer() else value


def _portfolio_token(payload: dict) -> str:
    from apps.decisions import fingerprint

    fields = {
        "version": payload["version"],
        "source": payload["source"],
        "date_utc": payload.get("date_utc"),
        "mode": payload.get("mode"),
        "runs": payload.get("runs"),
        "site_meta": payload.get("site_meta"),
        "site_errors": payload.get("site_errors"),
        "policy": payload["policy"],
        "summary": payload["summary"],
        "selected": payload["selected"],
        "candidates": payload["candidates"],
        "frontier": payload["frontier"],
    }
    if "schedule" in payload:
        fields.update(schedule=payload["schedule"], sites=payload.get("sites"),
                      confirm_idle=payload.get("confirm_idle"),
                      assumption_source=payload["assumption_source"])
        fields = _json_numbers(fields)
    return fingerprint(fields)


def projects_csv_template(sample: bool = False) -> str:
    """Return a UTF-8 CSV template (blank or prefilled with the CNY 100k enterprise demo)."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    if sample:
        for p in ENTERPRISE_DEMO["projects"]:
            writer.writerow([
                p["id"], p["site"], p.get("group", p["site"]), p["title"],
                f"{p['upfront_yuan']:.2f}", f"{p['net_yuan']:.2f}",
                "" if p.get("saving_yuan") is None else f"{p['saving_yuan']:.2f}",
                p["staff"], p["lead_days"], p["risk_hours"],
                "" if p.get("payback_runs") is None else p["payback_runs"],
                "true" if p.get("requires_idle_confirm") else "false",
                "true" if p.get("confirm_idle") else "false",
            ])
    return buf.getvalue()


def _parse_bool(raw: str) -> bool:
    text = raw.strip().lower()
    if text in ("", "false", "0", "no"):
        return False
    if text in ("true", "1", "yes"):
        return True
    raise ValueError("invalid_portfolio_csv")


def _parse_nonneg_int(raw: str, upper: int, *, optional: bool = False) -> int | None:
    text = raw.strip()
    if not text:
        if optional:
            return None
        raise ValueError("invalid_portfolio_csv")
    if not text.isdigit():
        raise ValueError("invalid_portfolio_csv")
    val = int(text)
    if not 0 <= val <= upper:
        raise ValueError("invalid_portfolio_csv")
    return val


def _parse_money(raw: str, *, allow_negative: bool = False, optional: bool = False) -> float | None:
    text = raw.strip()
    if not text:
        if optional:
            return None
        raise ValueError("invalid_portfolio_csv")
    try:
        val = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("invalid_portfolio_csv") from exc
    # Exactly the same monetary range as the approval request. Comparing
    # with the round-tripped Decimal rejects sub-cent strings lost by float().
    if (not val.is_finite() or val.copy_abs() > 10**9 or (not allow_negative and val < 0)
            or Decimal(str(float(val))) != val):
        raise ValueError("invalid_portfolio_csv")
    scaled(abs(float(val)), 100, 10**9)
    return float(val)


def parse_projects_csv(raw_csv: str) -> list[dict]:
    """Strictly parse a UTF-8 CSV of multi-plant candidate projects (1..100 rows)."""
    if not isinstance(raw_csv, str) or not raw_csv.strip():
        raise ValueError("invalid_portfolio_csv")
    text = raw_csv.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or tuple(f.strip() for f in reader.fieldnames) != CSV_COLUMNS:
        raise ValueError("invalid_portfolio_csv_headers")
    reader.fieldnames = list(CSV_COLUMNS)
    projects = []
    seen_ids = set()
    for row in reader:
        if None in row or any(v is None for v in row.values()):
            raise ValueError("invalid_portfolio_csv")
        if all(not str(v).strip() for v in row.values()):
            continue
        pid = row["id"].strip()
        site = row["site"].strip()
        group = row["group"].strip() or site
        title = row["title"].strip()
        if not pid or not site or not title or len(pid) > 64 or len(site) > 64 or len(group) > 64 or len(title) > 1200:
            raise ValueError("invalid_portfolio_csv")
        if pid in seen_ids:
            raise ValueError("duplicate_candidate_id")
        seen_ids.add(pid)
        projects.append({
            "id": pid,
            "site": site,
            "group": group,
            "title": title,
            "title_en": title,
            "upfront_yuan": _parse_money(row["upfront_yuan"], allow_negative=False),
            "net_yuan": _parse_money(row["net_yuan"], allow_negative=True),
            "saving_yuan": _parse_money(row["saving_yuan"], allow_negative=True, optional=True),
            "staff": _parse_nonneg_int(row["staff"], 10000),
            "lead_days": _parse_nonneg_int(row["lead_days"], 3650),
            "risk_hours": _parse_nonneg_int(row["risk_hours"], 10000),
            "payback_runs": _parse_nonneg_int(row["payback_runs"], 10000, optional=True),
            "requires_idle_confirm": _parse_bool(row["requires_idle_confirm"]),
            "confirm_idle": _parse_bool(row["confirm_idle"]),
        })
        if len(projects) > 100:
            raise ValueError("too_many_portfolio_projects")
    if not projects:
        raise ValueError("empty_portfolio_csv")
    return projects


def _optimize(candidates: list[dict], request: dict, risk_limit: int) -> dict:
    return optimize_with_frontier(
        candidates, budget_yuan=request["budget_yuan"], staff_limit=request["staff_limit"],
        schedule_mode=request.get("schedule_mode", "parallel"),
        max_lead_days=request["max_lead_days"], max_risk_hours=risk_limit,
        max_total_risk_hours=request.get("max_total_risk_hours"),
        max_projects=request.get("max_projects"), max_payback_runs=request.get("max_payback_runs"),
        risk_penalty_yuan=request.get("risk_penalty_yuan", 0.0),
    )


def optimize_opsd(request: dict) -> dict:
    """Build real frozen-forecast candidates across German industrial sites 1-3 and optimize."""
    date_utc = request["date_utc"]
    mode = request.get("mode", "auto")
    sites = tuple(request.get("sites") or SITES)
    runs = request["runs"]
    confirm_idle = request.get("confirm_idle", False)
    # Pydantic includes None for fields omitted inside a partial override.
    overrides = {k: {key: v for key, v in changes.items() if v is not None}
                 for k, changes in (request.get("option_overrides") or {}).items()
                 if any(v is not None for v in changes.values())}
    assumption_source = "entered" if overrides else "example"

    candidates = []
    site_meta = {}
    site_errors = {}

    for site in sites:
        costs = {}
        eff_params = {}
        for key, base in EXAMPLE_OPTION_PARAMS.items():
            ov = overrides.get(key) or {}
            upfront = ov.get("upfront_yuan", base["upfront_yuan"])
            per_run = ov.get("per_run_yuan", base["per_run_yuan"])
            staff = ov.get("staff", base["staff"])
            lead_days = ov.get("lead_days", base["lead_days"])
            idle_ok = ov.get("confirm_idle", confirm_idle)
            costs[key] = {"upfront_yuan": upfront, "per_run_yuan": per_run, "confirm_idle": idle_ok}
            eff_params[key] = {"staff": staff, "lead_days": lead_days}

        try:
            comp = opsd_priorities.compare(site, {
                "scenario": {"date_utc": date_utc, "mode": mode},
                "terms": {
                    "runs": runs,
                    "max_payback_runs": (request["max_payback_runs"]
                                         if request.get("max_payback_runs") is not None else 10000),
                    "max_review_hours": request["max_review_hours"],
                    "costs": costs,
                },
            })
        except Conflict as exc:
            site_errors[site] = str(exc)
            continue
        except LookupError as exc:
            # Meters have different coverage. Never mask a damaged snapshot
            # (KeyError is also a LookupError) or an unrelated lookup failure.
            if type(exc) is not LookupError or exc.args != ("unknown_date",):
                raise
            site_errors[site] = "unknown_date"
            continue

        site_meta[site] = {
            "model": comp["model"],
            "forecast_as_of": comp["forecast_as_of"],
            "forecast_kwh": comp["forecast_kwh"],
            "price_source": comp["price_source"],
            "reference_dates": comp["reference_dates"],
        }
        for item in comp["items"]:
            key = item["key"]
            zh, en = OPTION_LABELS.get(key, (key, key))
            meta = eff_params.get(key, {"staff": 1, "lead_days": 7})
            if item["status"] == "unavailable":
                candidates.append({
                    "id": f"{site}:{key}",
                    "site": site,
                    "group": site,
                    "option_key": key,
                    "title": f"工厂 {site[-1]} · {zh}",
                    "title_en": f"Site {site[-1]} · {en}",
                    "available": False,
                    "error": (item.get("reasons") or ["unavailable"])[0],
                })
                continue
            candidates.append({
                "id": f"{site}:{key}",
                "site": site,
                "group": site,
                "option_key": key,
                "title": f"工厂 {site[-1]} · {zh}",
                "title_en": f"Site {site[-1]} · {en}",
                "upfront_yuan": item["upfront_yuan"],
                "per_run_yuan": item["per_run_yuan"],
                "saving_yuan": item["saving_yuan"],
                "net_yuan": item["net_yuan"],
                "payback_runs": item["payback_runs"],
                "shifted_kwh": item["shifted_kwh"],
                "saved_kwh": item["saved_kwh"],
                "risk_hours": item["risk"]["hours"],
                "staff": meta["staff"],
                "lead_days": meta["lead_days"],
                "requires_idle_confirm": bool(item["limits"]["idle_kw"]),
                "confirm_idle": bool(item["confirm_idle"]),
            })

    if not candidates and site_errors:
        if all(reason == "unknown_date" for reason in site_errors.values()):
            raise LookupError("unknown_date")
        raise Conflict("no_portfolio_candidates")

    solved = _optimize(candidates, request, request["max_review_hours"])
    payload = {
        "version": VERSION,
        "source": "opsd",
        "date_utc": date_utc,
        "mode": mode,
        "runs": runs,
        "sites": list(sites),
        "confirm_idle": confirm_idle,
        "site_meta": site_meta,
        "site_errors": site_errors,
        "assumption_source": assumption_source,
        "device_control": False,
        "is_estimate": True,
        "note": "基于德国三厂冻结预测与奥地利日前参考电价的组合优化；投入成本、人员与实施周期默认采用示例参数，非已核验实测收益。",
        "note_en": "Optimized over frozen forecasts for German sites 1-3 and Austrian day-ahead reference prices. Default CAPEX, staff and lead days are illustrative; projected savings are not measured actuals.",
        **solved,
    }
    return {**payload, "portfolio_token": _portfolio_token(payload)}


def optimize_custom(request: dict) -> dict:
    """Optimize a caller-supplied cross-plant project list (e.g. CNY 100,000 enterprise budget)."""
    solved = _optimize(request["projects"], request, request["max_risk_hours"])
    payload = {
        "version": VERSION,
        "source": "custom",
        "assumption_source": "entered",
        "device_control": False,
        "is_estimate": True,
        "note": "基于录入的多厂候选项目参数求解全局最优组合；同一互斥组最多入选一项，预计收益须经现场实施与核验确认。",
        "note_en": "Exact global optimum over entered multi-plant candidates. At most one option is chosen per mutually exclusive group; projected savings require field verification.",
        **solved,
    }
    return {**payload, "portfolio_token": _portfolio_token(payload)}
