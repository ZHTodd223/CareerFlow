"""L5-B3 最小日程规划页面：邮件事件 → SchedulePlanningWorkflow → 共享日程仓储。

应用层只做三件事：

1. 把用户从邮件事件详情选择并核对的事件，构造为真实 PlanningTask 并加入会话内任务表；
2. 把 PlanningRun 展示成 Streamlit 控件，所有恢复动作都调用现有 SchedulePlanningWorkflow
   的方法（start / choose_candidate / decide_communication / decide_registration /
   submit_recruiter_reply / resume_execution / inspect）；不复制状态机、不重写冲突/登记校验；
3. 在规划页使用 I1 的 ``get_schedule_repository()`` 同一个会话内存仓储实例；工作流与任务表
   实例存放在 ``st.session_state`` 中，普通 rerun / 页面切换稳定，进程重启不保留。

真实邮件事件只作为展示与人工关联来源；模拟沟通记录不是真实邮件发送，B2 的事件类型不被
自动等同于招聘方回复类型。
"""

from datetime import datetime, timezone
import hashlib
import json
from zoneinfo import ZoneInfo

import streamlit as st
from pydantic import ValidationError

from career.mail import JobMailEvent, MailEventStatus, MailEventType
from career.mail.event_repository import SqliteMailEventRepository
from career.mail.models import MailboxKey
from career.mail.settings import MailSettings
from career.planning import ConflictDecisionService, TargetSchedule
from career.db.errors import RepositoryError
from career.db.planning_repository import PlanningStore, build_planning_store
from career.schedule.mail_models import ScheduleMailSource
from career.schedule.models import ScheduleKind, TimeRange
from career.schedule_page import get_schedule_repository
from career.workflows.checkpoint import default_checkpoint_path, memory_checkpointer
from career.workflows.planning_errors import (
    PlanningRecruiterReplyRejectedError,
    PlanningWaitingTypeMismatchError,
    PlanningWorkflowError,
)
from career.workflows.planning_state import (
    ConfirmationDecision,
    PlanningOutcome,
    PlanningReplyConsumption,
    PlanningRun,
    PlanningStage,
    PlanningTask,
    PlanningTaskLink,
    RecruiterReply,
    RecruiterReplyType,
    RegistrationConfirmationRequest,
    ReplyConsumptionStatus,
    WaitingType,
)
from career.workflows.planning_ids import planning_task_id_for_event as _planning_task_id_for_event
from career.workflows.planning_service import PlanningWorkflowService, recover_confirmed_reply_with
from career.workflows.schedule_planning import SchedulePlanningWorkflow

BEIJING = ZoneInfo("Asia/Shanghai")
PLANNING_PAGE_TITLE = "日程规划"
PLANNING_PAGE_ICON = ":material/event_note:"

PLANNING_SELECTED_EVENT_KEY = "l5b3_planning_selected_event"
PLANNING_RUNTIME_KEY = "l5b3_planning_runtime"
PLANNING_TASK_LINKS_KEY = "l5b3_planning_task_links"
PLANNING_REPLY_LINKS_KEY = "l5b3_planning_reply_links"
PLANNING_STORE_KEY = "l5c_planning_store"
PLANNING_CHECKPOINT_PATH = default_checkpoint_path()

EVENT_TYPE_LABELS = {
    MailEventType.INTERVIEW: "面试邀请",
    MailEventType.WRITTEN_TEST: "笔试通知",
    MailEventType.DEADLINE: "截止提醒",
    MailEventType.RESCHEDULE: "改期通知",
    MailEventType.CANCELLATION: "取消通知",
    MailEventType.UNKNOWN: "未知事件",
}
EVENT_STATUS_LABELS = {
    MailEventStatus.EXTRACTED: "已抽取（待用户核对）",
    MailEventStatus.NEEDS_REVIEW: "待人工核对",
    MailEventStatus.LINKED: "已关联（不等同于用户确认）",
}
REPLY_TYPE_LABELS = {
    RecruiterReplyType.ACCEPT.value: "接受当前候选时段",
    RecruiterReplyType.REJECT.value: "拒绝当前候选时段",
    RecruiterReplyType.PROPOSE_NEW_TIME.value: "提出新的具体时段",
}
PLANNABLE_EVENT_TYPES = (MailEventType.INTERVIEW, MailEventType.WRITTEN_TEST)


def planning_task_id_for_event(event: JobMailEvent) -> str:
    """确定性任务 ID：包含邮箱范围（账户/文件夹）与来源事件 ID，用于防重复创建。"""
    if not isinstance(event, JobMailEvent):
        raise TypeError("event 必须是 JobMailEvent")
    return _planning_task_id_for_event(event)


def planning_page():
    """返回与 app.py 导航一致的 callable Page 对象，供邮件页 st.switch_page 使用。"""
    return st.Page(
        render_planning_page, title=PLANNING_PAGE_TITLE, icon=PLANNING_PAGE_ICON
    )


def _runtime():
    """会话内稳定的业务仓储 + 工作流门面；memory 用内存检查点，mysql 用 SQLite。"""
    repository = get_schedule_repository()
    store = get_planning_store()
    runtime = st.session_state.get(PLANNING_RUNTIME_KEY)
    if (
        isinstance(runtime, dict)
        and runtime.get("source") is store
        and "workflow" in runtime
        and runtime.get("repository") is repository
    ):
        return runtime
    if store.backend == "mysql":
        workflow = PlanningWorkflowService(
            store, repository, checkpoint_path=PLANNING_CHECKPOINT_PATH
        )
    else:
        workflow = SchedulePlanningWorkflow(
            store, repository, checkpointer=memory_checkpointer(), registrations=store
        )
    runtime = {
        "source": store,
        "store": store,
        "workflow": workflow,
        "repository": repository,
    }
    st.session_state[PLANNING_RUNTIME_KEY] = runtime
    return runtime


def get_planning_store() -> PlanningStore:
    """当前会话唯一共享的规划业务仓储；memory/mysql 按 I2 配置装配，失败不降级。"""
    store = st.session_state.get(PLANNING_STORE_KEY)
    if isinstance(store, PlanningStore):
        return store
    store = build_planning_store()
    st.session_state[PLANNING_STORE_KEY] = store
    return store


