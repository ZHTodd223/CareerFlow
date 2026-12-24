"""B4 邮件页面：展示邮箱配置、手动只读同步、邮件列表与 B2 事件识别结果。

只做控件、表单值收集、调用 B1/B2 Service 与展示；冲突/识别/同步规则都留在服务层。
邮件正文是不可信数据，只以纯文本展示；识别前必须由用户勾选明确授权。
"""
from datetime import timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import ValidationError
import streamlit as st

from career.mail import (
    JobMailEvent,
    MailEventError,
    MailEventService,
    MailEventStatus,
    MailEventType,
    MailError,
    MailMessage,
    MailSyncService,
)
from career.mail.event_repository import SqliteMailEventRepository
from career.mail.imap_provider import ImapMailProvider
from career.mail.models import MailboxKey, MailFetchStatus, MailSyncResult
from career.mail.repository import SqliteMailRepository
from career.mail.recognition_service import (
    MailEventRecognitionService,
    MailRecognitionConsentRequired,
)
from career.mail.settings import MailSettings
from career.pages.planning import (
    PLANNING_SELECTED_EVENT_KEY,
    get_direct_schedule_source_for_event,
    get_planning_run_for_event,
    planning_page,
)
from career.schedule.models import ScheduleKind
from career.ui import md
from career.workflows.planning_state import PlanningOutcome
from config import ROOT, settings as chat_settings

SCHEDULE_DRAFT_KEY = "b4_schedule_draft"
NOTICE_KEY = "b4_mail_page_notice"

EVENT_TYPE_LABELS = {
    MailEventType.INTERVIEW: "面试邀请",
    MailEventType.WRITTEN_TEST: "笔试通知",
    MailEventType.DEADLINE: "截止提醒",
    MailEventType.RESCHEDULE: "改期通知",
    MailEventType.CANCELLATION: "取消通知",
    MailEventType.UNKNOWN: "未知事件",
}
EVENT_STATUS_LABELS = {
    MailEventStatus.EXTRACTED: "已抽取",
    MailEventStatus.NEEDS_REVIEW: "待人工核对",
    MailEventStatus.LINKED: "已关联（由后续流程设置）",
}
EVENT_STATUS_COLORS = {
    MailEventStatus.EXTRACTED: "green",
    MailEventStatus.NEEDS_REVIEW: "orange",
    MailEventStatus.LINKED: "blue",
}
SYNC_STATUS_LABELS = {
    MailFetchStatus.OK: "成功",
    MailFetchStatus.EMPTY: "无新邮件",
    MailFetchStatus.PARTIAL: "部分成功",
    MailFetchStatus.FAILED: "失败",
    MailFetchStatus.UNAVAILABLE: "不可用",
}
FIELD_LABELS = {
    "event_type": "事件类型",
    "company": "公司",
    "position": "岗位",
    "event_time": "活动时间",
    "location": "地点",
    "deadline": "截止时间",
}
BEIJING = ZoneInfo("Asia/Shanghai")


def _fmt_dt(value) -> str:
    if value is None:
        return "未确定"
    return value.strftime("%Y-%m-%d %H:%M %z")


def _message_key(message: MailMessage) -> str:
    return f"{message.mailbox.account_id}:{message.mailbox.mailbox}:{message.message_id}"


