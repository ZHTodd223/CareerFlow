"""A4 投递记录页面：本地模拟投递的创建、筛选列表、状态推进与关联材料查看。

页面只读会话中的岗位/简历对象并调用 A2 Service；材料列表调用 A2 MaterialRecordService。
与材料页共用 ``career.business_state.get_business_services()`` 的同一份业务仓储。
"""
from __future__ import annotations

from datetime import datetime

import streamlit as st

from career.business_state import (
    collect_session_jobs,
    get_business_services,
    session_confirmed_resume,
)
from career.db.errors import RepositoryError
from career.db.memory_repository import ALLOWED_TRANSITIONS
from career.db.models import ApplicationSource, ApplicationStatus
from career.feedback.models import (
    MAX_FEEDBACK_CONTENT_CHARS,
    FeedbackSource,
    FeedbackValidationError,
)
from career.feedback.service import TimelineKind
from career.jobs.models import Job
from career.materials.models import MaterialType
from career.reminders_page import render_reminder_summary
from career.ui import md
from career.workflows.state import ApprovalDecision, RunStage, WorkflowOutcome

NOTICE_KEY = "a4_application_notice"
ERROR_KEY = "a4_application_error"
JOB_SELECT_KEY = "a4_application_job_identity"
STATUS_FILTER_KEY = "a4_application_status_filter"
NOTE_VERSION_KEY = "a4_application_note_version"

STATUS_ORDER = (
    ApplicationStatus.DRAFT,
    ApplicationStatus.SUBMITTED,
    ApplicationStatus.INTERVIEWING,
    ApplicationStatus.OFFERED,
    ApplicationStatus.REJECTED,
    ApplicationStatus.CANCELLED,
)
STATUS_LABELS = {
    ApplicationStatus.DRAFT: "草稿",
    ApplicationStatus.SUBMITTED: "已提交（本地模拟）",
    ApplicationStatus.INTERVIEWING: "面试中",
    ApplicationStatus.OFFERED: "已录用",
    ApplicationStatus.REJECTED: "已拒绝",
    ApplicationStatus.CANCELLED: "已取消",
}
STATUS_COLORS = {
    ApplicationStatus.DRAFT: "gray",
    ApplicationStatus.SUBMITTED: "blue",
    ApplicationStatus.INTERVIEWING: "orange",
    ApplicationStatus.OFFERED: "green",
    ApplicationStatus.REJECTED: "red",
    ApplicationStatus.CANCELLED: "gray",
}
STATUS_INDEX = {status: index for index, status in enumerate(STATUS_ORDER)}
SOURCE_LABELS = {
    ApplicationSource.MANUAL: "手动记录（本地模拟）",
    ApplicationSource.SIMULATED: "系统模拟",
    ApplicationSource.EXTERNAL: "外部记录（当前不执行）",
}
MATERIAL_TYPE_LABELS = {
    MaterialType.RESUME_SUGGESTION: "简历优化建议",
    MaterialType.COVER_LETTER: "求职信",
    MaterialType.GREETING: "打招呼话术",
    MaterialType.APPLICATION_EMAIL: "投递邮件",
    MaterialType.SELF_INTRO: "自我介绍",
    MaterialType.INTERVIEW_PREP: "面试准备建议",
}
DECISION_LABELS = {
    ApprovalDecision.APPROVED: "已批准",
    ApprovalDecision.REJECTED: "已拒绝",
}
FEEDBACK_SOURCE_LABELS = {
    FeedbackSource.RECRUITER: "招聘方明确反馈",
    FeedbackSource.SELF_REVIEW: "我的自行复盘",
    FeedbackSource.UNKNOWN: "来源未知",
}
FEEDBACK_VERSION_KEY = "a6_feedback_form_version"


def _feedback_version_key(application_id: str) -> str:
    """每条投递各自一个表单版本号：保存后只清空该条记录的表单。"""
    return f"{FEEDBACK_VERSION_KEY}_{application_id}"


def _fmt_dt(value: datetime | None) -> str:
    if value is None:
        return "未提供"
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def _job_label(job: Job) -> str:
    return f"{job.title} · {job.company}（{job.source}: {job.source_job_id}）"