def get_planning_task_source() -> PlanningStore:
    return _runtime()["source"]


def get_planning_workflow() -> SchedulePlanningWorkflow | PlanningWorkflowService:
    return _runtime()["workflow"]


def get_planning_run_for_event(event: JobMailEvent) -> PlanningRun | None:
    """只读查看某邮件事件已有关联任务进度（重启后从持久化任务表查找）。"""
    task_id = planning_task_id_for_event(event)
    store = get_planning_store()
    if store.get_task(task_id) is None:
        return None
    return get_planning_workflow().inspect(task_id)


def get_direct_schedule_source_for_event(event: JobMailEvent) -> ScheduleMailSource | None:
    """查询该邮件事件是否已有直接登记的日程来源关联（不通过 note 文本）。"""
    return get_planning_store().get_direct_schedule_source(
        event.mailbox.account_id, event.mailbox.mailbox, event.event_id
    )


def _task_link(task_id: str) -> dict | None:
    links = st.session_state.get(PLANNING_TASK_LINKS_KEY)
    if isinstance(links, dict):
        link = links.get(task_id)
        if isinstance(link, dict):
            return dict(link)
    stored = get_planning_store().get_task_link(task_id)
    if stored is None:
        return None
    return _task_link_dict(task_id, stored)


def _task_link_dict(task_id: str, link: PlanningTaskLink) -> dict:
    return {
        "task_id": task_id,
        "account_id": link.account_id,
        "mailbox": link.mailbox,
        "event_id": link.event_id,
        "source_message_id": link.source_message_id,
        "event_index": link.event_index,
        "event_type": link.event_type,
    }


def _ensure_task_link(event: JobMailEvent, task_id: str) -> None:
    link = PlanningTaskLink(
        account_id=event.mailbox.account_id,
        mailbox=event.mailbox.mailbox,
        event_id=event.event_id,
        source_message_id=event.source_message_id,
        event_index=event.event_index,
        event_type=event.event_type.value,
    )
    get_planning_store().set_task_link(task_id, link)
    links = st.session_state.get(PLANNING_TASK_LINKS_KEY)
    if not isinstance(links, dict):
        links = {}
        st.session_state[PLANNING_TASK_LINKS_KEY] = links
    links.setdefault(task_id, _task_link_dict(task_id, link))


def create_planning_task_from_event(
    event: JobMailEvent,
    *,
    title: str,
    target_start: datetime,
    target_end: datetime,
    candidate_windows: list[TimeRange],
    buffer_minutes: int = 0,
    confirmed: bool = False,
) -> str:
    """在用户显式确认后创建真实 PlanningTask；同一邮箱/事件 ID 重复调用返回原任务。"""
    if not isinstance(event, JobMailEvent):
        raise ValueError("event 必须是 JobMailEvent")
    if confirmed is not True:
        raise ValueError("必须先由用户明确核对事件证据并确认，才能创建规划任务。")
    if event.event_type not in PLANNABLE_EVENT_TYPES:
        raise ValueError("日程规划只接受面试邀请或笔试通知事件。")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("规划日程标题不能为空")
    if not isinstance(candidate_windows, (list, tuple)) or not candidate_windows:
        raise ValueError("候选时间窗口不能为空")
    kind = (
        ScheduleKind.INTERVIEW
        if event.event_type is MailEventType.INTERVIEW
        else ScheduleKind.EXAM
    )
    task_id = planning_task_id_for_event(event)
    source = get_planning_task_source()
    workflow = get_planning_workflow()
    existing = source.get_task(task_id)
    if existing is not None:
        _ensure_task_link(event, task_id)
        run = workflow.inspect(task_id)
        if run.stage is PlanningStage.NOT_STARTED:
            workflow.start(task_id)
        return task_id

    if source.get_direct_schedule_source(
        event.mailbox.account_id, event.mailbox.mailbox, event.event_id
    ) is not None:
        raise ValueError("该邮件事件已直接登记日程，不能同时进入规划；请人工处理")
    if source.get_registration(task_id) is not None:
        raise ValueError("该邮件事件已有规划登记记录，不能重新创建规划任务")
    task = PlanningTask(
        task_id=task_id,
        target=TargetSchedule(
            title=title.strip(),
            kind=kind,
            time_range=TimeRange(start=target_start, end=target_end),
        ),
        candidate_windows=list(candidate_windows),
        buffer_minutes=buffer_minutes,
    )
    source.add_task(task, link=PlanningTaskLink(
        account_id=event.mailbox.account_id,
        mailbox=event.mailbox.mailbox,
        event_id=event.event_id,
        source_message_id=event.source_message_id,
        event_index=event.event_index,
        event_type=event.event_type.value,
    ))
    _ensure_task_link(event, task_id)
    workflow.start(task_id)
    return task_id


def _stable_digest(payload: dict) -> str:
    material = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def reply_confirmation_fingerprint(
    *,
    task_id: str,
    plan_version: int,
    communication_id: str,
    event: JobMailEvent,
    reply_type: RecruiterReplyType | str,
    proposed_time: TimeRange | None = None,
) -> str:
    """人工回复确认的内容指纹：任务/版本/沟通记录/邮件事件/回复类型/新具体时段。"""
    if isinstance(reply_type, RecruiterReplyType):
        reply_value = reply_type.value
    else:
        reply_value = str(reply_type)
    proposed = None
    if proposed_time is not None:
        if not isinstance(proposed_time, TimeRange):
            raise ValueError("proposed_time 必须是 TimeRange 或 None")
        proposed = {
            "start": proposed_time.start.astimezone(timezone.utc).isoformat(),
            "end": proposed_time.end.astimezone(timezone.utc).isoformat(),
        }
    payload = {
        "task_id": task_id,
        "plan_version": plan_version,
        "communication_id": communication_id,
        "mail_account_id": event.mailbox.account_id,
        "mailbox": event.mailbox.mailbox,
        "event_id": event.event_id,
        "source_message_id": event.source_message_id,
        "event_type": event.event_type.value,
        "reply_type": reply_value,
        "proposed_time": proposed,
    }
    return _stable_digest(payload)


def _reply_event_key(event: JobMailEvent) -> tuple[str, str, str]:
    return (event.mailbox.account_id, event.mailbox.mailbox, event.event_id)


