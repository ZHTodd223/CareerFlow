"""A4 求职材料页面：选择、生成、展示事实/警告、编辑重核验、人工确认与快照。

页面只做控件、会话值读取、调用 A1/A2 Service 与展示；事实校验、版本推进、
确认门和持久化都由服务层负责。业务仓储与投递页共用同一份会话实例。
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable

import streamlit as st

from career.business_state import (
    collect_session_jobs,
    get_business_services,
    session_confirmed_resume,
)
from career.db.errors import RepositoryError
from career.db.models import Application, ApplicationStatus, StoredMaterial
from career.jobs.models import Job
from career.materials.models import MaterialError, MaterialType
from career.schemas import ConfirmedResume
from career.ui import md

NOTICE_KEY = "a4_materials_notice"
ERROR_KEY = "a4_materials_error"
JOB_SELECT_KEY = "a4_materials_job_identity"
TYPE_SELECT_KEY = "a4_materials_type"
RECORD_SELECT_KEY = "a4_materials_record_id"

MATERIAL_TYPE_LABELS = {
    MaterialType.RESUME_SUGGESTION: "简历优化建议",
    MaterialType.COVER_LETTER: "求职信",
    MaterialType.GREETING: "打招呼话术",
    MaterialType.APPLICATION_EMAIL: "投递邮件",
    MaterialType.SELF_INTRO: "自我介绍",
    MaterialType.INTERVIEW_PREP: "面试准备建议",
}
APPLICATION_STATUS_LABELS = {
    ApplicationStatus.DRAFT: "草稿",
    ApplicationStatus.SUBMITTED: "已提交（本地模拟）",
    ApplicationStatus.INTERVIEWING: "面试中",
    ApplicationStatus.OFFERED: "已录用",
    ApplicationStatus.REJECTED: "已拒绝",
    ApplicationStatus.CANCELLED: "已取消",
}


def _fmt_dt(value: datetime | None) -> str:
    if value is None:
        return "未提供"
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def _job_label(job: Job) -> str:
    return f"{job.title} · {job.company}（{job.source}: {job.source_job_id}）"


def _record_option_label(record: StoredMaterial) -> str:
    state = "已确认" if record.confirmed is not None else "草稿"
    return f"{MATERIAL_TYPE_LABELS[record.material_type]} · {state} · 版本 {record.revision} · {record.material_id[:8]}"


def _fact_source_label(fact) -> str:
    if fact.is_placeholder:
        return "待用户补充的占位提示"
    if fact.user_supplied:
        return "用户补充并已确认"
    return "简历原文证据"


def _render_fact_list(facts: Iterable) -> None:
    facts = list(facts)
    if not facts:
        st.caption("没有事实断言。")
        return
    for fact in facts:
        st.markdown(
            f"- **{md(fact.statement)}** ｜ {_fact_source_label(fact)} ｜ "
            f"字段：{md(fact.resume_field or '未定位')}"
        )
        st.text("依据原文：" + (fact.evidence or "（无原文片段）"))


def _render_material_record(
    services,
    record: StoredMaterial,
    *,
    current_resume: ConfirmedResume | None,
) -> None:
    draft = record.draft
    st.subheader("材料记录")
    st.caption(
        f"材料 ID：{md(record.material_id)} ｜ 投递 ID：{md(record.application_id)} ｜ "
        f"材料类型：{MATERIAL_TYPE_LABELS[record.material_type]} ｜ 当前版本：{record.revision}"
    )
    if draft is None:
        st.info("这条材料记录没有草稿。")
    else:
        version_mismatch = (
            current_resume is None
            or current_resume.confirmed_at != draft.resume_confirmed_at
        )
        if current_resume is None:
            st.warning("当前会话没有已确认简历，无法保存编辑；请先在“简历管理”确认简历。")
        elif version_mismatch:
            st.warning("当前会话已确认简历的确认时间与草稿生成时不一致；请重新生成材料，旧草稿不能按新简历确认。")
        if record.confirmed is not None:
            st.success("当前材料已有确认快照；重新编辑并保存会使确认失效。")
        else:
            st.info("当前材料仍是草稿，尚未确认。")

        st.caption(
            f"草稿版本：{draft.revision} ｜ 生成时简历确认时间：{_fmt_dt(draft.resume_confirmed_at)} ｜ "
            "事实校验只提供核对线索，最终必须由用户逐条阅读确认。"
        )
        unsupported = list(draft.unsupported_claims)
        if unsupported:
            st.error(
                f"发现 {len(unsupported)} 条无法回指已确认简历的断言（无依据断言）！"
                "当前草稿不能确认；请修改正文删除或改写这些表述后保存并重新核验。"
            )
            for index, claim in enumerate(unsupported, start=1):
                with st.container(border=True):
                    st.markdown(f"**无依据断言 {index}：{md(claim.statement)}**")
                    st.caption(
                        f"对应字段：{md(claim.resume_field or '未定位')} ｜ "
                        f"原文依据：{claim.evidence or '（无原文证据）'}"
                    )
        else:
            st.success("当前草稿没有无依据断言；仍需人工逐条核对事实与正文后才能确认。")

        st.markdown("**事实依据（草稿中声明的断言）**")
        _render_fact_list(draft.facts)

        with st.form(f"a4_material_edit_form_{record.material_id}_{draft.revision}"):
            content = st.text_area(
                "材料正文（可编辑）",
                value=draft.content,
                height=260,
                key=f"a4_material_edit_{record.material_id}_{draft.revision}",
            )
            save_clicked = st.form_submit_button(
                "保存修改并重新核验",
                disabled=version_mismatch,
            )
        if save_clicked:
            try:
                updated = services.materials.update_draft(
                    record.material_id,
                    content,
                    resume=current_resume,
                    expected_revision=record.revision,
                    expected_confirmed_at=(
                        record.confirmed.confirmed_at if record.confirmed is not None else None
                    ),
                )
            except (MaterialError, RepositoryError, ValueError) as exc:
                st.error(f"保存修改失败：{exc}")
            else:
                if updated.revision == record.revision:
                    st.session_state[NOTICE_KEY] = "内容未变化，草稿未修改。"
                else:
                    st.session_state[NOTICE_KEY] = (
                        "已保存修改并重新核验；确认快照已失效，请查看新的无依据断言并重新确认。"
                    )
                st.rerun()

        ack_key = f"a4_material_ack_{record.material_id}_{draft.revision}"
        blocked_by_claims = bool(unsupported)
        acknowledged = st.checkbox(
            "我已逐条核对材料正文与事实依据，确认生成不可变快照",
            key=ack_key,
            disabled=blocked_by_claims or version_mismatch,
        )
        if blocked_by_claims:
            st.caption("存在无依据断言时确认已禁用；请先修改正文并重新核验。")
        if st.button(
            "确认材料并生成快照",
            key=f"a4_material_confirm_{record.material_id}_{draft.revision}",
            disabled=not acknowledged or blocked_by_claims or version_mismatch,
        ):
            try:
                services.materials.confirm(
                    record.material_id,
                    acknowledged=acknowledged,
                    expected_revision=record.revision,
                    expected_confirmed_at=(
                        record.confirmed.confirmed_at if record.confirmed is not None else None
                    ),
                )
            except (MaterialError, RepositoryError, ValueError) as exc:
                st.error(f"确认失败：{exc}")
            else:
                st.session_state[NOTICE_KEY] = (
                    "材料已确认并保存只读快照；后续重新编辑会使确认失效。确认材料不会自动投递或发送邮件。"
                )
                st.rerun()

    if record.confirmed is not None:
        snapshot = record.confirmed
        st.subheader("已确认材料快照（只读）")
        with st.container(border=True):
            st.caption(
                f"确认时间：{_fmt_dt(snapshot.confirmed_at)} ｜ "
                f"简历确认版本：{_fmt_dt(snapshot.resume_confirmed_at)} ｜ "
                f"岗位身份：{md(snapshot.job_identity)} ｜ "
                f"材料类型：{MATERIAL_TYPE_LABELS[snapshot.material_type]}"
            )
            st.text(snapshot.content or "（内容为空）")
            st.markdown(f"**快照事实依据（{len(snapshot.facts)} 条）**")
            _render_fact_list(snapshot.facts)
    else:
        st.caption("尚未确认：完成人工核对并勾选确认后，这里显示只读快照。")


def render_materials_page() -> None:
    """A4 求职材料页：会话简历/岗位选择、授权生成、事实警告、编辑核验与确认。"""
    st.header("求职材料")
    st.caption(
        "基于当前会话已确认简历与已选岗位生成六类材料草稿，逐条展示事实依据和无法回指的断言；"
        "只有人工核对并显式确认后才形成只读快照。所有投递均为本地模拟，本页不投递、不发邮件。"
    )
    services = get_business_services()
    notice = st.session_state.pop(NOTICE_KEY, None)
    if notice:
        st.success(notice)
    error = st.session_state.pop(ERROR_KEY, None)
    if error:
        st.error(error)
    current_resume = session_confirmed_resume()

    with st.container(border=True):
        st.subheader("选择简历、目标岗位与材料类型")
        if current_resume is None:
            resume_text = "当前会话暂无已确认简历"
            st.warning("请先在“简历管理”完成用户确认；未确认草稿不能生成材料。")
        else:
            name = current_resume.profile.name.value.strip() or "（姓名为空）"
            resume_text = f"当前会话已确认简历 · {md(name)} · 确认于 {_fmt_dt(current_resume.confirmed_at)}"
        stamp = current_resume.confirmed_at.isoformat() if current_resume is not None else "none"
        st.selectbox(
            "选择已确认简历（来自当前会话）",
            options=["current"],
            format_func=lambda _: resume_text,
            key=f"a4_materials_resume_{stamp}",
            disabled=current_resume is None,
        )

        jobs = collect_session_jobs()
        jobs_by_identity = {job.identity: job for job in jobs}
        selected_job: Job | None = None
        if jobs_by_identity:
            if st.session_state.get(JOB_SELECT_KEY) not in jobs_by_identity:
                st.session_state.pop(JOB_SELECT_KEY, None)
            selected_identity = st.selectbox(
                "选择目标岗位（来自导入岗位库或搜索结果）",
                options=list(jobs_by_identity),
                format_func=lambda identity: _job_label(jobs_by_identity[identity]),
                key=JOB_SELECT_KEY,
            )
            selected_job = jobs_by_identity[selected_identity]
        else:
            st.selectbox(
                "选择目标岗位（来自导入岗位库或搜索结果）",
                options=["__none__"],
                format_func=lambda _: "暂无可用岗位",
                key="a4_materials_job_empty",
                disabled=True,
            )
            st.caption("请先在“导入岗位”确认岗位，或在“岗位搜索”完成一次查询后再选择。")

        selected_type = st.selectbox(
            "材料类型",
            options=list(MaterialType),
            format_func=lambda item: MATERIAL_TYPE_LABELS[item],
            index=1,
            key=TYPE_SELECT_KEY,
        )

        matching_application: Application | None = None
        if selected_job is not None:
            try:
                matching_application = next(
                    (
                        application
                        for application in services.applications.list_by_user(limit=100)
                        if application.job.identity == selected_job.identity
                    ),
                    None,
                )
            except (RepositoryError, ValueError) as exc:
                st.error(f"读取投递记录失败：{exc}")
                return
            if matching_application is None:
                st.info(
                    "所选岗位还没有本地模拟投递记录。材料必须关联投递记录："
                    "请先到“投递记录”页为该岗位创建草稿，再回到本页生成材料。"
                )
            else:
                st.caption(
                    f"关联投递记录：{md(matching_application.application_id)} ｜ "
                    f"状态：{APPLICATION_STATUS_LABELS[matching_application.status]} ｜ "
                    f"岗位：{md(matching_application.job.title)} @ {md(matching_application.job.company)}"
                )

        ready = (
            current_resume is not None
            and selected_job is not None
            and matching_application is not None
        )
        consent_key = (
            f"a4_materials_consent:{stamp}:"
            f"{selected_job.identity if selected_job is not None else 'none'}:"
            f"{selected_type.value}"
        )
        consent = st.checkbox(
            "我明确授权将当前会话已确认简历与所选岗位内容发送给外部模型，用于生成本次材料草稿",
            key=consent_key,
            disabled=not ready,
        )
        if st.button(
            "生成材料草稿",
            type="primary",
            key="a4_materials_generate",
            disabled=not ready or not consent,
        ):
            try:
                stored = services.materials.generate(
                    matching_application.application_id,
                    current_resume,
                    selected_job,
                    selected_type,
                    consented=consent,
                )
            except (MaterialError, RepositoryError, ValueError) as exc:
                st.session_state[ERROR_KEY] = f"生成失败：{exc}"
            else:
                st.session_state[RECORD_SELECT_KEY] = stored.material_id
                st.session_state[NOTICE_KEY] = "材料草稿已生成并保存；请核对事实依据与警告后编辑、确认。"
            st.rerun()

    if matching_application is None:
        st.caption("选择已确认简历、已有投递记录的目标岗位并授权后，可生成材料草稿。")
        return
    try:
        records = services.materials.list_by_application(matching_application.application_id)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取材料记录失败：{exc}")
        return
    if not records:
        st.info("该投递记录尚无材料草稿。请完成上方的显式授权并点击“生成材料草稿”。")
        return
    records_by_id = {item.material_id: item for item in records}
    if st.session_state.get(RECORD_SELECT_KEY) not in records_by_id:
        st.session_state[RECORD_SELECT_KEY] = records[0].material_id
    st.subheader("当前投递的材料记录")
    selected_record_id = st.selectbox(
        "选择要查看、编辑或确认的材料",
        options=list(records_by_id),
        format_func=lambda material_id: _record_option_label(records_by_id[material_id]),
        key=RECORD_SELECT_KEY,
    )
    try:
        record = services.materials.get(selected_record_id)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取材料记录失败：{exc}")
        return
    if record is None:
        st.session_state[ERROR_KEY] = "材料记录不存在，可能已被移除，请刷新后重试。"
        st.rerun()
    _render_material_record(services, record, current_resume=current_resume)
