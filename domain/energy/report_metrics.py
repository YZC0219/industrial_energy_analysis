"""Report calculations on supplied rows, independent of file and backend selection."""
import calendar
import collections
import statistics

from governance.metrics.analysis_formulas import dispersion, intensity_difference, convert_difference, cusum_summary
from domain.energy.analysis_context import DEFAULT_CONTEXT, UnsupportedScope


def f(v, default=0.0) -> float:
    """空串 -> default, 其余转 float (DATE/空值都可能出现)"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def opt(v):
    """可空数值: 空串返回 None, 便于 JSON 序列化成 null"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def production_growth(rows, *, context=None):
    """Legacy Q07 callers use year keys. A scoped report uses Q28 calendar days."""
    prod = {}
    if context is None:
        base = str(DEFAULT_CONTEXT.baseline_period.start.year)
        current = str(DEFAULT_CONTEXT.comparison_period.start.year)
    else:
        base, current = "baseline", "comparison"
    for r in rows:
        day = r.get("日期")
        if context is not None and day is None:
            if context != DEFAULT_CONTEXT:
                raise UnsupportedScope("自定义周期需要 Q28 日期明细，不能按月分摊产量")
            day = r["年月"] + "-01"
        if context is None:
            role = r["年月"][:4]
        elif context.baseline_period and context.baseline_period.contains(day):
            role = base
        elif context.comparison_period.contains(day):
            role = current
        else:
            continue
        qty = opt(r["产量"])
        if qty is not None:
            key = (r.get("车间编码") or r["车间"], role)
            prod[key] = prod.get(key, 0.0) + qty
    growth = {}
    for (ws, role), qty in prod.items():
        if role == base and qty > 0 and (context is None or (ws, current) in prod):
            g = (prod.get((ws, current), 0.0) - qty) / qty * 100.0
            growth[ws] = round(g, 2)
    return prod, growth


def savings(unit_yoy, prod, totals, monthly, *, context=None, comparison_tce=None):
    out = {}
    # 差额为基准期与对比期单耗之差乘以对比期实际产量，并非已核验的收益。
    if context is None:
        current = str(DEFAULT_CONTEXT.comparison_period.start.year)
        a, b = "y" + str(DEFAULT_CONTEXT.baseline_period.start.year), "y" + current
        comparison_tce = sum(r["tce"] for r in monthly if r["ym"].startswith(current + "-"))
    else:
        current, a, b = "comparison", "baseline", "comparison"
    #
    # 单位换算: Q08 的单耗是 kgce/产量单位, 产量单位随车间变(吨/件/台/平方米),
    # 所以 qty * kgce / 1000 = tce, **只在同一车间内成立**(跨车间相加无意义)。
    # 但这里加总的是"节能量", 它和产量不同 —— tce 是可加的, 七个车间的节能量
    # 相加有物理意义(都是标煤吨数)。
    save_rows = []
    for u in unit_yoy:
        qty = prod.get((u.get("code") or u["name"], current), 0.0)
        if qty <= 0 or u[a] is None or u[b] is None:
            continue
        save_rows.append({
            "name": u["name"],
            "save": round(intensity_difference(qty, u[a], u[b]), 1),
            "pct": u["pct"],
        })
    if not save_rows and context is not None:
        return {"savings": [], "save_total": None, "save_co2": None, "save_cost": None,
                "save_pct": None, "save_top2_pct": None}
    total_save = sum(r["save"] for r in save_rows)

    # 折算系数从**全期实测**取, 不写死: 碳强度 = 总碳排/总能耗,
    # 单位能耗成本 = 总费用/总能耗。换一批数据这两个数会变, 正文跟着变。
    converted = convert_difference(total_save, totals)

    save_rows.sort(key=lambda r: -r["save"])
    out["savings"] = save_rows
    out["save_total"] = round(total_save, 1)
    out["save_co2"] = round(converted['co2'], 1) if converted['co2'] is not None else None
    out["save_cost"] = round(converted['cost'], 0) if converted['cost'] is not None else None
    unavailable = 0.0 if context is None else None
    out["save_pct"] = round(total_save / comparison_tce * 100.0, 2) if comparison_tce else unavailable
    # 排名前两位的车间合计占比 —— 正文用它说明"高单耗车间杠杆最大"
    top2 = sum(r["save"] for r in save_rows[:2])
    out["save_top2_pct"] = round(top2 / total_save * 100.0, 1) if total_save else unavailable
    return out