def _consumed_reply_event_keys() -> set[tuple[str, str, str]]:
    """已被成功关联/消费的回复事件 key（持久化记录 + 旧会话审计镜像）。"""
    links = st.session_state.get(PLANNING_REPLY_LINKS_KEY)
    consumed: set[tuple[str, str, str]] = set()
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            account_id = link.get("mail_account_id")
            mailbox = link.get("mailbox")
            event_id = link.get("event_id")
            if all(isinstance(value, str) and value for value in (account_id, mailbox, event_id)):
                consumed.add((account_id, mailbox, event_id))
    for record in get_planning_store().list_replies(limit=1000):
        consumed.add(record.event_key)
    return consumed


def _reply_event_consumed(event: JobMailEvent) -> bool:
    return _reply_event_key(event) in _consumed_reply_event_keys()


def _record_reply_link(event, *, task_id, plan_version, communication_id, reply_type, proposed_time, updated, confirmation_token):
    links = st.session_state.get(PLANNING_REPLY_LINKS_KEY)
    if not isinstance(links, list):
        links = []
        st.session_state[PLANNING_REPLY_LINKS_KEY] = links
    links.append(
        {
            "task_id": task_id,
            "plan_version": plan_version,
            "communication_id": communication_id,
            "mail_account_id": event.mailbox.account_id,
            "mailbox": event.mailbox.mailbox,
            "event_id": event.event_id,
            "source_message_id": event.source_message_id,
            "event_type": event.event_type.value,
            "reply_type": reply_type.value,
            "confirmation_token": confirmation_token,
            "proposed_time": (
                proposed_time.model_dump(mode="json") if proposed_time is not None else None
            ),
            "result_plan_version": updated.plan_version,
            "result_stage": updated.stage.value,
            "result_waiting_type": updated.waiting_type.value if updated.waiting_type else None,
            "result_outcome": updated.outcome.value if updated.outcome else None,
        }
    )


def submit_recruiter_reply_from_event(
    event: JobMailEvent,
    *,
    task_id: str,
    plan_version: int,
    communication_id: str,
    reply_type: RecruiterReplyType,
    proposed_time: TimeRange | None = None,
    confirmed: bool = False,
    confirmation_token: str | None = None,
) -> PlanningRun:
    """人工核对邮件事件关系后的招聘方模拟回复入口；所有绑定校验后调用既有门面。"""
    if not isinstance(event, JobMailEvent):
        raise ValueError("event 必须是 JobMailEvent")
    if confirmed is not True:
        raise ValueError("必须先由用户明确核对所选邮件事件与任务/模拟沟通的关联，再提交回复。")
    if isinstance(reply_type, str):
        try:
            reply_type = RecruiterReplyType(reply_type)
        except ValueError:
            raise ValueError("回复类型必须是 accept / reject / propose_new_time") from None
    if not isinstance(reply_type, RecruiterReplyType):
        raise ValueError("回复类型必须是 RecruiterReplyType")
    if _reply_event_consumed(event):
        raise PlanningRecruiterReplyRejectedError(
            "该邮件事件已被成功关联为招聘方回复（会话内已消费），不能重复用于当前轮次或其他规划任务。"
        )
    task_link = _task_link(task_id)
    if task_link is None:
        raise PlanningRecruiterReplyRejectedError(
            "任务缺少来源邮件事件关联，无法可靠确认回复关系；请人工处理，不自动推进。"
        )
    if (
        event.mailbox.account_id != task_link.get("account_id")
        or event.mailbox.mailbox != task_link.get("mailbox")
    ):
        raise PlanningRecruiterReplyRejectedError(
            "所选邮件事件与任务的来源邮箱范围不一致，不能关联；请人工处理。"
        )
    if event.event_id == task_link.get("event_id"):
        raise PlanningRecruiterReplyRejectedError(
            "所选邮件事件是创建此规划任务的原始邀请，不能作为招聘方回复；请选择实际回复。"
        )
    workflow = get_planning_workflow()
    run = workflow.inspect(task_id)
    if (
        run.stage is not PlanningStage.AWAITING_INPUT
        or run.waiting_type is not WaitingType.RECRUITER_REPLY
    ):
        raise PlanningWaitingTypeMismatchError(
            "当前任务不在等待招聘方回复，不能提交招聘方回复；任务状态不变。"
        )
    communication = run.simulated_communication
    if (
        communication is None
        or plan_version != run.plan_version
        or communication_id != communication.communication_id
    ):
        raise PlanningRecruiterReplyRejectedError(
            "回复绑定的任务版本或模拟沟通记录与当前任务不一致；已拒绝且未推进。"
        )
    expected_token = reply_confirmation_fingerprint(
        task_id=task_id,
        plan_version=plan_version,
        communication_id=communication_id,
        event=event,
        reply_type=reply_type,
        proposed_time=proposed_time,
    )
    if not isinstance(confirmation_token, str) or confirmation_token != expected_token:
        raise ValueError(
            "人工确认未绑定当前任务/方案版本/沟通记录与实际回复内容（事件、回复类型、新时段），"
            "旧确认已失效；请重新核对并确认。"
        )
    now = datetime.now(timezone.utc)
    store = get_planning_store()
    consumption = PlanningReplyConsumption(
        operation_id=confirmation_token,
        content_fingerprint=confirmation_token,
        task_id=task_id,
        plan_version=plan_version,
        communication_id=communication_id,
        source_account_id=event.mailbox.account_id,
        source_mailbox=event.mailbox.mailbox,
        source_event_id=event.event_id,
        source_message_id=event.source_message_id,
        reply_type=reply_type,
        proposed_time=proposed_time,
        status=ReplyConsumptionStatus.PENDING,
        created_at=now,
        updated_at=now,
    )
    # 先写待处理消费记录（MySQL 唯一约束），再推进工作流；崩溃后可按记录受控恢复。
    store.reserve_reply(consumption)
    reply = RecruiterReply(
        task_id=task_id,
        plan_version=plan_version,
        communication_id=communication_id,
        reply_type=reply_type,
        proposed_time=proposed_time,
    )
    updated = workflow.submit_recruiter_reply(task_id, reply)
    store.update_reply_result(
        confirmation_token,
        status=ReplyConsumptionStatus.APPLIED,
        result_stage=updated.stage.value,
        result_plan_version=updated.plan_version,
        result_waiting_type=updated.waiting_type.value if updated.waiting_type else "",
        result_outcome=updated.outcome.value if updated.outcome else "",
    )
    _record_reply_link(
        event,
        task_id=task_id,
        plan_version=plan_version,
        communication_id=communication_id,
        reply_type=reply_type,
        proposed_time=proposed_time,
        updated=updated,
        confirmation_token=confirmation_token,
    )
    return updated


