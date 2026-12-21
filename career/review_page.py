"""P6-B2/B3 求职复盘页面：选择投递 → 明确授权 → 一次 AI 复盘 → 采纳搜索建议。

页面只做三件事：

1. 收集"分析哪几条投递"与"是否授权"，其余数据由服务层从仓储读取；
2. 展示服务返回的四态结果，事实区与假设区**分开渲染**；
3. 把用户认可（可编辑）的搜索建议写成一次性预填参数，交给岗位搜索页。

页面不调用模型、不拼 SQL、不实现状态机；授权判定在 ``JobSearchReviewService`` 内。
"""
from __future__ import annotations

import streamlit as st

from career.business_state import get_business_services, session_confirmed_resume
from career.db.errors import RepositoryError
from career.jobs.models import RecruitType
from career.review.models import (
    JobSearchReview,
    ReviewConsentRequired,
    ReviewError,
    ReviewEvidenceSource,
    ReviewStatus,
)
from career.review.rules import (
    feedback_source_label,
    split_reference,
    status_label,
)
from career.review.search_prefill import (
    JOB_SEARCH_PREFILL_KEY,
    SearchPrefillError,
    build_prefill,
    prefill_payload,
)
from career.review.service import JobSearchReviewService
from career.ui import md

REVIEW_RESULT_KEY = "p6b_review_result"
REVIEW_CONSENT_KEY = "p6b_review_consent"
REVIEW_SELECTION_KEY = "p6b_review_selection"
REVIEW_NOTICE_KEY = "p6b_review_notice"
REVIEW_ERROR_KEY = "p6b_review_error"

STATUS_LABELS = {
    ReviewStatus.OK: "已完成（通过结构与依据核对）",
    ReviewStatus.NEEDS_REVIEW: "已完成，但有内容需人工核对",
    ReviewStatus.INSUFFICIENT_DATA: "数据不足，未调用模型",
    ReviewStatus.FAILED: "复盘失败（原有记录未受影响）",
}
EVIDENCE_SOURCE_LABELS = {
    ReviewEvidenceSource.FEEDBACK: "反馈",
    ReviewEvidenceSource.STATUS_HISTORY: "状态历史",
    ReviewEvidenceSource.JOB: "岗位信息",
    ReviewEvidenceSource.RESUME: "当前简历",
    ReviewEvidenceSource.APPLICATION: "投递备注",
}
RECRUIT_TYPE_LABELS = {
    RecruitType.INTERN: "实习",
    RecruitType.CAMPUS: "校招",
    RecruitType.SOCIAL: "社招",
    RecruitType.FULL_TIME: "全职",
    RecruitType.PART_TIME: "兼职",
    RecruitType.OTHER: "其他",
}


def _fmt_dt(value) -> str:
    if value is None:
        return "未提供"
    return value.astimezone().strftime("%Y-%m-%d %H:%M %Z")


def _service() -> JobSearchReviewService:
    """复用共享业务仓储，不另建一套投递/反馈存储。"""
    services = get_business_services()
    return JobSearchReviewService(
        services.applications._repository,
        services.feedbacks._repository,
    )


def _render_evidence(ref) -> str:
    """展示一条依据：来源 + 该记录的可读定位 + 逐字引用。

    引用标识里带投递 ID（形如 <application_id>#job.title）。直接把整串 UUID
    铺在页面上没有可读性，因此拆成"哪条投递 + 哪个字段"展示；完整标识仍保留
    在括号里，便于核对具体是哪条记录。
    """
    application_id, local = split_reference(ref.reference)
    if application_id:
        location = f"{_short_id(application_id)} / {md(local)}"
    else:
        # 简历类引用没有投递 ID，局部键就是字段路径。
        location = md(ref.reference)
    return (
        f"{EVIDENCE_SOURCE_LABELS[ref.source]} / {location}："
        f"“{md(ref.quote)}”（记录 {md(ref.reference)}）"
    )


def _short_id(application_id: str) -> str:
    """投递 ID 的短展示：前 8 位足以在本次复盘的几条记录中区分。"""
    return md(application_id[:8])


def _render_statistics(review: JobSearchReview) -> None:
    stats = review.statistics
    st.markdown("#### 客观统计（由程序计算，不来自模型）")
    columns = st.columns(4)
    columns[0].metric("投递条数", stats.application_count)
    columns[1].metric("状态变化条数", stats.status_change_count)
    columns[2].metric("反馈条数", stats.feedback_count)
    columns[3].metric("无反馈投递", stats.applications_without_feedback)
    if stats.status_counts:
        st.caption(
            "当前状态分布："
            + "、".join(
                f"{status_label_key(key)} {value} 条"
                for key, value in sorted(stats.status_counts.items())
            )
        )
    if stats.feedback_source_counts:
        st.caption(
            "反馈来源分布："
            + "、".join(
                f"{source_label_key(key)} {value} 条"
                for key, value in sorted(stats.feedback_source_counts.items())
            )
        )


