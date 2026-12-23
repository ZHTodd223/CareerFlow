"""课程表导入应用服务：草稿、人工核验、事务确认与移除。"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
import uuid
from zoneinfo import ZoneInfo

from career.schedule.course_models import (
    CourseConfirmationRequiredError,
    CourseDraft,
    CourseDraftExpiredError,
    CourseDraftInvalidError,
    CourseDraftPatch,
    CourseDraftStatus,
    CourseEntryDraft,
    CourseError,
    CourseFileError,
    CourseNotFoundError,
    CourseRevisionConflictError,
    CourseSource,
    CourseTable,
    PeriodTime,
    WeekPattern,
)
from career.schedule.course_parser import (
    ParsedCourseFile,
    build_template_csv,
    build_template_xlsx,
    parse_course_file,
)
from career.schedule.course_repository import (
    MemoryCourseStore,
    MySQLCourseStore,
    OwnedCourseSchedule,
)
from career.schedule.course_rules import (
    ResolvedCourseEntry,
    format_clock,
    occurrence_dates,
    timezone_or_none,
    validate_course_draft,
)
from career.schedule.models import (
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)
from career.schedule.repository import ScheduleRepository

DRAFT_TTL = timedelta(hours=24)
MAX_COURSE_OCCURRENCES = 5000


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _entry_from_resolved(entry: ResolvedCourseEntry) -> CourseEntryDraft:
    return CourseEntryDraft(
        entry_id=entry.entry_id,
        course_name=entry.course_name,
        weekday=entry.weekday,
        start_time=format_clock(entry.start_time),
        end_time=format_clock(entry.end_time),
        location=entry.location,
        start_week=entry.start_week,
        end_week=entry.end_week,
        week_pattern=entry.week_pattern,
        specific_weeks=list(entry.specific_weeks),
    )


def _pattern_label(entry: ResolvedCourseEntry) -> str:
    if entry.week_pattern is WeekPattern.ALL:
        return "每周"
    if entry.week_pattern is WeekPattern.ODD:
        return "单周"
    if entry.week_pattern is WeekPattern.EVEN:
        return "双周"
    return "指定周次 " + ",".join(str(week) for week in entry.specific_weeks)


class CourseScheduleService:
    def __init__(
        self,
        store: MemoryCourseStore | MySQLCourseStore,
        schedules: ScheduleRepository,
        *,
        clock: Callable[[], datetime] | None = None,
        screenshot_recognizer=None,
    ) -> None:
        self._store = store
        self._schedules = schedules
        self._clock = clock or _utc_now
        self._screenshot_recognizer = screenshot_recognizer

    @property
    def backend(self) -> str:
        return self._store.backend

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("课程服务时钟必须返回带时区时间")
        return now

    def _view(self, draft: CourseDraft) -> CourseDraft:
        view = draft.model_copy(deep=True)
        _, errors = validate_course_draft(view)
        if view.status is CourseDraftStatus.ACTIVE and view.is_expired(self._now()):
            errors.insert(0, "导入草稿已过期，请重新开始导入。")
        view.validation_errors = errors
        return view

    def _apply_replacement_context(self, draft: CourseDraft, *, replace_table_id: str | None = None) -> CourseDraft:
        current = self._store.get_table()
        if replace_table_id is not None:
            if current is None or current.table_id != replace_table_id:
                raise CourseNotFoundError("待替换的课程表不存在或已变化，请刷新页面")
        if current is not None:
            draft.replace_table_id = current.table_id
            draft.base_table_revision = current.revision
        return draft

    def create_from_file(
        self, file_name: str, data: bytes, *, replace_table_id: str | None = None
    ) -> CourseDraft:
        parsed = parse_course_file(file_name, data)
        now = self._now()
        suffix = (file_name.rsplit(".", 1)[-1] if "." in file_name else "").lower()
        draft = CourseDraft(
            source=CourseSource.XLSX if suffix == "xlsx" else CourseSource.CSV,
            file_name=file_name[:255],
            term_name=parsed.term_name,
            first_week_start=parsed.first_week_start,
            timezone=parsed.timezone or "Asia/Shanghai",
            period_times=parsed.period_times,
            entries=parsed.entries,
            parse_messages=parsed.messages,
            created_at=now,
            updated_at=now,
            expires_at=now + DRAFT_TTL,
        )
        draft = self._apply_replacement_context(draft, replace_table_id=replace_table_id)
        saved = self._store.add_draft(draft)
        return self._view(saved)

    def create_manual(
        self,
        *,
        term_name: str = "",
        first_week_start: date | None = None,
        timezone_name: str = "Asia/Shanghai",
        period_times: list[PeriodTime] | None = None,
        entries: list[CourseEntryDraft] | None = None,
        replace_table_id: str | None = None,
    ) -> CourseDraft:
        now = self._now()
        draft = CourseDraft(
            source=CourseSource.MANUAL,
            term_name=term_name,
            first_week_start=first_week_start,
            timezone=timezone_name or "Asia/Shanghai",
            period_times=list(period_times or []),
            entries=list(entries or []),
            created_at=now,
            updated_at=now,
            expires_at=now + DRAFT_TTL,
        )
        draft = self._apply_replacement_context(draft, replace_table_id=replace_table_id)
        return self._view(self._store.add_draft(draft))

    def create_from_screenshot(
        self, file_name: str, data: bytes, *, consented: bool, replace_table_id: str | None = None
    ) -> CourseDraft:
        if self._screenshot_recognizer is None:
            from career.schedule.vision import ScreenshotCourseRecognizer

            self._screenshot_recognizer = ScreenshotCourseRecognizer()
        parsed: ParsedCourseFile = self._screenshot_recognizer.recognize(
            file_name, data, consented=consented
        )
        now = self._now()
        draft = CourseDraft(
            source=CourseSource.SCREENSHOT,
            file_name=file_name[:255],
            term_name=parsed.term_name,
            first_week_start=parsed.first_week_start,
            timezone=parsed.timezone or "Asia/Shanghai",
            period_times=parsed.period_times,
            entries=parsed.entries,
            parse_messages=parsed.messages,
            created_at=now,
            updated_at=now,
            expires_at=now + DRAFT_TTL,
        )
        draft = self._apply_replacement_context(draft, replace_table_id=replace_table_id)
        return self._view(self._store.add_draft(draft))

    def get_draft(self, draft_id: str) -> CourseDraft:
        draft = self._store.get_draft(draft_id)
        if draft is None:
            raise CourseNotFoundError("课程导入草稿不存在")
        return self._view(draft)

    def update_draft(self, draft_id: str, patch: CourseDraftPatch, *, expected_revision: int) -> CourseDraft:
        current = self._store.get_draft(draft_id)
        if current is None:
            raise CourseNotFoundError("课程导入草稿不存在")
        if current.status is not CourseDraftStatus.ACTIVE:
            raise CourseRevisionConflictError("当前草稿状态不可修改，请重新开始导入")
        if current.revision != expected_revision:
            raise CourseRevisionConflictError("草稿已被更新，请刷新后重新核验")
        if current.is_expired(self._now()):
            raise CourseDraftExpiredError("导入草稿已过期，请重新导入课程表")
        updates = patch.model_dump(exclude_unset=True)
        for nullable_list_field in ("entries", "period_times"):
            if nullable_list_field in updates and updates[nullable_list_field] is None:
                updates.pop(nullable_list_field)
        if "term_name" in updates and updates["term_name"] is None:
            updates["term_name"] = ""
        if "timezone" in updates:
            updates["timezone"] = updates["timezone"] or ""
        updated = CourseDraft.model_validate({**current.model_dump(), **updates})
        updated.updated_at = self._now()
        saved = self._store.update_draft(updated, expected_revision=expected_revision)
        return self._view(saved)

    def cancel_draft(self, draft_id: str, *, expected_revision: int) -> CourseDraft:
        saved = self._store.cancel_draft(draft_id, expected_revision=expected_revision)
        return self._view(saved)

    def confirm_draft(self, draft_id: str, *, expected_revision: int, acknowledged: bool) -> tuple[CourseTable, bool]:
        if acknowledged is not True:
            raise CourseConfirmationRequiredError("必须由用户明确确认课程表后才会写入正式日程。")
        current = self._store.get_draft(draft_id)
        if current is None:
            raise CourseNotFoundError("课程导入草稿不存在")
        if current.status is CourseDraftStatus.CONFIRMED:
            if current.revision != expected_revision:
                raise CourseRevisionConflictError("草稿已确认，确认版本不一致")
            existing = self._store.get_table()
            if existing is None or existing.table_id != current.confirmed_table_id:
                raise CourseNotFoundError("已确认的课程表已被移除，不能重复恢复")
            confirmed_revision = (
                current.confirmed_table_revision
                if current.confirmed_table_revision is not None
                else (1 if existing.revision == 1 else None)
            )
            if confirmed_revision is None or existing.revision != confirmed_revision:
                raise CourseRevisionConflictError("该草稿确认的课程表版本已被后续替换，不能重复确认新版本；请刷新查看当前课程表。")
            return existing, False
        if current.status is CourseDraftStatus.CANCELLED:
            raise CourseError("已取消的导入不能确认，请重新开始导入")
        now = self._now()
        if current.is_expired(now):
            raise CourseDraftExpiredError("导入草稿已过期，请重新导入课程表")
        if current.revision != expected_revision:
            raise CourseRevisionConflictError("草稿已被更新，请刷新后重新核验")
        resolved, errors = validate_course_draft(current)
        if errors:
            raise CourseDraftInvalidError(errors)
        normalized = current.model_copy(deep=True)
        normalized.entries = [_entry_from_resolved(entry) for entry in resolved]
        normalized.validation_errors = []
        normalized.updated_at = now
        schedules = self._build_schedules(normalized, resolved, now)
        existing = self._store.get_table()
        if current.replace_table_id:
            if existing is None or existing.table_id != current.replace_table_id:
                raise CourseNotFoundError("待替换的课程表已不存在，请重新开始导入")
            if current.base_table_revision != existing.revision:
                raise CourseRevisionConflictError("现行课程表已发生变化，请重新开始导入")
            table_id = existing.table_id
            revision = existing.revision + 1
            created_at = existing.created_at
        else:
            # 无替换目标时由仓储在写锁内再次判断：若已有课程表则拒绝全新导入；
            # 若是本页并发重复确认，已确认状态会按 confirmed_table_revision 幂等返回。
            table_id = str(uuid.uuid4())
            revision = 1
            created_at = now
        table = CourseTable(
            table_id=table_id,
            revision=revision,
            term_name=normalized.term_name.strip(),
            first_week_start=normalized.first_week_start,  # type: ignore[arg-type]
            timezone=normalized.timezone,
            period_times=normalized.period_times,
            entries=normalized.entries,
            schedule_item_count=len(schedules),
            created_at=created_at,
            updated_at=now,
        )
        return self._confirm_with_deadlock_retry(
            draft_id,
            expected_revision=expected_revision,
            normalized_draft=normalized,
            table=table,
            schedules=schedules,
            now=now,
        )

    def _confirm_with_deadlock_retry(self, draft_id: str, **kwargs):
        """MySQL 并发事务可能被选作死锁牺牲者；回滚后重试一次以返回最新业务冲突。"""
        from career.db.errors import RepositoryUnavailableError

        try:
            return self._store.confirm_draft(draft_id, **kwargs)
        except RepositoryUnavailableError:
            if self._store.backend != "mysql":
                raise
            # 第一次事务已完整回滚。重新进入写锁后再读取草稿/课程表，不沿用旧版本判断。
            return self._store.confirm_draft(draft_id, **kwargs)

    def _build_schedules(
        self, draft: CourseDraft, resolved: list[ResolvedCourseEntry], now: datetime
    ) -> list[OwnedCourseSchedule]:
        assert draft.first_week_start is not None
        zone = timezone_or_none(draft.timezone)
        if zone is None:
            raise CourseDraftInvalidError(["时区无效，请使用如 Asia/Shanghai 的时区名称。"])
        total = sum(len(occurrence_dates(entry, draft.first_week_start)) for entry in resolved)
        if total <= 0:
            raise CourseDraftInvalidError(["课程表没有生成任何上课日程。"])
        if total > MAX_COURSE_OCCURRENCES:
            raise CourseDraftInvalidError([f"生成的上课日程超过 {MAX_COURSE_OCCURRENCES} 条，请减少周次或课程行。"])
        result: list[OwnedCourseSchedule] = []
        for entry in resolved:
            for occurrence in occurrence_dates(entry, draft.first_week_start):
                start = datetime.combine(occurrence, entry.start_time, tzinfo=zone)
                end = datetime.combine(occurrence, entry.end_time, tzinfo=zone)
                note = f"课程表：{draft.term_name}；{_pattern_label(entry)}；第 {entry.start_week}-{entry.end_week} 教学周"
                item = ScheduleItem(
                    item_id=str(uuid.uuid4()),
                    title=entry.course_name,
                    kind=ScheduleKind.COURSE,
                    flexibility=ScheduleFlexibility.FIXED,
                    time_range=TimeRange(start=start, end=end),
                    location=entry.location,
                    note=note[:1000],
                    created_at=now,
                    updated_at=now,
                )
                result.append(OwnedCourseSchedule(item=item, entry_id=entry.entry_id, occurrence_date=occurrence))
        result.sort(key=lambda owned: (owned.item.time_range.start, owned.item.title, owned.entry_id))
        return result

    def table(self) -> CourseTable | None:
        return self._store.get_table()

    def list_tables(self) -> list[CourseTable]:
        return self._store.list_tables()

    def remove_table(self, table_id: str, *, expected_revision: int, acknowledged: bool) -> bool:
        if acknowledged is not True:
            raise CourseConfirmationRequiredError("必须由用户明确确认后才会移除课程表。")
        if (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or expected_revision < 1
        ):
            raise CourseRevisionConflictError("课程表修订号无效，请刷新后重试。")
        return self._store.delete_table(table_id, expected_revision=expected_revision)

    def owns_schedule(self, item_id: str) -> bool:
        return self._store.owns_schedule(item_id)

    def vision_capability(self):
        if self._screenshot_recognizer is None:
            from career.schedule.vision import ScreenshotCourseRecognizer

            self._screenshot_recognizer = ScreenshotCourseRecognizer()
        capability = getattr(self._screenshot_recognizer, "capability", None)
        if callable(capability):
            return capability()
        from career.schedule.vision import VisionCapability

        return VisionCapability(True, True, "已配置测试用视觉识别服务。")

    @staticmethod
    def template_xlsx() -> bytes:
        return build_template_xlsx()

    @staticmethod
    def template_csv() -> bytes:
        return build_template_csv()


def build_course_schedule_service(
    *,
    storage_backend: str | None = None,
    mysql_config=None,
    clock: Callable[[], datetime] | None = None,
    screenshot_recognizer=None,
) -> tuple[CourseScheduleService, ScheduleRepository]:
    """与 ScheduleService 共用同一仓储实例，保证课程确认后所有读写入口可见。"""
    from career.business_services import (
        _current_settings,
        _normalize_storage_backend,
        mysql_config_from_settings,
    )

    raw = _current_settings().careerflow_storage_backend if storage_backend is None else storage_backend
    backend = _normalize_storage_backend(raw)
    if backend == "memory":
        from career.schedule.repository import MemoryScheduleRepository

        schedules = MemoryScheduleRepository()
        store = MemoryCourseStore(schedules)
    else:
        from career.db.session import MySQLDatabase

        if mysql_config is None:
            mysql_config = mysql_config_from_settings(_current_settings())
        database = MySQLDatabase(mysql_config)
        from career.schedule.mysql_repository import MySQLScheduleRepository

        schedules = MySQLScheduleRepository(database)
        store = MySQLCourseStore(database)
    return (
        CourseScheduleService(store, schedules, clock=clock, screenshot_recognizer=screenshot_recognizer),
        schedules,
    )


__all__ = ["CourseScheduleService", "DRAFT_TTL", "build_course_schedule_service"]