def _render_linked_materials(services, application_id: str) -> None:
    try:
        materials = services.materials.list_by_application(application_id)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取关联材料失败：{exc}")
        return
    with st.expander(f"查看关联材料（{len(materials)}）", expanded=False):
        if not materials:
            st.caption(
                "该投递暂未关联材料。请前往“求职材料”页选择同一岗位，生成并确认材料后再查看。"
            )
            return
        for material in materials:
            if material.confirmed is not None:
                state = "已确认快照（只读）"
            else:
                state = "草稿（待确认）"
            st.markdown(
                f"**{MATERIAL_TYPE_LABELS[material.material_type]}** ｜ {state} ｜ 版本 {material.revision}"
            )
            st.caption(
                f"材料 ID：{md(material.material_id)} ｜ 创建：{_fmt_dt(material.created_at)} ｜ "
                f"更新：{_fmt_dt(material.updated_at)}"
            )
            if material.confirmed is not None:
                st.text(material.confirmed.content or "（内容为空）")
                st.caption(
                    f"确认时间：{_fmt_dt(material.confirmed.confirmed_at)} ｜ "
                    f"简历确认版本：{_fmt_dt(material.confirmed.resume_confirmed_at)} ｜ "
                    f"事实依据：{len(material.confirmed.facts)} 条"
                )
            elif material.draft is not None:
                st.text(material.draft.content or "（内容为空）")
                if material.draft.unsupported_claims:
                    st.warning(
                        f"仍有 {len(material.draft.unsupported_claims)} 条无依据断言，尚未确认。"
                    )
                st.caption(
                    f"草稿版本：{material.draft.revision} ｜ "
                    f"简历确认版本：{_fmt_dt(material.draft.resume_confirmed_at)} ｜ "
                    f"事实依据：{len(material.draft.facts)} 条"
                )
            else:
                st.caption("这条材料记录没有草稿内容。")


def _approval_material_label(material) -> str:
    confirmed = material.confirmed
    stamp = _fmt_dt(confirmed.confirmed_at if confirmed is not None else None)
    return (
        f"{MATERIAL_TYPE_LABELS[material.material_type]} · 版本 {material.revision} · "
        f"{material.material_id[:8]} · 确认于 {stamp}"
    )


def _render_status_history(services, application) -> None:
    """只读状态历史：状态、时间与当时填写的原因。"""
    try:
        events = services.feedbacks.status_events(application.application_id)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取状态历史失败：{exc}")
        return
    with st.expander(f"投递状态历史（{len(events)}）", expanded=False):
        if not events:
            st.caption(
                "该投递还没有状态变化记录。创建草稿本身不写状态事件；"
                "推进状态（含正式模拟投递审批）才会记录。"
            )
            return
        for event in events:
            from_label = (
                STATUS_LABELS[event.from_status]
                if event.from_status is not None
                else "（创建）"
            )
            st.markdown(
                f"**{_fmt_dt(event.occurred_at)}** ｜ {from_label} → "
                f"{STATUS_LABELS[event.to_status]}"
            )
            st.caption(f"原因：{md(event.reason) if event.reason else '未填写原因'}")


def _render_feedback_history(services, application) -> None:
    """只读反馈列表：来源与内容分开显示，没有反馈时不伪造内容。"""
    try:
        feedbacks = services.feedbacks.list_by_application(application.application_id)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取反馈失败：{exc}")
        return
    with st.expander(f"已记录的反馈（{len(feedbacks)}）", expanded=False):
        if not feedbacks:
            st.caption(
                "还没有记录反馈。没有真实反馈时可以留空，不需要编造原因；"
                "已结束的投递同样可以随时补充。"
            )
            return
        for feedback in feedbacks:
            st.markdown(
                f"**{FEEDBACK_SOURCE_LABELS[feedback.source]}** ｜ "
                f"{_fmt_dt(feedback.occurred_at)}"
            )
            st.text(feedback.content)
            if feedback.related_status is not None:
                st.caption(
                    f"关联状态：{STATUS_LABELS[feedback.related_status]}"
                    "（只是展示标签，不代表状态因此改变）"
                )