def unit_series(rows):
    # ---- Q24 单耗每日序列: 按车间分组, 每组自带该车间的均值/标准差 ----
    # 每个车间一个独立的 μ/σ, 所以不能合并成一张图(量级差三个数量级), 按车间分组
    groups: dict = {}
    for r in rows:
        code = r["车间编码"]
        g = groups.setdefault(code, {
            "code": code,
            "name": r["车间"],
            "mu": f(r["车间均值"]),
            "sd": f(r["标准差"]),
            "points": [],
        })
        g["points"].append({
            "d": r["日期"],
            "ue": f(r["单位产品能耗_kgce"]),
            "z": f(r["Z值"]),
            "qty": f(r["产量"]),
            "out": r["是否超限"] == "1",
        })
    series = sorted(groups.values(), key=lambda g: -len([p for p in g["points"] if p["out"]]))
    for g in series:
        g["n_out"] = len([p for p in g["points"] if p["out"]])
        cv = dispersion(g["mu"], g["sd"])['cv']
        g["cv"] = round(cv, 1) if cv is not None else None
    return series


def baseline(rows):
    # ---- Q25 产量基线: 按车间分组, 每日带上期望值/残差与两法判定 ----
    # 与 Q24 同构(按车间分组), 但每条点多了 yhat(期望单耗) 与两法是否超限的标记,
    # 供报告在同一张图上对比"固定阈值"与"产量基线"两条判据。
    bgroups: dict = {}
    for r in rows:
        code = r["车间编码"]
        g = bgroups.setdefault(code, {
            "code": code,
            "name": r["车间"],
            "mu_r": f(r["残差均值"]),
            "sd_r": f(r["残差标准差"]),
            "points": [],
        })
        g["points"].append({
            "d": r["日期"],
            "ue": f(r["实际单耗_kgce"]),
            "yhat": f(r["期望单耗_kgce"]),
            "res": f(r["单耗残差_kgce"]),
            "z": f(r["Z值"]),
            "qty": f(r["产量"]),
            "out": r["是否超限"] == "1",
            "out_fixed": r["固定阈值是否超限"] == "1",
        })
    bseries = sorted(bgroups.values(), key=lambda g: g["code"])
    for g in bseries:
        g["n_out"] = len([p for p in g["points"] if p["out"]])
        g["n_fixed"] = len([p for p in g["points"] if p["out_fixed"]])
        g["n_both"] = len([p for p in g["points"] if p["out"] and p["out_fixed"]])
    return bseries


def cusum(rows):
    # ---- Q27 CUSUM 日序列: 按车间分组, 供报告画累积和控制图 ----
    # 每条点带白化/未白化两套 S 轨迹 —— 图上并排画, 好直观看到季节伪影是怎么
    # 被一路累积上去的(连续型车间尤其明显)。
    cgroups: dict = {}
    for r in rows:
        code = r["车间编码"]
        g = cgroups.setdefault(code, {
            "code": code, "name": r["车间"], "h": f(r["判定限"]), "points": [],
        })
        if f(r["判定限"]) != g['h']:
            raise ValueError('CUSUM threshold must be stable within each workshop')
        g["points"].append({
            "d": r["日期"],
            "z": f(r["白化残差Z值"]),
            "hi": f(r["上侧累积和"]),
            "lo": f(r["下侧累积和"]),
            "hi_raw": f(r["上侧累积和_未白化"]),
            "lo_raw": f(r["下侧累积和_未白化"]),
            "alarm": r["是否报警"] == "1",
            "side": r["报警方向"],
        })
    cseries = sorted(cgroups.values(), key=lambda g: g["code"])
    for g in cseries:
        summary = cusum_summary(g['points'], g['h'])
        g.update({key: value for key, value in summary.items() if key not in ('threshold', 'observed_points')})
    return cseries


def _mom_daily_nov(monthly: list, observed_days=None) -> dict:
    """按**日均**重算 11 月的环比 —— 把月长效应除掉。

    Q05/Q22 的环比是"整月总量之比", 相邻两月天数不同（28~31 天）时, 天数差
    会混进结果里: 11 月 30 天、上月 31 天, 于是原始环比被**压低**约 3.9pp。
    日均环比把两个月都化成"每天多少 tce"再比, 天数影响即被约掉。

    **符号与直觉相反**: 11 月比上月短, 所以月长对它是负向的, 真实抬升比
    原始值**更强**。别照着"31 天的月更高"去推 11 月。

    返回 {"2024-11": 21.00, ...}, 键与 mom_nov 一致以便正文并排引用。
    """
    bym = {r["ym"]: r["tce"] for r in monthly}
    out = {}
    for ym in sorted(bym):
        if not ym.endswith("-11"):
            continue
        y, m = map(int, ym.split("-"))
        prev = f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"
        if prev not in bym:
            continue
        days = observed_days[ym] if observed_days else calendar.monthrange(y, m)[1]
        pdays = observed_days[prev] if observed_days else calendar.monthrange(*map(int, prev.split("-")))[1]
        prev_daily = bym[prev] / pdays
        if prev_daily:
            out[ym] = (bym[ym] / days - prev_daily) / prev_daily * 100
    return out


