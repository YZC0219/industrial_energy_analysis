"""Single-day equipment scheduling constraint ablation & sensitivity benchmark.

Synthetic tariffs and illustrative equipment inputs only — NOT measured field savings.
Read-only offline benchmark; never writes to decision ledgers or controls equipment.

Usage:
    python -m experiments.equipment_constraints_ablation --out tmp/equipment-ablation
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path
import time

from intelligence.optimization.equipment_schedule import demo_inputs, optimize_equipment

SYNTHETIC_WARNING = "模拟电价与合成工况，非实测收益；仅用于设备排程约束消融对比，不控制现场设备。"


@dataclasses.dataclass(frozen=True)
class ScenarioSpec:
    id: str
    name: str
    min_rate: float
    min_down: int
    maintenance_hours: tuple[int, ...]
    site_limit_kw: float


SCENARIOS: tuple[ScenarioSpec, ...] = (
    ScenarioSpec("C0", "baseline_no_new_constraints", 0.0, 0, (), 320.0),
    ScenarioSpec("C1", "min_rate_only", 5.0, 0, (), 320.0),
    ScenarioSpec("C2", "min_down_only", 0.0, 4, (), 320.0),
    ScenarioSpec("C3", "maintenance_only", 0.0, 0, (0, 1, 5), 320.0),
    ScenarioSpec("C4", "all_three_constraints", 5.0, 4, (0, 1, 5), 320.0),
    ScenarioSpec("C5", "tighter_site_limit_280kw", 5.0, 4, (0, 1, 5), 280.0),
)


def _peak_kw(inputs: dict, schedules: list[dict] | None = None) -> float:
    loads = [float(v) for v in inputs["base_kw"]]
    by_id = {s["id"]: s for s in schedules} if schedules is not None else None
    for spec in inputs["equipment"]:
        units = spec["baseline_units"] if by_id is None else by_id[spec["id"]]["units"]
        on = spec["baseline_on"] if by_id is None else by_id[spec["id"]]["on"]
        for hour in range(24):
            loads[hour] += float(units[hour]) * float(spec["kwh_per_unit"]) + float(on[hour]) * float(spec["on_kw"])
    return max(loads)


def build_scenario_inputs(spec: ScenarioSpec) -> dict:
    inputs = copy.deepcopy(demo_inputs())
    inputs["site_limit_kw"] = float(spec.site_limit_kw)
    for device in inputs["equipment"]:
        device["min_rate"] = float(spec.min_rate)
        device["min_down"] = int(spec.min_down)
        device["maintenance_hours"] = list(spec.maintenance_hours)
    return inputs


def evaluate_checks(results: list[dict]) -> list[dict]:
    by_id = {row["id"]: row for row in results}
    tol = 1e-6

    def cost(key: str) -> float:
        return float(by_id[key]["metrics"]["optimized_cost_yuan"])

    checks = [
        {
            "name": "all_scenarios_feasible_and_reconciled",
            "passed": all(r["feasible"] and r["metrics"]["constraints_reconciled"] is True for r in results),
            "detail": f"{sum(1 for r in results if r['feasible'])}/{len(results)} feasible",
        },
        {
            "name": "single_constraint_cost_ge_C0",
            "passed": all(cost(k) >= cost("C0") - tol for k in ("C1", "C2", "C3")),
            "detail": f"C0={cost('C0'):.2f}, C1={cost('C1'):.2f}, C2={cost('C2'):.2f}, C3={cost('C3'):.2f}",
        },
        {
            "name": "joint_C4_cost_ge_each_single_constraint",
            "passed": cost("C4") >= max(cost("C1"), cost("C2"), cost("C3")) - tol,
            "detail": f"C4={cost('C4'):.2f} >= max(C1..C3)={max(cost('C1'), cost('C2'), cost('C3')):.2f}",
        },
        {
            "name": "tighter_cap_C5_cost_ge_C4",
            "passed": cost("C5") >= cost("C4") - tol,
            "detail": f"C5={cost('C5'):.2f} >= C4={cost('C4'):.2f}",
        },
        {
            "name": "peak_power_within_site_limit",
            "passed": all(
                r["metrics"]["optimized_peak_kw"] <= r["params"]["site_limit_kw"] + tol
                for r in results if r["feasible"]
            ),
            "detail": f"C5 peak={by_id['C5']['metrics']['optimized_peak_kw']:.2f} <= {by_id['C5']['params']['site_limit_kw']:.2f} kW",
        },
        {
            "name": "saving_matches_baseline_minus_optimized",
            "passed": all(
                abs((r["metrics"]["baseline_cost_yuan"] - r["metrics"]["optimized_cost_yuan"])
                    - r["metrics"]["daily_saving_yuan"]) < tol
                for r in results if r["feasible"]
            ),
            "detail": "checked across all feasible scenarios",
        },
    ]
    return checks


def run_ablation(scenarios: tuple[ScenarioSpec, ...] = SCENARIOS) -> dict:
    rows = []
    for spec in scenarios:
        inputs = build_scenario_inputs(spec)
        t0 = time.perf_counter()
        try:
            outcome = optimize_equipment(**inputs)
            feasible, err = True, None
        except Exception as exc:
            outcome, feasible, err = None, False, f"{type(exc).__name__}: {exc}"
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if feasible and outcome is not None:
            metrics = {
                "baseline_cost_yuan": round(float(outcome["baseline_cost_yuan"]), 6),
                "optimized_cost_yuan": round(float(outcome["optimized_cost_yuan"]), 6),
                "daily_saving_yuan": round(float(outcome["daily_saving_yuan"]), 6),
                "baseline_peak_kw": round(_peak_kw(inputs), 6),
                "optimized_peak_kw": round(_peak_kw(inputs, outcome["schedules"]), 6),
                "total_starts": int(sum(sum(s["starts"]) for s in outcome["schedules"])),
                "constraints_reconciled": bool(outcome["constraints_reconciled"]),
                "solve_time_ms": elapsed_ms,
            }
        else:
            metrics = {
                "baseline_cost_yuan": None,
                "optimized_cost_yuan": None,
                "daily_saving_yuan": None,
                "baseline_peak_kw": None,
                "optimized_peak_kw": None,
                "total_starts": None,
                "constraints_reconciled": None,
                "solve_time_ms": elapsed_ms,
            }
        rows.append({
            "id": spec.id,
            "name": spec.name,
            "params": {
                "min_rate": spec.min_rate,
                "min_down": spec.min_down,
                "maintenance_hours": list(spec.maintenance_hours),
                "site_limit_kw": spec.site_limit_kw,
            },
            "feasible": feasible,
            "error": err,
            "metrics": metrics,
        })

    baseline_opt = next((r["metrics"]["optimized_cost_yuan"] for r in rows if r["id"] == "C0" and r["feasible"]), None)
    for row in rows:
        if row["feasible"] and baseline_opt is not None:
            row["metrics"]["cost_delta_vs_c0_yuan"] = round(row["metrics"]["optimized_cost_yuan"] - baseline_opt, 6)
        else:
            row["metrics"]["cost_delta_vs_c0_yuan"] = None

    checks = evaluate_checks(rows) if all(r["feasible"] for r in rows) else []
    return {
        "meta": {
            "data_source": "synthetic",
            "tariff_source": "illustrative_four_band",
            "device_control": False,
            "warning": SYNTHETIC_WARNING,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "scenarios": rows,
        "monotonicity_checks": checks,
    }


def render_markdown(report: dict) -> str:
    lines = [
        "# 单日设备排程约束消融与敏感性基准实验",
        "",
        f"> 警告：{report['meta']['warning']}",
        "",
        "| 工况 | 场景 | min_rate | min_down | 检修小时 | 上限(kW) | 原成本(元) | 优化成本(元) | 预计日省(元) | 较C0增费(元) | 优化峰值(kW) | 总启动次数 | 耗时(ms) |",
        "|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in report["scenarios"]:
        p, m = row["params"], row["metrics"]
        maint = ",".join(map(str, p["maintenance_hours"])) or "-"
        if row["feasible"]:
            lines.append(
                f"| {row['id']} | {row['name']} | {p['min_rate']:g} | {p['min_down']} | {maint} | "
                f"{p['site_limit_kw']:g} | {m['baseline_cost_yuan']:.2f} | {m['optimized_cost_yuan']:.2f} | "
                f"{m['daily_saving_yuan']:.2f} | +{m['cost_delta_vs_c0_yuan']:.2f} | "
                f"{m['optimized_peak_kw']:.2f} | {m['total_starts']} | {m['solve_time_ms']:.2f} |"
            )
        else:
            lines.append(f"| {row['id']} | {row['name']} | {p['min_rate']:g} | {p['min_down']} | {maint} | {p['site_limit_kw']:g} | - | - | - | - | - | - | {m['solve_time_ms']:.2f} |")
    lines.extend(["", "## 数学单调性与核验断言", ""])
    for chk in report["monotonicity_checks"]:
        mark = "PASS" if chk["passed"] else "FAIL"
        lines.append(f"- [{mark}] `{chk['name']}`: {chk['detail']}")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run single-day equipment schedule constraint ablation benchmark.")
    parser.add_argument("--out", type=Path, default=None, help="Optional directory to write results.json and results.md")
    args = parser.parse_args()
    report = run_ablation()
    md = render_markdown(report)
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.out / "results.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
