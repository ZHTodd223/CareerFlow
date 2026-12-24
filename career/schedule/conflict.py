"""日程时间事实的确定性纯函数。

本模块只做算术：不读当前时间、不调模型、不访问 Repository 或数据库。
所有区间都是左闭右开 ``[start, end)``，时长统一用整数秒表达。

精度与时区规则：
- 参与计算的起止时间必须带时区，且整组输入必须能被同一个时区规则解释，
  不做隐式跨区换算。对应时刻偏移吻合的固定偏移/IANA 表示及等价别名可共存；
  无法由同一规则解释的混合偏移仍然拒绝。
- 参与计算的时间必须位于整秒（``microsecond == 0``）；更细的精度明确拒绝，
  不静默截断，避免不足一秒的重叠被算成 0 而漏判。
- 内部统一换算到 UTC 时刻做比较与相减，这样夏令时回拨/跳变不会把墙钟差
  误当作真实时长。普通输出恢复调用方时区；若输出区间跨偏移变化、恢复原
  时区会使原生顺序或减法失真，则该区间改用 UTC 表示。
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from career.schedule.models import (
    ConflictKind,
    ConflictResult,
    FreeSlot,
    ScheduleConflictError,
    ScheduleItem,
    ScheduleValidationError,
    TimeRange,
)

# 缓冲必须能围绕 1900–2200 年内任意带时区输入做加减而不超出 datetime 范围。
# 两端各留两天余量，覆盖本地时间换算到 UTC 时可能出现的日期偏移。
_EARLIEST_NORMALIZED_UTC = datetime(1899, 12, 30, tzinfo=timezone.utc)
_LATEST_NORMALIZED_UTC = datetime(2201, 1, 2, tzinfo=timezone.utc)
MAX_BUFFER_MINUTES = min(
    (_EARLIEST_NORMALIZED_UTC - datetime.min.replace(tzinfo=timezone.utc))
    // timedelta(minutes=1),
    (datetime.max.replace(tzinfo=timezone.utc) - _LATEST_NORMALIZED_UTC)
    // timedelta(minutes=1),
)


@dataclass(frozen=True)
class _NormalizedRange:
    """已校验区间；start/end 是真实 UTC 时刻，zone 用于输出时恢复表示。"""

    start: datetime
    end: datetime
    zone: tzinfo


@lru_cache(maxsize=1)
def _iana_timezone_rules() -> tuple[tzinfo, ...]:
    """只读时区规则缓存，仅写入校验在已观察规则不足时按需使用。"""
    rules: list[tzinfo] = []
    for key in sorted(available_timezones()):
        try:
            rules.append(ZoneInfo(key))
        except ZoneInfoNotFoundError:
            continue
    return tuple(rules)


class _TimezoneContext:
    """校验同一组输入是否存在一个统一时区规则，结果与输入顺序无关。

    每个输入都已带明确的 UTC 偏移。若存在某个输入提供的时区规则，使得它在
    每个输入的真实时刻给出的偏移都与该输入一致，则这组时间可以放在同一时区
    语义下比较。例如纽约冬季的固定 -05:00 与纽约夏季的 IANA 时间可以共存；
    UTC 与 Etc/UTC 这类等价别名也可共存。不同偏移且无法由同一规则解释的输入
    仍被拒绝。
    """

    def __init__(self, reference_zones: tuple[tzinfo, ...] = ()) -> None:
        # 服务层查询窗口提供参考规则：调用方可能用随夏令时切换的固定偏移
        # 表示日程，只用日程自身的 tzinfo 无法还原完整规则。
        self._reference_zones: list[tzinfo] = []
        for zone in reference_zones:
            if not any(zone == seen for seen in self._reference_zones):
                self._reference_zones.append(zone)
        self._samples: list[tuple[datetime, str]] = []

    def add(self, value: datetime, *, label: str) -> None:
        self._samples.append((value, label))

    def validate(self, *, infer_iana_rules: bool = True) -> None:
        if len(self._samples) < 2:
            return
        candidates: list[tzinfo] = list(self._reference_zones)
        for value, _ in self._samples:
            candidate = value.tzinfo
            assert candidate is not None
            if not any(candidate == seen for seen in candidates):
                candidates.append(candidate)
        for candidate in candidates:
            if all(
                value.astimezone(candidate).utcoffset() == value.utcoffset()
                for value, _ in self._samples
            ):
                return
        if infer_iana_rules:
            # 固定偏移可能只覆盖某地冬令时/夏令时的一段。仅在已观察到的规则
            # 无法解释时，才在标准 IANA 数据库中寻找能统一解释全部时刻的规则。
            # 读写两侧默认使用同一判定，避免写侧接受而读侧拒绝。
            for candidate in _iana_timezone_rules():
                if all(
                    value.astimezone(candidate).utcoffset() == value.utcoffset()
                    for value, _ in self._samples
                ):
                    return
        _, first_label = self._samples[0]
        raise ScheduleValidationError(
            f"{first_label} 与其余输入的时区不一致；请先统一时区，不做隐式转换"
        )


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


def _safe_output_zone(
    start_utc: datetime, end_utc: datetime, preferred: tzinfo
) -> tzinfo:
    """优先保持调用方时区；若该表示跨偏移变化会让原生减法失真，改用 UTC。

    Python 对同一 tzinfo 的 aware datetime 按墙钟相减。正常的固定偏移时区与
    无切换区间没有这个问题；但夏令时回拨可能让 start > end，跳变会让
    end - start 与真实 duration_seconds 不一致。输出时间统一落在同一安全
    时区中，使下游不换算 UTC 也能得到正确的顺序与差值。
    """
    local_start = start_utc.astimezone(preferred)
    local_end = end_utc.astimezone(preferred)
    same_offset = local_start.utcoffset() == local_end.utcoffset()
    if (
        same_offset
        and local_start <= local_end
        and local_end - local_start == end_utc - start_utc
    ):
        return preferred
    return timezone.utc


def _normalize_range(
    time_range: TimeRange,
    *,
    label: str,
    context: _TimezoneContext,
) -> _NormalizedRange:
    """校验单个区间并换算为 UTC 时刻；不修改调用方对象。"""
    utc_endpoints: list[datetime] = []
    for field_name in ("start", "end"):
        value: datetime = getattr(time_range, field_name)
        if value.tzinfo is None or value.utcoffset() is None:
            raise ScheduleValidationError(
                f"{label}.{field_name} 必须是带时区的 datetime"
            )
        if value.microsecond != 0:
            raise ScheduleValidationError(
                f"{label}.{field_name} 只支持整秒精度；不接受微秒，也不做静默截断"
            )
        if not 1900 <= value.year <= 2200:
            raise ScheduleValidationError(
                f"{label}.{field_name} 必须在 1900–2200 年范围内"
            )
        context.add(value, label=f"{label}.{field_name}")
        utc_endpoints.append(_to_utc(value))

    start, end = utc_endpoints
    if start >= end:
        raise ScheduleValidationError(f"{label} 的开始时间必须早于结束时间")
    output_zone = time_range.start.tzinfo
    assert output_zone is not None
    return _NormalizedRange(start=start, end=end, zone=output_zone)


def _require_int(name: str, value: int, *, minimum: int) -> int:
    """参数是整数且不低于下界；bool 是 int 的子类，必须单独排除。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScheduleValidationError(f"{name} 必须是整数")
    if value < minimum:
        raise ScheduleValidationError(f"{name} 不能小于 {minimum}")
    return value


