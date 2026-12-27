"""Bind factory analysis periods before aggregation, fitting and window functions."""
import re

from domain.energy.analysis_context import DEFAULT_CONTEXT


# The raw MySQL script and old CSV files keep their public headings. Only these
# identifiers may change. No field names or SQL fragments come from the CLI.
PERIOD_COLUMNS = {
    "Q06": {"能耗2024_tce": "基准期能耗_tce", "能耗2025_tce": "对比期能耗_tce", "同比_pct": "变化_pct"},
    "Q08": {"单耗2024": "基准期单耗", "单耗2025": "对比期单耗", "单耗同比_pct": "单耗变化_pct"},
}
WITH_CODE = {"Q07", "Q08", "Q13", "Q22"}
_VIEWS = ("v_monthly_workshop", "v_unit_energy_baseline", "v_unit_energy_cusum")


def view_bodies(statements):
    """Reuse the reviewed MySQL view definitions, including the CUSUM threshold."""
    result = {}
    for statement in statements:
        match = re.fullmatch(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)\s+AS\s+(.+)", statement.strip(), re.S)
        if match and match[1] in _VIEWS:
            result[match[1]] = match[2]
    if set(result) != set(_VIEWS):
        raise ValueError("分析视图定义发生变化，请检查周期查询")
    return result


def _scoped_sql(sql, period, views):
    # An outer WHERE on an already computed view leaks historical observations
    # into the regression, CUSUM, monthly denominators and first LAG.
    sources = {}
    bounds = f"BETWEEN '{period.start}' AND '{period.end}'"
    raw = ("v_energy_enriched", "v_daily_workshop", "fact_production")
    tables = "|".join((*raw, *_VIEWS))

    def bind(match):
        table = match[2]
        if table not in sources:
            if table in raw:
                body = f"SELECT * FROM {table} WHERE record_date {bounds}"
            else:
                body = substitute(views[table])
            sources[table] = f"period_{table} AS (\n{body}\n)"
        return f"{match[1]} period_{table}"

    def substitute(text):
        return re.sub(rf"\b(FROM|JOIN)\s+({tables})\b", bind, text)

    body = substitute(sql)
    if not sources:
        raise ValueError("分析查询缺少可绑定的日期来源")
    separator = ",\n" if body.startswith("WITH ") else "\n"
    return "WITH " + ",\n".join(sources.values()) + separator + body.removeprefix("WITH ")


def has_custom_periods(context) -> bool:
    """Return True when the context overrides any default 2024/2025 calendar period."""
    return context is not None and context.periods() != DEFAULT_CONTEXT.periods()


def apply_period_bindings(query_id, sql, effective):
    """Bind @baseline_*/@comparison_* placeholders and period-specific headings."""
    custom_periods = has_custom_periods(effective)
    if query_id in PERIOD_COLUMNS:
        for role in ("baseline", "comparison"):
            period = getattr(effective, role + "_period")
            for boundary in ("start", "end"):
                token = f"@{role}_{boundary}"
                if sql.count(token) != 1:
                    raise ValueError(f"{query_id} 缺少唯一的周期边界 {token}")
                value = f"'{getattr(period, boundary)}'" if period else "NULL"
                sql = sql.replace(token, value)
        if custom_periods:
            for legacy, current in PERIOD_COLUMNS[query_id].items():
                sql = re.sub(rf"\b{legacy}\b", current, sql)
    if custom_periods and query_id in WITH_CODE:
        sql, count = re.subn(r"\bworkshop_name\s+AS 车间,", r"workshop_code AS 车间编码, \g<0>", sql)
        if count != 1:
            raise ValueError(f"{query_id} 车间绑定需要复核")
    return sql


def bind_query(query_id, sql, context, views):
    effective = context or DEFAULT_CONTEXT
    sql = apply_period_bindings(query_id, sql, effective)
    return _scoped_sql(sql, effective.analysis_period, views) if context is not None else sql
