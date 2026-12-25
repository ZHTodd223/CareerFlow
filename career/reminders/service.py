"""P6-B4 只读提醒汇总：从现有业务接口即时计算，不新增任何存储或后台任务。

五类提醒与数据来源（全部是既有真实接口）：

| 提醒 | 数据来源 | 判定 |
|---|---|---|
| 未来 24 小时内的面试及笔试 | ``ScheduleService.list_between`` | kind ∈ {interview, exam} 且开始时间落在 [now, now+24h) |
| 等待人工审批的模拟投递 | ``ApplicationApprovalService.list_task_views`` | 阶段为 awaiting_approval 且尚无决定与回执 |
| 等待用户确认的日程规划 | ``PlanningStore.list_task_records`` + 工作流 ``inspect`` | waiting_type ∈ {registration_confirmation, candidate_selection, communication_confirmation} |
| 等待招聘方回复的规划任务 | 同上 | waiting_type = recruiter_reply |
| 需要人工介入处理的规划任务 | 同上 | outcome ∈ {manual_review, invalid} |

规划类提醒的时间与标题优先取本次 ``run.target``（重规划后可能已更新），
只有它缺失时才回退到原始任务目标。审批与规划各最多扫描 50 条，
命中上限时 message 会明确说明"列表可能不完整"，不把有限结果说成全部待办。

严格只读：本模块没有写仓储、没有定时任务、没有轮询、不发通知、不调用模型，
也不执行任何提醒对应的业务动作。任何一类数据源读取失败都返回
``available=False`` 与失败原因，**不把它显示成"没有待办"**。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging

from career.reminders.models import (
    ReminderGroup,
    ReminderItem,
    ReminderKind,
    ReminderSeverity,
    ReminderSummary,
)
from career.schedule.models import ScheduleKind, TimeRange
from career.workflows.planning_service import inspect_planning_tasks
from career.workflows.planning_state import PlanningOutcome, WaitingType
from career.workflows.state import RunStage

log = logging.getLogger("careerflow")

DEFAULT_WINDOW_HOURS = 24
# 单次汇总最多扫描的任务条数（规划与审批各自独立）。命中上限时页面会明确说明
# "只扫描了最近 N 条、可能不完整"，不把有限结果描述成全部待办。
PLANNING_SCAN_LIMIT = 50
APPROVAL_SCAN_LIMIT = 50
# 提醒只看未来窗口；已结束/已取消/已删除的事项不会出现在这里，因为它们要么不在
# 日程快照里（已删除），要么不在等待/终态集合里（已决定、已登记、已拒绝）。
INTERVIEW_KINDS = (ScheduleKind.INTERVIEW, ScheduleKind.EXAM)
PLANNING_CONFIRMATION_WAITING = (
    WaitingType.REGISTRATION_CONFIRMATION,
    WaitingType.CANDIDATE_SELECTION,
    WaitingType.COMMUNICATION_CONFIRMATION,
)
PLANNING_MANUAL_OUTCOMES = (PlanningOutcome.MANUAL_REVIEW, PlanningOutcome.INVALID)
PLANNING_CONFIRMATION_HINTS = {
    WaitingType.CANDIDATE_SELECTION: "请查看候选时间并确认安排。",
    WaitingType.COMMUNICATION_CONFIRMATION: "请确认是否记录模拟改期沟通。",
    WaitingType.REGISTRATION_CONFIRMATION: "请确认最终登记安排。",
}
SOURCE_SCHEDULE = "日程服务 / ScheduleService"
SOURCE_APPROVAL = "投递审批 / ApplicationApprovalService"
SOURCE_PLANNING = "日程规划 / PlanningStore + 工作流 inspect"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _fmt(value: datetime | None) -> str:
    if value is None:
        return "未提供"
    return value.astimezone().strftime("%Y-%m-%d %H:%M %Z")


def _unavailable(kind: ReminderKind, message: str) -> ReminderGroup:
    """数据源不可用：明确标记，不伪装成空列表。"""
    return ReminderGroup(kind=kind, available=False, message=message, items=[])


def _upcoming_interviews(
    schedule_service, now: datetime, window_hours: int
) -> ReminderGroup:
    kind = ReminderKind.UPCOMING_INTERVIEW
    # 日程查询要求整秒精度，这里统一取整后再构造窗口。
    window_start = _ceil_second(now.astimezone(timezone.utc))
    window_end = window_start + timedelta(hours=window_hours)
    # ScheduleService 要求查询窗口与已存日程使用彼此可解释的时区表示。
    # 提醒的窗口语义是绝对时间；若日程使用 IANA 时区（如 Asia/Shanghai），
    # 直接用 UTC 窗口会被时区一致性校验拒绝。按已存日程的时区表达同一窗口，
    # 不改动绝对时刻，也不做隐式数据转换。
    query_start, query_end = window_start, window_end
    try:
        list_all = getattr(schedule_service, "list_all", None)
        existing = list_all() if callable(list_all) else []
        if existing:
            zone = existing[0].time_range.start.tzinfo
            if zone is not None:
                query_start = window_start.astimezone(zone)
                query_end = window_end.astimezone(zone)
    except Exception:
        log.warning("Reminder schedule read failed", exc_info=True)
        return _unavailable(kind, "近期日程暂时无法读取，请稍后重试。")
    try:
        items = schedule_service.list_between(
            TimeRange(start=query_start, end=query_end)
        )
    except Exception:  # 日程数据不可读时不猜测
        log.warning("Reminder upcoming schedule read failed", exc_info=True)
        return _unavailable(kind, "近期日程暂时无法读取，请稍后重试。")

    reminders: list[ReminderItem] = []
    for item in items:
        if item.kind not in INTERVIEW_KINDS:
            continue
        start = item.time_range.start.astimezone(timezone.utc)
        if not (window_start <= start < window_end):
            continue
        label = "面试" if item.kind is ScheduleKind.INTERVIEW else "笔试"
        reminders.append(
            ReminderItem(
                kind=kind,
                severity=ReminderSeverity.ATTENTION,
                title=f"{label}：{item.title}",
                detail=(
                    f"开始于 {_fmt(item.time_range.start)}，"
                    f"结束于 {_fmt(item.time_range.end)}"
                    + (f"；地点：{item.location}" if item.location else "")
                ),
                reference_id=item.item_id,
                due_at=item.time_range.start,
                source=SOURCE_SCHEDULE,
                task_label=label,
                business_name=item.title,
                action_hint="请提前准备并按时参加。",
                ends_at=item.time_range.end,
                location=item.location,
            )
        )
    reminders.sort(key=lambda item: item.due_at or now)
    return ReminderGroup(
        kind=kind,
        available=True,
        message=f"未来 {window_hours} 小时内的面试与笔试。",
        items=reminders,
    )


def _pending_approvals(approval_service) -> ReminderGroup:
    kind = ReminderKind.PENDING_APPROVAL
    if approval_service is None:
        return _unavailable(kind, "未接入模拟投递审批服务，无法读取待审批任务。")
    try:
        views = approval_service.list_task_views(limit=APPROVAL_SCAN_LIMIT)
    except Exception:
        log.warning("Reminder approval task read failed", exc_info=True)
        return _unavailable(kind, "待审批任务暂时无法读取，请稍后重试。")

    reminders: list[ReminderItem] = []
    for view in views:
        if view.run.stage is not RunStage.AWAITING_APPROVAL:
            continue
        # 已有决定或已有回执的任务不再算"等待人工审批"。
        if view.record.decision is not None or view.receipt is not None:
            continue
        task = view.task
        reminders.append(
            ReminderItem(
                kind=kind,
                severity=ReminderSeverity.ATTENTION,
                title=f"待审批的模拟投递：{task.action}",
                detail=(
                    f"投递记录 {task.application_id} ｜ 材料 {task.material_id or '未提供'} ｜ "
                    f"创建于 {_fmt(view.record.created_at)}"
                    + (f" ｜ {view.stale_reason}" if view.stale_reason else "")
                ),
                reference_id=task.task_id,
                due_at=view.record.created_at,
                source=SOURCE_APPROVAL,
                task_label="模拟投递",
                business_name="",
                action_hint=(
                    "该审批绑定已失效，请前往投递管理重新发起。"
                    if view.stale_reason
                    else "请确认投递材料后完成审批。"
                ),
                application_id=task.application_id,
            )
        )
    reminders.sort(key=lambda item: item.due_at or datetime.min.replace(tzinfo=timezone.utc))
    message = "等待你人工批准或拒绝的模拟投递任务。"
    if len(views) >= APPROVAL_SCAN_LIMIT:
        # 命中扫描上限：可能还有更早的待审批任务没被读到，必须说明。
        message += (
            f"（本次只扫描了最近 {APPROVAL_SCAN_LIMIT} 条审批任务，"
            "更早的任务未纳入汇总，列表可能不完整。）"
        )
    return ReminderGroup(
        kind=kind,
        available=True,
        truncated=len(views) >= APPROVAL_SCAN_LIMIT,
        message=message,
        items=reminders,
    )


def _planning_groups(planning_store, planning_workflow) -> list[ReminderGroup]:
    """一次读取规划任务并分到三类提醒里；读取失败时三类都标记不可用。"""
    kinds = (
        ReminderKind.PLANNING_CONFIRMATION,
        ReminderKind.RECRUITER_REPLY,
        ReminderKind.PLANNING_MANUAL,
    )
    if planning_store is None or planning_workflow is None:
        message = "未接入日程规划服务，无法读取规划任务状态。"
        return [_unavailable(kind, message) for kind in kinds]
    try:
        records = planning_store.list_task_records(limit=PLANNING_SCAN_LIMIT)
    except Exception:
        log.warning("Reminder planning task read failed", exc_info=True)
        message = "规划任务暂时无法读取，请稍后重试。"
        return [_unavailable(kind, message) for kind in kinds]

    confirmation: list[ReminderItem] = []
    recruiter: list[ReminderItem] = []
    manual: list[ReminderItem] = []
    inspect_failures = 0
    runs = inspect_planning_tasks(planning_workflow, [record.task.task_id for record in records])
    for record in records:
        task = record.task
        run = runs[task.task_id]
        if isinstance(run, Exception):
            log.warning("Reminder planning task inspect failed: task_id=%s", task.task_id, exc_info=run)
            # 单个任务读不到进度时跳过它，但整组仍标记为"部分不可用"。
            inspect_failures += 1
            continue
        # 优先使用本次 run 记录的目标：重规划后 target 可能已更新，
        # 用原始任务目标会显示过期的时间与标题。缺失时才回退。
        target = run.target if run.target is not None else task.target
        title = target.title
        target_start = target.time_range.start
        if run.waiting_type in PLANNING_CONFIRMATION_WAITING:
            confirmation.append(
                ReminderItem(
                    kind=ReminderKind.PLANNING_CONFIRMATION,
                    severity=ReminderSeverity.ATTENTION,
                    title=f"待你确认的日程规划：{title}",
                    detail=(
                        f"等待类型：{run.waiting_type.value} ｜ 方案版本 {run.plan_version} ｜ "
                        f"目标时段开始于 {_fmt(target_start)}"
                    ),
                    reference_id=task.task_id,
                    due_at=target_start,
                    source=SOURCE_PLANNING,
                    task_label="日程规划",
                    business_name=title,
                    action_hint=PLANNING_CONFIRMATION_HINTS.get(
                        run.waiting_type, "请确认日程规划安排。"
                    ),
                    ends_at=target.time_range.end,
                )
            )
        elif run.waiting_type is WaitingType.RECRUITER_REPLY:
            recruiter.append(
                ReminderItem(
                    kind=ReminderKind.RECRUITER_REPLY,
                    severity=ReminderSeverity.INFO,
                    title=f"等待招聘方回复：{title}",
                    detail=(
                        f"方案版本 {run.plan_version} ｜ 目标时段开始于 {_fmt(target_start)}。"
                        "招聘方尚未回复，不需要你立刻操作。"
                    ),
                    reference_id=task.task_id,
                    due_at=target_start,
                    source=SOURCE_PLANNING,
                    task_label="日程规划",
                    business_name=title,
                    action_hint="招聘方尚未回复，暂无需操作。",
                    ends_at=target.time_range.end,
                )
            )
        elif run.outcome in PLANNING_MANUAL_OUTCOMES:
            manual.append(
                ReminderItem(
                    kind=ReminderKind.PLANNING_MANUAL,
                    severity=ReminderSeverity.ATTENTION,
                    title=f"需要人工介入的规划任务：{title}",
                    detail=(
                        f"结局：{run.outcome.value}"
                        + (f" ｜ 原因：{run.invalid_reason}" if run.invalid_reason else "")
                        + (
                            " ｜ " + "；".join(run.manual_reasons)
                            if run.manual_reasons
                            else ""
                        )
                    ),
                    reference_id=task.task_id,
                    due_at=target_start,
                    source=SOURCE_PLANNING,
                    task_label="日程规划",
                    business_name=title,
                    action_hint="规划未能自动完成，请前往智能日程查看原因并处理。",
                    ends_at=target.time_range.end,
                )
            )

    def group(kind: ReminderKind, message: str, items: list[ReminderItem]) -> ReminderGroup:
        notes: list[str] = []
        if len(records) >= PLANNING_SCAN_LIMIT:
            # 扫描有上限：命中了上限就说明可能还有没读到的任务，
            # 不能把这一批结果说成"全部待办"。
            notes.append(
                f"本次只扫描了最近 {PLANNING_SCAN_LIMIT} 条规划任务，"
                "更早的任务未纳入汇总，列表可能不完整。"
            )
        if inspect_failures:
            notes.append(
                f"另有 {inspect_failures} 条任务读取进度失败，未计入本组；"
                "这不代表它们没有待办。"
            )
        if notes:
            message = message + "（" + " ".join(notes) + "）"
        items.sort(key=lambda item: item.due_at or datetime.min.replace(tzinfo=timezone.utc))
        return ReminderGroup(
            kind=kind,
            # 部分失败时仍然展示已成功读取的条目，同时标记为部分不可用：
            # 两者都要，不能因为"有内容"就把失败掩盖掉。
            available=inspect_failures == 0,
            truncated=len(records) >= PLANNING_SCAN_LIMIT,
            message=message,
            items=items,
        )

    return [
        group(
            ReminderKind.PLANNING_CONFIRMATION,
            "等待你确认候选时段、改期沟通或最终登记。",
            confirmation,
        ),
        group(
            ReminderKind.RECRUITER_REPLY,
            "已发出模拟沟通，等待招聘方回复。",
            recruiter,
        ),
        group(
            ReminderKind.PLANNING_MANUAL,
            "规划已转人工，需要你自己判断下一步。",
            manual,
        ),
    ]


class ReminderService:
    """只读提醒汇总。所有依赖都是既有业务接口，可注入替身便于测试。"""

    def __init__(
        self,
        *,
        schedule_service=None,
        approval_service=None,
        planning_store=None,
        planning_workflow=None,
        clock=None,
    ) -> None:
        self._schedule = schedule_service
        self._approvals = approval_service
        self._planning_store = planning_store
        self._planning_workflow = planning_workflow
        self._clock = clock or _utc_now

    def summarize(self, *, window_hours: int = DEFAULT_WINDOW_HOURS) -> ReminderSummary:
        """即时计算一次提醒汇总；不写任何数据，也不触发任何业务动作。"""
        if isinstance(window_hours, bool) or not isinstance(window_hours, int):
            raise ValueError("window_hours 必须是整数")
        if not 1 <= window_hours <= 168:
            raise ValueError("window_hours 必须在 1–168 之间")
        now = self._clock()
        groups: list[ReminderGroup] = []
        if self._schedule is None:
            groups.append(
                _unavailable(
                    ReminderKind.UPCOMING_INTERVIEW,
                    "未接入日程服务，无法读取未来面试与笔试。",
                )
            )
        else:
            groups.append(_upcoming_interviews(self._schedule, now, window_hours))
        groups.append(_pending_approvals(self._approvals))
        groups.extend(_planning_groups(self._planning_store, self._planning_workflow))
        return ReminderSummary(checked_at=now, window_hours=window_hours, groups=groups)


__all__ = [
    "DEFAULT_WINDOW_HOURS",
    "INTERVIEW_KINDS",
    "PLANNING_CONFIRMATION_WAITING",
    "PLANNING_MANUAL_OUTCOMES",
    "ReminderService",
]
def _ceil_second(value: datetime) -> datetime:
    """把时刻向上取整到整秒。

    ``ScheduleService`` 只接受整秒精度的查询窗口（微秒会被判为非法输入）。
    向上取整而不是截断：已经开始的面试不算"未来"，不会被误报成待办。
    """
    whole = value.replace(microsecond=0)
    return whole if whole == value else whole + timedelta(seconds=1)