def _whole_seconds(delta: timedelta) -> int:
    """把 UTC 整秒差转为整数秒；调用前已保证两端都是整秒时间。"""
    if delta.microseconds != 0:
        raise ScheduleValidationError("内部时间差不是整秒")
    return delta.days * 86400 + delta.seconds


def _buffer_padding(buffer_minutes: int) -> timedelta:
    """统一校验缓冲参数并返回对应时长；极端值在参与任何算术前拒绝。"""
    buffer_minutes = _require_int("buffer_minutes", buffer_minutes, minimum=0)
    if buffer_minutes > MAX_BUFFER_MINUTES:
        raise ScheduleValidationError(
            f"buffer_minutes 不能大于 {MAX_BUFFER_MINUTES}"
        )
    return timedelta(minutes=buffer_minutes)


def _normalize_schedule_items(
    items: list[ScheduleItem],
    *,
    reference_zones: tuple[tzinfo, ...] = (),
    label: str = "items",
    infer_iana_rules: bool = True,
) -> list[_NormalizedRange]:
    """复用同一套校验并返回各自区间；服务写入与纯函数计算共用此入口。"""
    context = _TimezoneContext(reference_zones)
    normalized = [
        _normalize_range(
            item.time_range,
            label=f"{label}[{index}].time_range",
            context=context,
        )
        for index, item in enumerate(items)
    ]
    context.validate(infer_iana_rules=infer_iana_rules)
    return normalized


