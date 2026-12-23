"""P6-C8 求职工作台只读聚合服务。

只复用现有业务服务与仓储：投递服务、收藏服务、只读提醒服务、智能日程
统一仓储、日程工作区的招聘事件状态规则。服务不写任何业务数据、不创建
后台任务、不调用模型、不访问 IMAP 或招聘数据源。

每个独立数据域分别捕获读取异常：一个域不可用时返回 available=False 与
说明，不影响其他域；真实零记录仍是 available=True 的 0，而不是错误状态。
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import logging
from typing import Callable
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from career.business_services import FavoriteService
from career.dashboard.models import (
    DashboardMetric,
    DashboardOverview,
    DashboardPending,
    DashboardPendingItem,
    DashboardPendingSource,
    DashboardProgress,
    DashboardProgressSegment,
    DashboardSchedule,
    DashboardScheduleItem,
)
from career.db.models import Application, ApplicationStatus
from career.db.service import ApplicationService
from career.mail.events import JobMailEvent, MailEventType
from career.reminders.models import ReminderGroup, ReminderItem, ReminderKind
from career.reminders.service import DEFAULT_WINDOW_HOURS, ReminderService
from career.schedule.models import ScheduleItem, TimeRange
from career.schedule.service import ScheduleService
from career.schedule.workspace_service import (
    MailEventCategory,
    MailEventDispositionView,
    ScheduleRequestError,
    ScheduleWorkspaceService,
)

log = logging.getLogger("careerflow")

APPLICATION_SCAN_LIMIT = 500
FAVORITE_SCAN_LIMIT = 500
SCHEDULE_SCAN_LIMIT = 500
MAIL_EVENT_SCAN_LIMIT = 200
REMINDER_WINDOW_HOURS = DEFAULT_WINDOW_HOURS

APPLICATION_STATUS_LABELS: dict[ApplicationStatus, str] = {
    ApplicationStatus.DRAFT: "待投递",
    ApplicationStatus.SUBMITTED: "已投递",
    ApplicationStatus.INTERVIEWING: "面试中",
    ApplicationStatus.OFFERED: "已获 Offer",
    ApplicationStatus.REJECTED: "已拒绝",
    ApplicationStatus.CANCELLED: "已撤回",
}

PENDING_SOURCE_LABELS: dict[str, str] = {
    ReminderKind.UPCOMING_INTERVIEW.value: "即将开始的面试或笔试",
    ReminderKind.PENDING_APPROVAL.value: "等待人工审批的模拟投递",
    ReminderKind.PLANNING_CONFIRMATION.value: "等待确认的日程规划",
    ReminderKind.RECRUITER_REPLY.value: "等待招聘方回复的规划任务",
    ReminderKind.PLANNING_MANUAL.value: "需要人工介入的异常工作流",
    "mail_event": "待核对的招聘事件",
}

MAIL_EVENT_TYPE_LABELS: dict[MailEventType, str] = {
    MailEventType.INTERVIEW: "面试邀请",
    MailEventType.WRITTEN_TEST: "笔试通知",
    MailEventType.DEADLINE: "申请截止",
    MailEventType.RESCHEDULE: "改期通知",
    MailEventType.CANCELLATION: "取消通知",
    MailEventType.UNKNOWN: "招聘事件",
}

MAIL_EVENT_PENDING_CATEGORIES = (
    MailEventCategory.NEEDS_REVIEW,
    MailEventCategory.READY_TO_PLAN,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_message(value: object, limit: int = 800) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _log_failure(context: str, exc: Exception) -> None:
    """详细异常只写服务端日志；浏览器只收到安全的通用提示。"""
    log.warning("Dashboard %s failed: %s", context, exc, exc_info=True)


def _business_subject(company: str, position: str) -> str:
    return " · ".join(part.strip() for part in (company, position) if part and part.strip())


def _day_label(local_date: date, today: date) -> str:
    delta = (local_date - today).days
    if delta == 0:
        return "今天"
    if delta == 1:
        return "明天"
    if local_date.year == today.year:
        return f"{local_date.month}月{local_date.day}日"
    return f"{local_date.year}年{local_date.month}月{local_date.day}日"


def _time_point_label(value: datetime, now: datetime, zone: ZoneInfo) -> str:
    local_value = value.astimezone(zone)
    local_now = now.astimezone(zone)
    return f"{_day_label(local_value.date(), local_now.date())} {local_value.strftime('%H:%M')}"


def _time_range_label(
    start: datetime | None, end: datetime | None, now: datetime, zone: ZoneInfo
) -> str:
    if start is None:
        return ""
    local_start = start.astimezone(zone)
    local_today = now.astimezone(zone).date()
    if end is None:
        return f"{_day_label(local_start.date(), local_today)} {local_start.strftime('%H:%M')}"
    local_end = end.astimezone(zone)
    if local_start.date() == local_end.date():
        return (
            f"{_day_label(local_start.date(), local_today)} "
            f"{local_start.strftime('%H:%M')}–{local_end.strftime('%H:%M')}"
        )
    return (
        f"{_day_label(local_start.date(), local_today)} {local_start.strftime('%H:%M')}–"
        f"{_day_label(local_end.date(), local_today)} {local_end.strftime('%H:%M')}"
    )


def _applications_limit_note() -> str:
    return (
        f"投递记录超过 {APPLICATION_SCAN_LIMIT} 条：统计与进度仅基于最近更新的 "
        f"{APPLICATION_SCAN_LIMIT} 条记录，未包含更早的记录，数量可能不完整。"
    )


def _target(path: str, **params: str) -> str:
    """只把服务端可信记录 ID 放进站内路由，不携带完整业务对象。"""
    return f"{path}?{urlencode({key: value for key, value in params.items() if value})}"


@dataclass(frozen=True)
class _ApplicationsRead:
    available: bool
    message: str = ""
    total: int | None = None
    submitted: int | None = None
    draft: int | None = None
    interviewing: int | None = None
    counts: dict[str, int] | None = None
    truncated: bool = False
    by_id: dict[str, Application] | None = None


@dataclass(frozen=True)
class _FavoritesRead:
    available: bool
    message: str = ""
    count: int | None = None
    truncated: bool = False


class DashboardWorkspaceService:
    """求职工作台只读聚合。依赖与页面/服务一致，读取失败按区域隔离。"""

    def __init__(
        self,
        *,
        applications: ApplicationService,
        favorites: FavoriteService,
        reminders: ReminderService,
        schedule_service: ScheduleService,
        schedule_workspace: ScheduleWorkspaceService,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._applications = applications
        self._favorites = favorites
        self._reminders = reminders
        self._schedule = schedule_service
        self._schedule_workspace = schedule_workspace
        self._clock = clock or _utc_now

    # ---------- 入口 ----------

    def overview(
        self, *, month: str | None = None, tz: str = "Asia/Shanghai"
    ) -> DashboardOverview:
        """读取一次工作台快照；参数错误抛领域异常，各数据域读取失败降级为块级状态。"""
        zone = self._zone(tz)
        now = self._now_utc()
        month_key, range_start, range_end = self._month_window(month, zone, now)
        warnings: list[str] = []

        applications = self._read_applications(warnings)
        favorites = self._read_favorites(warnings)
        pending = self._read_pending(now, zone, warnings, applications.by_id or {})
        schedule = self._read_schedule(
            month_key, zone, range_start, range_end, warnings
        )

        metrics = [
            self._applications_metric(applications),
            self._interviewing_metric(applications),
            self._favorites_metric(favorites),
            self._pending_metric(pending),
        ]
        progress = self._progress(applications)
        return DashboardOverview(
            generated_at=now,
            timezone=tz,
            month=month_key,
            metrics=metrics,
            pending=pending,
            schedule=schedule,
            progress=progress,
            warnings=_dedupe(warnings),
        )

    # ---------- 参数/时区 ----------

    def _now_utc(self) -> datetime:
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ScheduleRequestError("工作台服务时钟必须返回带时区时间。")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _zone(tz: str) -> ZoneInfo:
        if not isinstance(tz, str) or not tz.strip() or len(tz) > 64:
            raise ScheduleRequestError("时区名称无效，请使用如 Asia/Shanghai。")
        try:
            return ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ScheduleRequestError("时区名称无效，请使用如 Asia/Shanghai。") from exc

    @staticmethod
    def _month_window(
        month: str | None, zone: ZoneInfo, now: datetime
    ) -> tuple[str, datetime, datetime]:
        if month is None:
            month = now.astimezone(zone).strftime("%Y-%m")
        if not isinstance(month, str) or len(month) != 7 or month[4] != "-":
            raise ScheduleRequestError("月份格式必须为 YYYY-MM。")
        try:
            year = int(month[:4])
            month_number = int(month[5:])
            if year < 1900 or year > 2199 or month_number < 1 or month_number > 12:
                raise ValueError("月份超出范围")
        except ValueError as exc:
            raise ScheduleRequestError("月份格式必须为 YYYY-MM，且年份需在 1900–2199 之间。") from exc

        first_day = date(year, month_number, 1)
        last_day = date(year, month_number, calendar.monthrange(year, month_number)[1])
        grid_start = first_day - timedelta(days=first_day.weekday())
        grid_end = last_day + timedelta(days=6 - last_day.weekday()) + timedelta(days=1)
        start = datetime.combine(grid_start, time.min, tzinfo=zone)
        end = datetime.combine(grid_end, time.min, tzinfo=zone)
        return month, start, end

    # ---------- 投递统计/进度 ----------

    def _read_applications(self, warnings: list[str]) -> _ApplicationsRead:
        try:
            rows = self._applications.list_by_user(
                limit=APPLICATION_SCAN_LIMIT + 1, offset=0
            )
            truncated = len(rows) > APPLICATION_SCAN_LIMIT
            rows = rows[:APPLICATION_SCAN_LIMIT]
            counts = {status.value: 0 for status in ApplicationStatus}
            for application in rows:
                counts[application.status.value] += 1
            submitted = self._submitted_count(rows)
            if truncated:
                warnings.append(_applications_limit_note())
            return _ApplicationsRead(
                available=True,
                total=len(rows),
                submitted=submitted,
                draft=counts[ApplicationStatus.DRAFT.value],
                interviewing=counts[ApplicationStatus.INTERVIEWING.value],
                counts=counts,
                truncated=truncated,
                by_id={item.application_id: item for item in rows},
            )
        except Exception as exc:
            _log_failure("applications read", exc)
            return _ApplicationsRead(
                available=False,
                message="投递数据暂不可用，请稍后重试。",
            )

    def _submitted_count(self, rows: list[Application]) -> int:
        """累计投递口径：曾进入 submitted 状态；本地待投递草稿不计入。"""
        by_id = self._applications.list_status_events_for_applications(
            [item.application_id for item in rows]
        )
        definite_submitted = {
            ApplicationStatus.SUBMITTED,
            ApplicationStatus.INTERVIEWING,
            ApplicationStatus.OFFERED,
            ApplicationStatus.REJECTED,
        }
        count = 0
        for application in rows:
            if application.status in definite_submitted:
                count += 1
                continue
            if application.status is ApplicationStatus.CANCELLED and any(
                event.to_status is ApplicationStatus.SUBMITTED
                for event in by_id.get(application.application_id, [])
            ):
                count += 1
        return count

    @staticmethod
    def _applications_metric(data: _ApplicationsRead) -> DashboardMetric:
        if not data.available:
            return DashboardMetric(
                id="applications",
                label="累计投递",
                value=None,
                description="投递统计暂不可用",
                available=False,
            )
        return DashboardMetric(
            id="applications",
            label="累计投递",
            value=data.submitted,
            description=f"仅统计已提交记录 · 本地待投递草稿 {data.draft} 条",
            available=True,
            incomplete=data.truncated,
        )

    @staticmethod
    def _interviewing_metric(data: _ApplicationsRead) -> DashboardMetric:
        if not data.available:
            return DashboardMetric(
                id="interviewing",
                label="面试中",
                value=None,
                description="投递统计暂不可用",
                available=False,
            )
        return DashboardMetric(
            id="interviewing",
            label="面试中",
            value=data.interviewing,
            description="当前投递状态 · 非面试日程数量",
            available=True,
            incomplete=data.truncated,
        )

    @staticmethod
    def _progress(data: _ApplicationsRead) -> DashboardProgress:
        if not data.available or data.counts is None or data.total is None:
            return DashboardProgress(
                available=False,
                message=_safe_message(data.message or "投递统计暂不可用。", 400),
            )
        return DashboardProgress(
            available=True,
            truncated=data.truncated,
            message=_applications_limit_note() if data.truncated else "",
            total=data.total,
            segments=[
                DashboardProgressSegment(
                    status=status,
                    label=APPLICATION_STATUS_LABELS[status],
                    count=data.counts.get(status.value, 0),
                )
                for status in ApplicationStatus
            ],
        )

    # ---------- 收藏 ----------

    def _read_favorites(self, warnings: list[str]) -> _FavoritesRead:
        try:
            rows = self._favorites.list_by_user(limit=FAVORITE_SCAN_LIMIT + 1)
            truncated = len(rows) > FAVORITE_SCAN_LIMIT
            if truncated:
                warnings.append(
                    f"收藏岗位超过 {FAVORITE_SCAN_LIMIT} 个：仅统计最近 "
                    f"{FAVORITE_SCAN_LIMIT} 个收藏，未包含更早的收藏。"
                )
            return _FavoritesRead(
                available=True,
                count=min(len(rows), FAVORITE_SCAN_LIMIT),
                truncated=truncated,
            )
        except Exception as exc:
            _log_failure("favorites read", exc)
            return _FavoritesRead(
                available=False,
                message="收藏数据暂不可用，请稍后重试。",
            )

    @staticmethod
    def _favorites_metric(data: _FavoritesRead) -> DashboardMetric:
        if not data.available:
            return DashboardMetric(
                id="favorites",
                label="收藏岗位",
                value=None,
                description="收藏统计暂不可用",
                available=False,
            )
        return DashboardMetric(
            id="favorites",
            label="收藏岗位",
            value=data.count,
            description="已收藏的目标岗位",
            available=True,
            incomplete=data.truncated,
        )

    # ---------- 待办 ----------

    def _read_pending(
        self,
        now: datetime,
        zone: ZoneInfo,
        warnings: list[str],
        applications_by_id: dict[str, Application],
    ) -> DashboardPending:
        sources: list[DashboardPendingSource] = []
        items: list[DashboardPendingItem] = []
        seen_business_keys: set[tuple[str, str]] = set()

        try:
            summary = self._reminders.summarize(window_hours=REMINDER_WINDOW_HOURS)
        except Exception as exc:
            _log_failure("reminders summary read", exc)
            message = "待办提醒暂不可用，请稍后重试。"
            for kind in ReminderKind:
                sources.append(
                    DashboardPendingSource(
                        kind=kind.value,
                        label=PENDING_SOURCE_LABELS[kind.value],
                        available=False,
                        message=message,
                    )
                )
        else:
            for group in summary.groups:
                source_kind = group.kind.value
                label = PENDING_SOURCE_LABELS.get(source_kind, source_kind)
                sources.append(
                    DashboardPendingSource(
                        kind=source_kind,
                        label=label,
                        available=group.available,
                        message=_safe_message(group.message, 600) if group.message else "",
                        count=group.count,
                        incomplete=group.truncated,
                    )
                )
                for reminder in group.items:
                    item = self._reminder_pending_item(
                        reminder, zone, now, applications_by_id
                    )
                    if item is None:
                        continue
                    business_key = self._business_key(item)
                    if business_key in seen_business_keys:
                        continue
                    seen_business_keys.add(business_key)
                    items.append(item)
                self._collect_reminder_warning(label, group, warnings)

        mail_source, mail_items = self._read_mail_event_pending(now, zone, warnings)
        sources.append(mail_source)
        for item in mail_items:
            business_key = self._business_key(item)
            if business_key in seen_business_keys:
                continue
            seen_business_keys.add(business_key)
            items.append(item)

        priority = {
            "upcoming_interview": 0,
            "pending_approval": 1,
            "planning_confirmation": 2,
            "mail_event": 3,
            "planning_manual": 4,
            "recruiter_reply": 5,
        }
        items.sort(
            key=lambda item: (
                item.due_at.astimezone(timezone.utc) if item.due_at else datetime.max.replace(tzinfo=timezone.utc),
                priority.get(item.kind, 99),
                item.id,
            )
        )

        unavailable = [source for source in sources if not source.available]
        available = not unavailable
        incomplete = any(source.incomplete for source in sources)
        if unavailable:
            message = _safe_message(
                "部分待办数据源暂不可用：" + "；".join(
                    f"{source.label}：{source.message or '读取失败'}" for source in unavailable
                )
            )
        elif incomplete:
            details = "；".join(
                f"{source.label}：{source.message}"
                for source in sources
                if source.incomplete and source.message
            )
            message = _safe_message(
                "待办数量可能不完整：" + (details or "部分来源达到读取上限。"), 800
            )
        elif items:
            message = "汇总当前业务状态中的只读待办，不执行审批、登记或回复。"
        else:
            message = "当前没有需要处理的待办。"
        return DashboardPending(
            available=available,
            message=message,
            items=items,
            sources=sources,
            incomplete=incomplete,
        )

    @staticmethod
    def _collect_reminder_warning(
        label: str, group: ReminderGroup, warnings: list[str]
    ) -> None:
        message = group.message or ""
        if not group.available or any(
            marker in message
            for marker in ("可能不完整", "未计入", "只扫描了", "读取进度失败")
        ):
            warnings.append(_safe_message(f"{label}：{message}", 600))

    def _reminder_pending_item(
        self,
        reminder: ReminderItem,
        zone: ZoneInfo,
        now: datetime,
        applications_by_id: dict[str, Application],
    ) -> DashboardPendingItem | None:
        kind = reminder.kind.value
        reference = reminder.reference_id.strip()
        if not reference:
            return None

        business_name = reminder.business_name.strip()
        task_label = reminder.task_label.strip()
        action = reminder.action_hint.strip()
        event_time_text = _time_range_label(
            reminder.due_at, reminder.ends_at, now, zone
        )

        if reminder.kind is ReminderKind.UPCOMING_INTERVIEW:
            target = _target("/schedule", item_id=reference)
            if reminder.due_at is not None:
                target = _target(
                    "/schedule",
                    item_id=reference,
                    date=reminder.due_at.astimezone(zone).date().isoformat(),
                )
            presentation = ("即将开始", "brand", "interview", "teal")
            label = task_label or "近期安排"
            title = (
                f"即将开始的{label}：{business_name}"
                if business_name
                else f"即将开始的{label}"
            )
            detail_parts = [event_time_text] if event_time_text else []
            if reminder.location.strip():
                detail_parts.append(reminder.location.strip())
            detail_parts.append(action or "请提前准备并按时参加。")
            detail = " · ".join(detail_parts)
        elif reminder.kind is ReminderKind.PENDING_APPROVAL:
            target = _target("/applications", approval_task_id=reference)
            presentation = ("待审批", "amber", "clipboard", "amber")
            application = applications_by_id.get(reminder.application_id)
            subject = (
                _business_subject(application.job.company, application.job.title)
                if application is not None
                else ""
            )
            title = (
                f"待审批的模拟投递：{subject}"
                if subject
                else "待审批的模拟投递"
            )
            detail = action or "请确认投递材料后完成审批。"
        elif reminder.kind is ReminderKind.PLANNING_CONFIRMATION:
            target = _target("/schedule", planning_task_id=reference)
            presentation = ("待确认", "amber", "pending", "amber")
            title = (
                f"待确认的日程规划：{business_name}"
                if business_name
                else "待确认的日程规划"
            )
            detail = self._time_action_detail(
                event_time_text, action or "请查看候选时间并确认安排。"
            )
        elif reminder.kind is ReminderKind.RECRUITER_REPLY:
            target = _target("/schedule", planning_task_id=reference)
            presentation = ("等待中", "brand", "mail", "indigo")
            title = (
                f"等待招聘方回复：{business_name}"
                if business_name
                else "等待招聘方回复"
            )
            detail = self._time_action_detail(
                event_time_text, action or "招聘方尚未回复，暂无需操作。"
            )
        elif reminder.kind is ReminderKind.PLANNING_MANUAL:
            target = _target("/schedule", planning_task_id=reference)
            presentation = ("需人工", "rose", "warning", "rose")
            title = (
                f"需要人工处理的日程规划：{business_name}"
                if business_name
                else "需要人工处理的日程规划"
            )
            detail = self._time_action_detail(
                event_time_text,
                action or "规划未能自动完成，请前往智能日程查看原因并处理。",
            )
        else:
            return None

        status_label, status_tone, icon, icon_tone = presentation
        return DashboardPendingItem(
            id=f"{kind}:{reference}",
            kind=kind,
            title=_safe_message(title, 200),
            detail=_safe_message(detail, 600),
            status_label=status_label,
            status_tone=status_tone,
            icon=icon,
            icon_tone=icon_tone,
            target=target,
            due_at=reminder.due_at,
            reference_id=reference,
            source=_safe_message(reminder.source or "", 200),
            audit_detail=_safe_message(reminder.detail or "", 800),
        )

    @staticmethod
    def _time_action_detail(time_text: str, action: str) -> str:
        if time_text:
            return f"{time_text} · {action}"
        return action

    def _read_mail_event_pending(
        self, now: datetime, zone: ZoneInfo, warnings: list[str]
    ) -> tuple[DashboardPendingSource, list[DashboardPendingItem]]:
        label = PENDING_SOURCE_LABELS["mail_event"]
        try:
            events = self._schedule_workspace.mail.list_events()
            truncated = len(events) > MAIL_EVENT_SCAN_LIMIT
            if truncated:
                events = sorted(
                    events, key=lambda item: item.extracted_at, reverse=True
                )[:MAIL_EVENT_SCAN_LIMIT]
            states = self._schedule_workspace.mail_event_dispositions(events, now=now)
        except Exception as exc:
            _log_failure("mail events read", exc)
            return (
                DashboardPendingSource(
                    kind="mail_event",
                    label=label,
                    available=False,
                    message="招聘事件暂不可用，请稍后重试。",
                ),
                [],
            )

        by_event_id = {event.event_id: event for event in events}
        items: list[DashboardPendingItem] = []
        for state in states:
            if state.task_id:
                # 已关联规划任务的事件由规划类提醒统一呈现，避免同一业务事项重复计入。
                continue
            if state.category not in MAIL_EVENT_PENDING_CATEGORIES:
                continue
            event = by_event_id.get(state.event_id)
            if event is None:
                continue
            items.append(self._mail_pending_item(event, state, zone, now))

        notes: list[str] = [
            "仅纳入待核对或待规划的招聘事件；已完成、已过期、已关联规划或已登记日程的事件不重复计入。"
        ]
        if truncated:
            note = (
                f"招聘事件超过 {MAIL_EVENT_SCAN_LIMIT} 条：仅核对最近 "
                f"{MAIL_EVENT_SCAN_LIMIT} 条事件，未包含更早的事件。"
            )
            notes.append(note)
            warnings.append(note)
        return (
            DashboardPendingSource(
                kind="mail_event",
                label=label,
                available=True,
                message=_safe_message(" ".join(notes), 600),
                count=len(items),
                incomplete=truncated,
            ),
            items,
        )

    def _mail_pending_item(
        self,
        event: JobMailEvent,
        state: MailEventDispositionView,
        zone: ZoneInfo,
        now: datetime,
    ) -> DashboardPendingItem:
        type_label = MAIL_EVENT_TYPE_LABELS.get(event.event_type, "招聘事件")
        who = _business_subject(event.company, event.position)
        title = _safe_message(f"{type_label}：{who}" if who else type_label, 200)
        moment = event.event_time or event.deadline
        detail_parts: list[str] = []
        if moment is not None:
            detail_parts.append(_time_point_label(moment, now, zone))
        if event.location:
            detail_parts.append(event.location)
        if state.category is MailEventCategory.READY_TO_PLAN:
            detail_parts.append("请核对时间并创建日程规划。")
        else:
            detail_parts.append("请核对原文证据并确认招聘事件。")
        detail = _safe_message(" · ".join(part for part in detail_parts if part), 600)
        return DashboardPendingItem(
            id=f"mail_event:{event.event_id}",
            kind="mail_event",
            title=title,
            detail=detail,
            status_label=state.label,
            status_tone="amber" if state.category is MailEventCategory.READY_TO_PLAN else "brand",
            icon="mail",
            icon_tone="indigo",
            target=_target("/schedule", mail_event_id=event.event_id),
            due_at=moment,
            reference_id=event.event_id,
            source="招聘事件 / ScheduleWorkspaceService",
            audit_detail=_safe_message(
                "；".join(part for part in [state.category.value, state.reason, *event.warnings] if part),
                800,
            ),
        )

    @staticmethod
    def _business_key(item: DashboardPendingItem) -> tuple[str, str]:
        if item.kind == "upcoming_interview":
            domain = "schedule"
        elif item.kind == "pending_approval":
            domain = "approval_task"
        elif item.kind in (
            "planning_confirmation",
            "recruiter_reply",
            "planning_manual",
        ):
            domain = "planning_task"
        elif item.kind == "mail_event":
            domain = "mail_event"
        else:
            domain = item.kind
        return domain, item.reference_id

    @staticmethod
    def _pending_metric(pending: DashboardPending) -> DashboardMetric:
        if not pending.available:
            return DashboardMetric(
                id="pending",
                label="待处理事项",
                value=None,
                description="部分待办数据源暂不可用",
                available=False,
            )
        return DashboardMetric(
            id="pending",
            label="待处理事项",
            value=len(pending.items),
            description=(
                "提醒、审批、规划与招聘事件"
                if pending.items
                else (
                    "部分来源达到读取上限，数量可能不完整"
                    if pending.incomplete
                    else "当前没有待处理事项"
                )
            ),
            available=True,
            incomplete=pending.incomplete,
        )

    # ---------- 月历 ----------

    def _read_schedule(
        self,
        month: str,
        zone: ZoneInfo,
        range_start: datetime,
        range_end: datetime,
        warnings: list[str],
    ) -> DashboardSchedule:
        base = dict(
            month=month,
            timezone=zone.key,
            range_start=range_start,
            range_end=range_end,
        )
        try:
            rows = self._schedule.list_between(
                TimeRange(start=range_start, end=range_end)
            )
        except Exception as exc:
            _log_failure("month schedule read", exc)
            return DashboardSchedule(
                available=False,
                message="日程数据暂不可用，请稍后重试。",
                **base,
            )

        truncated = len(rows) > SCHEDULE_SCAN_LIMIT
        if truncated:
            rows = rows[:SCHEDULE_SCAN_LIMIT]
            note = (
                f"月历窗口内日程超过 {SCHEDULE_SCAN_LIMIT} 条：仅返回前 "
                f"{SCHEDULE_SCAN_LIMIT} 条，标记与列表可能不完整。"
            )
            warnings.append(note)
        else:
            note = ""
        items = [self._schedule_item(row) for row in rows]
        return DashboardSchedule(
            available=True,
            message=note,
            items=items,
            truncated=truncated,
            **base,
        )

    @staticmethod
    def _schedule_item(item: ScheduleItem) -> DashboardScheduleItem:
        return DashboardScheduleItem(
            item_id=item.item_id,
            title=item.title,
            kind=item.kind,
            start=item.time_range.start,
            end=item.time_range.end,
            location=item.location,
            linked_application_id=item.linked_application_id,
        )


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


__all__ = [
    "APPLICATION_SCAN_LIMIT",
    "FAVORITE_SCAN_LIMIT",
    "MAIL_EVENT_SCAN_LIMIT",
    "REMINDER_WINDOW_HOURS",
    "SCHEDULE_SCAN_LIMIT",
    "DashboardWorkspaceService",
]
