"""课程表确定性校验与展开规则：不读取时钟、不访问存储、不调用模型。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from career.schedule.course_models import (
    CourseDraft,
    CourseEntryDraft,
    PeriodTime,
    WeekPattern,
)

MAX_TEACHING_WEEKS = 60


@dataclass(frozen=True)
class ResolvedCourseEntry:
    entry_id: str
    course_name: str
    weekday: int
    start_time: time
    end_time: time
    location: str
    start_week: int
    end_week: int
    week_pattern: WeekPattern
    specific_weeks: tuple[int, ...]


def parse_clock(value: str) -> time | None:
    text = (value or "").strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None


def format_clock(value: time) -> str:
    return value.strftime("%H:%M")


def valid_weeks(entry: ResolvedCourseEntry) -> list[int]:
    weeks: list[int] = []
    for week in range(entry.start_week, entry.end_week + 1):
        if entry.week_pattern is WeekPattern.ODD and week % 2 == 0:
            continue
        if entry.week_pattern is WeekPattern.EVEN and week % 2 == 1:
            continue
        if entry.week_pattern is WeekPattern.SPECIFIC and week not in entry.specific_weeks:
            continue
        weeks.append(week)
    return weeks


def occurrence_dates(entry: ResolvedCourseEntry, first_week_start: date) -> list[date]:
    result: list[date] = []
    for week in valid_weeks(entry):
        monday = first_week_start + timedelta(days=(week - 1) * 7)
        result.append(monday + timedelta(days=entry.weekday - 1))
    return result


def timezone_or_none(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo((name or "").strip())
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _resolve_period_times(
    period_times: list[PeriodTime], errors: list[str]
) -> dict[int, tuple[time, time]]:
    mapping: dict[int, tuple[time, time]] = {}
    for index, item in enumerate(period_times, start=1):
        start = parse_clock(item.start_time)
        end = parse_clock(item.end_time)
        if start is None or end is None:
            errors.append(f"节次时间第 {index} 项：开始和结束时间都必须为 HH:MM。")
            continue
        if start >= end:
            errors.append(f"节次时间第 {index} 项：结束时间必须晚于开始时间。")
            continue
        if item.period in mapping:
            errors.append(f"节次时间第 {index} 项：第 {item.period} 节重复配置。")
            continue
        mapping[item.period] = (start, end)
    return mapping


def _resolve_entry(
    index: int,
    entry: CourseEntryDraft,
    period_map: dict[int, tuple[time, time]],
    errors: list[str],
) -> ResolvedCourseEntry | None:
    prefix = f"第 {index} 行"
    before = len(errors)
    name = entry.course_name.strip()
    if not name:
        errors.append(f"{prefix}：请填写课程名称。")
    if entry.weekday is None or entry.weekday < 1 or entry.weekday > 7:
        errors.append(f"{prefix}：星期必须是周一至周日之一。")

    explicit_start = entry.start_time.strip()
    explicit_end = entry.end_time.strip()
    start_time: time | None = None
    end_time: time | None = None
    if explicit_start or explicit_end:
        start_time = parse_clock(explicit_start)
        end_time = parse_clock(explicit_end)
        if start_time is None or end_time is None:
            errors.append(f"{prefix}：上课开始和结束时间必须为 HH:MM。")
    elif entry.start_period is not None or entry.end_period is not None:
        if entry.start_period is None or entry.end_period is None:
            errors.append(f"{prefix}：节次必须同时填写开始节次和结束节次。")
        else:
            first = period_map.get(entry.start_period)
            last = period_map.get(entry.end_period)
            if first is None or last is None:
                errors.append(f"{prefix}：所选节次尚未配置实际时间。")
            elif entry.start_period > entry.end_period:
                errors.append(f"{prefix}：结束节次不能早于开始节次。")
            else:
                start_time = first[0]
                end_time = last[1]
    else:
        errors.append(f"{prefix}：请填写上课起止时间，或配置并填写起止节次。")
    if start_time is not None and end_time is not None and start_time >= end_time:
        errors.append(f"{prefix}：结束时间必须晚于开始时间。")

    start_week = entry.start_week
    end_week = entry.end_week
    if start_week is None or end_week is None:
        errors.append(f"{prefix}：请填写起止教学周。")
    elif (
        start_week < 1
        or end_week < 1
        or start_week > MAX_TEACHING_WEEKS
        or end_week > MAX_TEACHING_WEEKS
    ):
        errors.append(f"{prefix}：教学周必须在 1–{MAX_TEACHING_WEEKS} 之间。")
    elif start_week > end_week:
        errors.append(f"{prefix}：结束教学周不能早于开始教学周。")

    pattern = entry.week_pattern
    specific: tuple[int, ...] = ()
    if pattern is None:
        errors.append(f"{prefix}：请选择每周、单周、双周或指定周次。")
    elif pattern is WeekPattern.SPECIFIC:
        normalized = sorted(set(entry.specific_weeks))
        if not normalized:
            errors.append(f"{prefix}：指定周次不能为空，请填写周次。")
        elif any(week < 1 or week > MAX_TEACHING_WEEKS for week in normalized):
            errors.append(f"{prefix}：指定周次必须在 1–{MAX_TEACHING_WEEKS} 之间。")
        elif (
            start_week is not None and end_week is not None
            and 1 <= start_week <= MAX_TEACHING_WEEKS
            and 1 <= end_week <= MAX_TEACHING_WEEKS
        ):
            outside = [week for week in normalized if week < start_week or week > end_week]
            if outside:
                errors.append(f"{prefix}：指定周次必须位于起止教学周范围内。")
        specific = tuple(normalized)

    if len(errors) != before:
        return None
    assert start_time is not None and end_time is not None
    assert start_week is not None and end_week is not None and entry.weekday is not None
    assert pattern is not None
    resolved = ResolvedCourseEntry(
        entry_id=entry.entry_id,
        course_name=name,
        weekday=entry.weekday,
        start_time=start_time,
        end_time=end_time,
        location=entry.location.strip(),
        start_week=start_week,
        end_week=end_week,
        week_pattern=pattern,
        specific_weeks=specific,
    )
    if not valid_weeks(resolved):
        errors.append(f"{prefix}：所选单双周或指定周次没有实际上课周，请调整周次。")
        return None
    return resolved


def validate_course_draft(
    draft: CourseDraft,
) -> tuple[list[ResolvedCourseEntry], list[str]]:
    """校验整份草稿；错误以用户可读句子返回，不抛出内部枚举。"""
    errors: list[str] = []
    if not draft.term_name.strip():
        errors.append("请填写学期名称。")
    if draft.first_week_start is None:
        errors.append("请填写第一教学周起始日期。")
    elif draft.first_week_start.weekday() != 0:
        errors.append("第一教学周起始日期必须为周一。")
    zone = timezone_or_none(draft.timezone)
    if zone is None:
        errors.append("时区无效，请使用如 Asia/Shanghai 的时区名称。")
    if not draft.entries:
        errors.append("课程表至少需要一门课程。")
    period_map = _resolve_period_times(draft.period_times, errors)
    resolved: list[ResolvedCourseEntry] = []
    for index, entry in enumerate(draft.entries, start=1):
        item = _resolve_entry(index, entry, period_map, errors)
        if item is not None:
            resolved.append(item)
    return resolved, errors


__all__ = [
    "MAX_TEACHING_WEEKS",
    "ResolvedCourseEntry",
    "format_clock",
    "occurrence_dates",
    "parse_clock",
    "timezone_or_none",
    "valid_weeks",
    "validate_course_draft",
]