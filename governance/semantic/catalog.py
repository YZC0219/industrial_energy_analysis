"""Allowlisted query artifacts and Unified Metric Center v3; never executes YAML as SQL or Python."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timezone
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
from typing import Any

import yaml

from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, Period, UnsupportedScope
from governance.metrics.period_sql import PERIOD_COLUMNS, WITH_CODE, has_custom_periods, view_bodies
from governance.metrics.scope_sql import (
    IDENTIFIER_RE,
    WORKSHOP_PUSHDOWN_SAFE_QUERIES,
    UnsupportedFilter,
    bind_scoped_query,
    meter_consumption_sql,
    validate_flow_direction,
    validate_identifier,
)

ROOT = Path(__file__).resolve().parents[2]

REQUIRED_DEFINITION_FIELDS = (
    "metric_code",
    "metric_name",
    "unit",
    "aggregation_method",
    "calculation_expression",
    "data_grain",
    "version",
)
VALID_DATA_GRAINS = frozenset({"workshop_day", "workshop_day_energy", "meter_day", "plant_period"})
VALID_AGGREGATION_METHODS = frozenset({"sum", "ratio_of_sums", "sql_result", "meter_sum"})
INTENSITY_METRICS = frozenset({
    "energy_intensity_kgce",
    "electricity_intensity_kwh",
    "unit_cost_yuan",
})
RESULT_ONLY_FIELDS = frozenset({"value", "rows", "row_count", "computed_at", "provenance"})


def _is_multi_plant_context(context: AnalysisContext | None) -> bool:
    return context is not None and (
        getattr(context, "plant_id", None) is not None
        or getattr(context, "workshop_id", None) is not None
    )


def _catalog_sql_context(context: AnalysisContext) -> AnalysisContext:
    """Strip sub-plant execution filters when computing plant/period catalog digests."""
    if (
        getattr(context, "workshop_id", None) is None
        and getattr(context, "line_id", None) is None
        and getattr(context, "equipment_id", None) is None
        and getattr(context, "meter_id", None) is None
    ):
        return context
    return replace(
        context,
        workshop_id=None,
        line_id=None,
        equipment_id=None,
        meter_id=None,
    )


def _workshop_code_from_id(workshop_id: str, plant_id: str | None = None) -> str:
    if plant_id and workshop_id.startswith(f"{plant_id}-"):
        return workshop_id[len(plant_id) + 1:]
    if "-" in workshop_id:
        return workshop_id.split("-", 1)[1]
    return workshop_id


def _raw_sql_templates() -> dict[str, str]:
    """Parse infrastructure/mysql/analysis.sql blocks keeping @baseline_*/@comparison_* tokens intact."""
    content = (ROOT / "infrastructure/mysql/analysis.sql").read_text(encoding="utf-8")
    blocks = re.split(r"^--\s*@@name\s+", content, flags=re.MULTILINE)[1:]
    templates: dict[str, str] = {}
    for block in blocks:
        lines = block.splitlines()
        name = lines[0].strip()
        sql_lines = [
            ln for ln in lines[1:]
            if not ln.strip().startswith("--") and ln.strip()
        ]
        statement = "\n".join(sql_lines).strip().rstrip(";")
        if statement:
            templates[name] = statement
    return templates


def _raw_analysis_queries() -> dict[str, str]:
    """Return Phase 1 pinned SQL strings (matches metrics.yaml sql_sha256)."""
    from pipelines.warehouse.import_mysql import parse_analysis
    return dict(parse_analysis(str(ROOT / "infrastructure/mysql/analysis.sql"), context=None))


def _view_definitions(*, multi_plant: bool = False) -> dict[str, str]:
    from pipelines.warehouse.import_mysql import split_sql
    rel_path = (
        "infrastructure/mysql/migrations/003_multi_plant_facts_and_views.sql"
        if multi_plant
        else "infrastructure/mysql/create_table.sql"
    )
    script = (ROOT / rel_path).read_text(encoding="utf-8")
    return view_bodies(split_sql(script))


def _scoped_query_sql(
    name: str,
    *,
    context: AnalysisContext | None = DEFAULT_CONTEXT,
    workshop_code: str | None = None,
    energy_code: str | None = None,
) -> tuple[str, tuple[Any, ...]]:
    """Bind a single allowlisted query by name for period and asset scope."""
    if (
        context is None
        and workshop_code is None
        and energy_code is None
    ):
        return _raw_analysis_queries()[name], ()
    statement = _raw_sql_templates()[name]
    views = _view_definitions(multi_plant=_is_multi_plant_context(context))
    query_id = name.split("_", 1)[0]
    return bind_scoped_query(
        query_id,
        statement,
        context,
        views,
        workshop_code=workshop_code,
        energy_code=energy_code,
    )


def scoped_sql(
    *,
    context: AnalysisContext | None = DEFAULT_CONTEXT,
    workshop_code: str | None = None,
    energy_code: str | None = None,
) -> dict[str, tuple[str, tuple[Any, ...]]]:
    """Return ``{query_name: (sql, params)}`` bound for period and asset scope."""
    if (
        context is None
        and workshop_code is None
        and energy_code is None
    ):
        return {name: (statement, ()) for name, statement in _raw_analysis_queries().items()}
    templates = _raw_sql_templates()
    views = _view_definitions(multi_plant=_is_multi_plant_context(context))
    bound: dict[str, tuple[str, tuple[Any, ...]]] = {}
    for name, statement in templates.items():
        query_id = name.split("_", 1)[0]
        q_energy = energy_code if query_id == "Q29" else None
        bound[name] = bind_scoped_query(
            query_id,
            statement,
            context,
            views,
            workshop_code=workshop_code,
            energy_code=q_energy,
        )
    return bound


def canonical_sql(*, context: AnalysisContext | None = DEFAULT_CONTEXT) -> dict[str, str]:
    """Return allowlisted SQL statements bound to ``context``.

    For legacy single-plant contexts (``plant_id is None`` and ``workshop_id is None``),
    delegates directly to ``pipelines.warehouse.import_mysql.parse_analysis`` for 100% compatibility.
    For multi-plant/asset-scoped contexts, uses ``governance.metrics.scope_sql.bind_scoped_query``.
    """
    if context is None:
        return _raw_analysis_queries()
    if getattr(context, "plant_id", None) is None and getattr(context, "workshop_id", None) is None:
        from pipelines.warehouse.import_mysql import parse_analysis
        return dict(parse_analysis(str(ROOT / "infrastructure/mysql/analysis.sql"), context=context))
    return {name: statement for name, (statement, _params) in scoped_sql(context=context).items()}


def _validate_metric_definition(definition: dict[str, Any]) -> None:
    if not isinstance(definition, dict):
        raise ValueError("Metric definition must be a mapping")
    if RESULT_ONLY_FIELDS & definition.keys():
        raise ValueError(
            f"Metric definition {definition.get('id')!r} must not embed result fields"
        )
    for field in REQUIRED_DEFINITION_FIELDS:
        val = definition.get(field)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Metric definition {definition.get('id')!r} missing required field {field!r}")
    if definition.get("id") != definition["metric_code"]:
        raise ValueError(f"Metric id {definition.get('id')!r} must equal metric_code {definition['metric_code']!r}")
    if definition.get("name") != definition["metric_name"]:
        raise ValueError(f"Metric name must equal metric_name for {definition['metric_code']!r}")
    if definition.get("aggregation") != definition["aggregation_method"]:
        raise ValueError(f"Metric aggregation must equal aggregation_method for {definition['metric_code']!r}")
    if definition["data_grain"] not in VALID_DATA_GRAINS:
        raise ValueError(f"Invalid data_grain {definition['data_grain']!r} for {definition['metric_code']!r}")
    if definition["aggregation_method"] not in VALID_AGGREGATION_METHODS:
        raise ValueError(
            f"Invalid aggregation_method {definition['aggregation_method']!r} for {definition['metric_code']!r}"
        )
    if definition["metric_code"] in INTENSITY_METRICS or definition.get("production_basis") is not None:
        basis = definition.get("production_basis")
        if not isinstance(basis, dict):
            raise ValueError(f"Intensity metric {definition['metric_code']!r} must define production_basis")
        required_basis = {
            "source_table": "fact_production",
            "valid_condition": "output_qty > 0",
            "exclude_process": "公用工程",
            "scope": "single_workshop_only",
        }
        for key, expected in required_basis.items():
            if basis.get(key) != expected:
                raise ValueError(
                    f"Intensity metric {definition['metric_code']!r} production_basis.{key} must be {expected!r}"
                )
        if definition.get("exclude_process") != "公用工程" or definition.get("scope") != "single_workshop_only":
            raise ValueError(
                f"Intensity metric {definition['metric_code']!r} must enforce exclude_process='公用工程' and single_workshop_only"
            )


def _all_config_metrics(config: dict[str, Any]) -> list[dict[str, Any]]:
    return list(config.get("metrics", [])) + list(config.get("extended_metrics", []))


def catalog(*, context: AnalysisContext | None = None) -> dict[str, Any]:
    config = yaml.safe_load((ROOT / "governance/metrics/metrics.yaml").read_text(encoding="utf-8"))
    entries = config["queries"]
    sql = canonical_sql(context=None)
    if len({q["id"] for q in entries}) != len(entries):
        raise ValueError("Duplicate query ids")
    for entry in entries:
        filename = entry["artifact"]
        if Path(filename).name != filename or not filename.endswith(".csv"):
            raise ValueError("Unsafe artifact name")
        if entry.get("sql_sha256") != hashlib.sha256(sql[filename[:-4]].encode()).hexdigest():
            raise ValueError("Semantic SQL definition is stale; review and refresh contract")
        columns = entry.get("columns", [])
        if not columns or len({c["name"] for c in columns}) != len(columns):
            raise ValueError("Invalid semantic output schema")

    all_metrics = _all_config_metrics(config)
    if len({m["id"] for m in all_metrics}) != len(all_metrics):
        raise ValueError("Duplicate metric IDs")
    for definition in all_metrics:
        _validate_metric_definition(definition)

    if context is not None:
        # Validate the pinned definitions first. The bound SQL digest below
        # identifies this execution, not a replacement for the reviewed pin.
        scoped = canonical_sql(context=_catalog_sql_context(context))
        custom_periods = has_custom_periods(context)
        if custom_periods:
            config["analysis_context"] = context.periods()
        for entry in entries:
            statement = scoped[entry["artifact"][:-4]]
            entry["sql_sha256"] = hashlib.sha256(statement.encode()).hexdigest()
            if custom_periods:
                names = PERIOD_COLUMNS.get(entry["id"], {})
                for col in entry["columns"]:
                    col["name"] = names.get(col["name"], col["name"])
                if entry["id"] in WITH_CODE:
                    index = next(i for i, c in enumerate(entry["columns"]) if c["name"] == "车间")
                    entry["columns"].insert(index, dict(entry["columns"][index], name="车间编码"))
                if names:
                    entry["name"] = entry["name"].replace("同比", "变化")
        for definition in all_metrics:
            if custom_periods and definition.get("source_query") in PERIOD_COLUMNS:
                updated_name = definition["name"].replace("同比", "变化")
                definition["name"] = updated_name
                definition["metric_name"] = updated_name

    # Unified Registry view exposing all v3 definitions while preserving
    # config["metrics"] for Phase 1 browser/BI backward compatibility.
    config["metric_definitions"] = [deepcopy(m) for m in all_metrics]
    return config


def metric_definitions(context: AnalysisContext | None = None) -> list[dict[str, Any]]:
    """Return the pure Metric Registry (definitions only; never computed results)."""
    config = catalog(context=context)
    return [deepcopy(m) for m in _all_config_metrics(config)]


def metric_definition(metric_code: str, context: AnalysisContext | None = None) -> dict[str, Any]:
    """Return a single pure MetricDefinition by ``metric_code`` / ``id``."""
    config = catalog(context=context)
    definition = next(
        (m for m in _all_config_metrics(config) if m["metric_code"] == metric_code or m["id"] == metric_code),
        None,
    )
    if definition is None:
        raise KeyError(metric_code)
    return deepcopy(definition)


def _manifest(directory) -> dict[str, Any]:
    path = Path(directory) / "semantic_manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise UnsupportedScope("无效的分析快照清单") from exc
    if not isinstance(manifest, dict):
        raise UnsupportedScope("无效的分析快照清单")
    if "analysis_context" in manifest and (
        manifest.get("success") is not True
        or not isinstance(manifest.get("queries"), dict)
    ):
        raise UnsupportedScope("无效的分析快照清单")
    if "plant_id" in manifest and manifest["plant_id"] is not None:
        try:
            validate_identifier(manifest["plant_id"], "plant_id")
        except ValueError as exc:
            raise UnsupportedScope("无效的分析快照清单") from exc
    return manifest


def snapshot_context(directory) -> AnalysisContext | None:
    """Read the declared CSV scope. Never infer periods or plant_id from filenames or row order."""
    manifest = _manifest(directory)
    top_plant_id = manifest.get("plant_id")
    if "analysis_context" in manifest:
        raw_ctx = manifest["analysis_context"]
        if hasattr(AnalysisContext, "from_manifest_dict"):
            ctx = AnalysisContext.from_manifest_dict(raw_ctx)
        else:
            ctx = AnalysisContext.from_periods(raw_ctx)
        if top_plant_id is not None:
            if ctx.plant_id is not None and ctx.plant_id != top_plant_id:
                raise UnsupportedScope("无效的分析快照清单")
            ctx = replace(ctx, plant_id=top_plant_id)
        return ctx
    if top_plant_id is not None:
        return replace(DEFAULT_CONTEXT, plant_id=top_plant_id)
    return None


def snapshot_manifest(directory, context: AnalysisContext | None) -> dict[str, Any] | None:
    manifest = _manifest(directory)
    requested_plant = getattr(context, "plant_id", None) if context is not None else None
    if "analysis_context" not in manifest and "plant_id" not in manifest:
        if context is not None and has_custom_periods(context):
            raise UnsupportedScope("缺少周期清单，旧版快照仅支持默认 2024/2025，其他周期请重新导出")
        if requested_plant is not None and requested_plant != "P01":
            raise UnsupportedScope(f"旧版 CSV 快照仅支持默认工厂 P01，不支持请求工厂 {requested_plant}")
        return None

    declared_ctx_plant = (
        manifest.get("analysis_context", {}).get("plant_id")
        if isinstance(manifest.get("analysis_context"), dict)
        else None
    )
    declared_plant = manifest.get("plant_id") or declared_ctx_plant
    if (
        manifest.get("plant_id") is not None
        and declared_ctx_plant is not None
        and manifest["plant_id"] != declared_ctx_plant
    ):
        raise UnsupportedScope("无效的分析快照清单")
    manifest_plant = declared_plant or "P01"
    if requested_plant is not None and requested_plant != manifest_plant:
        raise UnsupportedScope(
            f"快照工厂 ({manifest_plant}) 与请求的工厂 ({requested_plant}) 不一致，请重新导出"
        )
    if requested_plant is None and declared_plant not in (None, "P01"):
        raise UnsupportedScope(
            f"快照属于工厂 {manifest_plant}，请显式指定 plant_id={manifest_plant}"
        )
    if "analysis_context" in manifest:
        raw_ctx = manifest["analysis_context"]
        manifest_periods = (
            AnalysisContext.from_manifest_dict(raw_ctx).periods()
            if hasattr(AnalysisContext, "from_manifest_dict")
            else AnalysisContext.from_periods(raw_ctx).periods()
        )
        if manifest_periods != (context or DEFAULT_CONTEXT).periods():
            raise UnsupportedScope("快照与请求的分析期、基准期或对比期不一致，请重新导出")
    return manifest


def query(
    query_id: str,
    directory,
    strict_contract: bool = True,
    *,
    context: AnalysisContext | None = None,
    workshop_code: str | None = None,
    energy_code: str | None = None,
) -> dict[str, Any]:
    from governance.semantic.mysql_source import enabled, analytical_rows

    live = enabled()
    manifest = None if live else snapshot_manifest(directory, context)
    if context is None and (live or manifest):
        context = DEFAULT_CONTEXT

    # Legacy Phase 1 manifests do not declare plant_id and hash period_sql digests.
    # Allow explicit plant_id='P01' requests against those legacy manifests cleanly.
    digest_context = context
    if (
        not live
        and manifest is not None
        and "plant_id" not in manifest
        and context is not None
        and getattr(context, "plant_id", None) == "P01"
    ):
        digest_context = replace(context, plant_id=None)

    config = catalog(context=digest_context)
    entry = next((q for q in config["queries"] if q["id"] == query_id), None)
    if entry is None:
        raise KeyError(query_id)

    ctx_workshop_id = getattr(context, "workshop_id", None) if context is not None else None
    ctx_line_id = getattr(context, "line_id", None) if context is not None else None
    ctx_equipment_id = getattr(context, "equipment_id", None) if context is not None else None
    ctx_meter_id = getattr(context, "meter_id", None) if context is not None else None

    if ctx_line_id is not None or ctx_equipment_id is not None or ctx_meter_id is not None:
        raise UnsupportedFilter(
            f"查询 {query_id} 不支持按 line_id/equipment_id/meter_id 粒度筛选"
        )
    if workshop_code is not None:
        try:
            validate_identifier(workshop_code, "workshop_code")
        except ValueError as exc:
            raise UnsupportedFilter(str(exc)) from exc
    if energy_code is not None:
        try:
            validate_identifier(energy_code, "energy_code")
        except ValueError as exc:
            raise UnsupportedFilter(str(exc)) from exc
        if query_id != "Q29":
            raise UnsupportedFilter(f"energy_code 筛选仅支持 Q29，不支持 {query_id}")

    effective_ws_code = workshop_code
    if ctx_workshop_id is not None or workshop_code is not None:
        if query_id not in WORKSHOP_PUSHDOWN_SAFE_QUERIES:
            raise UnsupportedFilter(
                f"查询 {query_id} 不支持按车间粒度筛选 (workshop_id/workshop_code)"
            )
        if ctx_workshop_id is not None:
            derived_ws_code = _workshop_code_from_id(
                ctx_workshop_id, getattr(context, "plant_id", None)
            )
            if workshop_code is not None and workshop_code != derived_ws_code:
                raise UnsupportedFilter(
                    f"workshop_code={workshop_code} 与 workshop_id={ctx_workshop_id} 不一致"
                )
            effective_ws_code = workshop_code or derived_ws_code

    metadata: dict[str, Any] = {"semantic_version": config["version"]}
    if context is not None and has_custom_periods(context):
        metadata["analysis_context"] = context.periods()

    if live:
        has_scope = (
            getattr(context, "plant_id", None) is not None
            or ctx_workshop_id is not None
            or workshop_code is not None
            or energy_code is not None
        )
        if has_scope:
            statement, params = _scoped_query_sql(
                entry["artifact"][:-4],
                context=context,
                workshop_code=workshop_code,
                energy_code=energy_code,
            )
            entry = dict(entry, sql_sha256=hashlib.sha256(statement.encode()).hexdigest())
            rows = analytical_rows(entry, statement, params)
        else:
            statement = canonical_sql(context=context)[entry["artifact"][:-4]]
            rows = analytical_rows(entry, statement)
        context.analysis_period.check_rows(rows, query_id)
        for column in entry["columns"]:
            if column["type"] == "number":
                for row in rows:
                    if row[column["name"]] and not math.isfinite(float(row[column["name"]])):
                        raise ValueError("Nonfinite analytical output")
        return {"definition": entry, "rows": rows, **metadata, "source": "mysql"}

    raw = (Path(directory) / entry["artifact"]).read_bytes()
    if manifest and "queries" in manifest:
        evidence = manifest["queries"].get(query_id)
        if (
            manifest.get("semantic_version") != config["version"]
            or not isinstance(evidence, dict)
            or evidence.get("sha256") != hashlib.sha256(raw).hexdigest()
            or evidence.get("sql_sha256") != entry["sql_sha256"]
        ):
            raise UnsupportedScope(f"{query_id} 与该周期的快照清单不符，请重新导出")
    rows = csv_rows(entry, raw, strict_contract or (manifest is not None and "queries" in manifest))
    if context is not None:
        context.analysis_period.check_rows(rows, query_id)
    if effective_ws_code is not None or energy_code is not None:
        with io.StringIO(raw.decode("utf-8-sig"), newline="") as header_stream:
            csv_headers = set(next(csv.reader(header_stream, strict=True), ()))
        if effective_ws_code is not None:
            if "车间编码" not in csv_headers:
                raise UnsupportedFilter(
                    f"CSV 模式下查询 {query_id} 缺少 车间编码 列，无法按车间筛选"
                )
            rows = [r for r in rows if r.get("车间编码") == effective_ws_code]
        if energy_code is not None:
            if "能源编码" not in csv_headers:
                raise UnsupportedFilter(
                    f"CSV 模式下查询 {query_id} 缺少 能源编码 列，无法按能源编码筛选"
                )
            rows = [r for r in rows if r.get("能源编码") == energy_code]
    return {"definition": entry, "rows": rows, **metadata}


def csv_rows(entry: dict[str, Any], raw: bytes, strict_contract: bool = True) -> list[dict[str, str]]:
    with io.StringIO(raw.decode("utf-8-sig"), newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("Invalid artifact header")
        if strict_contract and reader.fieldnames != [c["name"] for c in entry["columns"]]:
            raise ValueError("Artifact schema differs from semantic definition")
        rows = list(reader)
        if any(None in row or any(v is None for v in row.values()) for row in rows):
            raise ValueError("Invalid artifact row")
    if strict_contract:
        for column in entry["columns"]:
            if column["type"] == "number":
                for row in rows:
                    if row[column["name"]] and not math.isfinite(float(row[column["name"]])):
                        raise ValueError("Nonfinite analytical output")
    return rows


def _parse_canonical_day(raw_value: Any) -> date:
    if isinstance(raw_value, date) and type(raw_value) is date:
        return raw_value
    if not isinstance(raw_value, str):
        raise ValueError("Noncanonical business date")
    day = date.fromisoformat(raw_value)
    if day.isoformat() != raw_value:
        raise ValueError("Noncanonical business date")
    return day


def _is_truthy_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return False


def _is_falsy_flag(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        return value.strip().lower() in ("0", "false", "no")
    return False


def _finite_nonnegative(raw_value: Any) -> float:
    value = float(raw_value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid metric values")
    return value


def _build_context_payload(
    effective_context: AnalysisContext,
    *,
    workshop_code: str | None,
    energy_code: str | None,
    meter_id: str | None,
    flow_direction: str | None,
    date_from: date | None,
    date_to: date | None,
) -> dict[str, Any]:
    return {
        "group_id": getattr(effective_context, "group_id", None),
        "plant_id": getattr(effective_context, "plant_id", None),
        "workshop_id": getattr(effective_context, "workshop_id", None),
        "line_id": getattr(effective_context, "line_id", None),
        "equipment_id": getattr(effective_context, "equipment_id", None),
        "meter_id": meter_id,
        "workshop_code": workshop_code,
        "energy_code": energy_code,
        "flow_direction": flow_direction,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
        "analysis_period": str(effective_context.analysis_period),
        "baseline_period": str(effective_context.baseline_period) if effective_context.baseline_period else None,
        "comparison_period": str(effective_context.comparison_period),
    }


def _build_provenance(
    config: dict[str, Any],
    definition: dict[str, Any],
    *,
    source: str,
    sql_sha256: str | None = None,
    resolved_unit: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "source": source,
        "semantic_version": config["version"],
        "metric_registry_version": config.get("metric_registry_version", "3.0.0"),
        "definition_version": definition["version"],
        "data_grain": definition["data_grain"],
        "source_query": definition.get("source_query"),
        "source_table": definition.get("source_table"),
        "sql_sha256": sql_sha256,
        "computed_at": datetime.now(timezone.utc).isoformat(),
    }
    if resolved_unit is not None:
        payload["resolved_unit"] = resolved_unit
    return payload


def _compute_meter_metric(
    definition: dict[str, Any],
    config: dict[str, Any],
    directory,
    *,
    date_from: date | None,
    date_to: date | None,
    workshop_code: str | None,
    context: AnalysisContext | None,
    energy_code: str | None,
    meter_id: str | None,
    flow_direction: str | None,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    from governance.semantic.mysql_source import enabled, query_rows

    ctx_workshop_id = getattr(context, "workshop_id", None) if context is not None else None
    ctx_line_id = getattr(context, "line_id", None) if context is not None else None
    ctx_equipment_id = getattr(context, "equipment_id", None) if context is not None else None

    if (
        workshop_code is not None
        or ctx_workshop_id is not None
        or ctx_line_id is not None
        or ctx_equipment_id is not None
    ):
        raise UnsupportedFilter(
            "meter_consumption_canonical uses meter_day grain; "
            "filter by meter_id instead of workshop_code/workshop_id/line_id/equipment_id"
        )
    if meter_id is not None:
        try:
            validate_identifier(meter_id, "meter_id")
        except ValueError as exc:
            raise UnsupportedFilter(str(exc)) from exc
    if energy_code is not None:
        try:
            validate_identifier(energy_code, "energy_code")
        except ValueError as exc:
            raise UnsupportedFilter(str(exc)) from exc
    if flow_direction is not None:
        try:
            validate_flow_direction(flow_direction)
        except ValueError as exc:
            raise UnsupportedFilter(str(exc)) from exc

    effective_context = context or DEFAULT_CONTEXT
    plant_id = getattr(effective_context, "plant_id", None) or "P01"
    live = enabled()
    sql_sha256: str | None = None

    if live:
        base_period = effective_context.analysis_period
        start = max(base_period.start, date_from) if date_from else base_period.start
        end = min(base_period.end, date_to) if date_to else base_period.end
        if start > end:
            raw_rows: list[dict[str, Any]] = []
        else:
            stmt, params = meter_consumption_sql(
                Period(start, end),
                plant_id,
                meter_id=meter_id,
                energy_code=energy_code,
                flow_direction=flow_direction,
                plant_total_only=(meter_id is None),
            )
            sql_sha256 = hashlib.sha256(stmt.encode()).hexdigest()
            raw_rows = query_rows(stmt, params)
        source_name = "mysql"
    else:
        snapshot_manifest(directory, context)
        path = Path(directory) / "fact_meter_reading_daily.csv"
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError("Invalid meter artifact header")
            raw_rows = list(reader)
            if any(None in row or any(v is None for v in row.values()) for row in raw_rows):
                raise ValueError("Invalid meter artifact row")
        source_name = "csv"

    selected: list[dict[str, Any]] = []
    for row in raw_rows:
        day = _parse_canonical_day(row["record_date"])
        if context is not None and not context.analysis_period.contains(day.isoformat()):
            continue
        if date_from and day < date_from or date_to and day > date_to:
            continue
        row_plant = row.get("plant_id")
        if row_plant is not None and row_plant != "" and row_plant != plant_id:
            continue
        if meter_id is not None and row.get("meter_id") != meter_id:
            continue
        if energy_code is not None and row.get("energy_code") != energy_code:
            continue
        if flow_direction is not None and row.get("flow_direction") != flow_direction:
            continue
        if not _is_truthy_flag(row.get("is_reliable_window")):
            continue
        selected.append(row)

    # Guardrail 1: never sum across submeters or non-plant-total meters when unscoped.
    if meter_id is None and selected:
        for row in selected:
            if _is_truthy_flag(row.get("is_submeter")) or _is_falsy_flag(row.get("include_in_plant_total")):
                raise UnsupportedFilter(
                    "Submeter readings are non-additive across submeters and cannot be summed into plant total; "
                    "specify a single meter_id or restrict to plant-total main meters (include_in_plant_total=1)"
                )

    # Guardrail 2: never sum across incompatible physical units / energy codes or flow directions.
    if selected:
        energy_codes = {str(r["energy_code"]) for r in selected if r.get("energy_code")}
        units = {str(r["canonical_unit"]) for r in selected if r.get("canonical_unit")}
        directions = {str(r["flow_direction"]) for r in selected if r.get("flow_direction")}
        if len(energy_codes) > 1 or len(units) > 1:
            raise UnsupportedFilter(
                "Cannot aggregate meter consumption across multiple energy types or units; specify energy_code or meter_id"
            )
        if len(directions) > 1:
            raise UnsupportedFilter(
                "Cannot aggregate meter consumption across multiple flow_direction values; specify flow_direction"
            )
        resolved_unit = next(iter(units), None)
        values = [_finite_nonnegative(r[definition["column"]]) for r in selected]
        value: float | None = math.fsum(values)
    else:
        resolved_unit = None
        value = None

    return {
        "definition": definition,
        "value": value,
        "row_count": len(selected),
        **metadata,
        "context": _build_context_payload(
            effective_context,
            workshop_code=None,
            energy_code=energy_code,
            meter_id=meter_id,
            flow_direction=flow_direction,
            date_from=date_from,
            date_to=date_to,
        ),
        "provenance": _build_provenance(
            config,
            definition,
            source=source_name,
            sql_sha256=sql_sha256,
            resolved_unit=resolved_unit,
        ),
    }


def _compute_cross_cube_intensity(
    definition: dict[str, Any],
    config: dict[str, Any],
    directory,
    *,
    date_from: date | None,
    date_to: date | None,
    workshop_code: str | None,
    context: AnalysisContext | None,
    effective_energy_code: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Compute intensity metric whose numerator is in Q29 and production basis is in Q28."""
    from governance.semantic.mysql_source import enabled

    live = enabled()
    q29_result = query(
        definition["source_query"],
        directory,
        strict_contract=False,
        context=context,
        workshop_code=workshop_code if live else None,
        energy_code=effective_energy_code if live else None,
    )
    q28_result = query(
        definition["denominator_source_query"],
        directory,
        strict_contract=False,
        context=context,
        workshop_code=workshop_code if live else None,
    )

    denom_col = definition["denominator"]
    exclude_process = definition.get("exclude_process")
    prod_by_key: dict[tuple[str, str], float] = {}
    for row in q28_result["rows"]:
        day = _parse_canonical_day(row["日期"])
        if date_from and day < date_from or date_to and day > date_to:
            continue
        if workshop_code and row["车间编码"] != workshop_code:
            continue
        if exclude_process and row["工序"] == exclude_process:
            continue
        raw_qty = row[denom_col]
        if raw_qty == "" or raw_qty is None:
            continue
        qty_val = _finite_nonnegative(raw_qty)
        if qty_val <= 0:
            continue
        prod_by_key[(row["日期"], row["车间编码"])] = qty_val

    matched_num: list[float] = []
    matched_den: list[float] = []
    matched_workshops: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    for row in q29_result["rows"]:
        day = _parse_canonical_day(row["日期"])
        if date_from and day < date_from or date_to and day > date_to:
            continue
        if workshop_code and row["车间编码"] != workshop_code:
            continue
        if row["能源编码"] != effective_energy_code:
            continue
        key = (row["日期"], row["车间编码"])
        if key not in prod_by_key:
            continue
        matched_num.append(_finite_nonnegative(row[definition["column"]]))
        if key not in seen_keys:
            matched_den.append(prod_by_key[key])
            seen_keys.add(key)
        matched_workshops.add(row["车间编码"])

    if definition.get("scope") == "single_workshop_only" and len(matched_workshops) > 1:
        raise UnsupportedFilter(
            "Product intensity requires one workshop; cross-workshop product units are not interchangeable"
        )

    if matched_num:
        numerator = math.fsum(matched_num)
        denominator = math.fsum(matched_den)
        scale = definition.get("scale", 1)
        value: float | None = numerator * scale / denominator if denominator > 0 else None
    else:
        value = None

    effective_context = context or DEFAULT_CONTEXT
    return {
        "definition": definition,
        "value": value,
        "row_count": len(seen_keys),
        **metadata,
        "context": _build_context_payload(
            effective_context,
            workshop_code=workshop_code,
            energy_code=effective_energy_code,
            meter_id=None,
            flow_direction=None,
            date_from=date_from,
            date_to=date_to,
        ),
        "provenance": _build_provenance(
            config,
            definition,
            source=q29_result.get("source", "csv"),
            sql_sha256=q29_result["definition"]["sql_sha256"],
        ),
    }


