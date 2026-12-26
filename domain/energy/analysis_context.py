"""Analysis dates are calendar dates, inclusive at both ends."""
from dataclasses import dataclass
from datetime import date


class UnsupportedScope(ValueError):
    """The requested scope cannot be represented by the source or snapshot."""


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

    def __str__(self):
        return f"{self.start.isoformat()}/{self.end.isoformat()}"

    @property
    def label(self):
        if self.start == date(self.start.year, 1, 1) and self.end == date(self.start.year, 12, 31):
            return f"{self.start.year} 年"
        return f"{self.start} 至 {self.end}"

    def contains(self, day: str) -> bool:
        return self.start.isoformat() <= day <= self.end.isoformat()

    def check_date(self, value, source, *, monthly=False):
        """Validate a calendar day or a month intersecting this closed interval."""
        width = 7 if monthly else 10
        try:
            day = date.fromisoformat(f"{value}-01" if monthly else value)
        except (TypeError, ValueError) as exc:
            raise UnsupportedScope(f"{source} {value} 无效") from exc
        first, last = self.start.isoformat()[:width], self.end.isoformat()[:width]
        if day.isoformat()[:width] != value or not first <= value <= last:
            raise UnsupportedScope(f"{source} {value} 超出报告分析期")

    def check_rows(self, rows, source):
        for key in ("日期", "年月"):
            for value in {r[key] for r in rows if key in r}:
                self.check_date(value, f"{source} 的{key}", monthly=key == "年月")


@dataclass(frozen=True)
class AnalysisContext:
    baseline_period: Period | None = Period(date(2024, 1, 1), date(2024, 12, 31))
    comparison_period: Period = Period(date(2025, 1, 1), date(2025, 12, 31))
    analysis_period: Period = Period(date(2024, 1, 1), date(2025, 12, 31))
    plant_id: str | None = None
    workshop_id: str | None = None
    equipment_id: str | None = None

    def __post_init__(self):
        baseline = self.baseline_period
        for key in PERIOD_KEYS:
            period = getattr(self, key)
            if not isinstance(period, Period) and not (key == "baseline_period" and period is None):
                raise ValueError("分析周期必须使用 Period")
        if baseline and baseline.end >= self.comparison_period.start:
            raise ValueError("基准期必须早于对比期且不能重叠")
        if (self.analysis_period.start > (baseline or self.comparison_period).start
                or self.analysis_period.end < self.comparison_period.end):
            raise ValueError("分析期必须覆盖基准期和对比期")
        for key in ("plant_id", "workshop_id", "equipment_id"):
            value = getattr(self, key)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{key} 必须是非空标识")

    def require_factory(self):
        for key in ("plant_id", "workshop_id", "equipment_id"):
            if getattr(self, key) is not None:
                raise UnsupportedScope(f"当前报告不支持 {key} 筛选")

    def periods(self):
        return {key: str(period) if (period := getattr(self, key)) else None for key in PERIOD_KEYS}

    @classmethod
    def from_periods(cls, values):
        if not isinstance(values, dict) or set(values) != set(PERIOD_KEYS):
            raise ValueError("缺少完整的分析周期")
        if any(v is not None and not isinstance(v, str) for v in values.values()):
            raise ValueError("分析周期格式错误")
        return cls(**{k: Period.parse(v) if v is not None else None for k, v in values.items()})


PERIOD_KEYS = ("baseline_period", "comparison_period", "analysis_period")
DEFAULT_CONTEXT = AnalysisContext()


def add_period_arguments(parser):
    for key, label in zip(PERIOD_KEYS, ("基准期", "对比期", "分析期")):
        parser.add_argument("--" + key.replace("_", "-"), metavar="YYYY-MM-DD/YYYY-MM-DD",
                            help=f"{label}，含首尾日期。仅指定自定义分析期时不推断基准期")


def context_from_args(args):
    baseline, comparison, analysis = (
        Period.parse(value) if (value := getattr(args, key)) is not None else None
        for key in PERIOD_KEYS
    )
    identifiers = {k: getattr(args, k, None) for k in ("plant_id", "workshop_id", "equipment_id")}
    # PR-08 callers could pass any subset of the default options.
    if all(period is None or period == getattr(DEFAULT_CONTEXT, key)
           for key, period in zip(PERIOD_KEYS, (baseline, comparison, analysis))):
        return AnalysisContext(**identifiers)
    if baseline and not comparison:
        raise ValueError("指定基准期时请同时指定对比期")
    comparison = comparison or analysis
    analysis = analysis or Period((baseline or comparison).start, comparison.end)
    return AnalysisContext(baseline, comparison, analysis, **identifiers)
