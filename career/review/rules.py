"""P6-B2 确定性规则：客观统计、证据核对与输入装配。

这里只做程序该做的事，不调用模型、不访问数据库：

- ``build_statistics``：投递数量、状态分布、状态变化数、反馈数与来源分布，
  全部由程序确定性计算。模型输出结构里没有数量字段，因此它无法改写这些数字。
- ``build_evidence_index``：把选中的投递、状态历史、反馈、岗位与**当前**简历
  整理成"来源 → 引用键 → 可核对文本"，供 ``validate_evidence_ref`` 逐条比对。
- ``validate_analysis``：逐条核对证据是否真的指向输入数据；核对失败的内容
  被剔除并记入 issues。宁可少报，不虚报。

证据核对只能证明"这段文字在给定记录里出现过"，**不能**证明结论正确，
也不能消除曲解、遗漏或把"了解"说成"精通"。界面必须标注并保留人工核对。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from career.db.models import Application, ApplicationStatus, ApplicationStatusEvent
from career.feedback.models import ApplicationFeedback, FeedbackSource
from career.jobs.models import Job, RecruitType
from career.review.models import (
    MAX_REVIEW_KEYWORD_CHARS,
    ReviewAnalysis,
    ReviewEvidenceRef,
    ReviewEvidenceSource,
    ReviewFinding,
    ReviewHypothesis,
    ReviewStatistics,
    ResumeAdvice,
    SearchSuggestion,
)
from career.schemas import ConfirmedResume

# 允许被引用的简历字段。只暴露与分析相关的最小集合。
RESUME_EVIDENCE_FIELDS = (
    "profile.skills",
    "profile.projects",
    "profile.work_experience_years",
)
# 允许被引用的岗位字段。
JOB_EVIDENCE_FIELDS = (
    "title",
    "company",
    "cities",
    "description",
    "requirements",
)
# 引用 application 来源时唯一合法的 reference。
APPLICATION_NOTE_REFERENCE = "note"


@dataclass(frozen=True)
class ReviewInput:
    """一次复盘的可信输入。由服务层从现有仓储读取，不接受页面传入。"""

    applications: list[Application]
    status_history: dict[str, list[ApplicationStatusEvent]] = field(default_factory=dict)
    feedbacks: dict[str, list[ApplicationFeedback]] = field(default_factory=dict)
    resume: ConfirmedResume | None = None
    resume_version_notes: list[str] = field(default_factory=list)


def build_statistics(
    applications: list[Application],
    status_history: dict[str, list[ApplicationStatusEvent]],
    feedbacks: dict[str, list[ApplicationFeedback]],
) -> ReviewStatistics:
    """确定性统计。与模型输出无关，失败也不受影响。"""
    status_counts: dict[str, int] = {}
    for application in applications:
        key = application.status.value
        status_counts[key] = status_counts.get(key, 0) + 1

    source_counts: dict[str, int] = {}
    feedback_total = 0
    without_feedback = 0
    for application in applications:
        rows = feedbacks.get(application.application_id, [])
        feedback_total += len(rows)
        if not rows:
            without_feedback += 1
        for row in rows:
            key = row.source.value
            source_counts[key] = source_counts.get(key, 0) + 1

    change_total = sum(
        len(status_history.get(application.application_id, []))
        for application in applications
    )
    return ReviewStatistics(
        application_count=len(applications),
        status_counts=status_counts,
        status_change_count=change_total,
        feedback_count=feedback_total,
        feedback_source_counts=source_counts,
        applications_without_feedback=without_feedback,
    )


def _job_field_text(job: Job, field_name: str) -> str:
    """取岗位可被引用的字段文本；城市用顿号连接，缺失为空串。"""
    if field_name == "title":
        return job.title
    if field_name == "company":
        return job.company
    if field_name == "cities":
        return "、".join(job.cities)
    if field_name == "description":
        return job.description or ""
    if field_name == "requirements":
        return job.requirements or ""
    return ""


def _resume_field_text(resume: ConfirmedResume, field_name: str) -> str:
    """取简历可被引用的字段文本。技能与项目拼成一段可逐字核对的文本。"""
    if field_name == "profile.skills":
        return "、".join(
            skill.name for skill in resume.profile.skills if skill.name.strip()
        )
    if field_name == "profile.projects":
        parts: list[str] = []
        for project in resume.profile.projects:
            for piece in (
                project.name,
                project.description,
                "、".join(project.tech_stack),
            ):
                if piece and piece.strip():
                    parts.append(piece)
        return "\n".join(parts)
    if field_name == "profile.work_experience_years":
        return resume.profile.work_experience_years.value
    return ""


def build_evidence_index(
    input_data: ReviewInput,
) -> dict[ReviewEvidenceSource, dict[str, list[str]]]:
    """建立"来源 → 引用键 → 可逐字核对的文本列表"索引。

    status_history 的引用键是状态历史下标（字符串），可核对文本是该条事件的 reason；
    reason 为空的事件不进入索引，因此模型无法引用一个空原因当作依据。
    """
    index: dict[ReviewEvidenceSource, dict[str, list[str]]] = {
        ReviewEvidenceSource.FEEDBACK: {},
        ReviewEvidenceSource.STATUS_HISTORY: {},
        ReviewEvidenceSource.JOB: {},
        ReviewEvidenceSource.RESUME: {},
        ReviewEvidenceSource.APPLICATION: {},
    }

    for application in input_data.applications:
        for feedback in input_data.feedbacks.get(application.application_id, []):
            index[ReviewEvidenceSource.FEEDBACK][feedback.feedback_id] = [
                feedback.content
            ]

    for application in input_data.applications:
        events = input_data.status_history.get(application.application_id, [])
        for position, event in enumerate(events):
            if not event.reason.strip():
                continue
            index[ReviewEvidenceSource.STATUS_HISTORY][str(position)] = [event.reason]

    for application in input_data.applications:
        job = _job_from_snapshot(application)
        for field_name in JOB_EVIDENCE_FIELDS:
            index[ReviewEvidenceSource.JOB][field_name] = [
                _job_field_text(job, field_name)
            ]
        index[ReviewEvidenceSource.APPLICATION][APPLICATION_NOTE_REFERENCE] = [
            application.note
        ]

    if input_data.resume is not None:
        for field_name in RESUME_EVIDENCE_FIELDS:
            index[ReviewEvidenceSource.RESUME][field_name] = [
                _resume_field_text(input_data.resume, field_name)
            ]
    return index


def _job_from_snapshot(application: Application) -> Job:
    """把投递记录里的岗位快照转成统一 Job，只用于取可引用文本。

    快照本身只有少量字段，缺失的字段留空，不推断。
    """
    return Job(
        source=application.job.source,
        source_job_id=application.job.source_job_id,
        title=application.job.title,
        company=application.job.company,
        cities=list(application.job.cities),
        source_url=application.job.source_url,
    )


def _quote_matches(quote: str, texts: list[str]) -> bool:
    """逐字核对：去掉首尾空白后必须是某段文本的子串。"""
    needle = quote.strip()
    if not needle:
        return False
    return any(needle in text for text in texts if text)


def validate_evidence_ref(
    ref: ReviewEvidenceRef,
    index: dict[ReviewEvidenceSource, dict[str, list[str]]],
) -> str:
    """核对一条引用；通过返回空字符串，否则返回原因。"""
    if not isinstance(ref, ReviewEvidenceRef):
        return "证据格式无效"
    by_source = index.get(ref.source)
    if by_source is None:
        return f"未知的证据来源 {ref.source}"
    texts = by_source.get(ref.reference.strip())
    if texts is None:
        return f"证据指向了不存在的记录：{ref.source.value}/{ref.reference}"
    if not _quote_matches(ref.quote, texts):
        return f"证据原文在 {ref.source.value}/{ref.reference} 中不存在"
    return ""


@dataclass(frozen=True)
class ValidatedAnalysis:
    """校验后的分析：保留通过项，记录被剔除项。"""

    analysis: ReviewAnalysis
    issues: list[str]


def validate_analysis(
    analysis: ReviewAnalysis,
    index: dict[ReviewEvidenceSource, dict[str, list[str]]],
) -> ValidatedAnalysis:
    """逐条核对模型输出，剔除无依据内容并记录原因。

    任一 findings 条目没有通过核对的证据 → 整条剔除（不是只删掉那条证据：
    删掉证据后剩下的结论就没有依据了）。
    """
    issues: list[str] = []

    findings: list[ReviewFinding] = []
    for position, finding in enumerate(analysis.findings):
        reasons = [validate_evidence_ref(ref, index) for ref in finding.evidence]
        failed = [reason for reason in reasons if reason]
        if failed:
            issues.append(
                f"发现第 {position + 1} 条因依据无法核对被剔除：{failed[0]}"
            )
            continue
        findings.append(finding)

    hypotheses: list[ReviewHypothesis] = []
    for position, hypothesis in enumerate(analysis.hypotheses):
        if not hypothesis.basis.strip() or not hypothesis.how_to_verify.strip():
            issues.append(
                f"假设第 {position + 1} 条缺少推理依据或验证方式，已剔除。"
            )
            continue
        hypotheses.append(hypothesis)

    resume_advice: list[ResumeAdvice] = [
        advice for advice in analysis.resume_advice if advice.advice.strip()
    ]

    suggestions: list[SearchSuggestion] = []
    for position, suggestion in enumerate(analysis.search_suggestions):
        keyword = (suggestion.keyword or "").strip() or None
        if keyword is not None and len(keyword) > MAX_REVIEW_KEYWORD_CHARS:
            issues.append(
                f"搜索建议第 {position + 1} 条的关键词超过 "
                f"{MAX_REVIEW_KEYWORD_CHARS} 字符，已剔除。"
            )
            continue
        cities = [
            city.strip() for city in suggestion.cities if city and city.strip()
        ]
        recruit_types = [
            item for item in suggestion.recruit_types if isinstance(item, RecruitType)
        ]
        if keyword is None and not cities and not recruit_types:
            issues.append(
                f"搜索建议第 {position + 1} 条没有任何可用参数，已剔除。"
            )
            continue
        failed_evidence = [
            validate_evidence_ref(ref, index) for ref in suggestion.evidence
        ]
        failed_evidence = [reason for reason in failed_evidence if reason]
        if failed_evidence:
            issues.append(
                f"搜索建议第 {position + 1} 条的依据无法核对，已剔除："
                f"{failed_evidence[0]}"
            )
            continue
        suggestions.append(
            suggestion.model_copy(
                update={
                    "suggestion_id": f"suggestion-{len(suggestions) + 1}",
                    "keyword": keyword,
                    "cities": list(dict.fromkeys(cities)),
                    "recruit_types": list(dict.fromkeys(recruit_types)),
                }
            )
        )

    checked = ReviewAnalysis(
        summary=analysis.summary,
        findings=findings,
        hypotheses=hypotheses,
        resume_advice=resume_advice,
        search_suggestions=suggestions,
        missing_information=[
            item for item in analysis.missing_information if item.strip()
        ],
    )
    return ValidatedAnalysis(analysis=checked, issues=issues)


def has_usable_content(analysis: ReviewAnalysis) -> bool:
    """模型输出是否还有可展示的内容（全部被剔除时按 failed 处理）。"""
    return bool(
        analysis.findings
        or analysis.hypotheses
        or analysis.resume_advice
        or analysis.search_suggestions
        or analysis.missing_information
        or analysis.summary.strip()
    )


def feedback_source_label(source: FeedbackSource) -> str:
    """反馈来源的中文标签；规则层与页面共用同一份映射。"""
    labels = {
        FeedbackSource.RECRUITER: "招聘方明确反馈",
        FeedbackSource.SELF_REVIEW: "我的自行复盘",
        FeedbackSource.UNKNOWN: "来源未知",
    }
    return labels[source]


def status_label(status: ApplicationStatus) -> str:
    """投递状态的中文标签。"""
    labels = {
        ApplicationStatus.DRAFT: "草稿",
        ApplicationStatus.SUBMITTED: "已提交（本地模拟）",
        ApplicationStatus.INTERVIEWING: "面试中",
        ApplicationStatus.OFFERED: "已录用",
        ApplicationStatus.REJECTED: "已拒绝",
        ApplicationStatus.CANCELLED: "已取消",
    }
    return labels[status]


__all__ = [
    "APPLICATION_NOTE_REFERENCE",
    "JOB_EVIDENCE_FIELDS",
    "RESUME_EVIDENCE_FIELDS",
    "ReviewInput",
    "ValidatedAnalysis",
    "build_evidence_index",
    "build_statistics",
    "feedback_source_label",
    "has_usable_content",
    "status_label",
    "validate_analysis",
    "validate_evidence_ref",
]