def metric(
    metric_id: str,
    directory,
    date_from: date | None = None,
    date_to: date | None = None,
    workshop_code: str | None = None,
    *,
    context: AnalysisContext | None = None,
    energy_code: str | None = None,
    meter_id: str | None = None,
    flow_direction: str | None = None,
) -> dict[str, Any]:
    """Compute a MetricResult strictly separated from its MetricDefinition."""
    if date_from and date_to and date_from > date_to:
        raise UnsupportedFilter("date_from cannot be later than date_to")

    config = catalog(context=context)
    definition = next(
        (m for m in _all_config_metrics(config) if m["metric_code"] == metric_id or m["id"] == metric_id),
        None,
    )
    if definition is None:
        raise KeyError(metric_id)
    definition = deepcopy(definition)

    effective_context = context or DEFAULT_CONTEXT
    ctx_workshop_id = getattr(context, "workshop_id", None) if context is not None else None
    ctx_line_id = getattr(context, "line_id", None) if context is not None else None
    ctx_equipment_id = getattr(context, "equipment_id", None) if context is not None else None
    effective_meter_id = meter_id if meter_id is not None else getattr(context, "meter_id", None)
    metadata: dict[str, Any] = {"semantic_version": config["version"]}
    if context is not None and has_custom_periods(context):
        metadata["analysis_context"] = context.periods()

    aggregation = definition["aggregation"]

    if aggregation == "sql_result":
        if any(
            v is not None
            for v in (
                date_from,
                date_to,
                workshop_code,
                ctx_workshop_id,
                ctx_line_id,
                ctx_equipment_id,
                energy_code,
                effective_meter_id,
                flow_direction,
            )
        ):
            raise UnsupportedFilter("Analytical tables use canonical SQL scope; filters require recomputation")
        result = query(definition["source_query"], directory, context=context)
        return {
            "definition": definition,
            "rows": result["rows"],
            "row_count": len(result["rows"]),
            "columns": result["definition"]["columns"],
            **metadata,
            "context": _build_context_payload(
                effective_context,
                workshop_code=None,
                energy_code=None,
                meter_id=None,
                flow_direction=None,
                date_from=None,
                date_to=None,
            ),
            "provenance": _build_provenance(
                config,
                definition,
                source=result.get("source", "csv"),
                sql_sha256=result["definition"]["sql_sha256"],
            ),
        }

    if aggregation == "meter_sum":
        return _compute_meter_metric(
            definition,
            config,
            directory,
            date_from=date_from,
            date_to=date_to,
            workshop_code=workshop_code,
            context=context,
            energy_code=energy_code,
            meter_id=effective_meter_id,
            flow_direction=flow_direction,
            metadata=metadata,
        )

    # Workshop-grain / plant-grain metrics cannot be sliced by line, equipment, or meter.
    if ctx_line_id is not None or ctx_equipment_id is not None:
        raise UnsupportedFilter("当前指标不支持按产线或设备粒度筛选")
    if effective_meter_id is not None:
        raise UnsupportedFilter(f"meter_id filter is not supported for {metric_id}")
    if flow_direction is not None:
        raise UnsupportedFilter(f"flow_direction filter is not supported for {metric_id}")
    if workshop_code is not None:
        try:
            validate_identifier(workshop_code, "workshop_code")
        except ValueError as exc:
            raise UnsupportedFilter(str(exc)) from exc
    if ctx_workshop_id is not None:
        derived_ws_code = _workshop_code_from_id(
            ctx_workshop_id, getattr(context, "plant_id", None)
        )
        if workshop_code is not None and workshop_code != derived_ws_code:
            raise UnsupportedFilter(
                f"workshop_code={workshop_code} 与 workshop_id={ctx_workshop_id} 不一致"
            )
        workshop_code = workshop_code or derived_ws_code

    # Resolve & validate energy_code filter according to metric definition.
    fixed_energy = definition.get("energy_code")
    requires_energy = "energy_code" in definition.get("requires_filter", [])
    if fixed_energy is not None:
        if energy_code is not None and energy_code != fixed_energy:
            raise UnsupportedFilter(
                f"{metric_id} is fixed to energy_code={fixed_energy}; cannot filter by {energy_code}"
            )
        effective_energy_code: str | None = fixed_energy
    elif requires_energy:
        if not isinstance(energy_code, str) or not IDENTIFIER_RE.fullmatch(energy_code):
            raise UnsupportedFilter(
                f"{metric_id} requires a single valid energy_code; mixing multiple energy types is forbidden"
            )
        effective_energy_code = energy_code
    else:
        if energy_code is not None:
            raise UnsupportedFilter(f"energy_code filter is not supported for {metric_id}")
        effective_energy_code = None

    # Cross-cube intensity metric (e.g. electricity_intensity_kwh: Q29 / Q28 production basis).
    if definition.get("denominator_source_query"):
        return _compute_cross_cube_intensity(
            definition,
            config,
            directory,
            date_from=date_from,
            date_to=date_to,
            workshop_code=workshop_code,
            context=context,
            effective_energy_code=effective_energy_code or "",
            metadata=metadata,
        )

    from governance.semantic.mysql_source import enabled

    live = enabled()
    source_query_id = definition["source_query"]
    query_result = query(
        source_query_id,
        directory,
        strict_contract=False,
        context=context,
        workshop_code=workshop_code if live else None,
        energy_code=(effective_energy_code if (live and source_query_id == "Q29") else None),
    )
    rows = query_result["rows"]

    has_production_basis = definition.get("production_basis") is not None
    denom_col = definition.get("denominator")

    selected: list[dict[str, str]] = []
    for row in rows:
        day = _parse_canonical_day(row["日期"])
        if date_from and day < date_from or date_to and day > date_to:
            continue
        if workshop_code and row["车间编码"] != workshop_code:
            continue
        if effective_energy_code is not None and row["能源编码"] != effective_energy_code:
            continue
        if definition.get("exclude_process") and row["工序"] == definition["exclude_process"]:
            continue
        if has_production_basis and denom_col is not None:
            raw_denom = row[denom_col]
            if raw_denom == "" or raw_denom is None:
                continue
            if _finite_nonnegative(raw_denom) <= 0:
                continue
        selected.append(row)

    def total(column: str) -> float:
        values = [_finite_nonnegative(r[column]) for r in selected]
        return math.fsum(values)

    value: float | None = total(definition["column"]) if selected else None
    if aggregation == "ratio_of_sums" and selected:
        if definition.get("scope") == "single_workshop_only" and len({row["车间编码"] for row in selected}) > 1:
            raise UnsupportedFilter(
                "Product intensity requires one workshop; cross-workshop product units are not interchangeable"
            )
        if definition.get("scope") == "single_energy_type_only" and len({row["能源编码"] for row in selected}) > 1:
            raise UnsupportedFilter(
                "Energy unit price requires a single energy_code; mixing energy types is forbidden"
            )
        denominator = total(definition["denominator"])
        scale = definition.get("scale", 1)
        value = value * scale / denominator if denominator > 0 else None

    return {
        "definition": definition,
        "value": value,
        "row_count": len(selected),
        **metadata,
        "context": _build_context_payload(
            effective_context,
            workshop_code=workshop_code,
            energy_code=effective_energy_code,
            meter_id=None,
            flow_direction=None,
            date_from=date_from,
            date_to=date_to,
        ),
        "provenance": _build_provenance(
            config,
            definition,
            source=query_result.get("source", "csv"),
            sql_sha256=query_result["definition"]["sql_sha256"],
        ),
    }
