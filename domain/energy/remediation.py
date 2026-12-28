"""The review is an arithmetic comparison, never an automatic savings certificate."""
from datetime import date

from domain.energy.analysis_context import Period
from domain.energy.decision_analysis import (
    DAY, WINDOW, EvidenceGap, Series, adjusted_difference, total, trailing,
)


class Conflict(ValueError):
    """Stale evidence, duplicate work or an invalid transition."""


TRANSITIONS = {
    "assigned": {"start": "in_progress", "cancel": "cancelled"},
    "in_progress": {"log": "in_progress", "implement": "implemented", "cancel": "cancelled"},
    "implemented": {"review": "reviewed", "cancel": "cancelled"},
}


def advance(task, operation, revision):
    if task["revision"] != revision:
        raise Conflict("任务已更新，请刷新后重试")
    status = TRANSITIONS.get(task["status"], {}).get(operation)
    if not status:
        raise Conflict("当前状态不允许这项操作")
    return status


def window_after(implemented_on: date) -> Period:
    # Exclude the changeover day. Compare four entire weeks with four entire weeks.
    return Period(implemented_on + DAY, implemented_on + WINDOW * DAY)


def verify(series: Series, frozen: list[dict], implemented_on: date, today: date) -> dict:
    """Compare to the exact days locked at assignment, not a freshly selected baseline."""
    cutoff = date.fromisoformat(frozen[-1]["day"])
    if implemented_on <= cutoff or implemented_on > today:
        raise EvidenceGap("实施日必须晚于预警期且不能晚于今天")
    period = window_after(implemented_on)
    if period.end >= today:
        raise EvidenceGap(f"观察期至 {period.end}，请等该日结束后复核")
    if series.observations(trailing(cutoff)) != frozen:
        raise EvidenceGap("立项时的基期数据已改变，请核对原始批次")
    observed = series.observations(period)
    before, after = total(frozen), total(observed)
    delta = round(adjusted_difference(before, after), 6)
    return {
        "before": before, "after": after, "observed": observed,
        "adjusted_difference_tce": delta,
        "result": "lower" if delta > 0 else "higher" if delta < 0 else "unchanged",
        "boundary": "同车间按产量调整后的差额，正数表示单耗下降。未排除天气、班次和产品结构变化，不能据此认定措施收益。",
    }