def status_label_key(value: str) -> str:
    from career.db.models import ApplicationStatus

    try:
        return status_label(ApplicationStatus(value))
    except ValueError:
        return value


def source_label_key(value: str) -> str:
    from career.feedback.models import FeedbackSource

    try:
        return feedback_source_label(FeedbackSource(value))
    except ValueError:
        return value


def _render_analysis(review: JobSearchReview) -> None:
    analysis = review.analysis
    if analysis is None:
        return
    st.markdown("#### 求职记录摘要")
    st.write(analysis.summary)

    st.markdown("#### 有依据的问题与发现")
    if analysis.findings:
        for finding in analysis.findings:
            st.markdown(f"- {md(finding.statement)}")
            for ref in finding.evidence:
                st.caption(f"依据：{_render_evidence(ref)}")
    else:
        st.caption("没有可展示的有依据发现。")

    st.markdown("#### 尚未证实的可能原因（假设，不是事实）")
    if analysis.hypotheses:
        for hypothesis in analysis.hypotheses:
            st.markdown(f"- {md(hypothesis.statement)}")
            st.caption(f"推理依据：{md(hypothesis.basis)}")
            st.caption(f"如何验证：{md(hypothesis.how_to_verify)}")
    else:
        st.caption("没有提出假设。")

    st.markdown("#### 简历或技能改进建议")
    if analysis.resume_advice:
        for advice in analysis.resume_advice:
            st.markdown(f"- {md(advice.advice)}")
            if advice.reason:
                st.caption(f"理由：{md(advice.reason)}")
    else:
        st.caption("没有给出简历建议。")

    st.markdown("#### 需要进一步补充的信息")
    if analysis.missing_information:
        for item in analysis.missing_information:
            st.markdown(f"- {md(item)}")
    else:
        st.caption("模型没有列出缺失信息；这并不代表数据已经充分。")


def _render_resume_versions(review: JobSearchReview) -> None:
    st.markdown("#### 简历版本说明")
    if review.resume_confirmed_at is None:
        st.caption("本次分析没有使用任何已确认简历（复盘时未确认简历）。")
    else:
        st.caption(
            f"本次分析使用的当前已确认简历：{_fmt_dt(review.resume_confirmed_at)}"
        )
    for note in review.resume_version_notes:
        st.markdown(f"- {md(note)}")


def _render_suggestions(review: JobSearchReview) -> None:
    """搜索建议：用户查看依据 → 可编辑 → 可只采纳一部分 → 填入表单。"""
    analysis = review.analysis
    if analysis is None or not analysis.search_suggestions:
        return
    st.markdown("#### 后续岗位搜索策略建议")
    st.caption(
        "只使用岗位搜索页已有的三个字段（关键词、城市、招聘类型）。"
        "采纳后只是**预填表单**，不会自动搜索、不消耗 OfferDao 额度、"
        "不修改已确认简历，也不写入长期偏好。一次拒绝不会被当成永久排除。"
    )
    for suggestion in analysis.search_suggestions:
        key = suggestion.suggestion_id or "suggestion"
        with st.container(border=True):
            st.markdown(f"**{key}**")
            if suggestion.rationale:
                st.caption(f"依据：{md(suggestion.rationale)}")
            for ref in suggestion.evidence:
                st.caption(f"证据：{_render_evidence(ref)}")
            adopt_keyword = st.checkbox(
                "采纳关键词", value=bool(suggestion.keyword), key=f"p6b_adopt_kw_{key}"
            )
            keyword_value = st.text_input(
                "关键词",
                value=suggestion.keyword or "",
                key=f"p6b_kw_{key}",
                max_chars=200,
                disabled=not adopt_keyword,
            )
            adopt_cities = st.checkbox(
                "采纳城市", value=bool(suggestion.cities), key=f"p6b_adopt_city_{key}"
            )
            cities_value = st.text_input(
                "城市（用顿号或逗号分隔）",
                value="、".join(suggestion.cities),
                key=f"p6b_city_{key}",
                disabled=not adopt_cities,
            )
            adopt_types = st.checkbox(
                "采纳招聘类型",
                value=bool(suggestion.recruit_types),
                key=f"p6b_adopt_type_{key}",
            )
            types_value = st.multiselect(
                "招聘类型",
                options=list(RecruitType),
                default=list(suggestion.recruit_types),
                format_func=lambda item: RECRUIT_TYPE_LABELS[item],
                key=f"p6b_type_{key}",
                disabled=not adopt_types,
            )
            if st.button("采纳并填入岗位搜索表单", key=f"p6b_apply_{key}"):
                try:
                    prefill = build_prefill(
                        suggestion,
                        adopt_keyword=adopt_keyword,
                        adopt_cities=adopt_cities,
                        adopt_recruit_types=adopt_types,
                        keyword_override=keyword_value,
                        cities_override=[
                            part.strip()
                            for part in cities_value.replace("，", "、")
                            .replace(",", "、")
                            .split("、")
                            if part.strip()
                        ],
                        recruit_types_override=list(types_value),
                    )
                except (SearchPrefillError, ValueError) as exc:
                    st.session_state[REVIEW_ERROR_KEY] = f"采纳建议失败：{exc}"
                else:
                    st.session_state[JOB_SEARCH_PREFILL_KEY] = prefill_payload(prefill)
                    st.session_state[REVIEW_NOTICE_KEY] = (
                        "已把采纳的参数写入岗位搜索表单的待填队列。"
                        "请切换到“岗位搜索”页核对后手动点击“搜索”——"
                        "本操作没有发起任何查询。"
                    )
                st.rerun()
            if st.button("拒绝这条建议", key=f"p6b_reject_{key}"):
                st.session_state[REVIEW_NOTICE_KEY] = (
                    f"已拒绝建议 {key}。拒绝不会修改任何偏好、简历或历史记录。"
                )
                st.rerun()