def recover_confirmed_reply(operation_id: str) -> PlanningRun:
    """受控恢复已确认回复（页面入口委托给纯业务 helper）。"""
    return recover_confirmed_reply_with(
        get_planning_store(), get_planning_workflow(), operation_id
    )


def _render_pending_reply_records(workflow, task_id: str, run: PlanningRun) -> None:
    """展示已持久化的待处理回复：匹配原等待点可恢复；不匹配则绝不再次投递。"""
    try:
        pending = get_planning_store().list_replies(
            task_id=task_id, status=ReplyConsumptionStatus.PENDING
        )
    except RepositoryError as exc:
        st.error(f"无法读取回复消费记录：{exc}")
        return
    if not pending:
        return
    st.warning("存在已持久化但尚未确认推进的已核对回复记录；不会自动重复投递。")
    communication = run.simulated_communication
    for record in pending:
        st.caption(
            f"回复记录 {record.operation_id[:12]}… ｜ 任务 {record.task_id} ｜ 方案 v{record.plan_version} ｜ "
            f"communication={record.communication_id} ｜ {record.reply_type.value} ｜ 状态={record.status.value}"
        )
        matches = (
            run.stage is PlanningStage.AWAITING_INPUT
            and run.waiting_type is WaitingType.RECRUITER_REPLY
            and run.plan_version == record.plan_version
            and communication is not None
            and communication.communication_id == record.communication_id
        )
        if matches:
            if st.button(
                "继续处理已确认回复（仅在原等待点匹配时）",
                key=f"planning_recover_reply_{record.operation_id}",
            ):
                _call_workflow_action(recover_confirmed_reply, record.operation_id)
        else:
            st.warning(
                "该回复记录与当前任务等待点/方案版本/沟通记录不匹配（工作流可能已推进）；"
                "不会再次投递或用于新方案，请人工核对处理。"
            )


def _fmt_dt(value: datetime | None) -> str:
    if value is None:
        return "未确定"
    return value.strftime("%Y-%m-%d %H:%M %z")


def _local_datetime(date_text: str, time_text: str, label: str) -> datetime:
    date_part = str(date_text or "").strip()
    time_part = str(time_text or "").strip()
    if not date_part or not time_part:
        raise ValueError(f"{label}需要填写日期（YYYY-MM-DD）和时间（HH:MM）。")
    try:
        parsed = datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError(f"{label}格式无效，请使用日期 YYYY-MM-DD、时间 HH:MM。") from None
    return parsed.replace(tzinfo=BEIJING)


def _default_task_title(event: JobMailEvent) -> str:
    parts = [EVENT_TYPE_LABELS[event.event_type]]
    if event.company.strip():
        parts.append(event.company.strip())
    if event.position.strip():
        parts.append(event.position.strip())
    return " - ".join(parts)[:200]


def _event_evidence(event: JobMailEvent) -> None:
    if not event.evidence:
        st.caption("没有通过证据校验的原文字段证据。")
        return
    field_labels = {
        "event_type": "事件类型",
        "company": "公司",
        "position": "岗位",
        "event_time": "活动时间",
        "location": "地点",
        "deadline": "截止时间",
    }
    for field_name, quote in event.evidence.items():
        st.text(
            f"{field_labels.get(field_name, field_name)}：{quote}"
        )
    st.caption("证据为邮件正文逐字片段；逐字存在不等于事实已被人工核实。")


def _call_workflow_action(action, *args, **kwargs) -> None:
    try:
        action(*args, **kwargs)
    except (PlanningWorkflowError, ValidationError, ValueError, RepositoryError) as exc:
        st.error(f"未能推进工作流：{exc}")
    else:
        st.rerun()