def _render_feedback_form(services, application) -> None:
    """补录反馈。**不推进状态**：终态记录同样可补充真实反馈。"""
    version_key = _feedback_version_key(application.application_id)
    version = st.session_state.get(version_key, 0)
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        version = 0
    with st.expander("补充反馈（不改变投递状态）", expanded=False):
        st.caption(
            "记录你真实收到的反馈或自己的复盘。留空表示暂不记录，不需要编造原因；"
            "这里不会推进状态，也不会修改状态历史。"
        )
        source = st.selectbox(
            "反馈来源",
            options=list(FeedbackSource),
            format_func=lambda item: FEEDBACK_SOURCE_LABELS[item],
            key=f"a6_feedback_source_{application.application_id}_{version}",
        )
        related_options: list[ApplicationStatus | None] = [None, *STATUS_ORDER]
        related = st.selectbox(
            "关联状态（可选）",
            options=related_options,
            format_func=lambda item: "不关联" if item is None else STATUS_LABELS[item],
            index=related_options.index(application.status),
            key=f"a6_feedback_related_{application.application_id}_{version}",
        )
        content = st.text_area(
            "反馈内容",
            key=f"a6_feedback_content_{application.application_id}_{version}",
            max_chars=MAX_FEEDBACK_CONTENT_CHARS,
            height=90,
            placeholder="例如：招聘方邮件说明岗位已招满（招聘方明确反馈）",
        )
        if st.button(
            "保存反馈（不改变投递状态）",
            key=f"a6_feedback_save_{application.application_id}",
        ):
            try:
                services.feedbacks.record(
                    application.application_id,
                    content=content,
                    source=source,
                    related_status=related,
                )
            except (RepositoryError, FeedbackValidationError, ValueError) as exc:
                st.session_state[ERROR_KEY] = f"保存反馈失败：{exc}"
            else:
                st.session_state[NOTICE_KEY] = (
                    f"已记录一条反馈（{FEEDBACK_SOURCE_LABELS[source]}）；"
                    "投递状态与状态历史均未改变。"
                )
                st.session_state[version_key] = version + 1
            st.rerun()


def _render_feedback_timeline(services, application) -> None:
    """状态变化与反馈合并后的只读时间线。"""
    try:
        entries = services.feedbacks.timeline(application.application_id)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取反馈时间线失败：{exc}")
        return
    with st.expander(f"反馈与状态时间线（{len(entries)}）", expanded=False):
        if not entries:
            st.caption("暂无状态变化与反馈记录。")
            return
        for entry in entries:
            stamp = _fmt_dt(entry.occurred_at)
            if entry.kind is TimelineKind.STATUS_CHANGE:
                from_label = (
                    STATUS_LABELS[entry.from_status]
                    if entry.from_status is not None
                    else "（创建）"
                )
                st.markdown(
                    f"**{stamp}** 状态变化：{from_label} → "
                    f"{STATUS_LABELS[entry.to_status]}"
                )
                if entry.reason:
                    st.caption(f"原因：{md(entry.reason)}")
            else:
                st.markdown(
                    f"**{stamp}** 反馈（"
                    f"{FEEDBACK_SOURCE_LABELS[entry.feedback_source]}）"
                )
                st.text(entry.feedback_content)


def _apply_approval_decision(approvals, task_id: str, decision: ApprovalDecision) -> None:
    try:
        approvals.decide_task(task_id, decision)
    except (RepositoryError, ValueError) as exc:
        st.session_state[ERROR_KEY] = f"审批决定失败：{exc}"
    else:
        st.session_state[NOTICE_KEY] = (
            "人工决定已处理；仅本地模拟投递，未访问招聘平台、未发送邮件。"
        )
    st.rerun()


