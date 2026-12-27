"""Build a standalone workshop energy baseline and savings scenario assessment.

This tool only reads the existing cleaned CSV artifacts. It does not modify the
warehouse, ETL pipeline, SQL analysis, API, or existing reports.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from governance.metrics.analysis_formulas import intensity_difference, proportional_scenario
from domain.energy.analysis_context import DEFAULT_CONTEXT, add_period_arguments, context_from_args


ENERGY = {
    "E01": ("电力", "kWh", 0.1229, 0.5703),
    "E02": ("天然气", "m³", 1.3300, 2.1622),
    "E03": ("蒸汽", "t", 95.7000, 260.0000),
    "E04": ("工业水", "m³", 0.2429, 0.3440),
    "E05": ("压缩空气", "m³", 0.0400, 0.0000),
    "E06": ("柴油", "kg", 1.4571, 3.0959),
}
WORKSHOPS = {
    "W01": ("熔炼车间", "吨", False),
    "W02": ("轧制车间", "吨", False),
    "W03": ("热处理车间", "吨", False),
    "W04": ("机加工车间", "件", False),
    "W05": ("表面处理车间", "平方米", False),
    "W06": ("装配车间", "台", False),
    "W07": ("动力站", "吨蒸汽", True),
    "W08": ("包装车间", "件", False),
}
ENERGY_COLUMNS = {
    "record_date", "workshop_code", "energy_code", "consumption", "cost"
}
PRODUCTION_COLUMNS = {"record_date", "workshop_code", "output_qty", "output_unit"}


def _period_rows(frame, context):
    days = frame.record_date.dt.date
    pieces = []
    for role, period in (("baseline", context.baseline_period), ("comparison", context.comparison_period)):
        if period is not None:
            mask = days.between(period.start, period.end) & (frame.workshop_code != "W07")
            pieces.append(frame.loc[mask].assign(period=role))
    return pd.concat(pieces, ignore_index=True)


def build_assessment(energy_path: Path, production_path: Path, output_dir: Path,
                     scenario_rates: tuple[float, ...] = (0.03, 0.05, 0.10), *,
                     context=DEFAULT_CONTEXT) -> dict:
    context.require_factory()
    energy = pd.read_csv(energy_path, parse_dates=["record_date"])
    production = pd.read_csv(production_path, parse_dates=["record_date"])
    _require_columns(energy, ENERGY_COLUMNS, energy_path)
    _require_columns(production, PRODUCTION_COLUMNS, production_path)
    _validate_codes(energy, production)
    if energy.duplicated(["record_date", "workshop_code", "energy_code"]).any():
        raise ValueError("能源数据存在重复的 日期×车间×能源 业务键")
    if production.duplicated(["record_date", "workshop_code"]).any():
        raise ValueError("产量数据存在重复的 日期×车间 业务键")
    if any(not 0 < rate < 1 for rate in scenario_rates):
        raise ValueError("情景比例必须大于 0 且小于 1")

    # W07 is a utility producer; including its steam production and downstream
    # steam consumption together would double count energy and mix output units.
    energy = _period_rows(energy, context)
    production = _period_rows(production, context)
    if energy.empty or production.empty:
        raise ValueError("排除动力站后没有可比较的车间数据")
    energy_keys = energy[["record_date", "workshop_code"]].drop_duplicates()
    production_keys = production[["record_date", "workshop_code"]].drop_duplicates()
    coverage = energy_keys.merge(production_keys, on=["record_date", "workshop_code"],
                                 how="outer", indicator=True, validate="one_to_one")
    if (coverage["_merge"] != "both").any():
        raise ValueError("能源与产量的 日期×车间 键不一致，不能生成完整单耗基线")
    energy["std_coal_tce"] = energy.apply(
        lambda row: row.consumption * ENERGY[row.energy_code][2] / 1000, axis=1
    )
    energy["co2_t"] = energy.apply(
        lambda row: row.consumption * ENERGY[row.energy_code][3] / 1000, axis=1
    )
    energy_annual = energy.groupby(["period", "workshop_code"], as_index=False).agg(
        energy_tce=("std_coal_tce", "sum"), cost_yuan=("cost", "sum"),
        co2_t=("co2_t", "sum"),
    )
    prod_annual = production.groupby(["period", "workshop_code"], as_index=False).agg(
        output_qty=("output_qty", "sum"),
        observed_days=("record_date", "nunique"),
        output_unit=("output_unit", "first"),
    )
    annual = energy_annual.merge(prod_annual, on=["period", "workshop_code"], how="left", validate="one_to_one")
    if (annual.output_qty <= 0).any():
        unit = "年度" if context == DEFAULT_CONTEXT else "周期"
        raise ValueError(f"车间{unit}产量必须大于 0，不能计算单耗")
    workshops = set(annual.workshop_code)
    for role in (("baseline", "comparison") if context.baseline_period else ("comparison",)):
        if set(annual.loc[annual.period == role, "workshop_code"]) != workshops:
            if context == DEFAULT_CONTEXT:
                raise ValueError(f"每个参与比较的车间都必须同时具备 {context.baseline_period.start.year} 和 "
                                 f"{context.comparison_period.start.year} 年数据")
            raise ValueError("每个参与比较的车间都必须有基准期与对比期数据")
    annual["intensity_kgce_per_unit"] = annual.energy_tce * 1000 / annual.output_qty.where(annual.output_qty > 0)
    annual["workshop_name"] = annual.workshop_code.map(lambda code: WORKSHOPS[code][0])
    annual["output_unit"] = annual.workshop_code.map(lambda code: WORKSHOPS[code][1])
    annual = annual[["period", "workshop_code", "workshop_name", "energy_tce", "cost_yuan",
                     "co2_t", "output_qty", "output_unit", "observed_days", "intensity_kgce_per_unit"]]
    annual = annual.sort_values(["period", "workshop_code"])

    baseline = annual.loc[annual.period == "baseline"].set_index("workshop_code")
    current = annual.loc[annual.period == "comparison"].set_index("workshop_code")
    compare = current[["workshop_name", "output_unit", "energy_tce", "cost_yuan", "co2_t", "output_qty"]].copy()
    compare = compare.rename(columns={k: "comparison_" + k for k in compare.columns[2:]})
    base = baseline.intensity_kgce_per_unit.reindex(current.index)
    compare["baseline_intensity_kgce_per_unit"] = base
    compare["comparison_intensity_kgce_per_unit"] = current.intensity_kgce_per_unit
    compare["intensity_change_pct"] = (current.intensity_kgce_per_unit / base.where(base > 0) - 1) * 100
    compare["baseline_energy_at_comparison_output_tce"] = base * current.output_qty / 1000
    compare["baseline_gap_tce"] = compare.apply(
        lambda row: intensity_difference(row["comparison_output_qty"],
                                         row["baseline_intensity_kgce_per_unit"],
                                         row["comparison_intensity_kgce_per_unit"]), axis=1
    ) if context.baseline_period else np.nan
    compare = compare.reset_index().sort_values("workshop_code")

    energy["energy_name"] = energy.energy_code.map(lambda code: ENERGY[code][0])
    opportunity = energy.loc[energy.period == "comparison"].groupby(
        ["workshop_code", "energy_code", "energy_name"], as_index=False
    ).agg(consumption=("consumption", "sum"), cost_yuan=("cost", "sum"),
          energy_tce=("std_coal_tce", "sum"), co2_t=("co2_t", "sum"))
    opportunity["workshop_name"] = opportunity.workshop_code.map(lambda code: WORKSHOPS[code][0])
    opportunity["energy_unit"] = opportunity.energy_code.map(lambda code: ENERGY[code][1])
    scenario_rows = []
    for rate in scenario_rates:
        scenario = opportunity.copy()
        scenario["reduction_rate_pct"] = rate * 100
        values = [proportional_scenario(row.energy_tce, row.cost_yuan, row.co2_t, rate * 100)
                  for row in opportunity.itertuples(index=False)]
        scenario["scenario_saving_tce"] = [value['tce'] for value in values]
        scenario["scenario_cost_saving_yuan"] = [value['cost'] for value in values]
        scenario["scenario_co2_reduction_t"] = [value['co2'] for value in values]
        scenario_rows.append(scenario)
    scenarios = pd.concat(scenario_rows, ignore_index=True)
    scenarios = scenarios.sort_values(["reduction_rate_pct", "scenario_cost_saving_yuan"], ascending=[True, False])

    output_dir.mkdir(parents=True, exist_ok=True)
    _write_summary(output_dir / "assessment.md", compare, scenarios, scenario_rates, context)
    if context == DEFAULT_CONTEXT:
        a, b = context.baseline_period.start.year, context.comparison_period.start.year
        annual["period"] = annual.period.map({"baseline": a, "comparison": b})
        annual = annual.rename(columns={"period": "year"})
        compare = compare.rename(columns={
            **{k: f"{b}_{k.removeprefix('comparison_')}" for k in compare if k.startswith("comparison_")},
            "baseline_intensity_kgce_per_unit": f"{a}_intensity_kgce_per_unit",
            "baseline_energy_at_comparison_output_tce": f"{a}_baseline_energy_at_{b}_output_tce",
        })
    else:
        for frame in (annual, compare, scenarios):
            for key, interval in context.periods().items():
                frame[key] = interval
    annual.to_csv(output_dir / "workshop_annual_baseline.csv", index=False, encoding="utf-8-sig")
    compare.to_csv(output_dir / "workshop_intensity_comparison.csv", index=False, encoding="utf-8-sig")
    scenarios.to_csv(output_dir / "energy_savings_scenarios.csv", index=False, encoding="utf-8-sig")
    return {"workshops": len(compare), "scenario_rows": len(scenarios), "output_dir": str(output_dir)}


def _require_columns(frame: pd.DataFrame, required: set[str], path: Path) -> None:
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{path} 缺少必需字段: {', '.join(missing)}")


def _validate_codes(energy: pd.DataFrame, production: pd.DataFrame) -> None:
    if energy[["record_date", "workshop_code", "energy_code"]].isna().any().any() or \
            production[["record_date", "workshop_code", "output_unit"]].isna().any().any():
        raise ValueError("输入存在空日期、编码或产量单位，不能静默丢弃记录")
    for frame in (energy, production):
        dates = frame["record_date"]
        if not pd.api.types.is_datetime64_any_dtype(dates) or (dates != dates.dt.normalize()).any():
            raise ValueError("记录日期必须是有效的日历日期，且不含时间")
    unknown_energy = sorted(set(energy.energy_code.dropna()) - set(ENERGY))
    unknown_workshops = sorted(
        (set(energy.workshop_code.dropna()) | set(production.workshop_code.dropna())) - set(WORKSHOPS)
    )
    if unknown_energy or unknown_workshops:
        raise ValueError(f"发现未登记编码: energy={unknown_energy}, workshop={unknown_workshops}")
    for frame, columns in ((energy, ("consumption", "cost")), (production, ("output_qty",))):
        for column in columns:
            values = pd.to_numeric(frame[column], errors="coerce")
            if not np.isfinite(values.to_numpy(dtype=float)).all() or (values < 0).any():
                raise ValueError(f"{column} 必须是有限的非负数，停止生成可能误导的基线")
            frame[column] = values
    expected_units = production.workshop_code.map(lambda code: WORKSHOPS[code][1])
    if (production.output_unit != expected_units).any():
        raise ValueError("产量单位与车间定义不一致，不能比较年度单耗")


def _write_summary(path: Path, compare: pd.DataFrame, scenarios: pd.DataFrame,
                   rates: tuple[float, ...], context) -> None:
    legacy = context == DEFAULT_CONTEXT
    a = str(context.baseline_period.start.year) if legacy else "基准期"
    b = str(context.comparison_period.start.year) if legacy else "对比期"
    unit = "年度" if legacy else "周期"
    scope = (f"单耗比较仅使用 {a} 与 {b} 两年均有数据的车间，并按各自产量单位解释。" if legacy else
             f"分析期为 {context.analysis_period.label}，基准期为 "
             f"{context.baseline_period.label if context.baseline_period else '未指定'}，"
             f"对比期为 {context.comparison_period.label}。")
    lines = [
        "# 阶段五：能效基线与节能情景评估",
        "",
        ("> 本报告由现有清洗 CSV 生成；当前数据为项目模拟数据。节能比例是情景假设，" if legacy
         else "> 本报告由选定周期的清洗数据生成。节能比例是情景假设，"),
        "> 不是已实施措施的实测收益、承诺值或投资回报结论。",
        "",
        "## 口径与边界",
        "",
        f"- 基线按车间、{unit}汇总；单耗为{unit}折标煤（kgce）除以{unit}产量。",
        f"- {scope}",
        "- 排除 W07 动力站，避免公用工程蒸汽生产与消费重复计入，且不混合不同产量单位。",
        (f"- “基线差额”是 {a} 单耗乘以 {b} 产量再减去 {b} 实耗；负值表示强度恶化，不代表因果归因。"
         if context.baseline_period else "- 未指定基准期，单耗变化率与基线差额留空。"),
        f"- 能源品种情景假设 {context.comparison_period.label}各车间该能源消耗同比例下降；费用按现有实付费用同比例估算，未计改造成本、负荷影响或价格变化。",
        "- 碳排按项目指标字典中的因子估算；压缩空气按二次能源因子 0 处理，以避免重复计碳。",
        "",
        f"## 车间{unit}单耗对照",
        "",
        f"| 车间 | 单位 | {a} kgce/单位 | {b} kgce/单位 | 变化 | {a} 基线下 {b} 产量能耗 (tce) | 基线差额 (tce) |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for _, row in compare.iterrows():
        change = "—" if pd.isna(row.intensity_change_pct) else _fmt(row.intensity_change_pct, 2) + "%"
        lines.append(
            f"| {row.workshop_name} | {row.output_unit} | "
            f"{_fmt(row['baseline_intensity_kgce_per_unit'])} | "
            f"{_fmt(row['comparison_intensity_kgce_per_unit'])} | "
            f"{change} | "
            f"{_fmt(row['baseline_energy_at_comparison_output_tce'])} | "
            f"{_fmt(row['baseline_gap_tce'])} |"
        )
    lines.extend(["", "## 节能情景汇总", "", "| 假设降幅 | 节能量 (tce) | 费用变化估算 (元) | 碳减排估算 (tCO₂) |", "|---:|---:|---:|---:|"])
    for rate in rates:
        part = scenarios.loc[scenarios.reduction_rate_pct == rate * 100]
        lines.append(f"| {rate:.0%} | {part.scenario_saving_tce.sum():,.2f} | {part.scenario_cost_saving_yuan.sum():,.2f} | {part.scenario_co2_reduction_t.sum():,.2f} |")
    lines.extend(["", "## 可复核产物", "", f"- `workshop_annual_baseline.csv`：{unit}车间基线。",
                  f"- `workshop_intensity_comparison.csv`：{unit}单耗、基线差额及{'同比' if legacy else '变化率'}。",
                  "- `energy_savings_scenarios.csv`：车间×能源品种×假设比例的情景明细。", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def _fmt(value: float, digits: int = 3) -> str:
    return "—" if pd.isna(value) else f"{value:,.{digits}f}"


def main() -> None:
    parser = argparse.ArgumentParser(description="生成独立的车间能效基线与节能情景评估")
    parser.add_argument("--energy", type=Path, default=Path("output/clean_energy.csv"))
    parser.add_argument("--production", type=Path, default=Path("output/clean_production.csv"))
    parser.add_argument("--output-dir", type=Path, default=Path("output/phase5_assessment"))
    parser.add_argument("--rates", default="0.03,0.05,0.10", help="情景比例，逗号分隔，例如 0.03,0.05,0.10")
    add_period_arguments(parser)
    args = parser.parse_args()
    rates = tuple(float(value.strip()) for value in args.rates.split(",") if value.strip())
    try:
        context = context_from_args(args)
    except ValueError as exc:
        parser.error(str(exc))
    result = build_assessment(args.energy, args.production, args.output_dir, rates, context=context)
    print(f"已生成阶段五评估：{result['workshops']} 个车间，{result['scenario_rows']} 条情景明细，目录 {result['output_dir']}")


if __name__ == "__main__":
    main()
