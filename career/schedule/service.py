"""日程服务：编排 CRUD、冲突查询与空闲查询。

时间事实完全委托给 ``conflict.py`` 的纯函数。本服务不调用模型，
不推断优先级，不自动改期，也不定义任何日程业务状态机。
"""
from collections.abc import Callable
from datetime import datetime, timezone, tzinfo

from career.schedule.conflict import (
    _NormalizedRange,
    _TimezoneContext,
    _detect_conflicts,
    _normalize_range,
    find_free_slots,
)
from career.schedule.models import (
    ConflictCheckResult,
    FreeSlot,
    ScheduleItem,
    ScheduleValidationError,
    TimeRange,
)
from career.schedule.repository import ScheduleRepository

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ScheduleService:
    """日程应用服务；通过注入的 Repository 隔离内存与未来可能的持久化实现。"""

    def __init__(
        self, repository: ScheduleRepository, *, clock: Clock | None = None
    ) -> None:
        self._repository = repository
        # clock 只用于 ConflictCheckResult.checked_at 的观测时间，不参与冲突判定。
        self._clock = clock or _utc_now

    def create(self, item: ScheduleItem) -> ScheduleItem:
        """保存一条日程；item_id 重复时抛出 ScheduleConflictError（ValueError 子类）。"""
        return self._repository.create(item)

    def update(self, item: ScheduleItem) -> ScheduleItem:
        """整体替换已有日程；不存在时抛出 KeyError。"""
        return self._repository.update(item)

    def delete(self, item_id: str) -> bool:
        """删除日程；返回是否删除了已有记录。"""
        return self._repository.delete(item_id)

    def get(self, item_id: str) -> ScheduleItem | None:
        """按标识读取日程；不存在时返回 None。"""
        return self._repository.get(item_id)

    def list_between(self, window: TimeRange) -> list[ScheduleItem]:
        """返回与窗口有非空交集的日程，按开始、结束、item_id 升序排列。

        左闭右开：恰好在窗口起点结束或恰好在窗口终点开始的日程不算相交。
        与 window 时区不一致的日期时间或非整秒精度输入抛出 ScheduleValidationError。
        """
        window_zones = self._window_zones(window)
        context = _TimezoneContext(window_zones)
        normalized_window = _normalize_range(window, label="window", context=context)
        selected: list[tuple[_NormalizedRange, ScheduleItem]] = []
        for index, item in enumerate(self._repository.list_all()):
            normalized_item = _normalize_range(
                item.time_range,
                label=f"stored[{index}].time_range",
                context=context,
            )
            if (
                normalized_item.end > normalized_window.start
                and normalized_item.start < normalized_window.end
            ):
                selected.append((normalized_item, item.model_copy(deep=True)))
        context.validate()
        selected.sort(
            key=lambda pair: (
                pair[0].start,
                pair[0].end,
                pair[1].item_id,
            )
        )
        return [item for _, item in selected]

    @staticmethod
    def _window_zones(window: TimeRange) -> tuple[tzinfo, ...]:
        """查询窗口自带的时区规则；用于保留跨夏令时的固定偏移日程上下文。"""
        zones: list[tzinfo] = []
        for zone in (window.start.tzinfo, window.end.tzinfo):
            if zone is not None and not any(zone == seen for seen in zones):
                zones.append(zone)
        return tuple(zones)

    def check_conflicts(
        self, window: TimeRange, *, buffer_minutes: int = 0
    ) -> ConflictCheckResult:
        """检查与窗口相交的所有日程之间的两两冲突。

        纯函数负责全部时间算术；这里仅投影窗口、记录调用时刻并组装结果。
        checked_at 来自可注入时钟，默认是当前 UTC 时间。
        """
        items = self.list_between(window)
        conflicts = _detect_conflicts(
            items,
            buffer_minutes=buffer_minutes,
            reference_zones=self._window_zones(window),
        )

        checked_at = self._clock()
        if not isinstance(checked_at, datetime) or checked_at.tzinfo is None:
            raise ScheduleValidationError("clock 必须返回带时区的 datetime")
        if checked_at.utcoffset() is None:
            raise ScheduleValidationError("clock 必须返回带时区的 datetime")

        return ConflictCheckResult(
            has_conflict=bool(conflicts),
            conflicts=conflicts,
            checked_at=checked_at,
            buffer_minutes=buffer_minutes,
        )

    def find_free(
        self, window: TimeRange, *, min_minutes: int = 30, buffer_minutes: int = 0
    ) -> list[FreeSlot]:
        """查询窗口内扣除所有日程及两侧缓冲后的空闲区间。

        传入库内全部日程：窗口外的日程本身不占用窗口，但紧邻窗口的日程
        仍可能把缓冲伸入窗口，必须在空闲区间中预留。
        """
        busy = [item.time_range for item in self._repository.list_all()]
        return find_free_slots(
            busy,
            window,
            min_minutes=min_minutes,
            buffer_minutes=buffer_minutes,
        )