def _render_approval_task(services, view) -> None:
    approvals = services.approvals
    task = view.task
    run = view.run
    record = view.record
    if approvals is None:
        return
    with st.container(border=True):
        st.markdown(f"**审批任务** {md(task.task_id)} · 本地模拟投递（submit_application）")
        st.caption(
            f"材料 ID：{md(task.material_id)} ｜ 材料版本：{task.material_version} ｜ "
            f"确认快照指纹：{md(task.material_fingerprint[:16])}… ｜ 创建：{_fmt_dt(record.created_at)}"
        )
        if record.decision is not None:
            st.caption(
                f"首次人工决定：{DECISION_LABELS.get(record.decision, record.decision)} ｜ "
                f"决定时间：{_fmt_dt(record.decided_at)}"
            )
        if view.stale_reason:
            st.warning(
                f"审批已失效：{view.stale_reason} 该任务不能按原批准执行，请重新发起审批。"
            )
        if run.executed and run.receipt is not None:
            receipt = run.receipt
            st.success("模拟投递审批已执行（仅本地记录）。")
            st.caption(
                f"模拟回执：投递 {md(receipt.application_id)} ｜ 材料 {md(receipt.material_id)} ｜ "
                f"版本 {receipt.material_version} ｜ 时间 {_fmt_dt(receipt.submitted_at)} ｜ "
                f"channel={receipt.channel}"
            )
            st.text(receipt.message)
            st.caption("这是本地模拟回执：未向招聘平台投递，也未发送邮件。")
            if run.checkpoint_error:
                st.warning(
                    "业务回执已写入并已执行（以回执为准），但 LangGraph 检查点异常："
                    f"{run.checkpoint_error}"
                )
            elif run.pending_nodes:
                st.info(
                    "业务回执已写入但 LangGraph 检查点尚未推进；可安全恢复同步，"
                    "将复用原回执，不会重复提交。"
                )
                if st.button("同步检查点（恢复）", key=f"l4c_approval_sync_{task.task_id}"):
                    try:
                        approvals.resume_task(task.task_id)
                    except (RepositoryError, ValueError) as exc:
                        st.session_state[ERROR_KEY] = f"恢复同步检查点失败：{exc}"
                    else:
                        st.session_state[NOTICE_KEY] = (
                            "检查点已同步；复用原业务回执，未产生重复提交。"
                        )
                    st.rerun()
            return
        if run.interrupted:
            st.warning(
                "已批准，但执行/检查点尚未完成；可在此恢复，已有业务回执会被复用，不会重复提交。"
            )
            if st.button("恢复模拟投递执行", key=f"l4c_approval_resume_{task.task_id}"):
                try:
                    approvals.resume_task(task.task_id)
                except (RepositoryError, ValueError) as exc:
                    st.session_state[ERROR_KEY] = f"恢复模拟投递执行失败：{exc}"
                else:
                    st.session_state[NOTICE_KEY] = "恢复完成；仅本地模拟投递，未访问招聘平台。"
                st.rerun()
            return
        if run.awaiting_approval:
            if record.decision is None and view.stale_reason:
                return
            if record.decision is not None:
                st.info("已记录首次人工决定，等待继续完成审批图恢复。")
                if st.button("继续完成已记录决定", key=f"l4c_approval_continue_{task.task_id}"):
                    _apply_approval_decision(approvals, task.task_id, record.decision)
                return
            st.info("当前状态：等待人工决定（尚未执行任何投递）。")
            approve_col, reject_col = st.columns(2)
            with approve_col:
                if st.button("批准并模拟提交", key=f"l4c_approval_approve_{task.task_id}"):
                    _apply_approval_decision(approvals, task.task_id, ApprovalDecision.APPROVED)
            with reject_col:
                if st.button("拒绝", key=f"l4c_approval_reject_{task.task_id}"):
                    _apply_approval_decision(approvals, task.task_id, ApprovalDecision.REJECTED)
            return
        if run.stage is RunStage.NOT_STARTED:
            st.info("审批任务已创建但尚未启动。")
            if st.button("启动模拟投递审批", key=f"l4c_approval_start_existing_{task.task_id}"):
                try:
                    approvals.start_task(task.task_id)
                except (RepositoryError, ValueError) as exc:
                    st.session_state[ERROR_KEY] = f"启动模拟投递审批失败：{exc}"
                else:
                    st.session_state[NOTICE_KEY] = "已启动模拟投递审批，当前等待人工决定。"
                st.rerun()
            return
        if run.outcome is WorkflowOutcome.INVALID:
            st.error(f"审批失效，未执行投递：{run.invalid_reason}")
        elif run.outcome is WorkflowOutcome.REJECTED:
            st.info("已拒绝本次模拟投递审批，未执行投递，无模拟回执。")
        elif run.outcome is WorkflowOutcome.UNKNOWN:
            st.error(f"审批任务状态无法归因：{run.invalid_reason}")
        elif run.outcome is WorkflowOutcome.AWAITING_APPROVAL:
            st.info("当前状态：等待人工决定（尚未执行任何投递）。")
        else:
            st.caption(f"当前状态：{run.outcome or run.stage}")