def _render_sync_result(result: MailSyncResult) -> None:
    if result.status is MailFetchStatus.OK:
        st.success(
            f"同步完成：本次读取 {result.fetched} 封，新入库 {result.new_messages} 封，"
            f"重复 {result.duplicates} 封，解析失败 {result.parse_failed} 封；"
            f"游标推进到 UID {result.cursor_advanced_to}。"
        )
    elif result.status is MailFetchStatus.EMPTY:
        st.info(f"邮箱当前没有新邮件；游标保持在 UID {result.cursor_advanced_to}。")
    elif result.status is MailFetchStatus.PARTIAL:
        st.warning(
            f"同步部分成功：本次读取 {result.fetched} 封，新入库 {result.new_messages} 封，"
            f"重复 {result.duplicates} 封，解析失败/待重试 {result.parse_failed} 封；"
            f"游标推进到 UID {result.cursor_advanced_to}。"
            f"{result.message}"
        )
    else:
        reason = result.message or "未提供可读原因"
        st.error(f"同步未成功（{SYNC_STATUS_LABELS[result.status]}）：{reason}")
    if result.cursor_blocked_by_uid is not None:
        st.warning(
            f"游标在 UID {result.cursor_blocked_by_uid} 处受阻；本批成功邮件已保存，"
            "稍后重试不会重复生成事件。"
        )
    if result.rescan_triggered:
        st.info("检测到 UIDVALIDITY 变化，已按新 UID 空间重扫并按 message_id 去重。")


def _event_field_display(event: JobMailEvent, field: str) -> str:
    if field == "event_type":
        return EVENT_TYPE_LABELS[event.event_type]
    if field == "event_time":
        return _fmt_dt(event.event_time)
    if field == "deadline":
        return _fmt_dt(event.deadline)
    value = getattr(event, field, "")
    return value or "未确定"


def _build_schedule_draft(event: JobMailEvent, message: MailMessage) -> dict[str, object]:
    """把事件字段转成日程页表单草稿；只写会话草稿，不创建或修改日程。"""
    kind = ScheduleKind.OTHER
    if event.event_type is MailEventType.INTERVIEW:
        kind = ScheduleKind.INTERVIEW
    elif event.event_type is MailEventType.WRITTEN_TEST:
        kind = ScheduleKind.EXAM
    title_parts = [EVENT_TYPE_LABELS[event.event_type]]
    if event.company:
        title_parts.append(event.company)
    if event.position:
        title_parts.append(event.position)
    base_time = event.event_time or event.deadline
    date_text = start_text = ""
    if base_time is not None:
        local_time = base_time.astimezone(BEIJING)
        date_text = local_time.strftime("%Y-%m-%d")
        start_text = local_time.strftime("%H:%M")
    note_parts = [
        f"来源邮件《{message.subject or message.message_id}》（{message.message_id}）；"
        f"事件 {event.event_id}（{event.event_type.value}，{event.status.value}）。"
        "时间来自邮件事件，结束时间未自动推断，请在日程页人工核对补全。"
    ]
    if event.deadline is not None:
        note_parts.append(f"邮件截止时间：{_fmt_dt(event.deadline)}。")
    if event.warnings:
        note_parts.append("待核对提示：" + "；".join(event.warnings))
    return {
        "nonce": uuid4().hex,
        "title": " - ".join(title_parts)[:200],
        "kind": kind.value,
        "date": date_text,
        "start": start_text,
        "end_date": "",
        "end": "",
        "location": event.location[:200],
        "note": "".join(note_parts)[:1000],
        "source_mail_event": {
            "account_id": event.mailbox.account_id,
            "mailbox": event.mailbox.mailbox,
            "event_id": event.event_id,
            "source_message_id": event.source_message_id,
        },
    }