def _cusum_lo_z(cusum: list) -> dict:
    """偏低(S⁻)那些报警日的单日 |Z| 范围。

    正文用它论证"偏低不是某天出现了极端值, 而是连续多天的小幅偏低把累积和
    推过了线"。所以取的是**偏低侧报警日**的 |Z|, 不是全表 Z 的极值 ——
    混用会让结论反过来(全表有 +19.62 的春节效应, 那是偏高侧)。
    """
    zs = [abs(p["z"]) for g in cusum for p in g["points"] if p["side"] == "偏低"]
    return {
        "cusum_lo_z_lo": round(min(zs), 2) if zs else 0,
        "cusum_lo_z_hi": round(max(zs), 2) if zs else 0,
    }


def _cmp_named(cmp: list) -> dict:
    """Retain historical JSON keys for legacy clients, independent of display names."""
    legacy = {"W01": "熔炼", "W02": "轧制", "W06": "装配", "W05": "表面处理", "W04": "机加工"}
    by = {}
    for row in cmp:
        code = row.get("code")
        if not code:
            code = next((k for k, label in legacy.items() if row["name"] == label + "车间"), None)
        if code in legacy:
            if code in by:
                raise ValueError(f"重复的车间对比记录：{code}")
            by[code] = row
    out = {}
    for code, short in legacy.items():
        if code not in by:
            continue
        c = by[code]
        out[f"cmp_{short}_fixed"] = c["n_fixed"]
        out[f"cmp_{short}_base"] = c["n_base"]
        out[f"cmp_{short}_both"] = c["n_both"]
        out[f"cmp_{short}_holiday"] = c["fixed_holiday"]
    noise = [c["noise_ratio"] for c in cmp if c["noise_ratio"] is not None]
    out["cmp_noise_min"] = min(noise, default=None)
    out["cmp_noise_max"] = max(noise, default=None)
    # 白化降幅最大的两个车间(连续型) —— 正文要指名道姓地举例
    cut = sorted(
        (c for c in cmp if c["s_raw"] and c["s_white"] is not None),
        key=lambda c: c["s_white"] / c["s_raw"],
    )[:2]
    for i, c in enumerate(cut):
        out[f"white_cut{i}_name"] = c["name"].replace("车间", "")
        out[f"white_cut{i}_raw"] = round(c["s_raw"], 1)
        out[f"white_cut{i}_white"] = round(c["s_white"], 1)
        out[f"white_cut{i}_pct"] = round((1 - c["s_white"] / c["s_raw"]) * 100, 1)
    return out


