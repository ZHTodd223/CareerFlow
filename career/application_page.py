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
from career.jobs.models import Job
from career.materials.models import MaterialType
from career.ui import md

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

        allowed = ALLOWED_TRANSITIONS.get(application.status, frozenset())
        if not allowed:
            st.caption("当前状态为终态，不能继续推进。")
            return
        st.markdown("**推进本地模拟状态**")
        targets = sorted(allowed, key=STATUS_INDEX.__getitem__)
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
        "状态推进只改本地记录，不执行真实投递、不发送邮件。与“求职材料”页共用同一份会话业务仓储。"
    )
    services = get_business_services()
    notice = st.session_state.pop(NOTICE_KEY, None)
    if notice:
        st.success(notice)
    error = st.session_state.pop(ERROR_KEY, None)
    if error:
        st.error(error)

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