def validate_schedule_items(items: list[ScheduleItem]) -> None:
    """共享写入门槛：整组日程必须是合法整秒区间，且能被同一时区规则解释。

    服务层与各仓储在事务内复查时共用同一个纯函数，不再反向调用 Service 私有方法。
    """
    _normalize_schedule_items(items, label="schedule", infer_iana_rules=True)


def detect_conflicts(
    items: list[ScheduleItem], *, buffer_minutes: int = 0
) -> list[ConflictResult]:
    """检测两两冲突，同时区分实际重叠与缓冲不足。

    左闭右开；相邻（gap=0）且 buffer_minutes=0 时不算冲突。
    buffer_minutes>0 时，gap < buffer 即判 BUFFER_VIOLATION。
    实际重叠时只产出一条 OVERLAP，不再额外报告缓冲不足。

    first_item_id / second_item_id 取输入列表中的先后顺序；每个无序对只检查一次。
    结果按 (first_item_id, second_item_id) 稳定排序，保证相同输入相同输出。
    本函数只报告事实，不判断优先级，也不决定移动哪一条。
    重复的 item_id 是非法输入，抛 ScheduleConflictError，不把同一条日程当作两条。
    """
    return _detect_conflicts(items, buffer_minutes=buffer_minutes)


def _detect_conflicts(
    items: list[ScheduleItem],
    *,
    buffer_minutes: int,
    reference_zones: tuple[tzinfo, ...] = (),
) -> list[ConflictResult]:
    """冲突检测实现；服务层可带入查询窗口的时区规则作为共同上下文。"""
    _buffer_padding(buffer_minutes)
    required_buffer_seconds = buffer_minutes * 60

    seen_ids: set[str] = set()
    for item in items:
        if item.item_id in seen_ids:
            raise ScheduleConflictError(f"日程 item_id 重复：{item.item_id}")
        seen_ids.add(item.item_id)

    normalized = _normalize_schedule_items(
        items, reference_zones=reference_zones
    )

    conflicts: list[ConflictResult] = []
    for first_index, first in enumerate(items):
        first_range = normalized[first_index]
        for offset, second in enumerate(items[first_index + 1 :], start=first_index + 1):
            second_range = normalized[offset]
            overlap_start = max(first_range.start, second_range.start)
            overlap_end = min(first_range.end, second_range.end)
            if overlap_start < overlap_end:
                overlap_zone = _safe_output_zone(
                    overlap_start, overlap_end, first_range.zone
                )
                conflicts.append(
                    ConflictResult(
                        kind=ConflictKind.OVERLAP,
                        first_item_id=first.item_id,
                        second_item_id=second.item_id,
                        overlap_start=overlap_start.astimezone(overlap_zone),
                        overlap_end=overlap_end.astimezone(overlap_zone),
                        overlap_seconds=_whole_seconds(overlap_end - overlap_start),
                        gap_seconds=0,
                        required_buffer_seconds=required_buffer_seconds,
                        buffer_shortfall_seconds=0,
                    )
                )
                continue

            # 没有实际重叠：此时两段必然有序（可首尾相接），找出真实间隔。
            if first_range.end <= second_range.start:
                gap_start = first_range.end
                gap_end = second_range.start
            else:
                gap_start = second_range.end
                gap_end = first_range.start
            gap_seconds = _whole_seconds(gap_end - gap_start)

            if gap_seconds < required_buffer_seconds:
                gap_zone = _safe_output_zone(gap_start, gap_end, first_range.zone)
                conflicts.append(
                    ConflictResult(
                        kind=ConflictKind.BUFFER_VIOLATION,
                        first_item_id=first.item_id,
                        second_item_id=second.item_id,
                        overlap_seconds=0,
                        gap_start=gap_start.astimezone(gap_zone),
                        gap_end=gap_end.astimezone(gap_zone),
                        gap_seconds=gap_seconds,
                        required_buffer_seconds=required_buffer_seconds,
                        buffer_shortfall_seconds=required_buffer_seconds - gap_seconds,
                    )
                )

    conflicts.sort(key=lambda conflict: (conflict.first_item_id, conflict.second_item_id))
    return conflicts


