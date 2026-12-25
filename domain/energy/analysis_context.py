"""Analysis dates are calendar dates, inclusive at both ends."""
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    def __post_init__(self):
        if type(self.start) is not date or type(self.end) is not date:
            raise ValueError("周期边界必须是日期")
        if self.start > self.end:
            raise ValueError("周期开始日期不能晚于结束日期")

    @classmethod
    def parse(cls, value: str):
        try:
            start, end = value.split("/")
            dates = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError as exc:
            raise ValueError("周期格式应为 YYYY-MM-DD/YYYY-MM-DD") from exc
        if tuple(d.isoformat() for d in dates) != (start, end):
            raise ValueError("周期格式应为 YYYY-MM-DD/YYYY-MM-DD")
        return cls(*dates)


@dataclass(frozen=True)
class AnalysisContext:
    baseline_period: Period = Period(date(2024, 1, 1), date(2024, 12, 31))
    comparison_period: Period = Period(date(2025, 1, 1), date(2025, 12, 31))
    analysis_period: Period = Period(date(2024, 1, 1), date(2025, 12, 31))
    plant_id: str | None = None
    workshop_id: str | None = None
    equipment_id: str | None = None

    def __post_init__(self):
        for period in (self.baseline_period, self.comparison_period, self.analysis_period):
            if not isinstance(period, Period):
                raise ValueError("分析周期必须使用 Period")
        if self.baseline_period.end >= self.comparison_period.start:
            raise ValueError("基准期必须早于对比期且不能重叠")
        if (self.analysis_period.start > self.baseline_period.start
                or self.analysis_period.end < self.comparison_period.end):
            raise ValueError("分析期必须覆盖基准期和对比期")
        for key in ("plant_id", "workshop_id", "equipment_id"):
            value = getattr(self, key)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{key} 必须是非空标识")
