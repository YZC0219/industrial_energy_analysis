"""Verify reproducibility and MILP monotonicity of equipment constraint ablation benchmark."""
import json
import subprocess
import sys

from experiments.equipment_constraints_ablation import render_markdown, run_ablation


def test_ablation_scenarios_and_monotonicity():
    report = run_ablation()
    assert report["meta"]["data_source"] == "synthetic"
    assert report["meta"]["device_control"] is False
    assert "非实测收益" in report["meta"]["warning"]
    assert len(report["scenarios"]) == 6
    assert all(row["feasible"] for row in report["scenarios"])
    assert report["monotonicity_checks"]
    assert all(check["passed"] for check in report["monotonicity_checks"])

    by_id = {row["id"]: row for row in report["scenarios"]}
    assert by_id["C0"]["metrics"]["cost_delta_vs_c0_yuan"] == 0.0
    assert by_id["C5"]["metrics"]["optimized_peak_kw"] <= 280.0 + 1e-6

    md = render_markdown(report)
    assert "非实测收益" in md
    assert "| C0 |" in md and "| C5 |" in md


def test_ablation_cli_writes_artifacts(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "experiments.equipment_constraints_ablation", "--out", str(tmp_path)],
        capture_output=True, text=True, check=True,
    )
    assert "| C0 |" in proc.stdout
    data = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert all(check["passed"] for check in data["monotonicity_checks"])
    assert (tmp_path / "results.md").read_text(encoding="utf-8").startswith("# 单日设备排程约束消融")
