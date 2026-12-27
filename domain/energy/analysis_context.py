"""Analysis dates are calendar dates, inclusive at both ends."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from domain.assets.models import validate_identifier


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


PERIOD_KEYS = ("baseline_period", "comparison_period", "analysis_period")
ASSET_SCOPE_KEYS = (
    "group_id",
    "plant_id",
    "workshop_id",
    "line_id",
    "equipment_id",
    "meter_id",
)
_MANIFEST_ALLOWED_KEYS = frozenset((*PERIOD_KEYS, *ASSET_SCOPE_KEYS, "metric_codes"))


@dataclass(frozen=True)
class AnalysisContext:
    baseline_period: Period | None = Period(date(2024, 1, 1), date(2024, 12, 31))
    comparison_period: Period = Period(date(2025, 1, 1), date(2025, 12, 31))
    analysis_period: Period = Period(date(2024, 1, 1), date(2025, 12, 31))
    plant_id: str | None = None
    workshop_id: str | None = None
    equipment_id: str | None = None
    group_id: str | None = None
    line_id: str | None = None
    meter_id: str | None = None
    metric_codes: tuple[str, ...] | None = None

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
        for key in ASSET_SCOPE_KEYS:
            value = getattr(self, key)
            if value is not None:
                validate_identifier(value, key)
        if self.metric_codes is not None:
            if not isinstance(self.metric_codes, tuple):
                raise ValueError("metric_codes 必须是字符串元组")
            if not self.metric_codes:
                raise ValueError("metric_codes 不能为空")
            for code in self.metric_codes:
                validate_identifier(code, "metric_codes")
            if len(set(self.metric_codes)) != len(self.metric_codes):
                raise ValueError("metric_codes 不能包含重复指标编码")

    @property
    def period(self) -> Period:
        """Primary analysis period convenience accessor."""
        return self.analysis_period

    def require_factory(self):
        for key in ASSET_SCOPE_KEYS:
            if getattr(self, key) is not None:
                raise UnsupportedScope(f"当前报告不支持 {key} 筛选")

    def asset_scope(self) -> dict[str, str | None]:
        return {key: getattr(self, key) for key in ASSET_SCOPE_KEYS}

    def has_asset_scope(self) -> bool:
        return any(getattr(self, key) is not None for key in ASSET_SCOPE_KEYS)

    def with_scope(self, **kwargs: Any) -> AnalysisContext:
        if "metric_codes" in kwargs and isinstance(kwargs["metric_codes"], list):
            kwargs = dict(kwargs)
            kwargs["metric_codes"] = tuple(kwargs["metric_codes"])
        return replace(self, **kwargs)

    def periods(self):
        return {key: str(period) if (period := getattr(self, key)) else None for key in PERIOD_KEYS}

    def to_manifest_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = self.periods()
        for key in ASSET_SCOPE_KEYS:
            value = getattr(self, key)
            if value is not None:
                payload[key] = value
        if self.metric_codes is not None:
            payload["metric_codes"] = list(self.metric_codes)
        return payload

    @classmethod
    def from_periods(cls, values):
        if not isinstance(values, dict) or set(values) != set(PERIOD_KEYS):
            raise ValueError("缺少完整的分析周期")
        if any(v is not None and not isinstance(v, str) for v in values.values()):
            raise ValueError("分析周期格式错误")
        return cls(**{k: Period.parse(v) if v is not None else None for k, v in values.items()})

    @classmethod
    def from_manifest_dict(cls, values: dict[str, Any]) -> AnalysisContext:
        if not isinstance(values, dict):
            raise ValueError("分析上下文清单必须是字典")
        keys = set(values)
        if not set(PERIOD_KEYS).issubset(keys):
            raise ValueError("缺少完整的分析周期")
        unknown = keys - _MANIFEST_ALLOWED_KEYS
        if unknown:
            raise ValueError(f"包含未支持的分析上下文字段: {sorted(unknown)}")
        parsed_periods: dict[str, Period | None] = {}
        for key in PERIOD_KEYS:
            raw = values[key]
            if raw is None:
                parsed_periods[key] = None
            elif isinstance(raw, str):
                parsed_periods[key] = Period.parse(raw)
            else:
                raise ValueError("分析周期格式错误")
        scope_kwargs: dict[str, Any] = {
            key: values.get(key) for key in ASSET_SCOPE_KEYS
        }
        raw_metrics = values.get("metric_codes")
        if raw_metrics is None:
            metric_codes = None
        elif isinstance(raw_metrics, (list, tuple)):
            metric_codes = tuple(raw_metrics)
        else:
            raise ValueError("metric_codes 必须是字符串列表或元组")
        return cls(**parsed_periods, **scope_kwargs, metric_codes=metric_codes)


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
    identifiers = {k: getattr(args, k, None) for k in ASSET_SCOPE_KEYS}
    # PR-08 callers could pass any subset of the default options.
    if all(period is None or period == getattr(DEFAULT_CONTEXT, key)
           for key, period in zip(PERIOD_KEYS, (baseline, comparison, analysis))):
        return AnalysisContext(**identifiers)
    if baseline and not comparison:
        raise ValueError("指定基准期时请同时指定对比期")
    comparison = comparison or analysis
    analysis = analysis or Period((baseline or comparison).start, comparison.end)
    return AnalysisContext(baseline, comparison, analysis, **identifiers)