def find_free_slots(
    busy: list[TimeRange],
    window: TimeRange,
    *,
    min_minutes: int = 30,
    buffer_minutes: int = 0,
) -> list[FreeSlot]:
    """在 window 内找长度 ≥ min_minutes 的空闲区间。

    buffer_minutes 从每个 busy 区间两侧向外扩张后再求补集，返回的空闲区间
    已经预留了缓冲。扩张后的忙区间先裁到窗口内、合并重叠或相接的部分，
    再取补集，因此跨天窗口也按同一连续时间轴处理。

    时长与阈值比较都用真实时间轴上的整数秒；短于阈值即过滤，
    返回的 FreeSlot.duration_seconds 是实际空闲秒数。
    """
    min_minutes = _require_int("min_minutes", min_minutes, minimum=0)
    padding = _buffer_padding(buffer_minutes)

    context = _TimezoneContext()
    normalized_window = _normalize_range(window, label="window", context=context)
    normalized_busy = [
        _normalize_range(busy_range, label=f"busy[{index}]", context=context)
        for index, busy_range in enumerate(busy)
    ]
    context.validate()

    window_start = normalized_window.start
    window_end = normalized_window.end
    output_zone = normalized_window.zone

    clipped: list[tuple[datetime, datetime]] = []
    for busy_range in normalized_busy:
        try:
            expanded_start = busy_range.start - padding
            expanded_end = busy_range.end + padding
        except OverflowError as exc:
            raise ScheduleValidationError("缓冲时间超出可表示的日期范围") from exc
        # 左闭右开：只在窗口边界相接的忙区间不会占用窗口内部。
        if expanded_end <= window_start or expanded_start >= window_end:
            continue
        clipped.append((max(expanded_start, window_start), min(expanded_end, window_end)))

    clipped.sort()
    merged: list[tuple[datetime, datetime]] = []
    for start, end in clipped:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)

    min_seconds = min_minutes * 60
    free_slots: list[FreeSlot] = []

    def append_if_long_enough(start: datetime, end: datetime) -> None:
        duration_seconds = _whole_seconds(end - start)
        if duration_seconds >= min_seconds:
            slot_zone = _safe_output_zone(start, end, output_zone)
            free_slots.append(
                FreeSlot(
                    start=start.astimezone(slot_zone),
                    end=end.astimezone(slot_zone),
                    duration_seconds=duration_seconds,
                )
            )

    cursor = window_start
    for start, end in merged:
        if cursor < start:
            append_if_long_enough(cursor, start)
        cursor = max(cursor, end)
    if cursor < window_end:
        append_if_long_enough(cursor, window_end)

    return free_slots


def suggest_candidate_slots(
    items: list[ScheduleItem],
    window: TimeRange,
    *,
    duration_minutes: int,
    buffer_minutes: int = 0,
    limit: int = 5,
) -> list[FreeSlot]:
    """按时间顺序返回可容纳 duration_minutes 的空闲区间。不做优先级排序。

    duration_minutes 是调用方传入的需求时长（参数，整数分钟，够用）；
    FreeSlot.duration_seconds 是返回的实际空闲时长（结果，用秒，避免截断）。
    两者单位不同是刻意的，不要统一。

    返回的是每个可用空档的完整区间，不会把空档裁剪成恰好 duration_minutes，
    也不按 kind、flexibility 或任何评分排序；所有日程都只作为占用时间参与计算。
    """
    _require_int("duration_minutes", duration_minutes, minimum=1)
    _buffer_padding(buffer_minutes)
    _require_int("limit", limit, minimum=0)

    candidates = find_free_slots(
        [item.time_range for item in items],
        window,
        min_minutes=duration_minutes,
        buffer_minutes=buffer_minutes,
    )
    return candidates[:limit]
