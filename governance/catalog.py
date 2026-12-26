"""Allowlisted query artifacts; never executes YAML as SQL or Python."""
from pathlib import Path
import csv
import math
import hashlib
import io
import json
import yaml
from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, UnsupportedScope
from governance.period_sql import PERIOD_COLUMNS, WITH_CODE

ROOT = Path(__file__).resolve().parents[1]


class UnsupportedFilter(ValueError):
    pass


def canonical_sql(*, context=DEFAULT_CONTEXT):
    from src.import_mysql import parse_analysis
    return dict(parse_analysis(str(ROOT / "sql/analysis.sql"), context=context))


def catalog(*, context=None):
    config = yaml.safe_load((ROOT / "governance/metrics.yaml").read_text(encoding="utf-8"))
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
    if len({m["id"] for m in config["metrics"]}) != len(config["metrics"]):
        raise ValueError("Duplicate metric IDs")
    if context is not None:
        # Validate the pinned definitions first. The bound SQL digest below
        # identifies this execution, not a replacement for the reviewed pin.
        scoped = canonical_sql(context=context)
        if context != DEFAULT_CONTEXT:
            config["analysis_context"] = context.periods()
        for entry in entries:
            statement = scoped[entry["artifact"][:-4]]
            entry["sql_sha256"] = hashlib.sha256(statement.encode()).hexdigest()
            if context != DEFAULT_CONTEXT:
                names = PERIOD_COLUMNS.get(entry["id"], {})
                for col in entry["columns"]:
                    col["name"] = names.get(col["name"], col["name"])
                if entry["id"] in WITH_CODE:
                    index = next(i for i, c in enumerate(entry["columns"]) if c["name"] == "车间")
                    entry["columns"].insert(index, dict(entry["columns"][index], name="车间编码"))
                if names:
                    entry["name"] = entry["name"].replace("同比", "变化")
        for definition in config["metrics"]:
            if context != DEFAULT_CONTEXT and definition["source_query"] in PERIOD_COLUMNS:
                definition["name"] = definition["name"].replace("同比", "变化")
    return config


def _manifest(directory):
    path = Path(directory) / "semantic_manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise UnsupportedScope("无效的分析快照清单") from exc
    if not isinstance(manifest, dict):
        raise UnsupportedScope("无效的分析快照清单")
    if "analysis_context" in manifest and (manifest.get("success") is not True
                                            or not isinstance(manifest.get("queries"), dict)):
        raise UnsupportedScope("无效的分析快照清单")
    return manifest


def snapshot_context(directory):
    """Read the declared CSV scope. Never infer periods from filenames or row order."""
    manifest = _manifest(directory)
    if "analysis_context" in manifest:
        return AnalysisContext.from_periods(manifest["analysis_context"])
    return None


def snapshot_manifest(directory, context):
    manifest = _manifest(directory)
    if "analysis_context" not in manifest:
        if context is not None and context != DEFAULT_CONTEXT:
            raise UnsupportedScope("缺少周期清单，旧版快照仅支持默认 2024/2025，其他周期请重新导出")
        return None
    if manifest["analysis_context"] != (context or DEFAULT_CONTEXT).periods():
        raise UnsupportedScope("快照与请求的分析期、基准期或对比期不一致，请重新导出")
    return manifest


def query(query_id, directory, strict_contract=True, *, context=None):
    from governance.mysql_source import enabled, analytical_rows
    live = enabled()
    manifest = None if live else snapshot_manifest(directory, context)
    if context is None and (live or manifest):
        context = DEFAULT_CONTEXT
    config = catalog(context=context)
    entry = next((q for q in config["queries"] if q["id"] == query_id), None)
    if entry is None:
        raise KeyError(query_id)
    metadata = {"semantic_version": config["version"]}
    if context is not None and context != DEFAULT_CONTEXT:
        metadata["analysis_context"] = context.periods()
    if live:
        rows = analytical_rows(entry, canonical_sql(context=context)[entry["artifact"][:-4]])
        context.analysis_period.check_rows(rows, query_id)
        for column in entry["columns"]:
            if column["type"] == "number":
                for row in rows:
                    if row[column["name"]] and not math.isfinite(float(row[column["name"]])):
                        raise ValueError("Nonfinite analytical output")
        return {"definition": entry, "rows": rows, **metadata, "source": "mysql"}
    raw = (Path(directory) / entry["artifact"]).read_bytes()
    if manifest:
        evidence = manifest["queries"].get(query_id)
        if (manifest.get("semantic_version") != config["version"] or not isinstance(evidence, dict)
                or evidence.get("sha256") != hashlib.sha256(raw).hexdigest()
                or evidence.get("sql_sha256") != entry["sql_sha256"]):
            raise UnsupportedScope(f"{query_id} 与该周期的快照清单不符，请重新导出")
    rows = csv_rows(entry, raw, strict_contract or manifest is not None)
    if context is not None:
        context.analysis_period.check_rows(rows, query_id)
    return {"definition": entry, "rows": rows, **metadata}


def csv_rows(entry, raw, strict_contract=True):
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


def metric(metric_id, directory, date_from=None, date_to=None, workshop_code=None, *, context=None):
    config = catalog(context=context)
    definition = next((m for m in config["metrics"] if m["id"] == metric_id), None)
    if definition is None:
        raise KeyError(metric_id)
    metadata = {"semantic_version": config["version"]}
    if context is not None and context != DEFAULT_CONTEXT:
        metadata["analysis_context"] = context.periods()
    if definition["aggregation"] == "sql_result":
        if date_from or date_to or workshop_code:
            raise UnsupportedFilter("Analytical tables use canonical SQL scope; filters require recomputation")
        result = query(definition["source_query"], directory, context=context)
        return {"definition": definition, "rows": result["rows"], "row_count": len(result["rows"]),
                "columns": result["definition"]["columns"], **metadata}
    rows = query(definition["source_query"], directory, strict_contract=False, context=context)["rows"]
    from datetime import date
    selected = []
    for row in rows:
        day = date.fromisoformat(row["日期"])
        if day.isoformat() != row["日期"]:
            raise ValueError("Noncanonical business date")
        if date_from and day < date_from or date_to and day > date_to:
            continue
        if workshop_code and row["车间编码"] != workshop_code:
            continue
        if definition.get("exclude_process") and row["工序"] == definition["exclude_process"]:
            continue
        selected.append(row)
    def total(column):
        values = [float(r[column]) for r in selected]
        if any(not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("Invalid metric values")
        return math.fsum(values)
    value = total(definition["column"]) if selected else None
    if definition["aggregation"] == "ratio_of_sums" and selected:
        if len({row["车间编码"] for row in selected}) > 1:
            raise UnsupportedFilter("Product intensity requires one workshop; cross-workshop product units are not interchangeable")
        denominator = total(definition["denominator"])
        value = value * definition["scale"] / denominator if denominator else None
    return {"definition": definition, "value": value, "row_count": len(selected), **metadata}