def _render_approval_section(services, application) -> None:
    approvals = getattr(services, "approvals", None)
    st.markdown("**模拟投递审批**")
    st.caption(
        "draft → submitted 只能通过本审批流程；即使执行成功也只是本地模拟投递记录，"
        "不访问招聘平台、不发送邮件。"
    )
    if approvals is None:
        st.warning("当前业务服务未装配正式模拟投递审批服务，无法发起或查询审批任务。")
        return
    if application.status is ApplicationStatus.DRAFT:
        try:
            materials = services.materials.list_by_application(application.application_id)
        except (RepositoryError, ValueError) as exc:
            st.error(f"读取可审批材料失败：{exc}")
            return
        confirmed_materials = [item for item in materials if item.confirmed is not None]
        if confirmed_materials:
            materials_by_id = {item.material_id: item for item in confirmed_materials}
            select_key = f"l4c_approval_material_{application.application_id}"
            if st.session_state.get(select_key) not in materials_by_id:
                st.session_state.pop(select_key, None)
            selected_material_id = st.selectbox(
                "选择已确认材料（不会默认选择最新材料）",
                options=list(materials_by_id),
                format_func=lambda material_id: _approval_material_label(
                    materials_by_id[material_id]
                ),
                index=None,
                placeholder="请选择一份已人工确认的材料",
                key=select_key,
            )
            if st.button(
                "发起模拟投递审批",
                key=f"l4c_approval_start_{application.application_id}",
                disabled=selected_material_id is None,
            ):
                try:
                    view = approvals.create_and_start_task(
                        application_id=application.application_id,
                        material_id=selected_material_id,
                    )
                except (RepositoryError, ValueError) as exc:
                    st.session_state[ERROR_KEY] = f"发起模拟投递审批失败：{exc}"
                else:
                    st.session_state[NOTICE_KEY] = (
                        f"已发起模拟投递审批（任务 {view.task.task_id}），"
                        "当前等待人工决定；尚未提交投递。"
                    )
                st.rerun()
        else:
            st.caption(
                "该投递暂无可用于审批的已确认材料。请先在“求职材料”页生成并人工确认材料。"
            )
    try:
        views = approvals.list_task_views(
            application_id=application.application_id, limit=10
        )
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取审批任务失败：{exc}")
        return
    if not views:
        if application.status is not ApplicationStatus.DRAFT:
            st.caption("该投递没有审批任务记录。")
        return
    for view in views:
        _render_approval_task(services, view)


def _render_application_card(services, application) -> None:
    with st.container(border=True):
        st.markdown(f"**{md(application.job.title)}** · {md(application.job.company)}")
        st.badge(
            STATUS_LABELS[application.status],
            color=STATUS_COLORS.get(application.status, "gray"),
        )
        cities = "、".join(md(city) for city in application.job.cities) or "未注明"
        st.caption(
            f"投递 ID：{md(application.application_id)} ｜ 岗位身份：{md(application.job.identity)} ｜ "
            f"城市：{cities} ｜ 来源：{SOURCE_LABELS[application.source]}"
        )
        st.caption(
            f"创建：{_fmt_dt(application.created_at)} ｜ 更新：{_fmt_dt(application.updated_at)} ｜ "
            f"关联简历确认时间：{_fmt_dt(application.resume_confirmed_at)}"
        )
        if application.note:
            st.text("备注：" + application.note)
        st.caption("这是本地模拟投递记录：未向招聘平台提交，也未发送邮件。")

        _render_linked_materials(services, application.application_id)
        _render_approval_section(services, application)
        _render_status_history(services, application)
        _render_feedback_history(services, application)
        _render_feedback_timeline(services, application)
        _render_feedback_form(services, application)

        allowed = ALLOWED_TRANSITIONS.get(application.status, frozenset())
        direct_targets = [
            target
            for target in allowed
            if not (
                application.status is ApplicationStatus.DRAFT
                and target is ApplicationStatus.SUBMITTED
            )
        ]
        if not allowed:
            st.caption("当前状态为终态，不能继续推进。")
            return
        if not direct_targets:
            st.caption("draft → submitted 已由上方模拟投递审批流程处理，不能直接推进。")
            return
        st.markdown("**推进本地模拟状态**")
        targets = sorted(direct_targets, key=STATUS_INDEX.__getitem__)
        columns = st.columns(len(targets))
        for column, target in zip(columns, targets):
            with column:
                if st.button(
                    f"推进到{STATUS_LABELS[target]}",
                    key=f"a4_application_transition_{application.application_id}_{target.value}",
                ):
                    try:
                        services.applications.transition(
                            application.application_id,
                            target,
                            reason="页面手动推进（本地模拟）",
                        )
                    except (RepositoryError, ValueError) as exc:
                        st.session_state[ERROR_KEY] = f"状态推进失败：{exc}"
                    else:
                        st.session_state[NOTICE_KEY] = (
                            f"投递状态已推进到「{STATUS_LABELS[target]}」；仅本地模拟，未触达真实平台。"
                        )
                    st.rerun()


