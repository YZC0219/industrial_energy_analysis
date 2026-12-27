"""Pre-aggregation multi-plant & asset scope SQL pushdown.

Extends the CTE pre-filtering architecture from ``governance.metrics.period_sql`` so that
``plant_id`` (and semantically valid ``workshop_id`` / ``workshop_code`` / ``energy_code``)
predicates are pushed into the innermost base CTEs BEFORE any regression fitting
(``v_unit_energy_baseline``), CUSUM window accumulation (``v_unit_energy_cusum``),
monthly denominators (``v_monthly_workshop``), ``RANK()``, or ``LAG()``.

All dynamic filter values are validated strictly and bound via ``%s`` placeholders;
no user input is ever interpolated into SQL strings.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, Period
from governance.metrics.period_sql import (
    PERIOD_COLUMNS,
    WITH_CODE,
    _VIEWS,
    apply_period_bindings,
    bind_query,
    has_custom_periods,
    view_bodies,
)

IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
VALID_FLOW_DIRECTIONS = frozenset({"consume", "generate", "export", "net"})


class UnsupportedFilter(ValueError):
    """Raised when a query or metric cannot be filtered at the requested asset grain."""

# Queries where each workshop is aggregated/partitioned independently, so
# pushing a workshop predicate into the innermost CTE preserves exact semantics.
WORKSHOP_PUSHDOWN_SAFE_QUERIES = frozenset({
    "Q06", "Q07", "Q08", "Q10", "Q13", "Q16", "Q17",
    "Q20", "Q22", "Q24", "Q25", "Q26", "Q27", "Q28", "Q29",
})

# Factory-level ranking / share queries where silently pushing down a single
# workshop would distort SUM(...) OVER () denominators and RANK() positions.
RANKING_QUERIES = frozenset({"Q03", "Q09"})

_RAW_DATED_TABLES = ("v_energy_enriched", "v_daily_workshop", "fact_production")
_RAW_DIM_TABLES = ("dim_workshop",)


def validate_identifier(value: str, field_name: str = "identifier") -> str:
    """Strictly validate a business identifier against SQL injection."""
    if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
        raise ValueError(
            f"Invalid {field_name}: must match {IDENTIFIER_RE.pattern!r}"
        )
    return value


def validate_flow_direction(value: str) -> str:
    """Strictly validate a meter flow_direction against the canonical allowlist."""
    if not isinstance(value, str) or value not in VALID_FLOW_DIRECTIONS:
        raise ValueError(
            f"Invalid flow_direction {value!r}: expected one of {sorted(VALID_FLOW_DIRECTIONS)}"
        )
    return value


def _build_scoped_cte_sql(
    sql: str,
    period: Period,
    views: dict[str, str],
    *,
    plant_id: str | None,
    workshop_id: str | None,
    workshop_code: str | None,
    energy_code: str | None,
) -> tuple[str, tuple[Any, ...]]:
    sources: dict[str, tuple[str, list[Any]]] = {}
    scope_dim = plant_id is not None or workshop_id is not None or workshop_code is not None
    raw_targets = _RAW_DATED_TABLES + (_RAW_DIM_TABLES if scope_dim else ())
    table_pattern = "|".join((*raw_targets, *_VIEWS))
    regex = re.compile(rf"\b(FROM|JOIN)\s+({table_pattern})\b")

    def bind(match: re.Match[str]) -> str:
        table = match.group(2)
        if table not in sources:
            if table in _RAW_DATED_TABLES:
                clauses: list[str] = []
                cte_params: list[Any] = []
                if plant_id is not None:
                    clauses.append("plant_id = %s")
                    cte_params.append(plant_id)
                clauses.append("record_date BETWEEN %s AND %s")
                cte_params.extend((period.start.isoformat(), period.end.isoformat()))
                if workshop_id is not None:
                    if table == "fact_production":
                        clauses.append(
                            "COALESCE(workshop_id, CONCAT(plant_id, '-', workshop_code)) = %s"
                        )
                    else:
                        clauses.append("workshop_id = %s")
                    cte_params.append(workshop_id)
                if workshop_code is not None:
                    clauses.append("workshop_code = %s")
                    cte_params.append(workshop_code)
                if energy_code is not None and table == "v_energy_enriched":
                    clauses.append("energy_code = %s")
                    cte_params.append(energy_code)
                body = f"SELECT * FROM {table} WHERE " + " AND ".join(clauses)
                sources[table] = (f"scoped_{table} AS (\n{body}\n)", cte_params)
            elif table in _RAW_DIM_TABLES:
                clauses = []
                cte_params = []
                if plant_id is not None:
                    clauses.append("plant_id = %s")
                    cte_params.append(plant_id)
                if workshop_id is not None:
                    if table == "fact_production":
                        clauses.append(
                            "COALESCE(workshop_id, CONCAT(plant_id, '-', workshop_code)) = %s"
                        )
                    else:
                        clauses.append("workshop_id = %s")
                    cte_params.append(workshop_id)
                if workshop_code is not None:
                    clauses.append("workshop_code = %s")
                    cte_params.append(workshop_code)
                body = f"SELECT * FROM {table} WHERE " + " AND ".join(clauses)
                sources[table] = (f"scoped_{table} AS (\n{body}\n)", cte_params)
            else:
                body = substitute(views[table])
                sources[table] = (f"scoped_{table} AS (\n{body}\n)", [])
        return f"{match.group(1)} scoped_{table}"

    def substitute(text: str) -> str:
        return regex.sub(bind, text)

    body = substitute(sql)
    if not any(table in sources for table in _RAW_DATED_TABLES):
        raise ValueError("分析查询缺少可绑定的日期来源")

    cte_blocks: list[str] = []
    params: list[Any] = []
    for cte_sql, cte_params in sources.values():
        cte_blocks.append(cte_sql)
        params.extend(cte_params)

    separator = ",\n" if body.startswith("WITH ") else "\n"
    final_sql = "WITH " + ",\n".join(cte_blocks) + separator + body.removeprefix("WITH ")
    if final_sql.count("%s") != len(params):
        raise RuntimeError("Parameterized SQL placeholder count mismatch")
    return final_sql, tuple(params)


def bind_scoped_query(
    query_id: str,
    sql: str,
    context: AnalysisContext | None,
    views: dict[str, str],
    *,
    workshop_code: str | None = None,
    energy_code: str | None = None,
    allow_ranking_workshop_filter: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    """Bind period and asset scope predicates inside innermost CTEs.

    When ``context`` has no ``plant_id``/``workshop_id`` and no explicit
    ``workshop_code``/``energy_code`` pushdown is requested, delegates directly
    to ``period_sql.bind_query`` and returns ``(legacy_sql, ())`` for 100%
    backward compatibility.
    """
    plant_id = getattr(context, "plant_id", None) if context is not None else None
    workshop_id = getattr(context, "workshop_id", None) if context is not None else None
    line_id = getattr(context, "line_id", None) if context is not None else None
    equipment_id = getattr(context, "equipment_id", None) if context is not None else None
    meter_id = getattr(context, "meter_id", None) if context is not None else None

    if line_id is not None or equipment_id is not None or meter_id is not None:
        raise UnsupportedFilter(
            f"Query {query_id} does not support line_id/equipment_id/meter_id filtering"
        )

    if plant_id is not None:
        validate_identifier(plant_id, "plant_id")
    if workshop_id is not None:
        validate_identifier(workshop_id, "workshop_id")
    if workshop_code is not None:
        validate_identifier(workshop_code, "workshop_code")
    if energy_code is not None:
        validate_identifier(energy_code, "energy_code")
        if query_id != "Q29":
            raise UnsupportedFilter(
                f"energy_code pushdown is only supported for Q29, not {query_id}"
            )

    has_workshop_filter = workshop_id is not None or workshop_code is not None
    if has_workshop_filter:
        push_workshop = (
            query_id in WORKSHOP_PUSHDOWN_SAFE_QUERIES
            or (query_id in RANKING_QUERIES and allow_ranking_workshop_filter)
        )
        if not push_workshop:
            raise UnsupportedFilter(
                f"Query {query_id} does not support workshop-level filtering "
                "(workshop_id/workshop_code)"
            )

    # Preserve exact Phase 1 SQL & empty params when no asset scope is requested.
    if (
        plant_id is None
        and workshop_id is None
        and workshop_code is None
        and energy_code is None
    ):
        return bind_query(query_id, sql, context, views), ()

    effective = context or DEFAULT_CONTEXT
    bound_sql = apply_period_bindings(query_id, sql, effective)

    return _build_scoped_cte_sql(
        bound_sql,
        effective.analysis_period,
        views,
        plant_id=plant_id,
        workshop_id=workshop_id,
        workshop_code=workshop_code,
        energy_code=energy_code,
    )


def plant_ranking_sql(
    period: Period,
    *,
    allowed_plant_ids: Iterable[str] | None = None,
    exclude_utility: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    """Build parameterized read-only SQL ranking active plants by energy/cost/carbon."""
    if not isinstance(period, Period):
        raise ValueError("period must be a Period instance")

    cte_clauses = ["e.record_date BETWEEN %s AND %s"]
    cte_params: list[Any] = [period.start.isoformat(), period.end.isoformat()]

    if exclude_utility:
        cte_clauses.append("e.process_type <> '公用工程'")

    plant_clauses = ["p.status = 'active'"]
    plant_params: list[Any] = []

    if allowed_plant_ids is not None:
        validated = sorted({validate_identifier(pid, "plant_id") for pid in allowed_plant_ids})
        if not validated:
            cte_clauses.append("1 = 0")
            plant_clauses.append("1 = 0")
        else:
            placeholders = ", ".join(["%s"] * len(validated))
            cte_clauses.append(f"e.plant_id IN ({placeholders})")
            cte_params.extend(validated)
            plant_clauses.append(f"p.plant_id IN ({placeholders})")
            plant_params.extend(validated)

    sql = (
        "WITH plant_energy AS (\n"
        "    SELECT\n"
        "        e.plant_id,\n"
        "        COUNT(DISTINCT e.record_date) AS active_days,\n"
        "        COUNT(DISTINCT e.workshop_code) AS workshop_count,\n"
        "        ROUND(SUM(e.std_coal_kgce) / 1000, 4) AS tce,\n"
        "        ROUND(SUM(e.cost), 2) AS cost_yuan,\n"
        "        ROUND(SUM(e.co2_kg) / 1000, 3) AS co2_t\n"
        "    FROM v_energy_enriched e\n"
        f"    WHERE {' AND '.join(cte_clauses)}\n"
        "    GROUP BY e.plant_id\n"
        ")\n"
        "SELECT\n"
        "    p.plant_id,\n"
        "    p.plant_code,\n"
        "    p.plant_name,\n"
        "    p.region,\n"
        "    p.industry_type,\n"
        "    COALESCE(pe.active_days, 0) AS active_days,\n"
        "    COALESCE(pe.workshop_count, 0) AS workshop_count,\n"
        "    COALESCE(pe.tce, 0) AS tce,\n"
        "    COALESCE(pe.cost_yuan, 0) AS cost_yuan,\n"
        "    COALESCE(pe.co2_t, 0) AS co2_t,\n"
        "    ROUND(100 * COALESCE(pe.tce, 0) / NULLIF(SUM(COALESCE(pe.tce, 0)) OVER (), 0), 2) AS tce_share_pct,\n"
        "    ROUND(100 * COALESCE(pe.cost_yuan, 0) / NULLIF(SUM(COALESCE(pe.cost_yuan, 0)) OVER (), 0), 2) AS cost_share_pct,\n"
        "    RANK() OVER (ORDER BY COALESCE(pe.tce, 0) DESC, p.plant_id ASC) AS energy_rank\n"
        "FROM dim_plant p\n"
        "LEFT JOIN plant_energy pe ON pe.plant_id = p.plant_id\n"
        f"WHERE {' AND '.join(plant_clauses)}\n"
        "ORDER BY tce DESC, p.plant_id ASC"
    )
    params = tuple(cte_params + plant_params)
    if sql.count("%s") != len(params):
        raise RuntimeError("Parameterized SQL placeholder count mismatch")
    return sql, params


def meter_consumption_sql(
    period: Period,
    plant_id: str,
    *,
    meter_id: str | None = None,
    energy_code: str | None = None,
    flow_direction: str | None = None,
    plant_total_only: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    """Build parameterized read-only SQL over ``fact_meter_reading_daily JOIN dim_meter``.

    Strictly enforces ``is_reliable_window = 1`` and ``m.plant_id = %s`` (and
    ``r.plant_id = %s``) so cross-plant meter readings can never leak.
    """
    if not isinstance(period, Period):
        raise ValueError("period must be a Period instance")
    validate_identifier(plant_id, "plant_id")

    clauses = [
        "r.is_reliable_window = 1",
        "m.plant_id = %s",
        "r.plant_id = %s",
        "r.record_date BETWEEN %s AND %s",
    ]
    params: list[Any] = [
        plant_id,
        plant_id,
        period.start.isoformat(),
        period.end.isoformat(),
    ]

    if meter_id is not None:
        validate_identifier(meter_id, "meter_id")
        clauses.append("r.meter_id = %s")
        params.append(meter_id)
    if energy_code is not None:
        validate_identifier(energy_code, "energy_code")
        clauses.append("r.energy_code = %s")
        params.append(energy_code)
    if flow_direction is not None:
        validate_flow_direction(flow_direction)
        clauses.append("r.flow_direction = %s")
        params.append(flow_direction)
    if plant_total_only:
        clauses.append("m.include_in_plant_total = 1")
        clauses.append("m.is_submeter = 0")

    sql = (
        "SELECT\n"
        "    r.record_date,\n"
        "    r.plant_id,\n"
        "    r.meter_id,\n"
        "    m.meter_code,\n"
        "    m.meter_name,\n"
        "    m.meter_level,\n"
        "    r.energy_code,\n"
        "    r.canonical_consumption,\n"
        "    r.canonical_unit,\n"
        "    r.flow_direction,\n"
        "    r.peak_kw,\n"
        "    r.is_reliable_window,\n"
        "    r.quality_flag,\n"
        "    m.is_submeter,\n"
        "    m.include_in_plant_total\n"
        "FROM fact_meter_reading_daily r\n"
        "JOIN dim_meter m\n"
        "  ON m.meter_id = r.meter_id\n"
        " AND m.plant_id = r.plant_id\n"
        f"WHERE {' AND '.join(clauses)}\n"
        "ORDER BY r.meter_id, r.record_date"
    )
    if sql.count("%s") != len(params):
        raise RuntimeError("Parameterized SQL placeholder count mismatch")
    return sql, tuple(params)


__all__ = [
    "IDENTIFIER_RE",
    "PERIOD_COLUMNS",
    "RANKING_QUERIES",
    "UnsupportedFilter",
    "VALID_FLOW_DIRECTIONS",
    "WITH_CODE",
    "WORKSHOP_PUSHDOWN_SAFE_QUERIES",
    "bind_query",
    "bind_scoped_query",
    "has_custom_periods",
    "meter_consumption_sql",
    "plant_ranking_sql",
    "validate_flow_direction",
    "validate_identifier",
    "view_bodies",
]
