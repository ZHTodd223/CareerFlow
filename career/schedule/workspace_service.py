"""智能日程工作区聚合：真实日程、课程表、邮件事件与规划任务的统一读模型。"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time, timedelta, timezone
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import uuid

from pydantic import BaseModel, ConfigDict

from career.mail.events import JobMailEvent, MailEventStatus, MailEventType
from career.mail.schedule_service import MailWorkspaceView
from career.schedule.course_models import CourseTable
from career.schedule.course_service import CourseScheduleService
from career.schedule.models import (
    ConflictCheckResult,
    ConflictResult,
    FreeSlot,
    ScheduleConcurrencyError,
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    ScheduleValidationError,
    TimeRange,
)
from career.schedule.planning_workspace_service import (
    PlanningTaskView,
    SchedulePlanningWorkspaceService,
)
from career.schedule.service import ScheduleService
from career.workflows.planning_state import PlanningStage


class ScheduleRequestError(ValueError):
    """页面请求参数不符合日程规则。"""


class ScheduleNotFoundError(LookupError):
    """指定日程不存在。"""


class CourseManagedScheduleError(ValueError):
    """课程表生成的日程只能通过课程表管理入口修改或删除。"""


class ScheduleKindNotAllowedError(ValueError):
    """此入口不允许直接写入课程类日程。"""


class MailEventCategory(StrEnum):
    NEEDS_REVIEW = "needs_review"
    READY_TO_PLAN = "ready_to_plan"
    WAITING_CONFIRMATION = "waiting_confirmation"
    COMPLETED = "completed"
    EXPIRED = "expired"
    INFORMATIONAL = "informational"
    UNAVAILABLE = "unavailable"


class MailEventDispositionView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str
    category: MailEventCategory
    label: str
    can_plan: bool = False
    reason: str = ""
    task_id: str | None = None


class ScheduleSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    today_count: int = 0
    week_interview_count: int = 0
    pending_count: int = 0
    pending_mail_count: int = 0
    pending_planning_count: int = 0
    planning_status_error_count: int = 0
    conflict_count: int = 0


class VisionStatusView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    configured: bool
    supported: bool
    message: str


class AssistantHandoffView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str
    requires_schedule_authorization: bool = True
    auto_sent: bool = False


class PreparationSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    kind: ScheduleKind = ScheduleKind.OTHER
    start: datetime
    end: datetime
    duration_minutes: int
    reason: str


class PreparationPlanView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: ScheduleItem
    window: TimeRange
    suggestions: list[PreparationSuggestion]
    message: str


class ScheduleMutationView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: ScheduleItem
    conflicts: list[ConflictResult] = []


class FreeSlotResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: TimeRange
    slots: list[FreeSlot]
    buffer_minutes: int
    min_minutes: int


class ScheduleWorkspaceView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_time: datetime
    timezone: str
    range: TimeRange
    items: list[ScheduleItem]
    conflicts: list[ConflictResult]
    summary: ScheduleSummary
    upcoming: list[ScheduleItem]
    course_table: CourseTable | None = None
    mail: MailWorkspaceView
    event_states: list[MailEventDispositionView]
    planning: list[PlanningTaskView]
    vision: VisionStatusView
    notices: list[str] = []


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ScheduleWorkspaceService:
    def __init__(
        self,
        schedule_service: ScheduleService,
        course_service: CourseScheduleService,
        mail_service,
        planning_service: SchedulePlanningWorkspaceService,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.schedule = schedule_service
        self.course = course_service
        self.mail = mail_service
        self.planning = planning_service
        self._clock = clock or _utc_now

    def now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ScheduleValidationError("服务时钟必须返回带时区时间")
        return value

    @staticmethod
    def _zone(name: str) -> ZoneInfo:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ScheduleRequestError("时区名称无效，请使用如 Asia/Shanghai。") from exc

    def _window(self, start: datetime | None, end: datetime | None, tz: str) -> tuple[TimeRange, ZoneInfo]:
        zone = self._zone(tz)
        now = self.now().astimezone(zone)
        if start is None and end is None:
            monday = now.date() - timedelta(days=now.weekday())
            first = datetime.combine(monday, time.min, tzinfo=zone)
            return TimeRange(start=first, end=first + timedelta(days=7)), zone
        if start is None:
            assert end is not None
            start = end - timedelta(days=7)
        if end is None:
            end = start + timedelta(days=7)
        if start.tzinfo is None or end.tzinfo is None or start.utcoffset() is None or end.utcoffset() is None:
            raise ScheduleRequestError("日程查询起止时间必须带时区。")
        if end <= start:
            raise ScheduleRequestError("日程查询结束时间必须晚于开始时间。")
        if end - start > timedelta(days=370):
            raise ScheduleRequestError("单次日程查询范围不能超过 370 天。")
        return TimeRange(start=start, end=end), zone

    @staticmethod
    def _conflicts_for_item(conflicts: list[ConflictResult], item_id: str) -> list[ConflictResult]:
        return [c for c in conflicts if item_id in (c.first_item_id, c.second_item_id)]

    def create_item(
        self,
        *,
        title: str,
        kind: ScheduleKind,
        start: datetime,
        end: datetime,
        flexibility: ScheduleFlexibility = ScheduleFlexibility.NEGOTIABLE,
        location: str = "",
        note: str = "",
        linked_application_id: str | None = None,
    ) -> ScheduleMutationView:
        if kind is ScheduleKind.COURSE:
            raise ScheduleKindNotAllowedError("课程日程请通过课程表导入或手动录入确认后生成。")
        now = self.now()
        item = ScheduleItem(
            item_id=str(uuid.uuid4()),
            title=title.strip(),
            kind=kind,
            flexibility=flexibility,
            time_range=TimeRange(start=start, end=end),
            location=location,
            note=note,
            linked_application_id=linked_application_id,
            created_at=now,
            updated_at=now,
        )
        saved = self.schedule.create(item)
        conflicts = self._conflicts_for_item(
            self.schedule.check_conflicts(TimeRange(start=start, end=end)).conflicts, saved.item_id
        )
        return ScheduleMutationView(item=saved, conflicts=conflicts)

    def update_item(
        self,
        item_id: str,
        *,
        changes: dict,
        expected_updated_at: datetime | None = None,
    ) -> ScheduleMutationView:
        existing = self.schedule.get(item_id)
        if existing is None:
            raise ScheduleNotFoundError("日程不存在或已被删除。")
        if self.course.owns_schedule(item_id):
            raise CourseManagedScheduleError("该日程由课程表生成，请通过课程表管理入口修改。")
        if expected_updated_at is not None and existing.updated_at != expected_updated_at:
            raise ScheduleConcurrencyError("日程已被其他操作更新，请刷新后重试。")
        allowed = {"title", "kind", "flexibility", "start", "end", "location", "note", "linked_application_id"}
        unknown = set(changes) - allowed
        if unknown:
            raise ScheduleRequestError("包含不支持修改的日程字段。")
        if "kind" in changes and changes["kind"] is ScheduleKind.COURSE:
            raise ScheduleKindNotAllowedError("不能把普通日程直接改成课程；请使用课程表导入。")
        if existing.kind is ScheduleKind.COURSE:
            raise CourseManagedScheduleError("课程日程请通过课程表管理入口修改。")
        start = changes.get("start", existing.time_range.start)
        end = changes.get("end", existing.time_range.end)
        now = self.now()
        # 成功更新后的版本标识必须可靠变化：时钟未前进时至少前进 1 微秒。
        new_updated_at = (
            now if now > existing.updated_at else existing.updated_at + timedelta(microseconds=1)
        )
        updated = existing.model_copy(
            update={
                **{key: value for key, value in changes.items() if key not in {"start", "end"}},
                "time_range": TimeRange(start=start, end=end),
                "updated_at": new_updated_at,
            }
        )
        saved = self.schedule.update(updated, expected_updated_at=expected_updated_at)
        conflicts = self._conflicts_for_item(
            self.schedule.check_conflicts(saved.time_range).conflicts, saved.item_id
        )
        return ScheduleMutationView(item=saved, conflicts=conflicts)

    def delete_item(
        self,
        item_id: str,
        *,
        expected_updated_at: datetime | None = None,
    ) -> bool:
        existing = self.schedule.get(item_id)
        if existing is None:
            return False
        if self.course.owns_schedule(item_id) or existing.kind is ScheduleKind.COURSE:
            raise CourseManagedScheduleError("课程日程由课程表维护，请移除或替换课程表。")
        if expected_updated_at is not None and existing.updated_at != expected_updated_at:
            raise ScheduleConcurrencyError("日程已被其他操作更新，请刷新后重试。")
        return self.schedule.delete(item_id, expected_updated_at=expected_updated_at)

    def check_conflicts(self, window: TimeRange, *, buffer_minutes: int = 0) -> ConflictCheckResult:
        return self.schedule.check_conflicts(window, buffer_minutes=buffer_minutes)

    def find_free(self, window: TimeRange, *, min_minutes: int = 30, buffer_minutes: int = 0) -> FreeSlotResponse:
        slots = self.schedule.find_free(window, min_minutes=min_minutes, buffer_minutes=buffer_minutes)
        return FreeSlotResponse(
            window=window,
            slots=slots,
            buffer_minutes=buffer_minutes,
            min_minutes=min_minutes,
        )

    @staticmethod
    def _planning_pending(view: PlanningTaskView) -> bool:
        if view.error or view.run is None:
            return True
        return view.run.stage is not PlanningStage.FINISHED and view.run.outcome is None

    def mail_event_dispositions(
        self, events: list[JobMailEvent], *, now: datetime | None = None
    ) -> list[MailEventDispositionView]:
        """只对事件的关联规划任务按需读取状态，复用页面同一套招聘事件处置规则。

        与 ``workspace()`` 的完整汇总相比，这里不加载日程窗口、冲突与规划任务列表；
        只有确实关联了规划事件的邮件事件才查询对应任务。
        """
        return self._event_dispositions(events, [], now or self.now())

    def _event_dispositions(
        self,
        events,
        planning: list[PlanningTaskView],
        now: datetime,
    ) -> list[MailEventDispositionView]:
        if not events:
            return []
        by_task_id = {view.task_id: view for view in planning}
        keys = {(e.mailbox.account_id, e.mailbox.mailbox, e.event_id) for e in events}
        links = self.planning.store.event_links(keys)
        missing = [
            record for key, record in links.tasks.items()
            if key not in links.direct and record.task.task_id not in by_task_id
        ]
        for view in self.planning.views_for_records(missing):
            by_task_id[view.task_id] = view
        plannable = (MailEventType.INTERVIEW, MailEventType.WRITTEN_TEST)
        states: list[MailEventDispositionView] = []
        for event in events:
            def add(category: MailEventCategory, label: str, reason: str, *, can_plan: bool = False, task_id: str | None = None):
                states.append(
                    MailEventDispositionView(
                        event_id=event.event_id,
                        category=category,
                        label=label,
                        can_plan=can_plan,
                        reason=reason,
                        task_id=task_id,
                    )
                )

            key = (event.mailbox.account_id, event.mailbox.mailbox, event.event_id)
            if key in links.direct:
                add(MailEventCategory.COMPLETED, "已完成", "该招聘事件已直接登记为日程，不重复计入待处理。")
                continue
            if key in links.tasks:
                task_id = links.tasks[key].task.task_id
                view = by_task_id.get(task_id)
                if view is None or view.error or view.run is None:
                    add(
                        MailEventCategory.UNAVAILABLE,
                        "状态不可用",
                        "该事件已关联规划任务，但任务状态暂时无法读取，未按已完成处理。",
                        task_id=task_id,
                    )
                    continue
                run = view.run
                if self._planning_pending(view):
                    add(
                        MailEventCategory.WAITING_CONFIRMATION,
                        "等待人工确认",
                        "该事件已进入规划任务，正在等待你的确认或处理，不重复计入邮件待办。",
                        task_id=task_id,
                    )
                elif run.outcome is not None and run.outcome.value in ("manual_review", "invalid"):
                    add(
                        MailEventCategory.NEEDS_REVIEW,
                        "需人工核对",
                        "关联的规划任务已结束但需人工核对；不能重复创建任务，请查看已结束任务详情。",
                        task_id=task_id,
                    )
                else:
                    add(
                        MailEventCategory.COMPLETED,
                        "已完成",
                        "该事件关联的规划任务已结束，不重复计入待处理。",
                        task_id=task_id,
                    )
                continue
            if event.status is MailEventStatus.LINKED:
                add(MailEventCategory.COMPLETED, "已完成", "该招聘事件已标记为关联，不重复计入待处理。")
                continue
            if key in links.replies:
                add(MailEventCategory.COMPLETED, "已完成", "该招聘事件已作为规划任务的模拟回复消费。")
                continue
            if self.planning.event_expired(event, now):
                add(MailEventCategory.EXPIRED, "已过期", "该招聘事件的活动或截止时间已过，不进入待处理且不能新建规划任务。")
                continue
            if event.status is MailEventStatus.NEEDS_REVIEW:
                add(
                    MailEventCategory.NEEDS_REVIEW,
                    "待核对",
                    "信息不足或存在警告，请查看原文证据；核对后可创建规划任务。" if event.event_type in plannable else "请查看招聘事件原文证据并人工核对。",
                    can_plan=event.event_type in plannable,
                )
                continue
            if event.event_type in plannable:
                add(
                    MailEventCategory.READY_TO_PLAN,
                    "待规划",
                    "已识别为未来的面试或笔试通知，尚未创建规划任务。",
                    can_plan=True,
                )
                continue
            if event.event_type is MailEventType.UNKNOWN:
                add(MailEventCategory.INFORMATIONAL, "无需处理", "未能识别为可规划的招聘事件，仅保留原文记录。")
                continue
            add(
                MailEventCategory.NEEDS_REVIEW,
                "待核对",
                "改期、取消或截止通知需人工核对；系统不会自动改期或取消日程。",
            )
        return states

    def workspace(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        tz: str = "Asia/Shanghai",
    ) -> ScheduleWorkspaceView:
        window, zone = self._window(start, end, tz)
        now = self.now()
        now_local = now.astimezone(zone)
        items, all_items, conflict_check = self.schedule.window_snapshot(window)
        conflicts = conflict_check.conflicts
        today_start = datetime.combine(now_local.date(), time.min, tzinfo=zone)
        today_end = today_start + timedelta(days=1)
        week_start = today_start - timedelta(days=now_local.weekday())
        week_end = week_start + timedelta(days=7)

        def overlaps(item: ScheduleItem, left: datetime, right: datetime) -> bool:
            return item.time_range.start < right and item.time_range.end > left

        today_count = sum(1 for item in all_items if overlaps(item, today_start, today_end))
        week_interviews = sum(1 for item in all_items if item.kind is ScheduleKind.INTERVIEW and overlaps(item, week_start, week_end))
        horizon = now + timedelta(days=14)
        upcoming_all = [
            item for item in all_items
            if item.kind in (ScheduleKind.INTERVIEW, ScheduleKind.EXAM)
            and item.time_range.end > now and item.time_range.start < horizon
        ]
        upcoming_all.sort(key=lambda item: (item.time_range.start, item.item_id))
        upcoming = upcoming_all[:12]
        notices: list[str] = []
        if len(upcoming_all) > 12:
            notices.append("未来 14 天内的面试/笔试超过 12 项：近期待面试列表仅展示最近 12 项。")

        planning_all = self.planning.list_tasks(limit=500)
        planning = planning_all[:100]
        if len(planning_all) >= 500:
            notices.append("规划任务达到 500 条读取上限：待处理统计与列表可能不完整。")
        if len(planning_all) > 100:
            notices.append("规划任务超过 100 项：事务中心仅展示最近 100 项。")
        mail = self.mail.workspace()
        event_states = self._event_dispositions(mail.events, planning_all, now)
        pending_mail = sum(
            1 for state in event_states
            if state.category in (MailEventCategory.NEEDS_REVIEW, MailEventCategory.READY_TO_PLAN)
        )
        pending_planning = sum(1 for view in planning_all if self._planning_pending(view))
        planning_status_errors = sum(
            1 for view in planning_all if view.error or view.run is None
        )
        summary = ScheduleSummary(
            today_count=today_count,
            week_interview_count=week_interviews,
            pending_count=pending_mail + pending_planning,
            pending_mail_count=pending_mail,
            pending_planning_count=pending_planning,
            planning_status_error_count=planning_status_errors,
            conflict_count=len(conflicts),
        )
        capability = self.course.vision_capability()
        vision = VisionStatusView(
            configured=capability.configured,
            supported=capability.supported,
            message=capability.reason,
        )
        return ScheduleWorkspaceView(
            server_time=now,
            timezone=tz,
            range=window,
            items=items,
            conflicts=conflicts,
            summary=summary,
            upcoming=upcoming,
            course_table=self.course.table(),
            mail=mail,
            event_states=event_states,
            planning=planning,
            vision=vision,
            notices=notices,
        )

    def preparation_plan(
        self,
        *,
        item_id: str,
        window: TimeRange,
        session_minutes: int,
        max_sessions: int = 3,
        buffer_minutes: int = 0,
    ) -> PreparationPlanView:
        """用真实空闲计算生成准备任务建议；只返回建议，不自动写入日程。"""
        target = self.schedule.get(item_id)
        if target is None:
            raise ScheduleNotFoundError("日程不存在或已被删除。")
        if target.kind not in (ScheduleKind.INTERVIEW, ScheduleKind.EXAM):
            raise ScheduleRequestError("准备计划仅适用于面试或笔试日程。")
        if window.end > target.time_range.start:
            raise ScheduleRequestError("准备时段必须在面试或笔试开始之前结束。")
        if session_minutes < 15 or session_minutes > 240:
            raise ScheduleRequestError("单次准备时长必须在 15–240 分钟之间。")
        if max_sessions < 1 or max_sessions > 6:
            raise ScheduleRequestError("建议数量必须在 1–6 次之间。")
        local_now = self.now().astimezone(window.start.tzinfo)
        now = local_now.replace(second=0, microsecond=0)
        if local_now.second or local_now.microsecond:
            now += timedelta(minutes=1)
        effective_start = max(window.start, now)
        if effective_start >= window.end:
            return PreparationPlanView(
                item=target,
                window=window,
                suggestions=[],
                message="所选准备时段已经过去，请选择晚于当前时间的范围。",
            )
        effective_window = TimeRange(start=effective_start, end=window.end)
        slots = self.schedule.find_free(
            effective_window, min_minutes=session_minutes, buffer_minutes=buffer_minutes
        )
        suggestions: list[PreparationSuggestion] = []
        for slot in slots[:max_sessions]:
            suggestion_end = slot.start + timedelta(minutes=session_minutes)
            if suggestion_end > slot.end:
                continue
            suggestions.append(
                PreparationSuggestion(
                    title=("准备：" + target.title)[:200],
                    start=slot.start,
                    end=suggestion_end,
                    duration_minutes=session_minutes,
                    reason=f"该时段在真实日程中连续空闲 {slot.duration_seconds // 60} 分钟，且不占用课程、面试等已有安排。",
                )
            )
        message = (
            f"根据真实日程生成了 {len(suggestions)} 条准备建议；确认后才会写入日程。"
            if suggestions
            else "所选时段没有足够长的连续空闲时间，请调整时间范围、缓冲或缩短单次时长。"
        )
        return PreparationPlanView(
            item=target, window=window, suggestions=suggestions, message=message
        )


    def assistant_handoff(self, *, item_id: str | None = None, task_id: str | None = None, request: str = "") -> AssistantHandoffView:
        if item_id and task_id:
            raise ScheduleRequestError("请选择一个日程或一条规划任务进行交接。")
        prompt = ""
        if item_id:
            item = self.schedule.get(item_id)
            if item is None:
                raise ScheduleNotFoundError("日程不存在或已被删除。")
            local = item.time_range.start.astimezone(self._zone("Asia/Shanghai"))
            prompt = f"请查看服务端智能日程中《{item.title}》（{local.month}月{local.day}日 {local:%H:%M}）的冲突与可用时间，必要时先向我申请日程授权，再给出准备建议。不要自动修改日程。"
        elif task_id:
            view = self.planning.get_task(task_id)
            prompt = f"请查看服务端智能日程的规划任务《{view.target.title}》，基于真实空闲时间给出准备建议；需要时先向我申请日程授权。不要自动修改日程或发送消息。"
        else:
            text = (request or "").strip()
            if not text:
                raise ScheduleRequestError("请填写规划需求或选择一条日程。")
            prompt = ("请基于服务端智能日程，帮我完成以下规划需求：" + text + " 需要时先向我申请日程授权；不要自动修改日程或发送消息。")
        return AssistantHandoffView(prompt=prompt[:300], requires_schedule_authorization=True, auto_sent=False)


__all__ = [
    "AssistantHandoffView",
    "PreparationPlanView",
    "PreparationSuggestion",
    "CourseManagedScheduleError",
    "FreeSlotResponse",
    "MailEventCategory",
    "MailEventDispositionView",
    "ScheduleConcurrencyError",
    "ScheduleKindNotAllowedError",
    "ScheduleMutationView",
    "ScheduleNotFoundError",
    "ScheduleRequestError",
    "ScheduleSummary",
    "ScheduleWorkspaceService",
    "ScheduleWorkspaceView",
    "VisionStatusView",
]
