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
    text = str(value).strip() or type(value).__name__
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _error_message(prefix: str, exc: Exception) -> str:
    return _safe_message(f"{prefix}（{type(exc).__name__}）：{exc}")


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
        pending = self._read_pending(now, zone, warnings)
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
                warnings.append(
                    f"投递记录超过 {APPLICATION_SCAN_LIMIT} 条：统计与进度仅基于最近更新的 "
                    f"{APPLICATION_SCAN_LIMIT} 条记录，未包含更早的记录。"
                )
            return _ApplicationsRead(
                available=True,
                total=len(rows),
                submitted=submitted,
                draft=counts[ApplicationStatus.DRAFT.value],
                interviewing=counts[ApplicationStatus.INTERVIEWING.value],
                counts=counts,
                truncated=truncated,
            )
        except Exception as exc:
            return _ApplicationsRead(
                available=False,
                message=_error_message("读取投递统计失败", exc),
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
            return _FavoritesRead(
                available=False,
                message=_error_message("读取收藏统计失败", exc),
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
        )

    # ---------- 待办 ----------

    def _read_pending(
        self, now: datetime, zone: ZoneInfo, warnings: list[str]
    ) -> DashboardPending:
        sources: list[DashboardPendingSource] = []
        items: list[DashboardPendingItem] = []
        seen_business_keys: set[tuple[str, str]] = set()

        try:
            summary = self._reminders.summarize(window_hours=REMINDER_WINDOW_HOURS)
        except Exception as exc:
            message = _error_message("读取提醒汇总失败", exc)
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
                    )
                )
                for reminder in group.items:
                    item = self._reminder_pending_item(reminder, zone)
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
        if unavailable:
            message = _safe_message(
                "部分待办数据源暂不可用：" + "；".join(
                    f"{source.label}：{source.message or '读取失败'}" for source in unavailable
                )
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
        self, reminder: ReminderItem, zone: ZoneInfo
    ) -> DashboardPendingItem | None:
        kind = reminder.kind.value
        reference = reminder.reference_id.strip()
        if not reference:
            return None

        if reminder.kind is ReminderKind.UPCOMING_INTERVIEW:
            target = _target("/schedule", item_id=reference)
            if reminder.due_at is not None:
                target = _target(
                    "/schedule",
                    item_id=reference,
                    date=reminder.due_at.astimezone(zone).date().isoformat(),
                )
            presentation = ("即将开始", "brand", "interview", "teal")
        elif reminder.kind is ReminderKind.PENDING_APPROVAL:
            target = _target("/applications", approval_task_id=reference)
            presentation = ("待审批", "amber", "clipboard", "amber")
        elif reminder.kind is ReminderKind.PLANNING_CONFIRMATION:
            target = _target("/schedule", planning_task_id=reference)
            presentation = ("待确认", "amber", "pending", "amber")
        elif reminder.kind is ReminderKind.RECRUITER_REPLY:
            target = _target("/schedule", planning_task_id=reference)
            presentation = ("等待中", "brand", "mail", "indigo")
        elif reminder.kind is ReminderKind.PLANNING_MANUAL:
            target = _target("/schedule", planning_task_id=reference)
            presentation = ("需人工", "rose", "warning", "rose")
        else:
            return None

        status_label, status_tone, icon, icon_tone = presentation
        return DashboardPendingItem(
            id=f"{kind}:{reference}",
            kind=kind,
            title=_safe_message(reminder.title, 200),
            detail=_safe_message(reminder.detail or "", 600),
            status_label=status_label,
            status_tone=status_tone,
            icon=icon,
            icon_tone=icon_tone,
            target=target,
            due_at=reminder.due_at,
            reference_id=reference,
            source=_safe_message(reminder.source or "", 200),
        )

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
            message = _error_message("读取招聘事件失败", exc)
            return (
                DashboardPendingSource(
                    kind="mail_event",
                    label=label,
                    available=False,
                    message=message,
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
            items.append(self._mail_pending_item(event, state, zone))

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
            ),
            items,
        )

    def _mail_pending_item(
        self, event: JobMailEvent, state: MailEventDispositionView, zone: ZoneInfo
    ) -> DashboardPendingItem:
        type_label = MAIL_EVENT_TYPE_LABELS.get(event.event_type, "招聘事件")
        who = " · ".join(part for part in (event.company, event.position) if part)
        title = _safe_message(f"{type_label}：{who}" if who else type_label, 200)
        detail_parts = [state.reason]
        moment = event.event_time or event.deadline
        if event.event_time is not None:
            detail_parts.append(
                "活动时间：" + event.event_time.astimezone(zone).strftime("%Y-%m-%d %H:%M")
            )
        if event.deadline is not None:
            detail_parts.append(
                "截止时间：" + event.deadline.astimezone(zone).strftime("%Y-%m-%d %H:%M")
            )
        if event.location:
            detail_parts.append("地点：" + event.location)
        detail = _safe_message("；".join(part for part in detail_parts if part), 600)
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
                "提醒、审批、规划与招聘事件" if pending.items else "当前没有待处理事项"
            ),
            available=True,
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
            return DashboardSchedule(
                available=False,
                message=_safe_message(_error_message("读取月历日程失败", exc), 400),
                **base,
            )

        truncated = len(rows) > SCHEDULE_SCAN_LIMIT
        if truncated:
            rows = rows[:SCHEDULE_SCAN_LIMIT]
            warnings.append(
                f"月历窗口内日程超过 {SCHEDULE_SCAN_LIMIT} 条：仅返回前 "
                f"{SCHEDULE_SCAN_LIMIT} 条，未包含全部日程。"
            )
        items = [self._schedule_item(row) for row in rows]
        return DashboardSchedule(
            available=True,
            message="",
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
