# -*- coding: utf-8 -*-
"""
make_report.py — 把 analysis.sql 导出的查询结果渲染成一份可视化报告

读取 output/ 下的 Q*.csv (由 import_mysql.py --run-analysis 生成),
组装成一份自包含的 HTML 报告 output/report.html —— 无外部依赖、无构建步骤,
数据以 JSON 内联在页面里, 双击即可打开。

用法:
  python apps/report/cli.py
  python pipelines/warehouse/import_mysql.py --run-analysis && python apps/report/cli.py
"""

import argparse
import os
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
from apps.report import assembler, evidence, reader
from apps.report.compatibility import (
    LEGACY,
    UNSUPPORTED_REPORT_SCOPES,
    UnsupportedScope,
    is_legacy_periods,
    validate_scope,
)
from domain.assets.models import validate_identifier
from domain.energy.analysis_context import AnalysisContext, Period, add_period_arguments, context_from_args
from domain.energy.report_metrics import (
    f, opt, _mom_daily_nov, _cusum_lo_z, _cmp_named, clean_volumes,
)
from governance.metrics.analysis_formulas import dispersion, intensity_difference, convert_difference, cusum_summary
OUT_DIR = os.path.join(BASE_DIR, "output")
TEMPLATE = os.path.join(BASE_DIR, "apps", "web", "report_template.html")
TARGET = os.path.join(OUT_DIR, "report.html")

Q = {  # 查询名 -> output/ 下的文件名
    "totals":      "Q01_能源消费总览.csv",
    "totals_ex":   "Q02_剔除公用工程后的能耗总览.csv",
    "workshops":   "Q03_各车间综合能耗排名.csv",
    "mix":         "Q04_能源结构_折标煤与费用双口径.csv",
    "monthly":     "Q05_月度能耗趋势与环比.csv",
    "yoy":         "Q06_各车间能耗同比.csv",
    "unit_month":  "Q07_各车间单位产品能耗月度趋势.csv",
    "unit_yoy":    "Q08_单位产品能耗同比_节能改造效果.csv",
    "temp_bins":   "Q11_气温与能耗的关系_分档.csv",
    "temp_corr":   "Q12_气温与各能源相关系数.csv",
    "standby":     "Q13_停产日待机损耗分析.csv",
    "daytype":     "Q14_工作日与周末节假日能耗对比.csv",
    "carbon":      "Q21_碳排放强度.csv",
    "alerts":      "Q22_能耗突增预警_环比超25pct.csv",
    "unit_series": "Q24_单耗每日序列与2sigma带.csv",
    "baseline":    "Q25_产量基线单耗期望值.csv",
    "cmp":         "Q26_三种检测方法对比.csv",
    "cusum":       "Q27_单耗CUSUM累积和序列.csv",
    "daily_ws":    "Q28_各车间日度能耗与产量.csv",
    "energy_daily": "Q29_各车间日度能耗结构.csv",
}


def read(name: str):
    return reader.read(OUT_DIR, name, Q)


def build(*, context: AnalysisContext | None = None) -> dict:
    if context is None or context == LEGACY:
        return assembler.assemble(read, Q, _recent_evidence, _clean_volumes)

    from governance.semantic.mysql_source import enabled
    from governance.semantic.catalog import snapshot_manifest
    validate_scope(context)
    directory = OUT_DIR
    if not enabled():
        snapshot_manifest(directory, context)

    def scoped_read(name):
        return reader.read(directory, name, Q, context=context)

    return assembler.assemble(scoped_read, Q, _recent_evidence, _clean_volumes, context=context)


def _json_soft(name: str) -> dict:
    return evidence.json_soft(OUT_DIR, name)


def _warehouse_evidence_matches_report(engine: dict, lake: dict) -> bool:
    return evidence.warehouse_evidence_matches_report(OUT_DIR, Q, engine, lake)


def _recent_evidence() -> dict:
    return evidence.recent_evidence(_json_soft, _warehouse_evidence_matches_report)


def _read_soft(name: str) -> list:
    return reader.read_soft(name, read)


def _clean_volumes() -> dict:
    """清洗量级 —— 从留痕文件现数, 而不是手写。

    正文那句"剔除 228 条（全部是业务键重复）、另修正 708 处（插补 329、
    单价 267、费用重算 243）"曾经全是手写值。这类数字每次调清洗参数都会变,
    必须自动取。

    **"插补"要按 clean_report.txt 的口径取, 不是窄口径**: 清洗报告把
    "消耗量离群置空后插补" 计入"消耗量缺失插补 (其中离群置空 34)", 即
    `329 = 295 + 34`。正文列举的是**修了多少处**, 两种都算"修", 所以用
    `clean_impute_all`(329)。窄口径 295 只是 genuinely-missing 那部分,
    两个数都对, 但混用会让读者以为是同一个量 —— 早先我按 295 改并断言
    329 是重复计数, 是错的: 329 才是与清洗报告一致的口径。

    clean_rejects 里同时含"业务键重复"与"消耗量离群"两类 —— 后者**不再删行**
    (只把该格置空后插补), 只是留痕, 所以剔除数要按原因过滤, 不能数总行数。
    """
    raw = read(os.path.join(BASE_DIR, "data", "raw_energy_data.csv"))
    # 清洗产物与留痕全部软读 —— 理由见 _read_soft 的 docstring: CI 渲染报告时
    # output/ 里只有基线 Q*.csv, 没有这些文件。
    energy = _read_soft("clean_energy.csv")
    prod = _read_soft("clean_production.csv")
    days = _read_soft("dim_calendar.csv")
    rejects = _read_soft("clean_rejects.csv")
    fixed = _read_soft("clean_fixed.csv")
    return clean_volumes(raw, energy, prod, days, rejects, fixed)


