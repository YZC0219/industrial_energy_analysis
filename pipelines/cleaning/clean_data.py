# -*- coding: utf-8 -*-
"""
clean_data.py — 原始能耗数据清洗与结构化

输入: data/raw_energy_data.csv
输出:
  output/clean_energy.csv      能源消耗事实表(已清洗)
  output/clean_production.csv  产量事实表(按 日期×车间 去重后独立成型)
  output/dim_calendar.csv      日期维表(周末/法定节假日标记)
  output/clean_rejects.csv     剔除明细(可追溯)
  output/clean_fixed.csv       已修正明细(缺失插补/负值/单价异常)
  output/clean_report.txt      清洗报告

增量批模式 (--batch-since / --batch-until / --batch-all / --batch-out):
  只写出 clean_batch_energy.csv 与 clean_batch_production.csv, 供增量装载读取。
  --batch-all 写出**全量范围**的批次文件, 管道每夜用这个: 清洗是无状态的, 不该
  知道数据库里的水位线停在哪, 过滤交给装载端(它本来就要按水位线过滤)。
  **清洗口径与全量模式完全一致** —— 内部仍按完整数据计算, 窗口只影响落盘范围。
  这不是实现取巧, 而是必需的: 离群判决靠全体分位数、插补靠分组中位数, 切窗口
  去算会得到与全量不同的值, 于是"增量入库"与"全量重建"给出两个事实表。
  批模式下不写 clean_rejects/fixed.csv (那两份是全量口径的留痕)。

清洗动作:
  1. 日期格式归一 (4 种格式 -> YYYY-MM-DD)
  2. 字符串去首尾空格/全角空格
  3. 车间名、能源名 别名与错别字 -> 标准编码
  4. 单位写法归一
  5. 重复记录去重 (按 日期×车间×能源 业务键)
  6. 负消耗量 -> 取绝对值 (仪表倒走)
  7. 消耗量离群值 (Q3 + 3*IQR) -> 置空, 交由第 8 步插补
  8. 缺失 消耗量/单价 -> 按 车间×能源×年月 中位数插补
  9. 单价为 0 -> 按能源品种月度中位数插补
 10. 费用与 量×价 偏差 >5% -> 以 量×价 重算

处理顺序不是随意的, 三条原则:
  (1) 先定编码, 再剔除, 最后修正。车间编码/能源编码是所有分组统计的键, 必须在
      剔除与插补之前确定; 否则分组键为空会让中位数算错、甚至整组插补失败。
  (2) 离群值置空放在缺失插补之前。若先插补, 用混有 10 倍离群值的组内中位数去
      填补缺失, 会把离群污染扩散到本来正常的记录上。
  (3) 去重放在离群检测之前。重复行会把分位数算歪, 导致按 IQR 划定的离群边界失真。

"剔除"与"置空"的分工(容易搞混, 这里定死):
  - **整行剔除**只用于记录本身不可用的情况: 缺日期/缺车间/缺能源品种(没有分组键,
    无法修补), 或业务键重复(同键多条, 只能留一条)。这些行进 clean_rejects.csv。
  - **单格置空**用于数值不可信的情况: 离群值, 以及第 4 步转不动的脏值。记录本身
    是好的, 只是那个数不能用, 所以置空后交给插补补一个估计值。
  两者都不做"静默清洗", 明细分别落盘(clean_rejects.csv / clean_fixed.csv),
  便于事后复盘与回答"这条数据为什么变了"。
"""

import argparse
import os
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RAW_PATH = os.path.join(BASE_DIR, "data", "raw_energy_data.csv")
OUT_DIR = os.path.join(BASE_DIR, "output")

DATE_FORMATS = ["%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日",
                "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"]

# 车间名别名 -> 标准编码
WORKSHOP_ALIAS = {
    "熔炼车间": "W01", "熔炼": "W01",
    "轧制车间": "W02", "轧制": "W02",
    "热处理车间": "W03", "热处理": "W03",
    "机加工车间": "W04", "机加工": "W04", "机加车间": "W04",
    "表面处理车间": "W05", "表面处理": "W05", "表处车间": "W05",
    "装配车间": "W06", "装配": "W06", "总装车间": "W06",
    "动力站": "W07", "动力车间": "W07",
    "包装车间": "W08", "包装": "W08",
}

# 能源名别名/错别字 -> 标准编码
ENERGY_ALIAS = {
    "电力": "E01", "电": "E01", "外购电": "E01", "电力度": "E01",
    "天然气": "E02", "天燃气": "E02",
    "蒸汽": "E03", "蒸气": "E03",
    "工业水": "E04", "自来水": "E04", "新水": "E04",
    "压缩空气": "E05", "压缩风": "E05",
    "柴油": "E06", "0#柴油": "E06",
}

# 能源编码 -> 标准单位
CANONICAL_UNIT = {"E01": "kWh", "E02": "m³", "E03": "t",
                  "E04": "m³", "E05": "m³", "E06": "kg"}