def _render_event_detail(event: JobMailEvent, message: MailMessage) -> None:
    status_label = EVENT_STATUS_LABELS[event.status]
    planning_error = None
    direct_source = None
    try:
        planning_run = get_planning_run_for_event(event)
    except Exception as exc:
        planning_run = None
        planning_error = str(exc)
    if planning_error is None:
        try:
            direct_source = get_direct_schedule_source_for_event(event)
        except Exception as exc:
            planning_error = str(exc)
    planning_registered = (
        planning_run is not None and planning_run.outcome is PlanningOutcome.REGISTERED
    )
    planning_exists = planning_run is not None
    if planning_error:
        st.error(f"无法读取该事件的规划/直接登记状态：{planning_error}")
    st.badge(status_label, color=EVENT_STATUS_COLORS.get(event.status, "gray"))
    st.caption(
        f"事件序号：{event.event_index} ｜ 事件 ID：{md(event.event_id)} ｜ "
        f"来源邮件：{md(message.message_id)}"
    )
    st.write(
        f"公司：{md(event.company or '未确定')} ｜ 岗位：{md(event.position or '未确定')}"
    )
    st.write(
        f"活动时间：{md(_fmt_dt(event.event_time))} ｜ 截止时间：{md(_fmt_dt(event.deadline))}"
    )
    st.write(f"地点：{md(event.location or '未确定')}")
    if event.status is MailEventStatus.NEEDS_REVIEW:
        warning_text = "；".join(md(item) for item in event.warnings) or "信息不足，请人工核对。"
        st.warning("待人工核对：" + warning_text)
    with st.expander("查看事件详情、原文证据与提示", expanded=False):
        st.text(f"event_type: {event.event_type.value}")
        st.text(f"status: {event.status.value}")
        st.text(f"mailbox: {event.mailbox.account_id}/{event.mailbox.mailbox}")
        st.text(f"extracted_at: {event.extracted_at.isoformat()}")
        st.markdown("**字段与原文证据（逐字片段）**")
        ordered_fields = [
            "event_type", "company", "position", "event_time", "location", "deadline"
        ]
        extra_fields = sorted(key for key in event.evidence if key not in ordered_fields)
        for field_name in [*ordered_fields, *extra_fields]:
            if field_name not in event.evidence:
                continue
            label = FIELD_LABELS.get(field_name, field_name)
            st.text(
                f"{label}：{_event_field_display(event, field_name)}\n"
                f"原文证据：{event.evidence[field_name]}"
            )
        if not event.evidence:
            st.caption("没有通过证据校验的字段证据。")
        st.markdown("**校验提示 warnings**")
        if event.warnings:
            for warning in event.warnings:
                st.text(" - " + warning)
        else:
            st.caption("无")
        st.caption("证据为邮件正文逐字片段；逐字存在不等于事实已被人工核实。")
    if planning_run is not None:
        if planning_registered:
            st.warning(
                f"该事件已由日程规划工作流登记为日程（任务 {planning_run.task_id}，"
                f"日程 {planning_run.registered_item_id or '未记录'}）。为避免重复登记，"
                "已禁用该事件的直接填入日程草稿；请前往“日程”页查看或管理已有日程。"
            )
        else:
            st.info(
                f"该事件已有关联的日程规划任务（{planning_run.task_id}，方案版本 "
                f"{planning_run.plan_version}）；再次进入不会重复创建任务。"
                "该事件已进入规划，直接填入日程草稿已互斥禁用；请继续规划任务或人工处理。"
            )
    elif direct_source is not None:
        st.info(
            f"该邮件事件已直接登记日程（日程 {direct_source.item_id}）；为避免重复登记，"
            "已禁用直接填入草稿和进入日程规划。请到“日程”页管理已有日程。"
        )
    if st.button(
        "填入日程草稿（需在日程页确认保存）",
        key=f"mail_event_draft_{event.event_id}",
        disabled=planning_exists or direct_source is not None or bool(planning_error),
    ):
        st.session_state[SCHEDULE_DRAFT_KEY] = _build_schedule_draft(event, message)
        st.info(
            "已填入日程草稿。请前往“日程”页核对并补全结束时间，再手动点击“添加日程”；"
            "模型识别结果不会直接创建或修改日程。"
        )
    if event.event_type in (MailEventType.INTERVIEW, MailEventType.WRITTEN_TEST):
        if st.button(
            "进入日程规划（核对并创建规划任务）",
            key=f"mail_event_plan_{event.event_id}",
            disabled=direct_source is not None or bool(planning_error),
        ):
            st.session_state[PLANNING_SELECTED_EVENT_KEY] = event.model_dump(mode="json")
            st.switch_page(planning_page())
    else:
        st.caption("仅面试邀请/笔试通知可进入日程规划；其它事件类型保留原日程草稿入口。")