def _render_creation_form(event: JobMailEvent) -> str | None:
    st.subheader("创建规划任务（必须由用户核对并补全）")
    st.caption(
        "已识别/已关联不等于用户已确认；活动时间来自邮件事件或你的填写，结束时间、候选窗口和缓冲必须由你补全。"
    )
    event_id = event.event_id
    default_start = None
    if event.event_time is not None:
        local = event.event_time.astimezone(BEIJING)
        default_start = (local.strftime("%Y-%m-%d"), local.strftime("%H:%M"))
    st.text_input("规划日程标题", value=_default_task_title(event), key=f"planning_title_{event_id}")
    title = st.session_state[f"planning_title_{event_id}"]
    start_cols = st.columns(2)
    start_date = start_cols[0].text_input(
        "活动开始日期（YYYY-MM-DD）",
        value=default_start[0] if default_start else "",
        key=f"planning_target_date_{event_id}",
    )
    start_time = start_cols[1].text_input(
        "活动开始时间（HH:MM）",
        value=default_start[1] if default_start else "",
        key=f"planning_target_time_{event_id}",
    )
    end_cols = st.columns(2)
    end_date = end_cols[0].text_input(
        "活动结束日期（YYYY-MM-DD）", value="", key=f"planning_target_end_date_{event_id}"
    )
    end_time = end_cols[1].text_input(
        "活动结束时间（HH:MM）", value="", key=f"planning_target_end_time_{event_id}"
    )
    st.caption(
        "结束时间不会自动推断；活动时间为空时需由你填写，绝不会用邮件截止时间冒充活动时间。"
    )
    window_count = st.number_input(
        "候选窗口数量（1–3）", min_value=1, max_value=3, value=1, step=1,
        key=f"planning_window_count_{event_id}",
    )
    for index in range(int(window_count)):
        st.markdown(f"**候选窗口 {index + 1}**")
        w = st.columns(4)
        w[0].text_input(
            f"候选窗口 {index + 1} 开始日期（YYYY-MM-DD）", value="",
            key=f"planning_win_{event_id}_{index}_start_date",
        )
        w[1].text_input(
            f"候选窗口 {index + 1} 开始时间（HH:MM）", value="",
            key=f"planning_win_{event_id}_{index}_start_time",
        )
        w[2].text_input(
            f"候选窗口 {index + 1} 结束日期（YYYY-MM-DD）", value="",
            key=f"planning_win_{event_id}_{index}_end_date",
        )
        w[3].text_input(
            f"候选窗口 {index + 1} 结束时间（HH:MM）", value="",
            key=f"planning_win_{event_id}_{index}_end_time",
        )
    buffer_minutes = st.number_input(
        "缓冲分钟数", min_value=0, value=0, step=5,
        key=f"planning_buffer_{event_id}",
    )
    confirmed = st.checkbox(
        "我已逐条核对以上邮件事件证据与待核对提示，并确认以上活动时间和候选窗口均由我明确补全/确认",
        key=f"planning_confirm_{event_id}",
    )
    if st.button(
        "确认并创建规划任务",
        key=f"planning_create_{event_id}",
        disabled=not confirmed,
    ):
        if not confirmed:
            st.error("必须先勾选人工核对确认。")
            return None
        try:
            target_start = _local_datetime(start_date, start_time, "开始时间")
            target_end = _local_datetime(end_date, end_time, "结束时间")
            windows = []
            for index in range(int(window_count)):
                w_start = _local_datetime(
                    st.session_state[f"planning_win_{event_id}_{index}_start_date"],
                    st.session_state[f"planning_win_{event_id}_{index}_start_time"],
                    f"候选窗口 {index + 1} 开始时间",
                )
                w_end = _local_datetime(
                    st.session_state[f"planning_win_{event_id}_{index}_end_date"],
                    st.session_state[f"planning_win_{event_id}_{index}_end_time"],
                    f"候选窗口 {index + 1} 结束时间",
                )
                windows.append(TimeRange(start=w_start, end=w_end))
            return create_planning_task_from_event(
                event,
                title=title,
                target_start=target_start,
                target_end=target_end,
                candidate_windows=windows,
                buffer_minutes=int(buffer_minutes),
                confirmed=True,
            )
        except (ValueError, ValidationError) as exc:
            st.error(f"无法创建规划任务：{exc}")
            return None
    return None


def _render_decision_display(task_id: str, run: PlanningRun) -> None:
    decision = None
    if run.stage in (PlanningStage.AWAITING_INPUT, PlanningStage.INTERRUPTED):
        try:
            task = get_planning_task_source().get_task(task_id)
            if task is not None and run.target is not None:
                snapshot = get_schedule_repository().list_all()
                decision = ConflictDecisionService().plan(
                    task.to_request(snapshot, target=run.target)
                )
        except RepositoryError as exc:
            st.error(f"无法读取当前日程快照：{exc}")
            decision = None
        except Exception:
            decision = None
    if decision is not None:
        st.markdown("**当前冲突（基于当前日程快照的只读检查）**")
        if decision.conflicts:
            for related in decision.conflicts:
                detail = "；".join(reason.detail for reason in related.reasons)
                st.warning(f"与「{related.counterpart_title}」：{detail}")
        else:
            st.caption("当前目标与现有日程未发现相关冲突。")
        st.markdown("**保留的既有日程（系统不会自动移动）**")
        if decision.preserved:
            for item in decision.preserved:
                st.write(
                    f"- 「{item.title}」{_fmt_dt(item.time_range.start)} ~ {_fmt_dt(item.time_range.end)}："
                    f"{item.reasons[0].detail}"
                )
        else:
            st.caption("无")
    elif run.conflict_details:
        st.markdown("**当前方案冲突摘要**")
        for detail in run.conflict_details:
            st.warning(detail)


def _candidate_label(candidate) -> str:
    return (
        f"候选 {candidate.rank}：{_fmt_dt(candidate.start)} ~ {_fmt_dt(candidate.end)}"
        f"（{candidate.duration_minutes} 分钟）"
    )


def _load_reply_events(task_link: dict) -> tuple[list[JobMailEvent], str | None]:
    try:
        settings = MailSettings()
        if (
            settings.mail_account_id != task_link.get("account_id")
            or settings.mail_mailbox != task_link.get("mailbox")
        ):
            return (
                [],
                "当前邮箱配置与任务来源邮箱不一致，无法可靠关联回复；请人工处理，不自动推进。",
            )
        mailbox = MailboxKey(
            account_id=settings.mail_account_id, mailbox=settings.mail_mailbox
        )
        with SqliteMailEventRepository(settings.database_path) as repository:
            events = repository.list_events(mailbox=mailbox)
    except Exception:
        return [], "无法读取本地邮件事件，无法可靠关联回复；请人工处理，不自动推进。"
    origin_event_id = task_link.get("event_id")
    try:
        consumed = _consumed_reply_event_keys()
    except RepositoryError:
        return [], "无法读取回复消费记录，无法可靠关联回复；请人工处理，不自动推进。"
    return [
        event
        for event in events
        if event.event_id != origin_event_id and _reply_event_key(event) not in consumed
    ], None


def _reply_event_label(event: JobMailEvent) -> str:
    return (
        f"{EVENT_TYPE_LABELS[event.event_type]} | {event.company or '未确定公司'} | "
        f"{event.position or '未确定岗位'} | {_fmt_dt(event.event_time)} | "
        f"{EVENT_STATUS_LABELS[event.status]} | 事件 {event.event_id}"
    )


