"""智能日程页面的真实 LangGraph 规划工作流门面。

不重写工作流状态机：只负责从已识别招聘事件创建任务、按等待类型调用既有
PlanningWorkflowService / SchedulePlanningWorkflow，并返回真实 PlanningRun。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict

from career.db.planning_repository import PlanningStore
from career.mail.events import JobMailEvent, MailEventStatus, MailEventType
from career.planning.models import TargetSchedule
from career.schedule.models import ScheduleKind, TimeRange
from career.schedule.repository import ScheduleRepository
from career.workflows.checkpoint import default_checkpoint_path, memory_checkpointer
from career.workflows.planning_ids import planning_task_id_for_event
from career.workflows.planning_service import PlanningWorkflowService, inspect_planning_tasks
from career.workflows.planning_state import (
    ConfirmationDecision,
    PlanningRun,
    PlanningStage,
    PlanningTask,
    PlanningTaskLink,
    PlanningTaskRecord,
    RecruiterReply,
    RecruiterReplyType,
    WaitingType,
)
from career.workflows.schedule_planning import SchedulePlanningWorkflow


class SchedulePlanningError(ValueError):
    """页面级规划调用错误基类。"""


class PlanningTaskNotFoundError(SchedulePlanningError):
    """规划任务不存在。"""


class PlanningEventNotFoundError(SchedulePlanningError):
    """指定招聘事件不存在。"""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PlanningConfirmationRequiredError(SchedulePlanningError):
    """创建、选择、确认或恢复都必须由用户明确操作。"""


class PlanningEventExpiredError(SchedulePlanningError):
    """招聘事件已过期，不能新建规划任务或计入待处理。"""


class PlanningEventNotEligibleError(SchedulePlanningError):
    """招聘事件已关联/消费或状态不再允许新建规划任务。"""


class PlanningEventTypeUnsupportedError(SchedulePlanningError):
    """只有面试邀请或笔试通知可以进入日程规划。"""


class PlanningReplyVersionConflictError(SchedulePlanningError):
    """用户看到的方案版本或模拟沟通记录已过期，不能绑定到新一轮回复。"""


class PlanningTaskView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str
    target: TargetSchedule
    candidate_windows: list[TimeRange]
    created_at: datetime
    updated_at: datetime
    link: PlanningTaskLink | None = None
    run: PlanningRun | None = None
    error: str = ""


class SchedulePlanningWorkspaceService:
    def __init__(
        self,
        store: PlanningStore,
        schedules: ScheduleRepository,
        *,
        mail_service=None,
        checkpoint_path=None,
        workflow=None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._schedules = schedules
        self._mail = mail_service
        self._clock = clock or _utc_now
        if workflow is not None:
            self._workflow = workflow
        elif store.backend == "mysql":
            self._workflow = PlanningWorkflowService(
                store,
                schedules,
                checkpoint_path=checkpoint_path or default_checkpoint_path(),
                clock=clock,
            )
        else:
            self._workflow = SchedulePlanningWorkflow(
                store,
                schedules,
                checkpointer=memory_checkpointer(),
                registrations=store,
                clock=clock,
            )

    def _require_task(self, task_id: str):
        task = self._store.get_task(task_id)
        if task is None:
            raise PlanningTaskNotFoundError("规划任务不存在。")
        return task

    @property
    def store(self):
        """提醒聚合等只读协作者复用的同一规划仓储实例。"""
        return self._store

    @property
    def workflow(self):
        """提醒聚合等只读协作者复用的同一规划工作流门面。"""
        return self._workflow

    @staticmethod
    def _task_view(record: PlanningTaskRecord, result: PlanningRun | Exception) -> PlanningTaskView:
        failed = isinstance(result, Exception)
        return PlanningTaskView(
            task_id=record.task.task_id,
            target=record.task.target,
            candidate_windows=record.task.candidate_windows,
            created_at=record.created_at,
            updated_at=record.updated_at,
            link=record.link,
            run=None if failed else result,
            error="工作流状态暂时无法读取，请稍后重试。" if failed else "",
        )

    def _view(self, task_id: str) -> PlanningTaskView:
        record = self._store.get_task_record(task_id)
        if record is None:
            raise PlanningTaskNotFoundError("规划任务不存在。")
        try:
            result = self._workflow.inspect(task_id)
        except Exception as exc:
            result = exc
        return self._task_view(record, result)

    def list_tasks(self, *, limit: int = 100) -> list[PlanningTaskView]:
        records = self._store.list_task_records(limit=max(1, min(limit, 500)))
        return self.views_for_records(records)

    def views_for_records(self, records: list[PlanningTaskRecord]) -> list[PlanningTaskView]:
        runs = inspect_planning_tasks(self._workflow, [record.task.task_id for record in records])
        views = [self._task_view(record, runs[record.task.task_id]) for record in records]
        views.sort(key=lambda view: view.updated_at, reverse=True)
        return views

    def get_task(self, task_id: str) -> PlanningTaskView:
        return self._view(task_id)

    def _event(self, event_id: str) -> JobMailEvent:
        if self._mail is None:
            raise PlanningEventNotFoundError("招聘事件来源不可用。")
        event = self._mail.event(event_id)
        if event is None:
            raise PlanningEventNotFoundError("指定的招聘事件不存在，请重新同步邮件。")
        return event

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise SchedulePlanningError("规划服务时钟必须返回带时区时间。")
        return now

    @staticmethod
    def event_expired(event: JobMailEvent, now: datetime) -> bool:
        if event.event_time is not None:
            return event.event_time <= now
        if event.deadline is not None:
            return event.deadline <= now
        return False

    def event_task_id(self, event: JobMailEvent) -> str | None:
        return self._store.find_task_by_event(
            event.mailbox.account_id, event.mailbox.mailbox, event.event_id
        )

    def event_has_direct_schedule(self, event: JobMailEvent) -> bool:
        return self._store.get_direct_schedule_source(
            event.mailbox.account_id, event.mailbox.mailbox, event.event_id
        ) is not None

    def event_reply_consumed(self, event: JobMailEvent) -> bool:
        return self._store.get_reply_by_event(
            event.mailbox.account_id, event.mailbox.mailbox, event.event_id
        ) is not None

    def create_from_event(
        self,
        *,
        event_id: str,
        title: str,
        start: datetime,
        end: datetime,
        candidate_windows: list[TimeRange],
        buffer_minutes: int = 0,
        confirmed: bool = False,
    ) -> PlanningTaskView:
        if confirmed is not True:
            raise PlanningConfirmationRequiredError("必须先由用户核对邮件证据与时间后，才能创建规划任务。")
        event = self._event(event_id)
        if event.event_type not in (MailEventType.INTERVIEW, MailEventType.WRITTEN_TEST):
            raise PlanningEventTypeUnsupportedError("只有面试邀请或笔试通知可以进入日程规划。")
        if not candidate_windows:
            raise SchedulePlanningError("请至少提供一个候选时间窗口。")
        kind = ScheduleKind.INTERVIEW if event.event_type is MailEventType.INTERVIEW else ScheduleKind.EXAM
        task_id = planning_task_id_for_event(event)
        existing = self._store.get_task(task_id)
        if existing is None:
            if self.event_has_direct_schedule(event):
                raise PlanningEventNotEligibleError("该邮件事件已直接登记日程，不能同时进入规划。")
            if self._store.get_registration(task_id) is not None:
                raise PlanningEventNotEligibleError("该邮件事件已有规划登记记录，不能重复创建。")
            if event.status is MailEventStatus.LINKED or self.event_reply_consumed(event):
                raise PlanningEventNotEligibleError("该招聘事件已关联或已作为规划回复消费，不能重复创建规划任务。")
            if self.event_expired(event, self._now()):
                raise PlanningEventExpiredError("该招聘事件已过期，不能新建规划任务；请核对更新的招聘邮件。")
            task = PlanningTask(
                task_id=task_id,
                target=TargetSchedule(
                    title=title.strip(),
                    kind=kind,
                    time_range=TimeRange(start=start, end=end),
                ),
                candidate_windows=list(candidate_windows),
                buffer_minutes=buffer_minutes,
            )
            self._store.add_task(
                task,
                link=PlanningTaskLink(
                    account_id=event.mailbox.account_id,
                    mailbox=event.mailbox.mailbox,
                    event_id=event.event_id,
                    source_message_id=event.source_message_id,
                    event_index=event.event_index,
                    event_type=event.event_type.value,
                ),
            )
        run = self._workflow.inspect(task_id)
        if run.stage is PlanningStage.NOT_STARTED:
            self._workflow.start(task_id)
        return self._view(task_id)

    def start_task(self, task_id: str, *, confirmed: bool) -> PlanningTaskView:
        if confirmed is not True:
            raise PlanningConfirmationRequiredError("必须由用户明确启动规划任务。")
        self._require_task(task_id)
        self._workflow.start(task_id)
        return self._view(task_id)

    def choose_candidate(self, task_id: str, *, plan_version: int, candidate_id: str, confirmed: bool) -> PlanningTaskView:
        if confirmed is not True:
            raise PlanningConfirmationRequiredError("必须由用户明确选择候选时段。")
        self._require_task(task_id)
        self._workflow.choose_candidate(task_id, plan_version=plan_version, candidate_id=candidate_id)
        return self._view(task_id)

    def decide_communication(self, task_id: str, *, plan_version: int, decision: str, acknowledged: bool) -> PlanningTaskView:
        if acknowledged is not True:
            raise PlanningConfirmationRequiredError("必须由用户明确确认是否记录模拟沟通。")
        self._require_task(task_id)
        choice = ConfirmationDecision(decision)
        self._workflow.decide_communication(task_id, plan_version=plan_version, decision=choice)
        return self._view(task_id)

    def decide_registration(self, task_id: str, *, plan_version: int, decision: str, acknowledged: bool) -> PlanningTaskView:
        if acknowledged is not True:
            raise PlanningConfirmationRequiredError("必须由用户明确确认后才会登记日程。")
        self._require_task(task_id)
        choice = ConfirmationDecision(decision)
        self._workflow.decide_registration(task_id, plan_version=plan_version, decision=choice)
        return self._view(task_id)

    def submit_reply(
        self,
        task_id: str,
        *,
        plan_version: int,
        communication_id: str,
        reply_type: str,
        proposed_time: TimeRange | None = None,
        confirmed: bool,
    ) -> PlanningTaskView:
        if confirmed is not True:
            raise PlanningConfirmationRequiredError("必须由用户明确记录模拟回复；系统不会发送邮件。")
        if isinstance(plan_version, bool) or not isinstance(plan_version, int) or plan_version < 1:
            raise PlanningReplyVersionConflictError("提交的方案版本无效，请刷新任务后重新核对。")
        if not isinstance(communication_id, str) or not communication_id.strip():
            raise PlanningReplyVersionConflictError("提交的模拟沟通标识无效，请刷新任务后重新核对。")
        self._require_task(task_id)
        run = self._workflow.inspect(task_id)
        communication = run.simulated_communication
        if run.waiting_type is not WaitingType.RECRUITER_REPLY or communication is None:
            raise PlanningReplyVersionConflictError("当前任务已不在等待招聘方回复，方案版本或沟通记录已变化；请刷新后重新核对。")
        if run.plan_version != plan_version or communication.communication_id != communication_id:
            raise PlanningReplyVersionConflictError("提交的方案版本或模拟沟通记录已过期，不能绑定到当前回复；请刷新后重新核对。")
        try:
            kind = RecruiterReplyType(reply_type)
        except ValueError as exc:
            raise SchedulePlanningError("回复类型不合法。") from exc
        reply = RecruiterReply(
            task_id=task_id,
            plan_version=plan_version,
            communication_id=communication.communication_id,
            reply_type=kind,
            proposed_time=proposed_time,
        )
        from career.workflows.planning_errors import (
            PlanningRecruiterReplyRejectedError,
            PlanningWaitingTypeMismatchError,
        )

        try:
            self._workflow.submit_recruiter_reply(task_id, reply)
        except (PlanningRecruiterReplyRejectedError, PlanningWaitingTypeMismatchError) as exc:
            raise PlanningReplyVersionConflictError(
                "提交的方案版本或模拟沟通记录与当前工作流不一致，已拒绝且未推进；请刷新后重新核对。"
            ) from exc
        return self._view(task_id)

    def resume_task(self, task_id: str, *, confirmed: bool) -> PlanningTaskView:
        if confirmed is not True:
            raise PlanningConfirmationRequiredError("必须由用户明确恢复执行中断的工作流。")
        self._require_task(task_id)
        self._workflow.resume_execution(task_id)
        return self._view(task_id)


__all__ = [
    "PlanningConfirmationRequiredError",
    "PlanningEventExpiredError",
    "PlanningEventNotEligibleError",
    "PlanningEventNotFoundError",
    "PlanningEventTypeUnsupportedError",
    "PlanningReplyVersionConflictError",
    "PlanningTaskNotFoundError",
    "PlanningTaskView",
    "SchedulePlanningError",
    "SchedulePlanningWorkspaceService",
]