# 能源编码 -> 标准名称 (取 ENERGY_ALIAS 里每种编码的**第一个**写法, 即标准名)。
# 用途: 分析 SQL 与报告立方体只传编码(省体积), 需要显示时在这里查名。
# 由别名表反推而不是另写一份字面量, 是为了兑现"标准名只有一处定义"——
# 且 test_all_energy_types_have_alias_entries 已经在守别名表的完整性。
ENERGY_NAME = {code: next(n for n, c in ENERGY_ALIAS.items() if c == code)
               for code in CANONICAL_UNIT}

# 法定节假日 (与国务院办公厅放假安排一致)
HOLIDAY_RANGES = [
    ("2024-01-01", "2024-01-01", "元旦"),
    ("2024-02-10", "2024-02-17", "春节"),
    ("2024-04-04", "2024-04-06", "清明节"),
    ("2024-05-01", "2024-05-05", "劳动节"),
    ("2024-06-08", "2024-06-10", "端午节"),
    ("2024-09-15", "2024-09-17", "中秋节"),
    ("2024-10-01", "2024-10-07", "国庆节"),
    ("2025-01-01", "2025-01-01", "元旦"),
    ("2025-01-28", "2025-02-04", "春节"),
    ("2025-04-04", "2025-04-06", "清明节"),
    ("2025-05-01", "2025-05-05", "劳动节"),
    ("2025-05-31", "2025-06-02", "端午节"),
    ("2025-10-01", "2025-10-08", "国庆节/中秋节"),
]

OUTLIER_IQR_MULT = 3.0
COST_TOLERANCE = 0.05


def log(msg: str) -> None:
    """统一输出入口(日后要换成 logging 或写日志文件, 只需改这一处)"""
    print(msg)


def norm_text(s: pd.Series) -> pd.Series:
    """
    字符串列归一: 清除全角空格、零宽字符与首尾空白, 空串转成缺失值。

    参数:
        s: 待处理的字符串列
    返回:
        StringDtype 列; 原为空串的元素变为 pd.NA

    说明: 全角空格(U+3000)与零宽字符(BOM/ZWNBSP U+FEFF、零宽空格 U+200B)在 ERP
          导出中很常见, 肉眼完全看不出区别, 却会让 "熔炼车间" 与 "熔炼车间 "
          变成两个不同的分组键, 在 SQL 里聚成两行。所以任何文本比对之前先统一清理。
          strip 放在最后, 保证"全角空格 + 半角空格"这种混排也能被彻底去干净。
    """
    return (s.astype("string")
             .str.replace("　", "", regex=False)
             .str.replace("﻿", "", regex=False)
             .str.replace("​", "", regex=False)
             .str.strip()
             .replace({"": pd.NA}))