def _render_review(review: JobSearchReview) -> None:
    st.markdown(f"### {STATUS_LABELS[review.status]}")
    if review.message:
        if review.status is ReviewStatus.OK:
            st.success(review.message)
        elif review.status is ReviewStatus.NEEDS_REVIEW:
            st.warning(review.message)
        elif review.status is ReviewStatus.INSUFFICIENT_DATA:
            st.info(review.message)
        else:
            st.error(review.message)
    if review.issues:
        with st.expander(f"核对与失败说明（{len(review.issues)}）", expanded=True):
            for issue in review.issues:
                st.markdown(f"- {md(issue)}")
    _render_statistics(review)
    _render_resume_versions(review)
    _render_analysis(review)
    _render_suggestions(review)
    st.caption(review.disclaimer)
    st.caption(f"复盘时间：{_fmt_dt(review.reviewed_at)}")


def _render_form() -> None:
    services = get_business_services()
    try:
        applications = services.feedbacks.list_applications(limit=100)
    except (RepositoryError, ValueError) as exc:
        st.error(f"读取投递记录失败：{exc}")
        return
    if not applications:
        st.info(
            "还没有投递记录。请先在“投递记录”页创建本地模拟投递记录，再回来复盘。"
        )
        return

    labels = {
        application.application_id: (
            f"{application.job.title} · {application.job.company}"
            f"（{status_label(application.status)}）"
        )
        for application in applications
    }
    selected = st.multiselect(
        "选择要复盘的投递记录（可多选）",
        options=list(labels),
        format_func=lambda value: labels[value],
        key=REVIEW_SELECTION_KEY,
        help="只分析你在这里明确选中的记录；系统不会自动挑选或扫描全部投递。",
    )
    resume = session_confirmed_resume()
    if resume is None:
        st.warning(
            "当前没有已确认简历。复盘仍可基于投递记录与反馈进行，"
            "但不会包含简历字段；如需简历建议，请先在“简历管理”确认画像。"
        )
    else:
        st.caption(
            f"将使用当前已确认简历（确认于 {_fmt_dt(resume.confirmed_at)}）。"
            "历史投递时的简历版本可能与当前不同，页面会在结果中单独说明。"
        )
    st.caption(
        "本地模拟投递记录不代表真实招聘平台的投递结果；复盘只基于你在本系统里记录的内容。"
    )
    consented = st.checkbox(
        "我已知悉并同意：把所选投递记录、反馈与当前已确认简历的相关字段发送给外部模型",
        key=REVIEW_CONSENT_KEY,
        help=(
            "未勾选时服务层直接拒绝，不创建模型客户端、不发送任何数据。"
            "授权只对本次复盘有效，不会保存为长期偏好。"
        ),
    )
    if st.button("开始 AI 复盘", type="primary", disabled=not consented):
        try:
            result = _service().review(
                list(selected), resume=resume, consented=consented
            )
        except ReviewConsentRequired as exc:
            st.session_state[REVIEW_ERROR_KEY] = f"未授权：{exc}"
        except ReviewError as exc:
            st.session_state[REVIEW_ERROR_KEY] = f"复盘未执行：{exc}"
        except (RepositoryError, ValueError) as exc:
            st.session_state[REVIEW_ERROR_KEY] = f"复盘未执行：{exc}"
        else:
            st.session_state[REVIEW_RESULT_KEY] = result
            st.session_state[REVIEW_ERROR_KEY] = ""
        st.rerun()


def render_review_page() -> None:
    """求职复盘入口。"""
    st.title("求职复盘")
    st.caption(
        "对**你自己选中的投递记录**做一次 AI 复盘。事实与假设分开列出，"
        "客观统计由程序计算；复盘不会修改任何投递记录、反馈、简历或搜索偏好。"
    )
    notice = st.session_state.pop(REVIEW_NOTICE_KEY, None)
    if notice:
        st.info(notice)
    error = st.session_state.pop(REVIEW_ERROR_KEY, None)
    if error:
        st.error(error)

    _render_form()
    result = st.session_state.get(REVIEW_RESULT_KEY)
    if isinstance(result, JobSearchReview):
        st.divider()
        _render_review(result)


__all__ = ["REVIEW_RESULT_KEY", "render_review_page"]
