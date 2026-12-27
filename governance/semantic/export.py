"""Export all semantic analyses in one read-only consistent MySQL snapshot."""
import csv
import hashlib
import json
from pathlib import Path
from domain.energy.analysis_context import DEFAULT_CONTEXT
from governance.semantic.catalog import catalog, csv_rows, scoped_sql


def export_all(connection, directory, *, context=DEFAULT_CONTEXT):
    context = context or DEFAULT_CONTEXT
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("Semantic export requires a new empty directory")
    config = catalog(context=context)
    sql = scoped_sql(context=context)
    connection.rollback()
    evidence = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            for entry in config["queries"]:
                statement, params = sql[entry["artifact"][:-4]]
                if params:
                    cursor.execute(statement, params)
                else:
                    cursor.execute(statement)
                columns = [description[0] for description in cursor.description]
                if columns != [column["name"] for column in entry["columns"]]:
                    raise ValueError("Live SQL schema differs from semantic contract")
                path = directory / entry["artifact"]
                with path.open("w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(columns)
                    writer.writerows(cursor.fetchall())
                raw = path.read_bytes()
                rows = csv_rows(entry, raw)
                context.analysis_period.check_rows(rows, entry["id"])
                evidence[entry["id"]] = {
                    "rows": len(rows),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "sql_sha256": entry["sql_sha256"],
                }
        connection.rollback()  # Never commits a write or changes the business schema.
    except BaseException:
        connection.rollback()
        raise
    manifest = {
        "success": True,
        "semantic_version": config["version"],
        "queries": evidence,
        "consistency": "MySQL REPEATABLE READ consistent snapshot READ ONLY",
        "filters": "canonical SQL scopes; not arbitrary ad-hoc SQL",
    }
    manifest["analysis_context"] = (
        context.to_manifest_dict()
        if hasattr(context, "to_manifest_dict")
        else context.periods()
    )
    if getattr(context, "plant_id", None) is not None:
        manifest["plant_id"] = context.plant_id
    (directory / "semantic_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