def _split_latest_duplicate_rows(
    rows: pd.DataFrame, key_cols: list[str], updated_at_col: str = "updated_at"
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return the newest row per key and the superseded rows.

    Stable descending order puts valid, latest timestamps first, missing
    timestamps last, and preserves input order when timestamps tie.
    """
    ordered = rows.sort_values(
        updated_at_col, ascending=False, na_position="last", kind="stable"
    )
    duplicate_mask = ordered.duplicated(subset=key_cols, keep="first")
    return ordered.loc[~duplicate_mask], ordered.loc[duplicate_mask]


def parse_dates(s: pd.Series) -> pd.Series:
    """
    按 DATE_FORMATS 逐种格式尝试解析日期。

    参数:
        s: 原始日期字符串列(可能混用多种格式, 也可能为空)
    返回:
        解析成功的为 Timestamp, 所有格式都失败的为 NaT(后续按"无法解析"剔除)

    说明: 逐格式显式尝试, 而不是交给 pandas 自动推断 —— 自动推断在不同 pandas
          版本下行为会变, 且可能把 "2024.01.05" 这类写法静默猜错。这里把系统
          真正接受的格式明确列出来, 可预期、可复现。
          每一轮用 mask 只处理上一轮尚未解析成功的行, 已解析的不再重复处理;
          全部解析完就提前 break, 不做无谓的遍历。
    """
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    for fmt in DATE_FORMATS:
        mask = out.isna() & s.notna()
        if not mask.any():
            break
        out.loc[mask] = pd.to_datetime(s[mask], format=fmt, errors="coerce")
    return out


def build_calendar(min_date: str | date | None = None,
                  max_date: str | date | None = None) -> pd.DataFrame:
    """
    构造日期维表: 至少覆盖 2024-01-01 ~ 2025-12-31, 并按数据日期自动向外扩展。

    返回:
        DataFrame, 含 calendar_date / year / quarter / month / year_month /
        day_of_week / weekday_name / is_weekend / holiday_name / is_holiday

    说明: HOLIDAY_RANGES 是中国节假日历在本项目中的唯一副本, 生成后的 CSV 由
          import_mysql.py 装载为 dim_calendar 表。分析 SQL 通过这张维表做
          "工作日 vs 周末 vs 节假日"的对比下钻(Q14/Q15), 因此节假日口径只需在此维护。
    """
    holiday_map = {}
    for start, end, name in HOLIDAY_RANGES:
        d, last = date.fromisoformat(start), date.fromisoformat(end)
        while d <= last:
            holiday_map[d] = name
            d += timedelta(days=1)

    # 固定基准范围保证历史分析/空输入行为稳定; 传入源数据范围后, 新的历史或
    # 未来日期会自动纳入维表, 避免 INNER JOIN 静默过滤维表之外的事实记录。
    parsed_min = pd.Timestamp(min_date).date() if min_date is not None else None
    parsed_max = pd.Timestamp(max_date).date() if max_date is not None else None
    if parsed_min is not None and parsed_max is not None and parsed_min > parsed_max:
        raise ValueError(f"日期维表起始日期晚于结束日期: {parsed_min} > {parsed_max}")

    start = date(2024, 1, 1)
    end = date(2025, 12, 31)
    if parsed_min is not None and not pd.isna(parsed_min):
        start = min(start, parsed_min)
    if parsed_max is not None and not pd.isna(parsed_max):
        end = max(end, parsed_max)
    if start > end:
        raise ValueError(f"日期维表起始日期晚于结束日期: {start} > {end}")
    days = pd.date_range(start, end, freq="D")
    df = pd.DataFrame({"calendar_date": days})
    df["year"] = df["calendar_date"].dt.year
    df["quarter"] = df["calendar_date"].dt.quarter
    df["month"] = df["calendar_date"].dt.month
    df["year_month"] = df["calendar_date"].dt.strftime("%Y-%m")
    df["day_of_week"] = df["calendar_date"].dt.dayofweek + 1
    df["weekday_name"] = df["calendar_date"].dt.day_name()
    df["is_weekend"] = (df["calendar_date"].dt.dayofweek >= 5).astype(int)
    df["holiday_name"] = df["calendar_date"].dt.date.map(holiday_map)
    df["is_holiday"] = df["holiday_name"].notna().astype(int)
    df["calendar_date"] = df["calendar_date"].dt.strftime("%Y-%m-%d")
    return df


def _deduplicate_by_updated_at(df: pd.DataFrame,
                               key_cols: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按业务键去重, 每组保留更新时间最新的一行; 时间打平时保留原顺序首行。"""
    dup_mask = df.duplicated(subset=key_cols, keep=False)
    ordered = df.loc[dup_mask].sort_values(
        "updated_at", ascending=False, na_position="last", kind="stable")
    dup_rows = ordered.loc[
        ordered.duplicated(subset=key_cols, keep="first")
    ].copy()
    keep_idx = ordered.drop_duplicates(subset=key_cols, keep="first").index
    dropped_idx = ordered.index.difference(keep_idx)
    kept = df.loc[~df.index.isin(dropped_idx)].copy()
    return kept, dup_rows


def main() -> None:
    """执行完整清洗流程: 读取 -> 编码标定 -> 剔除 -> 修正 -> 结构化 -> 落盘 -> 出报告"""
    ap = argparse.ArgumentParser(
        description="原始能耗数据清洗与结构化",
        epilog="不带参数时写出全量产物(clean_*.csv)。带 --batch-since 时只把窗口内的行"
               "写成 clean_batch_*.csv, 且**不写** clean_rejects/fixed.csv —— "
               "那两份是全量口径的留痕, 批次行掺进去会让追溯变成两套文件。"
               "--batch-all 不设窗口, 按批次文件名写出全量范围(管道每夜用这个)。"
               "注意: 清洗口径各模式完全一致, 窗口只影响落盘范围。")
    ap.add_argument("--batch-since", metavar="YYYY-MM-DD",
                    help="增量批下界(含当天), 落盘到 clean_batch_*.csv")
    ap.add_argument("--batch-until", metavar="YYYY-MM-DD",
                    help="增量批上界(含当天), 缺省为无上界")
    ap.add_argument("--batch-all", action="store_true",
                    help="按批次文件名写出**全量范围**的数据; 管道每夜用这个, 不设窗口")
    ap.add_argument("--batch-out", help=f"批次输出目录(默认 {OUT_DIR})")
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    if not os.path.exists(RAW_PATH):
        raise SystemExit(f"找不到原始数据: {RAW_PATH}\n请先运行 python pipelines/ingestion/generate_data.py")

    # dtype=str: 整表按字符串读入, 不让 pandas 在读取阶段就自作主张地把空串转成 NaN、
    # 或把日期串猜成别的格式。类型的显式转换统一放到第 4 步, 保证"读进来什么样就是什么样"。
    raw = pd.read_csv(RAW_PATH, dtype=str, encoding="utf-8-sig")
    n_raw = len(raw)
    log(f"[读取] {RAW_PATH}")
    log(f"       原始记录 {n_raw:,} 行, {len(raw.columns)} 列")

    # stats 收集各步骤的处理条数, 最后统一汇总成清洗报告; 用 dict 而非一堆局部变量,
    # 是为了让"加一步新清洗动作"只需多写一行 stats[...] = ..., 报告部分再取用即可
    stats = {}
    df = raw.copy()  # 保留 raw 不动: 报告里的原始行数、以及排查问题时都要回看原始值

    # ---- 1. 文本归一 ------------------------------------------------------
    # 这些都是要和别名表做等值匹配的文本列, 必须先归一, 否则 "熔炼车间 " 匹配不上别名表
    for col in ["workshop_name", "energy_name", "unit", "record_status", "data_source"]:
        if col in df.columns:
            df[col] = norm_text(df[col])

    # ---- 2. 日期解析 ------------------------------------------------------
    df["record_date"] = parse_dates(norm_text(df["record_date"]))
    bad_date = df["record_date"].isna()
    stats["日期无法解析"] = int(bad_date.sum())

    # ---- 3. 编码回填 ------------------------------------------------------
    # 编码是权威来源(名称可能被人工改乱), 但编码本身也可能缺失或写错,
    # 因此策略是: 编码合法就用编码, 否则回退到"名称 -> 别名表 -> 编码"
    df["workshop_code"] = norm_text(df["workshop_code"])
    df["energy_code"] = norm_text(df["energy_code"])
    stats["能源编码缺失(按名称回填)"] = int(
        (~df["energy_code"].isin(CANONICAL_UNIT)).sum())

    mapped_ws = df["workshop_name"].map(WORKSHOP_ALIAS)
    mapped_en = df["energy_name"].map(ENERGY_ALIAS)

    # 用 where 而不是 fillna: fillna 只补"缺失"的值, 而这里还要覆盖"编码存在但
    # 不在合法集合内"的情况(即写错的编码), where(条件, 替换值) 正好两者都处理
    df["workshop_code"] = df["workshop_code"].where(
        df["workshop_code"].isin(set(WORKSHOP_ALIAS.values())), mapped_ws)
    df["energy_code"] = df["energy_code"].where(
        df["energy_code"].isin(CANONICAL_UNIT), mapped_en)

    # 编码和名称都认不出来的行, 缺失了分组键, 无法参与后续任何按车间/能源的统计
    bad_ws = df["workshop_code"].isna()
    bad_en = df["energy_code"].isna()
    stats["车间无法识别"] = int(bad_ws.sum())
    stats["能源品种无法识别"] = int(bad_en.sum())

    # ---- 4. 数值转换 ------------------------------------------------------
    # errors="coerce": 转不动的(如 "N/A"、空串)一律变 NaN, 不抛异常中断流程;
    # 这些 NaN 会在第 10 步按分组中位数插补, 而不是简单丢掉整行
    for col in ["consumption", "unit_price", "cost", "output_qty", "avg_temperature"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # updated_at: 源系统最后修改时刻, 用于去重时判断"哪个版本更新"。
    # 解析失败或缺失的行不会被剔除 —— 它只是元数据, 不参与任何能耗计算,
    # 缺了不该让一条有效能耗记录消失。去重时这类行按 NaT 处理(排在最旧)。
    df["updated_at"] = pd.to_datetime(
        norm_text(df.get("updated_at")), errors="coerce")

    # ---- 5. 单位归一 ------------------------------------------------------
    # 以能源编码为准映射标准单位(kWh/m³/t/kg), 只有编码映射不出来时才保留原写法
    stats["单位写法归一"] = int(
        (df["unit"] != df["energy_code"].map(CANONICAL_UNIT)).sum())
    df["unit"] = df["energy_code"].map(CANONICAL_UNIT).fillna(df["unit"])

    # ---- 6. 剔除不可用记录 ------------------------------------------------
    # 缺日期/缺车间/缺能源品种的记录没有任何可用的分组键, 无法修补, 只能剔除。
    # 注意这里剔除的是"记录", 而数值缺失的记录会保留到第 10 步插补, 两者处理不同。
    reject_mask = df["record_date"].isna() | bad_ws | bad_en
    rejects = df.loc[reject_mask].copy()
    # np.select 按条件顺序取第一个命中的标签, 因此原因之间不会互相覆盖
    rejects["reject_reason"] = np.select(
        [rejects["record_date"].isna(), rejects["workshop_code"].isna(),
         rejects["energy_code"].isna()],
        ["日期无法解析", "车间无法识别", "能源品种无法识别"], default="其他")
    df = df.loc[~reject_mask].copy()
    stats["剔除-合计"] = int(reject_mask.sum())

    # ---- 7. 重复记录去重(按事实表业务键) -----------------------------------
    # 事实表的粒度是 日期×车间×能源品种, 所以去重必须按这三列组成的业务键来做,
    # 而不是按"整行完全相等": 两条记录只要业务键相同, 就只能保留一条。
    # 若按整行去重, 一条 cost 被改过、其余字段相同的记录会逃过检查, 之后被事实表的
    # 唯一键 uk_date_ws_energy 静默丢弃, 导致"清洗后行数"与"实际入库行数"对不上。
    # 本步必须早于离群检测: 重复行会改变分位数位置, 让 IQR 划出的离群边界偏移。
    #
    # 保留哪一条: 按 updated_at 取**最新**的那个版本, 而不是取"首条"。
    # 早期版本用 keep="first", 而 inject_dirt 末尾会把整表打乱, 所以"首条"是
    # 随机的 —— 一旦上游推来同业务键的修正记录, 随机保留可能把旧值留下来。
    #
    # 打平时(updated_at 相同)必须回落到原版语义, 即保留 df 顺序里的**首条**:
    # inject_dirt 注入的"完全重复行"会各自被后续步骤独立改写(如 cost 重算),
    # 于是同一业务键可能出现时间戳相同、内容却不同的两条。kind="stable" 保证
    # 相等的时间戳不打乱原有相对顺序, keep="first" 于是恰好等于原版 keep="first",
    # 使这次改动对既有数据集的去重结果零影响。
    key_cols = ["record_date", "workshop_code", "energy_code"]
    # 降序排列, 最新时间排最前; NaT 放最后, 不让缺时间版本胜过有效时间。
    df, dup_rows = _deduplicate_by_updated_at(df, key_cols)
    dup_rows["reject_reason"] = "业务键重复(日期×车间×能源)"
    rejects = pd.concat([rejects, dup_rows], ignore_index=True)
    stats["重复记录剔除"] = int(len(dup_rows))
    # 真正被删掉的行数(报告【剔除】的合计用它, 而不是 len(rejects)):
    # rejects 是**留痕**日志, 除了被删的行, 还收了第 8 步那些"只置空、没删行"的
    # 离群记录, 两者混在一起会让合计虚高, 且与上方各项对不上。
    stats["剔除-合计"] = stats["剔除-合计"] + int(len(dup_rows))
    # ---- 8. 离群值处理 (Q3 + 3*IQR, 按 车间×能源 分组) ---------------------
    # 按 车间×能源 分组而非全表: 熔炼车间的天然气用量天然是包装车间的几十倍,
    # 混在一起算分位数的话, 所有高耗能车间都会被误判成离群。
    grp = df.groupby(["workshop_code", "energy_code"])["consumption"]
    q1 = grp.transform(lambda s: s.quantile(0.25))
    q3 = grp.transform(lambda s: s.quantile(0.75))
    # 乘数取 3 而非经典的 1.5: 1.5 会把正常的季节高峰(冬季天然气翻倍)判成离群,
    # 3 倍只抓 8~15 倍的仪表故障级异常值, 与本数据的注入方式对应
    upper = q3 + OUTLIER_IQR_MULT * (q3 - q1)
    out_mask = df["consumption"] > upper
    # 留痕行要在置空之前取 —— 它保存的是被判定离群的**原始数值**, 供事后审计
    # "这条为什么被改写"; 而事后落盘的明细里该格已是插补值, 原始值只能从这里回看。
    # 注意: 这些行**没有**被删除(下面只把该格置空), 所以它们出现在 clean_rejects.csv
    # 里是作为"被规则改写过"的留痕, 不计入【剔除】的合计 —— 原因文字里写明这一点,
    # 免得后来人看到 reject_reason 就以为整条记录没了。
    out_rows = df.loc[out_mask].copy()
    out_rows["reject_reason"] = "消耗量离群(>Q3+3*IQR, 已置空并插补)"
    rejects = pd.concat([rejects, out_rows], ignore_index=True)
    stats["剔除-消耗量离群"] = int(out_mask.sum())
    # 语义修正(2026-09-20): 离群值判决的是"这个**数值**不可信", 而不是"这条记录
    # 不该存在"。原先写 df = df.loc[~out_mask] 把整行删掉, 而第 10 步的插补判据是
    # df["consumption"].isna() —— 它只看得见"本来是 NaN 的行", 看不见被删掉的行,
    # 于是被剔除的格子**永久缺失**, 插补根本不会触发。
    # 后果不是"少了一个数"而是"少了一个能源品种": 丢掉一条 E02(天然气, 占当日
    # tce 约 70%)后, 该车间当天只剩 3 个品种, 当日总能耗直接掉七成, 分析层把它
    # 读成一次真实的能耗骤降(残差冲到 -11σ), 在 CUSUM 里表现为持续偏低报警。
    # 即清洗脚本自己造出了数据里并不存在的异常 —— 全部 34 条都是这么来的。
    # 正确做法是只把该格置空, 让它和第 4 步转不动而变 NaN 的格子走同一条插补路径。
    df.loc[out_mask, "consumption"] = np.nan
    # 说明: NaN > upper 恒为 False, 所以本来就是缺失的格子不会被误判为离群,
    # 会顺利留到第 10 步插补; 上面置空的格子则在此加入它们的行列

    # ---- 9. 负值修正 ------------------------------------------------------
    # 负消耗量来自仪表倒走/抄表口径切换, 物理上不存在, 数值本身仍有效, 故取绝对值保留
    neg_mask = df["consumption"] < 0
    stats["负值修正(取绝对值)"] = int(neg_mask.sum())
    df.loc[neg_mask, "consumption"] = df.loc[neg_mask, "consumption"].abs()

    # ---- 10. 缺失插补 -----------------------------------------------------
    df["year_month"] = df["record_date"].dt.strftime("%Y-%m")
    key = ["workshop_code", "energy_code", "year_month"]

    # 两级回退插补: 先用最贴近的口径(同车间+同能源+同月), 仍补不上再放宽到
    # (同车间+同能源) 全期。逐级放宽是为了在"口径尽量准"和"尽量补得上"之间取平衡
    miss_qty = df["consumption"].isna()
    df["consumption"] = df["consumption"].fillna(
        df.groupby(key)["consumption"].transform("median"))
    df["consumption"] = df["consumption"].fillna(
        df.groupby(["workshop_code", "energy_code"])["consumption"].transform("median"))
    stats["插补-消耗量"] = int(miss_qty.sum())

    # 单价为 0 或缺失 -> 按 能源×年月 中位数
    # 单价按能源品种插补(不分车间): 同一能源全厂是同一个采购价, 按车间分会引入无谓偏差。
    # 先把 <=0 的置为 NaN, 让"缺失"和"为0"走同一条 fillna 逻辑, 不必写两遍
    bad_price = df["unit_price"].isna() | (df["unit_price"] <= 0)
    df.loc[bad_price, "unit_price"] = np.nan
    df["unit_price"] = df["unit_price"].fillna(
        df.groupby(["energy_code", "year_month"])["unit_price"].transform("median"))
    df["unit_price"] = df["unit_price"].fillna(
        df.groupby("energy_code")["unit_price"].transform("median"))
    stats["插补-单价(含0值)"] = int(bad_price.sum())

    # ---- 11. 费用重算 -----------------------------------------------------
    # 以 量×价 为权威口径。采集系统里 cost 常常是手工录入或另一条链路算出来的,
    # 与 量×价 对不上时不可信; 偏差超过 COST_TOLERANCE 就整列重算。
    calc_cost = (df["consumption"] * df["unit_price"]).round(2)
    # cost 缺失时用 0 参与相减, 得到的偏差必然为 100%, 同样会被下面的阈值判定命中
    diff = (df["cost"].fillna(0) - calc_cost).abs()
    # 除零保护: 量为 0 时不计算相对偏差(置 0), 避免 NaN 影响后面的布尔比较
    dev = np.where(calc_cost.abs() > 0, diff / calc_cost.abs(), 0.0)
    cost_mask = (df["cost"].isna()) | (dev > COST_TOLERANCE)
    stats["费用重算(量×价)"] = int(cost_mask.sum())
    df.loc[cost_mask, "cost"] = calc_cost[cost_mask]

    # ---- 12. 修正明细留痕 -------------------------------------------------
    # 把被修正过的记录单独存一份, 便于审计"哪些数不是原始值"
    fixed_mask = miss_qty | bad_price | neg_mask | cost_mask
    fixed = df.loc[fixed_mask].copy()
    # 掩码是整表长度, 而 fixed 只是其中的子集, 所以必须用 .loc[fixed.index] 按子集
    # 索引取一遍, 否则长度对不上会直接报错(这里踩过坑)。一行同时命中多种修正时,
    # np.select 取第一个命中的原因作为主因
    # 离群置空的格子与"本来就缺"的格子走了同一条插补路径, 所以都落在 miss_qty 里;
    # 但两者的业务含义完全不同(一个是仪表故障被改写, 一个是采集缺失),
    # np.select 按顺序取第一个命中, 把 out_mask 放最前就能把前者单独标出来。
    fixed["fix_reason"] = np.select(
        [out_mask.loc[fixed.index], miss_qty.loc[fixed.index],
         neg_mask.loc[fixed.index], bad_price.loc[fixed.index],
         cost_mask.loc[fixed.index]],
        ["消耗量离群置空后插补", "消耗量插补", "负值取绝对值",
         "单价插补", "费用重算"], default="其他")

    # ---- 13. 事实表成型 ---------------------------------------------------
    # 生产状态由源系统的 record_status 派生; 停产日仍有基础负荷, 这些行必须保留,
    # 因为"待机损耗"分析(Q13)正是要靠 is_production_day=0 的记录才算得出来
    df["is_production_day"] = (df["record_status"] != "停产").astype(int)

    energy_fact = df[[
        "record_date", "workshop_code", "energy_code", "consumption", "unit",
        "unit_price", "cost", "record_status", "avg_temperature",
        "data_source", "is_production_day", "updated_at",
    ]].copy()
    # CSV 里的常规快照表示当前有效行; 上游删除必须通过数据库里的 tombstone
    # (is_deleted=1 + 新 updated_at) 单独表达, 不能靠从 CSV 消失来推断。
    energy_fact["is_deleted"] = 0
    energy_fact["record_date"] = energy_fact["record_date"].dt.strftime("%Y-%m-%d")
    # updated_at 落盘为 'YYYY-MM-DD HH:MM:SS'; NaT 写成空串, 由装载侧的
    # NULLIF(@col,'') 转成 NULL(与 avg_temperature 的处理一致)
    energy_fact["updated_at"] = energy_fact["updated_at"].dt.strftime(
        "%Y-%m-%d %H:%M:%S")
    energy_fact["consumption"] = energy_fact["consumption"].round(3)
    energy_fact["unit_price"] = energy_fact["unit_price"].round(4)
    energy_fact["cost"] = energy_fact["cost"].round(2)
    energy_fact["avg_temperature"] = energy_fact["avg_temperature"].round(2)

    # 产量在原始明细中随能源品种重复(一天一个车间的产量被抄了 3~4 遍, 每个能源一行),
    # 所以要按 日期×车间 聚合成独立的事实表:
    #   - median 而非 sum: 同一天同一车间的产量本就该是同一个值, 取中位数是稳健去重,
    #     即使个别行缺失或被改错, 也不会像 sum 那样把产量翻几倍
    #   - output_unit 取 first: 同一车间的计量单位唯一, 取哪个都一样
    #   - dropna: 产量确实缺失的整行直接不要, 不插补 —— 产量是单耗的分母,
    #     凭空插补会直接污染"单位产品能耗"这个核心指标
    prod_fact = (df[["record_date", "workshop_code", "output_qty", "output_unit"]]
                 .dropna(subset=["output_qty"])
                 .groupby(["record_date", "workshop_code"], as_index=False)
                 .agg(output_qty=("output_qty", "median"),
                      output_unit=("output_unit", "first")))
    prod_fact["record_date"] = prod_fact["record_date"].dt.strftime("%Y-%m-%d")
    prod_fact["output_qty"] = prod_fact["output_qty"].round(3)
    stats["产量记录数"] = len(prod_fact)

    all_record_dates = pd.concat(
        [energy_fact["record_date"], prod_fact["record_date"]], ignore_index=True
    ).dropna()
    calendar = build_calendar(
        min_date=all_record_dates.min() if not all_record_dates.empty else None,
        max_date=all_record_dates.max() if not all_record_dates.empty else None,
    )

    # ---- 14. 落盘 ---------------------------------------------------------
    # encoding="utf-8-sig" 会写入 BOM, 这样 Excel 双击打开中文表头不会乱码;
    # lineterminator="\n" 固定为 LF: 否则 pandas 跟着操作系统走(Windows 出
    # CRLF、Linux 出 LF), 而下游 LOAD DATA 的行终止符只能写死一个, 跨平台
    # 装载会整文件被当成一行, 静默装入 0 行。
    # 两个留痕文件用 if len() 判断, 该步没有命中记录时不生成空文件
    csv_kw = dict(index=False, encoding="utf-8-sig", lineterminator="\n")

    if args.batch_since or args.batch_all:
        # 增量批模式: 只把落在窗口内的行写成批次文件, 供增量装载读取。
        #
        # 为什么窗口筛选放在**最后一步**(全量算完之后), 而不是开头就只读窗口内的
        # 原始数据: 清洗有**全局统计依赖**。第 8 步的离群判决用 车间×能源 全体的
        # Q1/Q3, 第 10 步的消耗量插补用 车间×能源×年月 的中位数、单价插补用
        # 能源×年月 的中位数。这些统计量必须从**完整**数据算出来, 否则"增量跑一天"
        # 得到的中位数与"重跑全量"不同 —— 同一个格子会有两个值, 而下游事实表只有
        # 一个位置。那种不一致不会报错, 只会让增量装载的结果与全量重建的结果出现
        # 几十行的静默差异, 而且**只在跨月、跨年的批次边界上**出现, 极难查。
        #
        # 所以口径统一为: 无论增量还是全量, 清洗一律按完整数据计算; 增量模式唯一的
        # 区别是最后只把窗口内的行写出去。这样"增量批里的一行"与"全量跑的同名行"
        # 逐字节相同(tests/test_clean_data.py 有一条测试守着这一点)。
        #
        # --batch-all: 不设窗口, 批次文件名 + 全量范围。管道每夜的 clean_data 用这个。
        # 为什么需要它: 管道是"上游给我什么, 我清洗什么", 它是**无状态**的, 不知道
        # 数据库里的水位线停在哪。让 clean_data 自己去读水位线或猜日期, 会把"上游
        # 边界"和"数仓进度"耦合起来 —— 换数据源就得改清洗脚本。所以固定输出**全量
        # 范围的批次文件**, 由装载端按水位线过滤(它本来就要做这件事, 且只取
        # updated_at > 水位线 的行, 全量批里绝大多数会被恰好滤掉)。
        lo = args.batch_since or "0000-01-01"
        hi = args.batch_until or "9999-12-31"
        keep_e = ((energy_fact["record_date"] >= lo)
                  & (energy_fact["record_date"] <= hi))
        keep_p = (prod_fact["record_date"] >= lo) & (prod_fact["record_date"] <= hi)
        batch_energy, batch_prod = energy_fact.loc[keep_e], prod_fact.loc[keep_p]
        batch_dir = args.batch_out or OUT_DIR
        os.makedirs(batch_dir, exist_ok=True)
        batch_energy.to_csv(os.path.join(batch_dir, "clean_batch_energy.csv"), **csv_kw)
        batch_prod.to_csv(os.path.join(batch_dir, "clean_batch_production.csv"), **csv_kw)
        # dim_calendar 照**全量**写: 事实表有指向 dim_calendar.calendar_date 的外键,
        # 若维表只装窗口内的日期, 跨月批次的新日期尚未入库, 外键会失败。维表范围由
        # 全量事实数据自动确定, 装载幂等(INSERT IGNORE), 每批完整写出以覆盖新增日期。
        calendar.to_csv(os.path.join(OUT_DIR, "dim_calendar.csv"), **csv_kw)
        # 留痕文件在批模式下**不写**: clean_rejects/fixed.csv 是全量口径的留痕,
        # 掺进批次行会让"这条记录为什么变了"的追溯变成两套文件。批次的留痕需求
        # 由"重跑一次全量"来满足。
        log(f"[批次] record_date ∈ [{lo}, {hi}] -> "
            f"能源 {len(batch_energy):,} 行 / 产量 {len(batch_prod):,} 行 "
            f"-> {batch_dir}")
    else:
        energy_fact.to_csv(os.path.join(OUT_DIR, "clean_energy.csv"), **csv_kw)
        prod_fact.to_csv(os.path.join(OUT_DIR, "clean_production.csv"), **csv_kw)
        calendar.to_csv(os.path.join(OUT_DIR, "dim_calendar.csv"), **csv_kw)
        if len(rejects):
            rejects.to_csv(os.path.join(OUT_DIR, "clean_rejects.csv"), **csv_kw)
        if len(fixed):
            fixed.to_csv(os.path.join(OUT_DIR, "clean_fixed.csv"), **csv_kw)

    # ---- 15. 报告 ---------------------------------------------------------
    lines = []
    lines.append("=" * 62)
    lines.append("工业能耗数据清洗报告")
    lines.append("=" * 62)
    lines.append(f"原始记录数            : {n_raw:,}")
    lines.append(f"清洗后能源明细        : {len(energy_fact):,}")
    lines.append(f"清洗后产量明细        : {len(prod_fact):,}")
    lines.append(f"数据保留率            : {len(energy_fact) / n_raw:.2%}")
    lines.append("-" * 62)
    lines.append("【剔除】(整行删除: 记录本身不可用)")
    lines.append(f"  日期无法解析        : {stats['日期无法解析']:,}")
    lines.append(f"  车间无法识别        : {stats['车间无法识别']:,}")
    lines.append(f"  能源品种无法识别    : {stats['能源品种无法识别']:,}")
    lines.append(f"  重复记录(业务键)    : {stats['重复记录剔除']:,}")
    lines.append(f"  合计(实际删除行)    : {stats['剔除-合计']:,}")
    lines.append("-" * 62)
    lines.append("【修正】(保留记录, 只改写不可信的格)")
    lines.append(f"  单位写法归一        : {stats['单位写法归一']:,}")
    lines.append(f"  能源编码回填        : {stats['能源编码缺失(按名称回填)']:,}")
    lines.append(f"  负值取绝对值        : {stats['负值修正(取绝对值)']:,}")
    # 离群值只置空不删行, 所以计在"修正"而非"剔除"里; 括号里点明它同时是被插补的
    lines.append(f"  消耗量离群(置空)    : {stats['剔除-消耗量离群']:,}"
                 f"  ← 已并入下方插补")
    lines.append(f"  消耗量缺失插补      : {stats['插补-消耗量']:,}"
                 f"  (其中离群置空 {stats['剔除-消耗量离群']:,})")
    lines.append(f"  单价缺失/0 插补     : {stats['插补-单价(含0值)']:,}")
    lines.append(f"  费用按量×价重算     : {stats['费用重算(量×价)']:,}")
    lines.append("-" * 62)
    lines.append("【业务口径核对】")
    lines.append(f"  日期范围            : {energy_fact['record_date'].min()} ~ "
                 f"{energy_fact['record_date'].max()}")
    lines.append(f"  车间数              : {energy_fact['workshop_code'].nunique()}")
    lines.append(f"  能源品种数          : {energy_fact['energy_code'].nunique()}")
    lines.append(f"  停产记录占比        : "
                 f"{(energy_fact['is_production_day'] == 0).mean():.2%}")
    # 批次模式下这份报告的**所有数字仍是全量口径** —— 因为清洗一律按完整数据计算,
    # 窗口只影响落盘。不明说的话, 读报告的人会以为上面那些条数只统计了窗口内的行。
    if args.batch_since or args.batch_all:
        lines.append("-" * 62)
        if args.batch_all:
            lines.append("【批次模式】本次落盘全量范围的 clean_batch_*.csv(由装载端按水位线过滤)")
        else:
            lines.append(f"【批次模式】本次只落盘 record_date >= {args.batch_since}"
                         + (f" 且 <= {args.batch_until}" if args.batch_until else "")
                         + " 的行")
        lines.append("  以上所有条数均为**全量口径**(清洗按完整数据计算, 窗口只影响落盘)")
    lines.append("=" * 62)

    report = "\n".join(lines)
    with open(os.path.join(OUT_DIR, "clean_report.txt"), "w", encoding="utf-8") as f:
        f.write(report + "\n")

    log("")
    log(report)
    log("")
    if args.batch_since or args.batch_all:
        # 批模式下不列全量产物名 —— 那些文件本次并没有重新生成, 列出来会误导
        log(f"[输出] 批次文件 -> {args.batch_out or OUT_DIR}")
        log("       clean_batch_energy.csv")
        log("       clean_batch_production.csv")
        log(f"       dim_calendar.csv  (全量, 供外键) -> {OUT_DIR}")
    else:
        log(f"[输出] {OUT_DIR}")
        for name in ["clean_energy.csv", "clean_production.csv", "dim_calendar.csv",
                     "clean_rejects.csv", "clean_fixed.csv", "clean_report.txt"]:
            p = os.path.join(OUT_DIR, name)
            if os.path.exists(p):
                log(f"       {name}")


if __name__ == "__main__":
    main()