def _render_reply_form(workflow, task_id: str, run: PlanningRun) -> None:
    st.subheader("招聘方回复关联（人工选择，不自动关联）")
    st.info(
        "模拟改期沟通记录不代表真实邮件已发送。请从当前邮箱已存在的邮件事件中选择你已核对的回复，"
        "独立于 B2 事件类型明确选择回复类型与具体时间；无法可靠关联时不要提交，由人工处理。"
    )
    communication = run.simulated_communication
    if communication is None:
        st.error("当前任务缺少已确认的模拟沟通记录，无法关联招聘方回复。")
        return
    link = _task_link(task_id)
    if link is None:
        st.warning("当前任务缺少来源邮件事件关联，无法可靠关联回复；请人工处理，不自动推进。")
        return
    try:
        pending = get_planning_store().list_replies(
            task_id=task_id, status=ReplyConsumptionStatus.PENDING
        )
    except RepositoryError as exc:
        st.error(f"无法读取回复消费记录：{exc}")
        return
    if pending:
        st.warning("存在已持久化的已核对回复记录，请先在上方受控恢复/人工核对，不能再选择新回复。")
        return
    events, load_error = _load_reply_events(link)
    if load_error:
        st.warning(load_error)
        return
    if not events:
        st.warning(
            "当前配置邮箱没有可选的其它已识别邮件事件作为回复；无法可靠关联时请人工处理，"
            "系统不会自动推进。"
        )
        return
    by_id = {event.event_id: event for event in events}
    event_id = st.selectbox(
        "选择招聘方回复的邮件事件",
        options=list(by_id),
        index=None,
        format_func=lambda value: _reply_event_label(by_id[value]) if value in by_id else str(value),
        placeholder="请选择已识别的相关回复事件",
        key=f"planning_reply_event_{task_id}_{run.plan_version}",
    )
    if event_id is None:
        st.caption("必须先显式选择相关邮件事件；公司/岗位名称不会被用来自动匹配任务。")
        return
    selected_event = by_id[event_id]
    st.write(
        f"所选事件：{EVENT_TYPE_LABELS[selected_event.event_type]} ｜ 公司：{selected_event.company or '未确定'} ｜ "
        f"岗位：{selected_event.position or '未确定'} ｜ 活动时间：{_fmt_dt(selected_event.event_time)} ｜ "
        f"截止时间：{_fmt_dt(selected_event.deadline)} ｜ 状态：{EVENT_STATUS_LABELS[selected_event.status]}"
    )
    if selected_event.status is MailEventStatus.NEEDS_REVIEW:
        warning_text = "；".join(selected_event.warnings) or "信息不足，请人工核对。"
        st.warning("待人工核对：" + warning_text)
    with st.expander("查看所选回复邮件的原文证据与提示", expanded=False):
        _event_evidence(selected_event)
        if selected_event.warnings:
            for warning in selected_event.warnings:
                st.text(" - " + warning)
    reply_type_value = st.selectbox(
        "人工确认的招聘方回复类型",
        options=list(REPLY_TYPE_LABELS),
        index=None,
        format_func=lambda value: REPLY_TYPE_LABELS[value],
        placeholder="请根据你的实际邮件阅读选择，不由 B2 事件类型推断",
        key=f"planning_reply_type_{task_id}_{run.plan_version}",
    )
    psd = pst = ped = pet = ""
    proposed_time = None
    proposed_fields_valid = True
    if reply_type_value == RecruiterReplyType.PROPOSE_NEW_TIME.value:
        st.markdown("**人工填写招聘方提出的新具体时段**")
        cols = st.columns(4)
        psd = cols[0].text_input(
            "提议新时段开始日期（YYYY-MM-DD）", value="",
            key=f"planning_proposed_start_date_{task_id}_{run.plan_version}",
        )
        pst = cols[1].text_input(
            "提议新时段开始时间（HH:MM）", value="",
            key=f"planning_proposed_start_time_{task_id}_{run.plan_version}",
        )
        ped = cols[2].text_input(
            "提议新时段结束日期（YYYY-MM-DD）", value="",
            key=f"planning_proposed_end_date_{task_id}_{run.plan_version}",
        )
        pet = cols[3].text_input(
            "提议新时段结束时间（HH:MM）", value="",
            key=f"planning_proposed_end_time_{task_id}_{run.plan_version}",
        )
        try:
            proposed_time = TimeRange(
                start=_local_datetime(psd, pst, "提议新时段开始时间"),
                end=_local_datetime(ped, pet, "提议新时段结束时间"),
            )
        except (ValueError, ValidationError):
            proposed_fields_valid = False
            proposed_time = None

    # 确认指纹：任务/方案版本/communication_id/所选邮件事件/回复类型/实际新时段。
    # 任一项改变都换 checkbox key，旧勾选不沿用，必须重新人工确认。
    confirmation_token = None
    if reply_type_value is not None and (
        reply_type_value != RecruiterReplyType.PROPOSE_NEW_TIME.value
        or proposed_fields_valid
    ):
        confirmation_token = reply_confirmation_fingerprint(
            task_id=task_id,
            plan_version=run.plan_version,
            communication_id=communication.communication_id,
            event=selected_event,
            reply_type=RecruiterReplyType(reply_type_value),
            proposed_time=proposed_time,
        )
        confirmation_key_suffix = confirmation_token
    else:
        confirmation_key_suffix = _stable_digest(
            {
                "task_id": task_id,
                "plan_version": run.plan_version,
                "communication_id": communication.communication_id,
                "mail_account_id": selected_event.mailbox.account_id,
                "mailbox": selected_event.mailbox.mailbox,
                "event_id": selected_event.event_id,
                "reply_type": reply_type_value,
                "proposed_fields": (
                    [psd, pst, ped, pet]
                    if reply_type_value == RecruiterReplyType.PROPOSE_NEW_TIME.value
                    else None
                ),
            }
        )
    confirm = st.checkbox(
        "我已核对：所选邮件事件是当前任务/模拟沟通的真实回复关系，回复类型与具体时间来自我的实际阅读，不是系统自动推断或自动关联",
        key=f"planning_reply_confirm_{confirmation_key_suffix}",
    )
    st.caption("修改所选邮件事件、回复类型或提议新时段后，旧确认会失效，必须重新核对并勾选确认。")
    disabled = (
        not confirm
        or reply_type_value is None
        or (reply_type_value == RecruiterReplyType.PROPOSE_NEW_TIME.value and not proposed_fields_valid)
    )
    if st.button(
        "提交已核对的招聘方回复",
        key=f"planning_submit_reply_{task_id}_{run.plan_version}",
        disabled=disabled,
    ):
        if not confirm or reply_type_value is None:
            st.error("必须选择回复类型并勾选人工关联确认。")
            return
        if reply_type_value == RecruiterReplyType.PROPOSE_NEW_TIME.value and proposed_time is None:
            st.error("提议新时段必须填写有效的具体开始/结束时间。")
            return
        try:
            submit_recruiter_reply_from_event(
                selected_event,
                task_id=task_id,
                plan_version=run.plan_version,
                communication_id=communication.communication_id,
                reply_type=RecruiterReplyType(reply_type_value),
                proposed_time=proposed_time,
                confirmed=True,
                confirmation_token=confirmation_token,
            )
        except (PlanningWorkflowError, ValidationError, ValueError) as exc:
            st.error(f"未提交或未推进招聘方回复：{exc}")
        else:
            st.rerun()