def render(data):
    from apps.report import renderer

    # Legacy callers can override TEMPLATE without changing renderer globals.
    if TEMPLATE != renderer.DEFAULT_TEMPLATE:
        return renderer.render(data, template=TEMPLATE)
    return renderer.render(data)


def main(argv=None) -> None:
    global OUT_DIR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-dir', type=Path, default=Path(OUT_DIR), help='Existing analysis artifact directory')
    parser.add_argument('--output', type=Path, default=Path(TARGET), help='Generated HTML destination')
    add_period_arguments(parser)
    parser.add_argument(
        "--plant-id",
        default=None,
        help="可选工厂业务标识（如 P01、P02）；未指定时保持默认单厂口径",
    )
    for key in UNSUPPORTED_REPORT_SCOPES:
        parser.add_argument("--" + key.replace("_", "-"), default=None, help="当前快照不支持此筛选")
    args = parser.parse_args(argv)
    try:
        if args.plant_id is not None:
            validate_identifier(args.plant_id, "plant_id")
        context = context_from_args(args)
        validate_scope(context)
    except ValueError as exc:
        parser.error(str(exc))
    original_out_dir = OUT_DIR
    OUT_DIR = str(args.input_dir)
    try:
        try:
            data = build(context=context) if context != LEGACY else build()
            html = render(data)
        except UnsupportedScope as exc:
            message = str(exc)
            if context.plant_id is not None and "plant_id" not in message:
                message = f"{message} (plant_id={context.plant_id})"
            parser.error(message)

        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as fh:
            fh.write(html)

        d = data["derived"]

        def display(key, suffix=""):
            return f"{d[key]}{suffix}" if d[key] is not None else "—"

        try:
            output_display = os.path.relpath(args.output, BASE_DIR)
        except ValueError:
            output_display = str(args.output)

        print(f"[完成] 报告已生成 -> {output_display}")
        if context.plant_id is not None:
            print(f"       工厂      {context.plant_id}")
        period = (f"{data['monthly'][0]['ym']} ~ {data['monthly'][-1]['ym']}"
                  if is_legacy_periods(context) else context.analysis_period.label)
        print(f"       期间      {period} ({data['totals']['days']} 天)")
        print(f"       综合能耗  {data['totals']['tce']:,.2f} tce"
              f" (剔除公用工程 {data['totals']['tce_ex']:,.2f} tce, "
              f"{display('utility_ratio', '%')})")
        print(f"       能源费用  ¥{data['totals']['cost']:,.2f}")
        print(f"       碳排放    {data['totals']['co2']:,.2f} tCO2")
        print(f"       图表数据  {len(data['workshops'])} 车间 / {len(data['energy_mix'])} 能源 / "
              f"{len(data['monthly'])} 月 / {len(data['temp_bins'])} 气温档 / "
              f"{len(data['standby'])} 待机车间 / {len(data['alerts'])} 条预警")
        print(f"       单耗序列  {len(data['unit_series'])} 车间 / {d['us_pts']} 个日点 / "
              f"{d['us_total']} 个超限点 (变异系数最大: {d['us_cv_top']})")
        print(f"       产量基线  固定阈值检出 {d['bl_fixed']} / 基线检出 {d['bl_base']} / "
              f"两法一致 {d['bl_both']} (残差噪声压到 {display('bl_noise_pct', '%')})")
        print(f"       误报结构  固定阈值检出中节假日占 {display('bl_fixed_holiday_pct', '%')}, "
              f"基线法占 {display('bl_base_holiday_pct', '%')}")
        print(f"       CUSUM     报警 {d['cs_days']} 天 / {d['cs_segs']} 段 "
              f"(平均 {display('cs_per_seg')} 天/段, 相对 2σ 的 {d['bl_fixed']} 个散点压缩 "
              f"{display('cs_compress')} 倍)")
        print(f"       报警方向  持续偏低 {d['cs_n_lo']} 个 ({d['cs_lo_names']}) / "
              f"持续偏高 {d['cs_n_hi']} 个 ({d['cs_hi_names']}); "
              f"白化把累积和峰值平均砍掉 {display('cs_white_cut_pct', '%')}")
    finally:
        OUT_DIR = original_out_dir


if __name__ == "__main__":
    main()