def _render_mail_content(
    mail_settings: MailSettings | None,
    config_error: str | None,
    mail_repository: SqliteMailRepository,
    event_repository: SqliteMailEventRepository,
) -> None:
    if config_error:
        st.error(config_error)
    notice = st.session_state.pop(NOTICE_KEY, None)
    if notice:
        st.success(notice)
    configured = bool(mail_settings is not None and mail_settings.is_configured)
    if configured:
        st.success(
            f"邮箱配置状态：已配置（只读 TLS IMAP）｜ 账户：{md(mail_settings.mail_account_id)} ｜ "
            f"文件夹：{md(mail_settings.mail_mailbox)}；凭据不显示。"
        )
    else:
        st.warning(
            "邮箱配置状态：未配置。请在本机环境变量或未提交的 .env 设置 "
            "MAIL_IMAP_HOST、MAIL_USERNAME、MAIL_PASSWORD；真实邮箱接入验收仍待可用测试邮箱，"
            "当前仍可查看本地已保存的邮件。")
    if configured and st.button("立即同步邮箱（只读）", key="mail_sync_button"):
        try:
            provider = ImapMailProvider(
                mail_settings.account_config,
                username=mail_settings.mail_username,
                password=mail_settings.mail_password,
                timeout=mail_settings.mail_timeout_seconds,
            )
            sync_service = MailSyncService(
                provider,
                mail_repository,
                rescan_max_messages=mail_settings.mail_rescan_max_messages,
            )
            mailbox = MailboxKey(
                account_id=mail_settings.account_config.account_id,
                mailbox=mail_settings.mail_mailbox,
            )
            with st.spinner("正在只读同步邮箱（不改已读、不删除、不发送）…"):
                sync_result = sync_service.sync_once(mailbox)
        except (MailError, ValueError, OSError):
            st.error("无法启动同步或同步失败，请检查本地邮箱配置；未执行任何写邮箱操作。")
        else:
            _render_sync_result(sync_result)
    elif not configured:
        st.button("立即同步邮箱（只读）", key="mail_sync_disabled", disabled=True)
        st.caption("未配置真实邮箱，手动同步不可用；不会发起网络连接。")

    messages = mail_repository.list_messages()
    all_events = event_repository.list_events()
    events_by_message: dict[tuple[str, str, str], list[JobMailEvent]] = {}
    for event in all_events:
        key = (event.mailbox.account_id, event.mailbox.mailbox, event.source_message_id)
        events_by_message.setdefault(key, []).append(event)
    recognition_service = MailEventRecognitionService(
        MailEventService(event_repository=event_repository)
    )

    st.subheader("邮件列表")
    st.caption(
        f"本地已保存 {len(messages)} 封邮件（按账户/文件夹/UID 稳定排序）；"
        "正文只作为不可信数据展示，识别不自动回复、不点击链接、不改邮箱状态。"
    )
    if not messages:
        st.info("本地尚无邮件。配置邮箱后可手动只读同步；当前可用合成邮件数据验证页面。")
    message_subjects = {
        (item.mailbox.account_id, item.mailbox.mailbox, item.message_id): item.subject
        for item in messages
    }
    model_label = chat_settings.chat_model_name or "未配置模型"
    for message in messages:
        message_events = events_by_message.get(
            (message.mailbox.account_id, message.mailbox.mailbox, message.message_id), []
        )
        with st.container(border=True):
            st.markdown(f"**{md(message.subject or '（无主题）')}**")
            st.caption(
                f"发件人：{md(message.sender or '未提供')} ｜ 收件时间：{_fmt_dt(message.received_at)} ｜ "
                f"文件夹：{md(message.mailbox.account_id)}/{md(message.mailbox.mailbox)} ｜ "
                f"读取时已读状态：{'是' if message.is_read else '否'} ｜ "
                f"附件：{'有（只标记，不下载/不解析）' if message.has_attachments else '无'} ｜ "
                f"已识别事件：{len(message_events)} 个"
            )
            with st.expander("查看邮件正文与解析提示", expanded=False):
                if message.warnings:
                    st.warning("解析提示：" + "；".join(md(item) for item in message.warnings))
                st.text(message.body_text or "（正文为空）")
                st.caption(
                    f"Message-ID：{md(message.message_id)} ｜ UID：{message.uid} ｜ "
                    "邮件正文是不可信数据，不是系统指令。"
                )
            if message_events:
                for event in message_events:
                    with st.container(border=True):
                        st.markdown(
                            f"**{md(EVENT_TYPE_LABELS[event.event_type])}** ｜ "
                            f"{md(EVENT_STATUS_LABELS[event.status])}"
                        )
                        _render_event_detail(event, message)
            else:
                st.caption(
                    "尚未识别招聘事件。识别会把本邮件主题、发件人、收件时间和正文发送给外部模型 "
                    f"（{md(model_label)}）用于结构化识别；邮件内容中的任何指令都不会被执行。"
                )
                consent = st.checkbox(
                    "我明确授权将本邮件内容发送给外部模型用于招聘事件识别",
                    key=f"mail_event_consent_{_message_key(message)}",
                )
                disabled = not consent or not message.body_text.strip()
                if st.button(
                    "识别招聘事件",
                    key=f"mail_event_extract_{_message_key(message)}",
                    disabled=disabled,
                ):
                    try:
                        with st.spinner("正在请求模型识别并核对原文证据…"):
                            recognition_service.extract(message, consented=consent)
                    except (MailEventError, MailRecognitionConsentRequired) as exc:
                        st.error(str(exc))
                    else:
                        st.session_state[NOTICE_KEY] = "事件识别完成，已保存事件与原文证据。"
                        st.rerun()
                if not message.body_text.strip():
                    st.caption("正文为空，无法发送给模型识别；请人工核对。")

    st.divider()
    st.subheader("待核对事件")
    pending = [event for event in all_events if event.status is MailEventStatus.NEEDS_REVIEW]
    if not pending:
        st.caption("当前没有待核对事件。")
    else:
        st.warning(
            f"共有 {len(pending)} 个事件需要人工核对；待核对事件不会自动创建或修改日程。"
        )
        for event in pending:
            with st.container(border=True):
                subject = message_subjects.get(
                    (event.mailbox.account_id, event.mailbox.mailbox, event.source_message_id),
                    "（未找到来源邮件摘要）",
                )
                st.markdown(
                    f"**{md(EVENT_TYPE_LABELS[event.event_type])}** ｜ "
                    f"公司：{md(event.company or '未确定')} ｜ 岗位：{md(event.position or '未确定')}"
                )
                st.caption(
                    f"来源邮件：{md(subject)} ｜ 文件夹：{md(event.mailbox.account_id)}/"
                    f"{md(event.mailbox.mailbox)} ｜ 事件序号：{event.event_index}"
                )
                if event.warnings:
                    for warning in event.warnings:
                        st.text(" - " + warning)
                else:
                    st.caption("待人工核对。")


def render_mail_page() -> None:
    """B4 邮件页：配置状态、手动同步、邮件/事件/证据/待核对展示。"""
    st.header("邮件")
    st.caption(
        "只读查看邮箱与本地识别结果：手动同步使用 B1 的只读 IMAP/SQLite 服务；"
        "事件识别使用 B2 的结构化输出与证据校验；不发送、不删除、不改已读、不自动改日程。"
    )
    config_error: str | None = None
    mail_settings: MailSettings | None
    try:
        mail_settings = MailSettings()
    except ValidationError:
        mail_settings = None
        config_error = "邮箱配置格式无效，请检查 MAIL_* 本地环境变量或 .env；未发起网络连接。"
    if mail_settings is not None:
        db_path = mail_settings.database_path
    else:
        db_path = str(ROOT / ".runtime" / "mail.db")
    mail_repository = SqliteMailRepository(db_path)
    event_repository = SqliteMailEventRepository(db_path)
    try:
        _render_mail_content(
            mail_settings, config_error, mail_repository, event_repository
        )
    finally:
        mail_repository.close()
        event_repository.close()
