"""Optional evidence and cross-checks against the report snapshot."""
import csv
import json
import os
from decimal import Decimal, InvalidOperation


def json_soft(directory, name: str) -> dict:
    path = os.path.join(directory, name)
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError, TypeError):
        return {}


def warehouse_evidence_matches_report(directory, queries, engine: dict, lake: dict) -> bool:
    """Do not mix a warehouse experiment from one batch with another Q01 snapshot."""
    try:
        with open(os.path.join(directory, queries["totals"]), encoding="utf-8-sig", newline="") as fh:
            summary = next(csv.DictReader(fh))
        with open(os.path.join(directory, "pandas_daily.csv"), encoding="utf-8-sig", newline="") as fh:
            daily = list(csv.DictReader(fh))
        if not daily or len(daily) != int(engine["rows"]["pandas"]):
            return False
        full = lake["full_load"]
        if len(daily) != int(full["workshop_day_rows"]):
            return False
        if int(summary["统计天数"]) != int(full["factory_day_rows"]):
            return False
        for daily_col, summary_col in (
            ("tce", "综合能耗_tce"),
            ("cost_yuan", "能源费用_元"),
            ("co2_t", "碳排放_tCO2"),
        ):
            actual = sum(Decimal(row[daily_col]) for row in daily)
            expected = Decimal(summary[summary_col])
            if abs(actual - expected) > Decimal("0.01"):
                return False
    except (OSError, KeyError, StopIteration, ValueError, InvalidOperation):
        return False
    return True


def recent_evidence(read_json, matches_report) -> dict:
    classic = read_json("ml_model_metrics.json")
    deep = read_json("ml_deep_metrics.json")
    engine = read_json("engine_comparison.json")
    lake = read_json("lakehouse_validation.json")
    attr = read_json("attribution_eval.json")

    models = []
    for source in (classic, deep):
        for model in source.get("models", []):
            models.append({
                "name": model.get("model", ""),
                "samples": model.get("samples", 0),
                "mae": model.get("mae", 0),
                "rmse": model.get("rmse", 0),
                "folds": [
                    {
                        "fold": f.get("fold"),
                        "start": f.get("test_start"),
                        "end": f.get("test_end"),
                        "mae": f.get("mae", 0),
                        "rmse": f.get("rmse", 0),
                    }
                    for f in model.get("fold_metrics", [])
                ],
            })

    full = lake.get("full_load", {})
    comparisons = engine.get("comparisons", {})
    cases = attr.get("cases", [])
    return {
        "available": bool(models and engine and lake and attr
                          and matches_report(engine, lake)),
        "models": models,
        "split": classic.get("split_contract") or deep.get("split_contract") or {},
        "warehouse": {
            "energy_rows": full.get("energy_dwd_rows", 0),
            "workshop_day_rows": full.get("workshop_day_rows", 0),
            "factory_day_rows": full.get("factory_day_rows", 0),
            "mysql_passed": comparisons.get("mysql", {}).get("passed", False),
            "spark_passed": comparisons.get("spark", {}).get("passed", False),
            "tolerance": engine.get("atol"),
            "late_correction_passed": bool(
                lake.get("late_correction", {}).get("quality_gates_passed_after_correction")
                and lake.get("late_correction", {}).get("quality_gates_passed_after_restore")
            ),
            "environment": lake.get("environment", {}),
            "scope": lake.get("scope", ""),
        },
        "attribution": {
            "passed": attr.get("passed", 0),
            "total": attr.get("total", 0),
            "grounded": sum(1 for c in cases if c.get("passed") and not c.get("insufficient_evidence")),
            "refused": sum(1 for c in cases if c.get("passed") and c.get("insufficient_evidence")),
        },
    }