def derived(out):
    series = out["unit_series"]
    intensities = [r["ci"] for r in out["monthly"] if r["ci"] is not None]
    noise = [c["noise_ratio"] for c in out["cmp"] if c["noise_ratio"] is not None]
    cuts = [1 - c["s_white"] / c["s_raw"] for c in out["cmp"]
            if c["s_raw"] and c["s_white"] is not None and c["s_white"] < c["s_raw"] * 0.6]
    observed = collections.Counter(day[:7] for day in {r["d"] for r in out["ws_daily"]})
    daytypes = {r["name"]: r["tce"] for r in out["daytype"]}

    def detection_ratio(numerator, denominator, scale=100.0):
        count = sum(c[denominator] for c in out["cmp"])
        return round(scale * sum(c[numerator] for c in out["cmp"]) / count, 1) if count else None

    def relative_to_workday(name):
        if daytypes.get("工作日") and name in daytypes:
            return round(100.0 * daytypes[name] / daytypes["工作日"])
        return None

    # ---- 由数据推出的派生结论, 供页面文案直接引用 ----
    return {
        "utility_ratio": (round(out["totals"]["tce_ex"] / out["totals"]["tce"] * 100, 1)
                          if out["totals"]["tce"] else None),
        "standby_tce": round(sum(r["tce"] for r in out["standby"]), 2),
        "standby_cost": round(sum(r["waste"] for r in out["standby"]), 2),
        "top4_pct": round(sum(w["tce_pct"] for w in out["workshops"][:4]), 1),
        "us_total": sum(g["n_out"] for g in series),
        "us_pts": sum(len(g["points"]) for g in series),
        # 变异系数最高的车间 —— 小基数放大的典型案例, 文案里点名
        "us_cv_top": max(series, key=lambda g: g["cv"] if g["cv"] is not None else -1)["name"] if series else "",
        # 产量基线法的效果指标, 全部从 Q25/Q26 算出, 不写死
        "bl_fixed": sum(c["n_fixed"] for c in out["cmp"]),
        "bl_base": sum(c["n_base"] for c in out["cmp"]),
        "bl_both": sum(c["n_both"] for c in out["cmp"]),
        # 基线法整体把残差噪声压到原始 σ 的百分之几(按车间平均)
        "bl_noise_pct": round(sum(noise) / len(noise) * 100, 1) if noise else None,
        # 固定阈值法检出中被基线法否掉的比例(按检出量加权)
        "bl_reject_pct": detection_ratio("only_fixed", "n_fixed"),
        # 节假日占检出的比例, 两法各一个 —— 对比"误报结构"的关键论据
        "bl_fixed_holiday_pct": detection_ratio("fixed_holiday", "n_fixed"),
        "bl_base_holiday_pct": detection_ratio("base_holiday", "n_base"),
        # CUSUM 把逐日散点压成持续段的效果 —— #11 的核心论据
        "cs_days": sum(c["n_cusum"] for c in out["cmp"]),
        "cs_segs": sum(c["n_seg"] for c in out["cmp"]),
        "cs_per_seg": detection_ratio("n_cusum", "n_seg", 1),
        "cs_compress": detection_ratio("n_fixed", "n_cusum", 1),
        "cs_holiday_pct": detection_ratio("cusum_holiday", "n_cusum"),
        # 报警方向按车间分裂: 持续偏低 / 持续偏高 各是哪几个车间。
        # 这个分裂本身就是结论 —— 连续型与间歇型车间的残差结构不同,
        # 所以列出来给文案点名, 而不是只报一个总数。
        "cs_lo_names": "、".join(c["name"] for c in out["cmp"] if c["cusum_lo"] > c["cusum_hi"]),
        "cs_hi_names": "、".join(c["name"] for c in out["cmp"] if c["cusum_hi"] > c["cusum_lo"]),
        "cs_n_lo": len([c for c in out["cmp"] if c["cusum_lo"] > c["cusum_hi"]]),
        "cs_n_hi": len([c for c in out["cmp"] if c["cusum_hi"] > c["cusum_lo"]]),
        # 偏低那几段的单日 |Z| 范围 —— 正文用它论证"不是某天极端值, 是连续多天
        # 累积推过线"。只取偏低侧的日子, 全部取绝对值: 早先手写 "0.86 ~ 2.35",
        # 下界错了(实为 0.11), 而 0.86 恰好是集合里的一员, 所以看着像对的。
        **_cusum_lo_z(out["cusum"]),
        # 白化把连续型车间的累积和峰值砍掉的比例(取三个降幅最大的平均)
        "cs_white_cut_pct": round(100.0 * sum(cuts) / len(cuts), 1) if cuts else None,
        # ---- 正文散文里引用的数字, 一律从这里取, 不在模板里手写 ----
        # 峰谷月与碳排强度极值: 正文要点名"哪个月最高", 所以连年月一起带出来,
        # 否则数字随数据变了、月份还停在旧值, 读者对不上。
        "tce_peak_ym": max(out["monthly"], key=lambda r: r["tce"])["ym"],
        "tce_peak": max(out["monthly"], key=lambda r: r["tce"])["tce"],
        "tce_trough_ym": min(out["monthly"], key=lambda r: r["tce"])["ym"],
        "tce_trough": min(out["monthly"], key=lambda r: r["tce"])["tce"],
        "ci_max": max(intensities, default=None),
        "ci_min": min(intensities, default=None),
        # 日型对比: 周末/节假日相对工作日的百分比, 正文用整数百分数叙述。
        # 名字取自 Q14 的 "1_法定节假日".split("_")[-1] == "法定节假日"
        # (前端 chip 上显示的 "节假日" 是缩短后的标签, 不是这里的数据键)
        "dt_weekend_pct": relative_to_workday("周末"),
        "dt_holiday_pct": relative_to_workday("法定节假日"),
        # 告警区正文要引用"11 月全厂环比"作为背景, 两个年份各一个。
        # 按 ym 的 "-11" 后缀取, 而不是写死 2024-11/2025-11 —— 换数据区间也不用改。
        "mom_nov": {r["ym"]: r["mom"] for r in out["monthly"] if r["ym"].endswith("-11")},
        # 正文要说清"11 月环比含月长效应, 剔除后真实抬升更强", 所以把剔除后的数
        # 也一并算出来 —— 光有原始环比, 读者无法判断那 3.9pp 有多大。
        # 口径与 tools/decompose_mom.py 一致(日均环比), 两处算法必须同步修改。
        "mom_nov_daily": _mom_daily_nov(out["monthly"], observed),
        # ---- 2026-09-22 补: 三处"图表脚注/检测卡片"里漏掉的手写数字 ----
        # 这批本来该在 A 类改造里一起插值, 但当时是按"卡片"扫的, 漏了图表脚的
        # 脚注(§4 气温关系)。事后核对发现它们早已与查询对不上(相关系数三个
        # 全偏、Q26 的两法对比整句都错), 正是 A 类改造要防的那类漂移。
        #
        # 旧版具名字段按编码兼容，当前正文直接使用逐行 Q26 数据。
        **{
            f"corr_{k}": out["temp_corr"][k]
            for k in ("elec", "gas", "steam")
        },
        **_cmp_named(out["cmp"]),
    }


