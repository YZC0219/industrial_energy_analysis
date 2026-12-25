"""Guard the fixed-year SQL exports before using the legacy report fields."""
from datetime import date

from domain.energy.analysis_context import AnalysisContext


LEGACY = AnalysisContext()


class UnsupportedScope(ValueError):
    """A request or snapshot cannot be represented by the current report."""


def validate_scope(context: AnalysisContext):
    for key in ("plant_id", "workshop_id", "equipment_id"):
        if getattr(context, key) is not None:
            raise UnsupportedScope(f"当前报告不支持 {key} 筛选")
    if context != LEGACY:
        raise UnsupportedScope("当前 SQL 报告仅支持 2024 全年基准期与 2025 全年对比期")


def checked_reader(read, context):
    validate_scope(context)
    period = context.analysis_period
    first, last = period.start.isoformat(), period.end.isoformat()

    def checked(name):
        rows = read(name)
        for row in rows:
            for key, width in (("日期", 10), ("年月", 7)):
                if key in row:
                    value = row[key]
                    try:
                        day = date.fromisoformat(value if width == 10 else f"{value}-01")
                    except (TypeError, ValueError) as exc:
                        raise UnsupportedScope(f"{name} 的{key} {value} 无效") from exc
                    if day.isoformat()[:width] != value or not first[:width] <= value <= last[:width]:
                        raise UnsupportedScope(f"{name} 的{key} {value} 超出报告分析期")
        return rows

    return checked