def _render_workflow_actions(workflow, task_id: str, run: PlanningRun) -> None:
    if run.stage is PlanningStage.INTERRUPTED:
        st.warning(run.note)
        st.caption("待执行节点：" + ", ".join(run.pending_nodes))
        if st.button("继续受控登记恢复（不跳过人工确认）", key=f"planning_resume_{task_id}"):
            _call_workflow_action(workflow.resume_execution, task_id)
        return
    if run.stage is PlanningStage.FINISHED:
        if run.outcome is PlanningOutcome.REGISTERED:
            st.success(run.note)
            st.write(
                f"登记日程 ID：{run.registered_item_id or '未记录'} ｜ 实际写入共享仓储：{'是' if run.schedule_written else '否'}"
            )
            if run.registration_recorded:
                st.caption("已存在持久化规划登记记录；不会因旧检查点重新创建或覆盖日程。")
            if run.checkpoint_error:
                st.warning(f"业务登记记录已存在（以登记记录为准），但 LangGraph 检查点异常：{run.checkpoint_error}")
            if not run.schedule_written and not run.registration_recorded:
                st.warning("检查点记录为已登记，但当前日程仓储中未找到该日程；不代表业务数据已持久化。")
        elif run.outcome is PlanningOutcome.MANUAL_REVIEW:
            st.warning(run.note)
            for reason in run.manual_reasons:
                st.write("- " + reason)
        elif run.outcome is PlanningOutcome.REJECTED:
            st.info(run.note)
        elif run.outcome is PlanningOutcome.INVALID:
            st.error(run.note or run.invalid_reason or "任务无效")
        return
    if run.stage is not PlanningStage.AWAITING_INPUT:
        st.info(run.note or "当前任务状态待确认。")
        return
    waiting = run.waiting_type
    if waiting is WaitingType.CANDIDATE_SELECTION:
        st.subheader("候选时间选择")
        if not run.candidates:
            st.warning("当前方案没有可用候选。")
            return
        labels = {candidate.candidate_id: _candidate_label(candidate) for candidate in run.candidates}
        candidate_id = st.selectbox(
            "选择候选时段",
            options=list(labels),
            index=None,
            format_func=lambda value: labels.get(value, str(value)),
            placeholder="请选择当前方案的真实候选",
            key=f"planning_candidate_{task_id}_{run.plan_version}",
        )
        if st.button(
            "选择候选并进入模拟沟通确认",
            key=f"planning_choose_candidate_{task_id}_{run.plan_version}",
            disabled=candidate_id is None,
        ):
            _call_workflow_action(
                workflow.choose_candidate,
                task_id,
                plan_version=run.plan_version,
                candidate_id=candidate_id,
            )
    elif waiting is WaitingType.COMMUNICATION_CONFIRMATION:
        st.subheader("模拟改期沟通确认")
        st.info("仅模拟改期沟通（simulated=True，real_email_sent=False）：不会发送真实邮件，不会修改既有日程。")
        selected = run.selected_candidate
        if selected is not None:
            st.write(f"已选候选：{_candidate_label(selected)}")
        cols = st.columns(2)
        if cols[0].button(
            "确认模拟沟通（不发送真实邮件）",
            key=f"planning_approve_comm_{task_id}_{run.plan_version}",
        ):
            _call_workflow_action(
                workflow.decide_communication, task_id,
                plan_version=run.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
        if cols[1].button(
            "拒绝模拟沟通（结束任务）",
            key=f"planning_reject_comm_{task_id}_{run.plan_version}",
        ):
            _call_workflow_action(
                workflow.decide_communication, task_id,
                plan_version=run.plan_version,
                decision=ConfirmationDecision.REJECTED,
            )
    elif waiting is WaitingType.REGISTRATION_CONFIRMATION:
        st.subheader("最终确认登记")
        request = run.request
        if isinstance(request, RegistrationConfirmationRequest):
            st.write(
                f"{request.title} ｜ {request.schedule_kind.value} ｜ {_fmt_dt(request.start)} ~ {_fmt_dt(request.end)} ｜ "
                f"登记来源：{request.source}"
            )
            st.info(request.message)
        st.caption("最终确认后工作流会重新检查当前日程与有效批准；若发现新冲突，会禁止按旧方案登记并进入重规划。")
        cols = st.columns(2)
        if cols[0].button("最终确认登记", key=f"planning_approve_registration_{task_id}_{run.plan_version}"):
            _call_workflow_action(
                workflow.decide_registration, task_id,
                plan_version=run.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
        if cols[1].button("拒绝登记（结束任务）", key=f"planning_reject_registration_{task_id}_{run.plan_version}"):
            _call_workflow_action(
                workflow.decide_registration, task_id,
                plan_version=run.plan_version,
                decision=ConfirmationDecision.REJECTED,
            )
    elif waiting is WaitingType.RECRUITER_REPLY:
        _render_reply_form(workflow, task_id, run)
    else:
        st.warning("当前等待类型没有对应的交互控件。")


def _render_task_panel(task_id: str, event: JobMailEvent | None = None) -> None:
    source = get_planning_task_source()
    workflow = get_planning_workflow()
    st.subheader("规划任务")
    try:
        link = _task_link(task_id)
    except RepositoryError as exc:
        st.error(f"无法读取规划任务来源关联：{exc}")
        return
    if link:
        st.caption(
            f"来源邮箱：{link.get('account_id')}/{link.get('mailbox')} ｜ 来源事件 ID：{link.get('event_id')} ｜ "
            f"来源邮件：{link.get('source_message_id')} ｜ 任务 ID：{task_id}"
        )
    try:
        run = workflow.inspect(task_id)
    except Exception as exc:
        st.error(f"无法读取规划任务：{exc}")
        return
    if run.stage is PlanningStage.NOT_STARTED:
        st.warning("任务尚未启动；页面不会自动启动或重复推进已有工作流。")
        if st.button("启动规划任务", key=f"planning_start_{task_id}"):
            _call_workflow_action(workflow.start, task_id)
        return
    if run.checkpoint_error:
        st.warning(f"业务登记记录已存在（以登记记录为准），但 LangGraph 检查点异常：{run.checkpoint_error}")
    if run.target is not None:
        st.write(
            f"当前方案版本：{run.plan_version} ｜ 重规划次数：{run.replan_count} ｜ "
            f"阶段：{run.stage.value} ｜ 等待：{run.waiting_type.value if run.waiting_type else '无'} ｜ "
            f"结局：{run.outcome.value if run.outcome else '未结束'}"
        )
        st.caption(
            f"当前规划目标：{run.target.title} ｜ {run.target.kind.value} ｜ "
            f"{_fmt_dt(run.target.time_range.start)} ~ {_fmt_dt(run.target.time_range.end)}"
        )
    if run.note:
        st.info(run.note)
    _render_decision_display(task_id, run)
    if run.simulated_communication is not None:
        comm = run.simulated_communication
        st.info(
            f"已确认模拟沟通（未发送真实邮件）：communication_id={comm.communication_id} ｜ "
            f"方案版本={comm.plan_version} ｜ 候选={_fmt_dt(comm.candidate.start)} ~ {_fmt_dt(comm.candidate.end)}"
        )
    if run.recruiter_accepted_slot is not None:
        slot = run.recruiter_accepted_slot
        st.caption(f"招聘方已接受时段（模拟回复）：{_fmt_dt(slot.start)} ~ {_fmt_dt(slot.end)}")
    _render_pending_reply_records(workflow, task_id, run)
    _render_workflow_actions(workflow, task_id, run)


def render_planning_page() -> None:
    """L5-C 日程规划页；支持已有任务列表/重启恢复，与日程页/Agent 共享仓储。"""
    st.header(PLANNING_PAGE_TITLE)
    st.caption(
        "本页把用户在邮件页核对过的面试/笔试事件接入现有 SchedulePlanningWorkflow；"
        "仅模拟沟通与人工确认，不发送真实邮件、不自动改期；登记使用与日程页/Agent 相同的共享仓储（memory 会话内，mysql 持久化）。"
    )
    try:
        records = get_planning_store().list_task_records(limit=50)
    except (RepositoryError, ValueError) as exc:
        st.error(f"无法读取规划任务：{exc}")
        return
    selected_task_id = None
    if records:
        labels = {record.task.task_id: f"{record.task.target.title} | {record.task.task_id}" for record in records}
        selected_task_id = st.selectbox(
            "选择已有规划任务（重启后也可从这里继续）",
            options=list(labels),
            index=None,
            format_func=lambda value: labels.get(value, str(value)),
            placeholder="选择一个已有规划任务",
            key="planning_existing_task_selector",
        )
        if selected_task_id is not None:
            _render_task_panel(selected_task_id)
            return
    selected_raw = st.session_state.get(PLANNING_SELECTED_EVENT_KEY)
    if not isinstance(selected_raw, dict):
        if records:
            st.info("请从上方选择一个已有规划任务继续；或从“邮件”页面事件详情进入以创建新任务。")
        else:
            st.info("尚无选中的邮件事件。请在“邮件”页面的事件详情点击“进入日程规划”，先核对事件再创建任务。")
        return
    try:
        event = JobMailEvent.model_validate(selected_raw)
    except ValidationError as exc:
        st.error(f"选中的邮件事件快照无效：{exc}")
        return
    st.subheader("来源邮件事件核对")
    st.write(
        f"事件类型：{EVENT_TYPE_LABELS[event.event_type]} ｜ 状态：{EVENT_STATUS_LABELS[event.status]} ｜ "
        f"公司：{event.company or '未确定'} ｜ 岗位：{event.position or '未确定'}"
    )
    st.write(
        f"活动时间：{_fmt_dt(event.event_time)} ｜ 截止时间：{_fmt_dt(event.deadline)}"
    )
    st.caption(
        f"邮箱范围：{event.mailbox.account_id}/{event.mailbox.mailbox} ｜ 来源事件 ID：{event.event_id} ｜ "
        f"来源邮件：{event.source_message_id}"
    )
    st.caption("截止时间只是邮件中的截止信息，不会被当作活动时间；活动结束时间与候选窗口必须由用户补全。")
    if event.status is MailEventStatus.NEEDS_REVIEW:
        warning_text = "；".join(event.warnings) or "信息不足，请人工核对。"
        st.warning("待人工核对：" + warning_text)
    with st.expander("原邮件证据与待核对提示", expanded=True):
        st.markdown("**原邮件证据与待核对提示（逐字片段）**")
        _event_evidence(event)
        if event.warnings:
            for warning in event.warnings:
                st.text(" - " + warning)
    if event.event_type not in PLANNABLE_EVENT_TYPES:
        st.info("仅面试邀请/笔试通知可以进入日程规划；其它事件类型请保留邮件页原日程草稿入口或直接到日程页处理。")
        return
    task_id = planning_task_id_for_event(event)
    source = get_planning_task_source()
    if source.get_task(task_id) is None:
        created_task_id = _render_creation_form(event)
        if created_task_id is None:
            return
        st.success(f"已创建日程规划任务：{created_task_id}")
    else:
        st.info(f"该邮箱范围与来源事件已创建规划任务（{task_id}）；不会重复创建。")
    _render_task_panel(task_id, event)


__all__ = [
    "PLANNING_PAGE_ICON",
    "PLANNING_PAGE_TITLE",
    "PLANNING_REPLY_LINKS_KEY",
    "PLANNING_RUNTIME_KEY",
    "PLANNING_STORE_KEY",
    "PLANNING_SELECTED_EVENT_KEY",
    "PLANNING_TASK_LINKS_KEY",
    "create_planning_task_from_event",
    "reply_confirmation_fingerprint",
    "get_direct_schedule_source_for_event",
    "get_planning_run_for_event",
    "get_planning_store",
    "get_planning_task_source",
    "get_planning_workflow",
    "planning_page",
    "planning_task_id_for_event",
    "recover_confirmed_reply",
    "render_planning_page",
    "submit_recruiter_reply_from_event",
]