def clean_volumes(raw, energy, prod, days, rejects, fixed):
    # 分项按 fix_reason 归类。"消耗量离群置空后插补"里也含"插补"二字, 但它与
    # "消耗量插补"在清洗报告里被合并成一项(329 = 295 + 34), 所以两个都给:
    # clean_impute 是窄口径(真·缺失), clean_impute_all 是清洗报告口径(含离群置空)。
    # 正文用后者 —— 它说的是"修了多少处"。
    reason = lambda r: r.get("fix_reason", "")
    impute_narrow = sum(1 for r in fixed if reason(r) == "消耗量插补")
    impute_outlier = sum(1 for r in fixed if reason(r) == "消耗量离群置空后插补")
    # 离群幅度的两个倍数 —— 正文用它说明"这些格子离谱到什么程度"。
    # 原值只存在 clean_rejects 里(置空后 clean_fixed 只剩插补值), 所以两边配对取。
    # 基准用该(车间,品种)在**事实表里**的中位数(即"正常水平"), 不是全厂中位数 ——
    # 不同品种量纲差几个数量级, 混在一起算出来的倍数没有意义。
    mult_lo = mult_hi = None
    imp_ratio = None
    normal = collections.defaultdict(list)
    for r in energy:
        try:
            normal[(r["workshop_code"], r["energy_code"])].append(float(r["consumption"]))
        except (KeyError, ValueError):
            pass
    orig = {}
    for r in rejects:
        if "离群" not in r.get("reject_reason", ""):
            continue
        try:
            orig[(r["record_date"], r["workshop_code"], r["energy_code"])] = float(r["consumption"])
        except (KeyError, ValueError):
            pass
    mults, ratios = [], []
    for r in fixed:
        if reason(r) != "消耗量离群置空后插补":
            continue
        key = (r["record_date"], r["workshop_code"], r["energy_code"])
        base = normal.get((r["workshop_code"], r["energy_code"]))
        if not base:
            continue
        med = statistics.median(base)
        if med:
            if key in orig:
                mults.append(orig[key] / med)
                if orig[key]:
                    ratios.append(float(r["consumption"]) / orig[key])
    if mults:
        mult_lo, mult_hi = round(min(mults)), round(max(mults))
    if ratios:
        imp_ratio = round(statistics.median(ratios) * 100)
    return {
        # ledgers 是否在场。CI 只用 tests/baseline/*.csv 渲染, 清洗产物一份都没有,
        # 上面那几个计数会整体退化成 0 —— 那不是"清洗掉了 0 条", 是"根本没读着"。
        # 页面据此把整段隐掉, 而不是显示一串 0(详见 _read_soft 的 docstring)。
        "clean_ledgers_present": bool(energy or fixed or rejects),
        "clean_raw": len(raw),
        "clean_energy": len(energy),
        "clean_prod": len(prod),
        "clean_days": len(days),
        "clean_dup": sum(1 for r in rejects if "重复" in r.get("reject_reason", "")),
        "clean_outlier": sum(1 for r in rejects if "离群" in r.get("reject_reason", "")),
        "clean_fixed_n": len(fixed),
        "clean_impute": impute_narrow,
        "clean_impute_all": impute_narrow + impute_outlier,
        "clean_price": sum(1 for r in fixed if reason(r) == "单价插补"),
        "clean_recalc": sum(1 for r in fixed if reason(r) == "费用重算"),
        "outlier_mult_lo": mult_lo,
        "outlier_mult_hi": mult_hi,
        "outlier_impute_pct": imp_ratio,
    }
