"""Keep the legacy report vocabulary at the boundary of the period model."""
from dataclasses import replace
import re

from domain.assets.models import validate_identifier
from domain.energy.analysis_context import (
    ASSET_SCOPE_KEYS,
    AnalysisContext,
    DEFAULT_CONTEXT,
    UnsupportedScope,
)
from domain.energy.report_metrics import opt
from governance.metrics.period_sql import PERIOD_COLUMNS, has_custom_periods


LEGACY = DEFAULT_CONTEXT
LEGACY_BASE = f"y{LEGACY.baseline_period.start.year}"
LEGACY_COMPARISON = f"y{LEGACY.comparison_period.start.year}"
UNSUPPORTED_REPORT_SCOPES = tuple(key for key in ASSET_SCOPE_KEYS if key != "plant_id")


def validate_scope(context: AnalysisContext):
    if context.plant_id is not None:
        validate_identifier(context.plant_id, "plant_id")
    for key in UNSUPPORTED_REPORT_SCOPES:
        if getattr(context, key, None) is not None:
            raise UnsupportedScope(f"当前报告不支持 {key} 筛选")


def is_legacy_periods(context: AnalysisContext) -> bool:
    """Return True when the context uses the legacy 2024/2025 calendar periods."""
    return not has_custom_periods(context)


def period_context(context: AnalysisContext) -> AnalysisContext:
    """Strip asset scope to obtain the equivalent period-only AnalysisContext."""
    if context == LEGACY or not context.has_asset_scope():
        return context
    return AnalysisContext(
        baseline_period=context.baseline_period,
        comparison_period=context.comparison_period,
        analysis_period=context.analysis_period,
    )


def intensity_row(row, context):
    fields = PERIOD_COLUMNS["Q08"]
    a, b, change = fields if is_legacy_periods(context) else fields.values()
    if not {a, b, change} <= row.keys():
        raise UnsupportedScope("Q08 的单耗字段与分析周期不一致")
    base, current = opt(row[a]), opt(row[b])
    if context.baseline_period is None and base is not None:
        raise UnsupportedScope("未指定基准期，Q08 却含有基准期单耗")
    return {"code": row["车间编码"], "name": row["车间"], "baseline": base,
            "comparison": current, "pct": opt(row[change]) if base and current is not None else None}


def public_intensities(units, context):
    if is_legacy_periods(context):
        return [{"name": u["name"], LEGACY_BASE: u["baseline"], LEGACY_COMPARISON: u["comparison"],
                 "pct": u["pct"]} for u in units]
    return units


def report_context(data):
    """Guard independent render(data) calls as well as the normal build path."""
    context = (AnalysisContext.from_periods(data["analysis_context"])
               if "analysis_context" in data else LEGACY)
    if "scope" in data:
        scope = data["scope"]
        if not isinstance(scope, dict):
            raise UnsupportedScope("报告的 scope 字段必须是字典")
        unknown_scope = sorted(set(scope) - {"plant_id"})
        if unknown_scope:
            raise UnsupportedScope(f"当前报告不支持 {unknown_scope[0]} 筛选")
        plant_id = scope.get("plant_id")
        if plant_id is not None:
            try:
                validate_identifier(plant_id, "plant_id")
            except ValueError as exc:
                raise UnsupportedScope(str(exc)) from exc
            context = replace(context, plant_id=plant_id)
    period = context.analysis_period
    for key in ("min_date", "max_date"):
        if key in data.get("filter_meta", {}):
            period.check_date(data["filter_meta"][key], key)
    for key in ("monthly", "alerts"):
        for row in data.get(key, ()):
            period.check_date(row["ym"], key, monthly=True)
    for key in ("ws_daily", "energy_daily"):
        for day in {r["d"] for r in data.get(key, ())}:
            period.check_date(day, key)
    for key in ("unit_series", "baseline", "cusum"):
        days = {point.get("d") for series in data.get(key, ()) for point in series["points"]}
        for day in days:
            period.check_date(day, key)
    legacy_keys = {LEGACY_BASE, LEGACY_COMPARISON}
    neutral_keys = {"baseline", "comparison"}
    expected, wrong = (
        (legacy_keys, neutral_keys) if is_legacy_periods(context) else (neutral_keys, legacy_keys)
    )
    for row in data.get("unit_yoy", ()):
        if not expected <= row.keys() or wrong.intersection(row):
            raise UnsupportedScope("报告的单耗字段与分析周期不一致")
        if context.baseline_period is None and (row["baseline"] is not None or row.get("pct") is not None):
            raise UnsupportedScope("未指定基准期，报告却含有基准期单耗或变化率")
    return context


def bind_period_labels(html, context):
    """Substitute trusted labels in the template only, never in the data."""
    analysis = context.analysis_period
    base, current = context.baseline_period, context.comparison_period
    legacy = is_legacy_periods(context)
    legacy_source = legacy and getattr(context, "plant_id", None) in (None, "P01")
    labels = {
        "range": f"{analysis.start.year} — {analysis.end.year}" if legacy else analysis.label,
        "badge": (f"{analysis.start:%Y.%m} — {analysis.end:%Y.%m}" if legacy else analysis.label),
        "duration": "两年" if legacy else "分析期",
        "baseline": base.label if base else "未指定",
        "comparison": current.label,
        "baseline_key": LEGACY_BASE if legacy else "baseline",
        "comparison_key": LEGACY_COMPARISON if legacy else "comparison",
        "baseline_column": str(base.start.year) if legacy else "基准期",
        "comparison_column": str(current.start.year) if legacy else "对比期",
        "change": "同比" if legacy else "变化",
        "source": "模拟数据（随机种子 20240918，可复现）" if legacy_source else "按分析期生成的查询快照",
    }
    return re.sub(r"\{\{period\.(\w+)\}\}", lambda match: labels[match[1]], html)


def checked_reader(read, context):
    validate_scope(context)

    def checked(name):
        rows = read(name)
        context.analysis_period.check_rows(rows, name)
        return rows

    return checked
