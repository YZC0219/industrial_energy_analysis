"""Report inputs. Resolve each read against the supplied directory."""
import csv
import os

from apps.report.compatibility import validate_scope


def read(directory, name: str, queries, *, context=None):
    """读取一条查询结果, 返回 list[dict] (utf-8-sig, 去多余空白)"""
    if context is not None:
        validate_scope(context)
    path = os.path.join(directory, name)
    from governance.semantic.mysql_source import enabled
    live = enabled()
    is_query = name in queries.values()
    if is_query and context is not None and not live:
        from governance.semantic.catalog import snapshot_manifest
        snapshot_manifest(directory, context)
    if not os.path.exists(path) and not (live and is_query):
        raise SystemExit(f"[错误] 找不到 {name}, 请先执行: python pipelines/warehouse/import_mysql.py --run-analysis")
    if is_query:
        from governance.semantic.consumers import read_artifact
        if context is None and live:
            from domain.energy.analysis_context import DEFAULT_CONTEXT
            context = DEFAULT_CONTEXT
        if name in (queries.get(k) for k in ("unit_month", "unit_yoy", "standby", "alerts")):
            return read_artifact(name, directory, report_workshop_code=True, context=context)
        return read_artifact(name, directory, context=context)
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [
            {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            for row in csv.DictReader(f)
        ]


def read_soft(name: str, read) -> list:
    """同 read(), 但文件不存在时返回空表而不是退出。

    用于**非查询**产物: 清洗留痕(clean_rejects / clean_fixed)与清洗结果
    (clean_energy / clean_production / dim_calendar)。它们不是 analysis.sql
    的输出, 只是给正文"清洗量级"那几句提供计数。

    为什么必须软读: CI 生成报告时 output/ 里**只有** tests/baseline/*.csv
    (29 份 Q*.csv), 清洗产物一份都没有 —— 报告是照基线离线渲染的。硬读会
    让报告根本生成不出来, 而这几行只是叙述性计数, 不该有这种权力。

    **代价要认清**: 缺失时退化成 0, 报告仍会生成。这个代价**不能只靠"CI 里
    看不到"来兜底** —— 线上确实因此出现过一整段"装载 0 条能耗明细"零值句子。
    所以 `_clean_volumes()` 另外返回 `clean_ledgers_present`(任一留痕文件在
    即为真), 页面据此把依赖台账的整段隐掉, 而不是显示一串 0。
    字数计数本身仍由对着真实 output/ 跑的 `test_prose_numbers_*` 守住。
    """
    try:
        return read(name)
    except SystemExit:
        return []
