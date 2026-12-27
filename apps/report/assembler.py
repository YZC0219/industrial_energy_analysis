"""Assemble the ordered report payload using the caller's snapshot readers."""
from apps.report.compatibility import (
    LEGACY,
    UnsupportedScope,
    checked_reader,
    intensity_row,
    is_legacy_periods,
    period_context,
    public_intensities,
)
from apps.report.workshops import Workshops
from domain.energy import report_metrics as metrics
from domain.energy.report_metrics import f, opt


def assemble(read, queries, recent_evidence, clean_volumes, *, context=LEGACY) -> dict:
    read = checked_reader(read, context)

    def summary_row(key):
        name = queries[key]
        rows = read(name)
        if len(rows) != 1:
            raise UnsupportedScope(f"{name} 应有且仅有一行分析期汇总，实际为 {len(rows)} 行")
        return rows[0]

    totals = summary_row("totals")
    totals_ex = summary_row("totals_ex")
    corr = summary_row("temp_corr")

    # ---- Q01/Q02 总览 ----
    out = {
        "totals": {
            "days": int(f(totals["统计天数"])),
            "tce": f(totals["综合能耗_tce"]),
            "cost": f(totals["能源费用_元"]),
            "co2": f(totals["碳排放_tCO2"]),
            "tce_ex": f(totals_ex["综合能耗_tce"]),
        },
    }

    legacy_periods = is_legacy_periods(context)
    period_ctx = period_context(context)
    allow_historical_evidence = legacy_periods and context.plant_id in (None, "P01")

    # 最近阶段的工程/模型证据。它们由阶段一真实集群验收与阶段二滚动验证生成，
    # 页面只负责展示，不在前端重新推导。文件缺失时返回 available=False，整段隐藏，
    # 这样仅用 SQL 基线生成报告的环境也不会伪造零值结论。
    if not legacy_periods:
        out["analysis_context"] = context.periods()
    if context.plant_id is not None:
        out["scope"] = {"plant_id": context.plant_id}
    # Historical model evidence and cleaning ledgers have no period or non-P01 plant provenance.
    out["recent_evidence"] = recent_evidence() if allow_historical_evidence else {"available": False}

    # ---- Q03 车间排名 ----
    roster = sorted(read(queries["workshops"]), key=lambda row: -f(row["综合能耗_tce"]))
    daily = read(queries["daily_ws"])
    if not daily or not out["totals"]["days"]:
        raise UnsupportedScope("所选分析期内没有能耗记录")
    if len({r["日期"] for r in daily}) != out["totals"]["days"]:
        raise UnsupportedScope("Q01 统计天数与 Q28 的有数据日期不一致")
    workshops = Workshops(roster, daily)
    out["workshops"] = [
        {
            "code": r["车间编码"],
            "name": r["车间"],
            "process": r["工序"],
            "tce": f(r["综合能耗_tce"]),
            "tce_pct": f(r["能耗占比_pct"]),
            "cost": f(r["能源费用_元"]),
            "cost_pct": f(r["费用占比_pct"]),
            "co2": f(r["碳排放_tCO2"]),
            # 动力站属公用工程, 其蒸汽被其他车间二次消费, 全厂口径会重复计入
            "utility": r["工序"] == "公用工程",
        }
        for r in workshops.rows(roster)
    ]

    # ---- Q04 能源结构双口径 ----
    out["energy_mix"] = [
        {
            "name": r["能源"],
            "unit": r["单位"],
            "qty": f(r["实物消耗量"]),
            "tce": f(r["折标煤_tce"]),
            "tce_pct": f(r["折标煤占比_pct"]),
            "cost": f(r["费用_元"]),
            "cost_pct": f(r["费用占比_pct"]),
            "co2": f(r["碳排放_tCO2"]),
            "price": f(r["实际均价"]),
        }
        for r in read(queries["mix"])
    ]

    # ---- Q05 + Q21 月度趋势 (碳排强度按年月并入) ----
    ci = {r["年月"]: opt(r["碳排强度_tCO2每tce"]) for r in read(queries["carbon"])}
    out["monthly"] = [
        {
            "ym": r["年月"],
            "tce": f(r["综合能耗_tce"]),
            "cost": f(r["能源费用_元"]),
            "co2": f(r["碳排放_tCO2"]),
            "mom": opt(r["环比_pct"]),
            "ci": ci.get(r["年月"]),
        }
        for r in read(queries["monthly"])
    ]
    if {r["ym"] for r in out["monthly"]} != {r["日期"][:7] for r in daily}:
        raise UnsupportedScope("Q05 月份与 Q28 日记录不一致")
    monthly_production = workshops.rows(read(queries["unit_month"]))
    if legacy_periods:
        # Preserve the exact monthly rounding of the published report.
        production = monthly_production
        comparison_tce = sum(r["tce"] for r in out["monthly"]
                             if period_ctx.comparison_period.contains(r["ym"] + "-01"))
    else:
        # Two periods can even share one calendar month. Never apportion Q07.
        production = daily
        comparison_tce = sum(f(r["综合能耗_tce"]) for r in daily
                             if period_ctx.comparison_period.contains(r["日期"]))
    prod, growth = metrics.production_growth(production, context=period_ctx)
    units = [intensity_row(r, period_ctx)
             for r in workshops.rows(read(queries["unit_yoy"]), unique=True)]
    out["unit_yoy"] = public_intensities(units, period_ctx)

    # ---- 增速差图: 同一批车间、同一单位(%), 产量同比 vs 单耗同比 ----
    out["deco"] = [
        {"name": u["name"], "a": growth[u["code"]], "b": u["pct"]}
        for u in units
        if u["code"] in growth and u["pct"] is not None
    ]
    out.update(metrics.savings(units, prod, out["totals"], out["monthly"],
                               context=period_ctx, comparison_tce=comparison_tce))

    # ---- Q11/Q12 气温 ----
    out["temp_bins"] = [
        {
            "label": r["气温区间"],
            "days": int(f(r["天数"])),
            "avg_t": f(r["区间均温"]),
            "elec": f(r["日均电耗_kWh"]),
            "gas": f(r["日均气耗_m3"]),
            "steam": f(r["日均蒸汽_t"]),
        }
        for r in read(queries["temp_bins"])
    ]
    out["temp_corr"] = {
        "n": int(f(corr["样本天数"])),
        "elec": opt(corr["电力_r"]),
        "gas": opt(corr["天然气_r"]),
        "steam": opt(corr["蒸汽_r"]),
    }

    # ---- Q13 待机损耗: 只保留真正有停产日的车间 ----
    standby = [
        {
            "name": r["车间"],
            "days": int(f(r["停产天数"])),
            "tce": f(r["待机能耗_tce"]),
            "total": f(r["综合能耗_tce"]),
            "pct": opt(r["待机占比_pct"]),
            "waste": f(r["待机浪费_元"]),
        }
        for r in workshops.rows(read(queries["standby"]), unique=True)
        if f(r["停产天数"]) > 0
    ]
    standby.sort(key=lambda r: r["tce"], reverse=True)
    out["standby"] = standby

    # ---- Q14 日型对比: 按 工作日 -> 周末 -> 节假日 排序 ----
    order = {"工作日": 0, "周末": 1, "法定节假日": 2}
    daytype = [
        {
            "name": r["日型"].split("_")[-1],
            "days": int(f(r["天数"])),
            "tce": f(r["日均能耗_tce"]),
            "cost": f(r["日均费用_元"]),
            "co2": f(r["日均碳排_tCO2"]),
        }
        for r in read(queries["daytype"])
    ]
    daytype.sort(key=lambda r: order.get(r["name"], 9))
    out["daytype"] = daytype

    # ---- Q22 突增预警 ----
    out["alerts"] = [
        {
            "ym": r["年月"],
            "ws": r["车间"],
            "cur": f(r["当月能耗_tce"]),
            "prev": f(r["上月能耗_tce"]),
            "mom": f(r["环比_pct"]),
        }
        for r in workshops.rows(read(queries["alerts"]))
    ]

    def estimable_rows(key, required):
        rows = workshops.rows(read(queries[key]))
        # Short intervals may not support a fit. Keep the entire affected
        # workshop out of the chart instead of plotting SQL NULLs as zero.
        unavailable = {r["车间编码"] for r in rows if opt(r[required]) is None}
        return [r for r in rows if r["车间编码"] not in unavailable]

    out["unit_series"] = metrics.unit_series(estimable_rows("unit_series", "标准差"))
    out["baseline"] = metrics.baseline(estimable_rows("baseline", "期望单耗_kgce"))

    # ---- Q26 三法对比(逐车间一行) ----
    out["cmp"] = [
        {
            "code": r["车间编码"],
            "name": r["车间"],
            "n_days": int(f(r["样本天数"])),
            "n_fixed": int(f(r["固定阈值检出"])),
            "n_base": int(f(r["产量基线检出"])),
            "n_cusum": int(f(r["累计和报警天数"])),
            "n_seg": int(f(r["累计和报警段数"])),
            "cusum_hi": int(f(r["累计和上侧天数"])),
            "cusum_lo": int(f(r["累计和下侧天数"])),
            "n_both": int(f(r["两法一致"])),
            "only_fixed": int(f(r["仅固定阈值"])),
            "only_base": int(f(r["仅产量基线"])),
            "fixed_reject_pct": opt(r["固定阈值中基线不认_pct"]),
            "fixed_holiday": int(f(r["固定_节假日"])),
            "base_holiday": int(f(r["基线_节假日"])),
            "cusum_holiday": int(f(r["累计和_节假日"])),
            "fixed_holiday_pct": opt(r["固定_节假日占比_pct"]),
            "base_holiday_pct": opt(r["基线_节假日占比_pct"]),
            "cusum_holiday_pct": opt(r["累计和_节假日占比_pct"]),
            "sd_fixed": opt(r["固定阈值σ"]),
            "sd_res": opt(r["残差σ"]),
            "noise_ratio": opt(r["噪声压低比"]),
            "s_raw": opt(r["未白化最大S"]),
            "s_white": opt(r["白化最大S"]),
        }
        for r in workshops.rows(read(queries["cmp"]), unique=True)
    ]

    out["cusum"] = metrics.cusum(estimable_rows("cusum", "白化残差Z值"))

    # ---- Q28/Q29 前端动态筛选用的两套序列 ----
    # #14 日期/车间筛选: 页面要在浏览器里按「日期区间 × 车间 × 日型」重算上面的图。
    # 但页面拿不到 fact 表, 只有这些 CSV —— 所以这里先把"可加的量"摊平导出,
    # 让前端能自己聚合。两条硬约束:
    #   1. 综合能耗/费用/碳排放必须由**同一行**带出(不能各取一个全厂数再拼),
    #      否则筛选后两个口径的比值会自相矛盾(实测全厂费用/能耗月际比值在
    #      3214~3658 之间摆动 13.8%, 不是常数, 乘一个比例常数会算错)。
    #   2. 按**全厂口径**导出, 即含动力站(W07 公用工程)。这一条是刻意的: 报告里
    #      "能源结构"一节的正文本身就在讲"全厂口径把动力站二次计入了", 若筛选器
    #      悄悄换成剔除口径, 一碰筛选 KPI 就会掉一块, 与正文自相矛盾。所以筛选
    #      前后都是同一个口径 —— Q28 求和 = Q01/Q03/Q05/Q14, Q29 求和 = Q04,
    #      逐个核对过(误差 < 0.01, 全部来自 SQL 里的显示位取整)。
    #      "剔除公用工程"那个口径仍然只由 Q02 单独提供, 不在筛选器覆盖范围内。
    # 两套都按 车间 × (日期|能源) 字典序排; 前端只按区间/集合做子集取值, 不重排。

    # Q29 只给最细的 (日期 × 车间 × 能源) 一层, 车间名/工序/能源名/单位都不在 SQL
    # 里 —— 这是**刻意的**: 19,006 行每行重复一遍名称会把内联 JSON 撑大一倍多,
    # 而名称只有 8 种车间 × 6 种能源。所以这里从前面的结果里取出两张小字典,
    # 让前端按编码查名字。字典的权威来源与 Q03/Q04 同源, 不另立一套。
    ws_meta = {w["code"]: {"name": w["name"], "proc": w["process"]} for w in out["workshops"]}
    # 能源编码 -> 名称/单位。别名表是"标准名"的唯一权威(见 clean_data.ENERGY_NAME),
    # 不在这里另写一份字面量; 单位取清洗阶段定的标准单位。
    from pipelines.cleaning.clean_data import CANONICAL_UNIT, ENERGY_NAME

    out["energy_daily"] = [
        {
            "d": r["日期"],
            "code": r["车间编码"],
            "e": r["能源编码"],
            "qty": f(r["实物消耗量"]),
            "tce": f(r["折标煤_tce"]),
            "cost": f(r["费用_元"]),
            "co2": f(r["碳排放_tCO2"]),
        }
        for r in workshops.rows(read(queries["energy_daily"]))
    ]
    # 前端渲染图例/表头要用的两张查找表, 与立方体分开传, 避免逐行重复
    out["ws_meta"] = ws_meta
    out["en_meta"] = {
        code: {"name": ENERGY_NAME.get(code, code), "unit": CANONICAL_UNIT.get(code, "")}
        for code in sorted({r["e"] for r in out["energy_daily"]})
    }

    # (2) 车间 × 日: KPI 总量、日型对比、生产日/待机这些**不含能源维度**的口径走这一份。
    # 为什么不从上面的立方体现算: 立方体是 (日×车间×能源) 三层, 按车间汇总要再
    # 遍历 19,006 行; 而 Q28 已经是 5,848 行的一层汇总, 且**带日型与是否生产日**
    # —— 那两个字段立方体里没有(能源没有"日型")。前端筛选一碰日型就必须有这一份。
    # 口径同 Q28: 全厂(含公用工程), 所以全区间+全部车间时 sum(tce) == Q01/Q03。
    out["ws_daily"] = [
        {
            "d": r["日期"],
            "code": r["车间编码"],
            "day": r["日型"],                       # 工作日 / 周末 / 节假日
            "prod": r["是否生产日"] == "1",
            "tce": f(r["综合能耗_tce"]),
            "cost": f(r["能源费用_元"]),
            "co2": f(r["碳排放_tCO2"]),
            "qty": f(r["产量"]),
            # 单耗为 0 时 SQL 会给 NULL(停产日), 用 opt 保留 null 而不是折成 0 ——
            # 折成 0 会让"停产日单耗=0"混进均值, 把筛选后的单耗算低。
            "ue": opt(r["单位产品能耗_kgce"]),
        }
        for r in workshops.rows(daily)
    ]

    # 前端筛选栏的区间锚点。取数据里的首末日, 而不是"报告生成日" ——
    # 报告是离线快照, 用今天当锚点会筛出一个空集。
    out["filter_meta"] = {
        "min_date": min(r["d"] for r in out["ws_daily"]),
        "max_date": max(r["d"] for r in out["ws_daily"]),
    }

    out["derived"] = metrics.derived(out)
    out["derived"].update(
        clean_volumes() if allow_historical_evidence else {"clean_ledgers_present": False}
    )
    return out
