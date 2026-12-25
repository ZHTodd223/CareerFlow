"""日程服务：编排 CRUD、冲突查询与空闲查询。

时间事实完全委托给 ``conflict.py`` 的纯函数。本服务不调用模型，
不推断优先级，不自动改期，也不定义任何日程业务状态机。
"""
from collections.abc import Callable
from datetime import datetime, timezone, tzinfo

from career.schedule.conflict import (
    _NormalizedRange,
    _TimezoneContext,
    _buffer_padding,
    _detect_conflicts,
    _normalize_range,
    find_free_slots,
    validate_schedule_items,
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

    @property
    def repository(self) -> ScheduleRepository:
        """只读仓储引用；供共享会话入口确认服务与仓储仍指向同一实例。"""
        return self._repository

    def create(self, item: ScheduleItem) -> ScheduleItem:
        """校验新日程与既有日程能否共同计算后保存；不合法时不写入。"""
        validate_schedule_items([*self._repository.list_all(), item])
        return self._repository.create(item)

    def update(
        self, item: ScheduleItem, *, expected_updated_at: datetime | None = None
    ) -> ScheduleItem:
        """校验替换后的整体状态再写入；校验或仓储失败不改变旧记录。"""
        stored = self._repository.list_all()
        resulting: list[ScheduleItem] = []
        replaced = False
        for existing in stored:
            if existing.item_id == item.item_id:
                resulting.append(item)
                replaced = True
            else:
                resulting.append(existing)
        if not replaced:
            # 不存在的更新目标交给仓储按原语义抛 KeyError；仍先校验输入本身。
            validate_schedule_items([item])
        else:
            validate_schedule_items(resulting)
        return self._repository.update(item, expected_updated_at=expected_updated_at)

    def delete(self, item_id: str, *, expected_updated_at: datetime | None = None) -> bool:
        """删除日程；返回是否删除了已有记录。"""
        return self._repository.delete(item_id, expected_updated_at=expected_updated_at)

    def get(self, item_id: str) -> ScheduleItem | None:
        """按标识读取日程；不存在时返回 None。"""
        return self._repository.get(item_id)

    def list_all(self) -> list[ScheduleItem]:
        """返回全部日程的隔离副本，供页面统计与受控服务使用。"""
        return [item.model_copy(deep=True) for item in self._repository.list_all()]

    def _normalized_snapshot(
        self, window: TimeRange
    ) -> tuple[_NormalizedRange, list[tuple[_NormalizedRange, ScheduleItem]]]:
        """一次读取并校验窗口与全部已存日程，返回隔离副本和 UTC 区间。"""
        context = _TimezoneContext(self._window_zones(window))
        normalized_window = _normalize_range(window, label="window", context=context)
        entries: list[tuple[_NormalizedRange, ScheduleItem]] = []
        for index, item in enumerate(self._repository.list_all()):
            normalized_item = _normalize_range(
                item.time_range,
                label=f"stored[{index}].time_range",
                context=context,
            )
            entries.append((normalized_item, item.model_copy(deep=True)))
        context.validate()
        return normalized_window, entries

    @staticmethod
    def _is_overlapping(
        item_range: _NormalizedRange, window: _NormalizedRange
    ) -> bool:
        """左闭右开：只在边界相接不算相交。"""
        return item_range.end > window.start and item_range.start < window.end

    @staticmethod
    def _chronological_key(
        pair: tuple[_NormalizedRange, ScheduleItem],
    ) -> tuple[datetime, datetime, str]:
        return (pair[0].start, pair[0].end, pair[1].item_id)

    def list_between(self, window: TimeRange) -> list[ScheduleItem]:
        """返回与窗口有非空交集的日程，按开始、结束、item_id 升序排列。

        左闭右开：恰好在窗口起点结束或恰好在窗口终点开始的日程不算相交。
        与 window 时区不一致的日期时间或非整秒精度输入抛出 ScheduleValidationError。
        """
        normalized_window, entries = self._normalized_snapshot(window)
        return self._select_range(normalized_window, entries)

    def _select_range(
        self, normalized_window: _NormalizedRange, entries: list[tuple[_NormalizedRange, ScheduleItem]]
    ) -> list[ScheduleItem]:
        selected = [
            pair
            for pair in entries
            if self._is_overlapping(pair[0], normalized_window)
        ]
        selected.sort(key=self._chronological_key)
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
        """检查窗口内日程及其有关外部邻居的冲突。

        报告范围：至少有一方与窗口有非空交集，且该日程与另一方（可为窗口外
        紧邻日程，也可位于窗口内日程延伸出窗口的部分旁）在给定缓冲下冲突。
        候选外部日程由每条窗口内日程向两侧扩展缓冲后取并集得到；两条均在
        窗口外、彼此冲突但与窗口内日程无关的组合不会返回。每个无序对最多
        一条，结果仍按 item_id 对稳定排序。
        checked_at 来自可注入时钟，默认是当前 UTC 时间。
        """
        normalized_window, entries = self._normalized_snapshot(window)
        selected = self._select_range(normalized_window, entries)
        return self._window_conflicts(window, entries, selected, buffer_minutes)

    def window_snapshot(
        self, window: TimeRange
    ) -> tuple[list[ScheduleItem], list[ScheduleItem], ConflictCheckResult]:
        """周/月视图、汇总和冲突检查使用同一次仓储读取。"""
        normalized_window, entries = self._normalized_snapshot(window)
        selected = self._select_range(normalized_window, entries)
        return selected, [item for _, item in entries], self._window_conflicts(window, entries, selected, 0)

    def _window_conflicts(
        self, window: TimeRange, entries: list[tuple[_NormalizedRange, ScheduleItem]],
        selected: list[ScheduleItem], buffer_minutes: int,
    ) -> ConflictCheckResult:
        padding = _buffer_padding(buffer_minutes)
        in_window_ids = {item.item_id for item in selected}

        in_window_ranges = [
            item_range
            for item_range, item in entries
            if item.item_id in in_window_ids
        ]
        conflicts = []
        if in_window_ranges:
            try:
                expanded_ranges = [
                    (item_range.start - padding, item_range.end + padding)
                    for item_range in in_window_ranges
                ]
            except OverflowError as exc:
                raise ScheduleValidationError(
                    "buffer_minutes 超出可表示的查询范围"
                ) from exc

            candidates = [
                pair
                for pair in entries
                if any(
                    pair[0].end > expanded_start and pair[0].start < expanded_end
                    for expanded_start, expanded_end in expanded_ranges
                )
            ]
            candidates.sort(key=self._chronological_key)
            all_conflicts = _detect_conflicts(
                [item for _, item in candidates],
                buffer_minutes=buffer_minutes,
                reference_zones=self._window_zones(window),
            )
            conflicts = [
                conflict
                for conflict in all_conflicts
                if conflict.first_item_id in in_window_ids
                or conflict.second_item_id in in_window_ids
            ]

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