def render_application_page() -> None:
    """A4 投递记录页：从会话岗位创建本地模拟投递、筛选、推进状态并查看关联材料。"""
    st.header("投递记录")
    st.caption(
        "从当前会话的导入岗位库或搜索结果选择岗位，创建并管理本地模拟投递记录；"
        "draft → submitted 必须通过正式模拟投递审批；审批与状态推进只改本地记录，"
        "不执行真实投递、不发送邮件。与“求职材料”页共用同一份会话业务仓储。"
    )
    services = get_business_services()
    notice = st.session_state.pop(NOTICE_KEY, None)
    if notice:
        st.success(notice)
    error = st.session_state.pop(ERROR_KEY, None)
    if error:
        st.error(error)
    render_reminder_summary(title="投递与日程待办提醒（只读）")

    with st.container(border=True):
        st.subheader("创建投递记录（本地模拟）")
        jobs = collect_session_jobs()
        jobs_by_identity = {job.identity: job for job in jobs}
        selected_job: Job | None = None
        if jobs_by_identity:
            if st.session_state.get(JOB_SELECT_KEY) not in jobs_by_identity:
                st.session_state.pop(JOB_SELECT_KEY, None)
            selected_identity = st.selectbox(
                "选择岗位（来自导入岗位库或搜索结果）",
                options=list(jobs_by_identity),
                format_func=lambda identity: _job_label(jobs_by_identity[identity]),
                key=JOB_SELECT_KEY,
            )
            selected_job = jobs_by_identity[selected_identity]
        else:
            st.selectbox(
                "选择岗位（来自导入岗位库或搜索结果）",
                options=["__none__"],
                format_func=lambda _: "暂无可用岗位",
                key="a4_application_job_empty",
                disabled=True,
            )
            st.caption("请先在“导入岗位”确认岗位，或在“岗位搜索”完成一次查询后再创建投递记录。")

        version = st.session_state.get(NOTE_VERSION_KEY, 0)
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            version = 0
        note = st.text_area(
            "投递备注（可选，最多 2000 字）",
            key=f"a4_application_note_{version}",
            max_chars=2000,
            height=80,
        )
        confirmed_resume = session_confirmed_resume()
        if confirmed_resume is not None:
            st.caption(
                f"将关联当前会话已确认简历版本：{_fmt_dt(confirmed_resume.confirmed_at)}（只记录确认时间，不复制简历正文）。"
            )
        else:
            st.caption("当前会话没有已确认简历；仍可创建投递草稿，但不能生成/确认关联材料。")
        if st.button(
            "创建投递记录（本地模拟）",
            type="primary",
            key="a4_application_create",
            disabled=selected_job is None,
        ):
            try:
                created = services.applications.create(
                    selected_job,
                    note=note,
                    resume_confirmed_at=(
                        confirmed_resume.confirmed_at if confirmed_resume is not None else None
                    ),
                )
            except (RepositoryError, ValueError) as exc:
                st.session_state[ERROR_KEY] = f"创建投递记录失败：{exc}"
            else:
                st.session_state[NOTICE_KEY] = (
                    f"已创建本地模拟投递记录草稿（{created.application_id}）；未提交到任何招聘平台。"
                )
                st.session_state[NOTE_VERSION_KEY] = version + 1
            st.rerun()

    st.divider()
    st.subheader("投递列表")
    status_filter = st.selectbox(
        "按状态筛选",
        options=[None, *STATUS_ORDER],
        format_func=lambda status: "全部状态" if status is None else STATUS_LABELS[status],
        key=STATUS_FILTER_KEY,
    )
    try:
        applications = services.applications.list_by_user(status=status_filter, limit=100)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取投递列表失败：{exc}")
        return
    st.caption(f"当前筛选条件下共 {len(applications)} 条投递记录（按更新时间倒序）。")
    if not applications:
        st.info(
            "没有符合条件的投递记录。可在上方选择岗位创建本地模拟投递草稿，或调整状态筛选。"
        )
        return
    for application in applications:
        _render_application_card(services, application)
