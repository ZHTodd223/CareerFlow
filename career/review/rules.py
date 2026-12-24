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
from career.review.prompts import (
    MAX_FEEDBACK_CHARS_IN_PROMPT,
    TRUNCATION_MARK,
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
# 引用标识的分隔符：<application_id>#<局部键>。选择 "#" 是因为投递 ID 是 UUID，
# 不可能含 "#"，因此不会与局部键混淆，也不会出现两条投递撞键。
REFERENCE_SEPARATOR = "#"
# 局部键前缀，与反馈的 feedback_id 天然区分。
STATUS_REFERENCE_PREFIX = "status-"
JOB_REFERENCE_PREFIX = "job."
NOTE_REFERENCE_KEY = "note"


def status_reference(application_id: str, position: int) -> str:
    """一次状态变化的引用标识：投递 ID + 该投递内的历史下标。

    下标只在**本条投递内部**有意义。以前用裸下标当 reference，复盘多条投递时
    第 2 条投递的 status-0 会覆盖第 1 条，导致跨记录错误引用。
    """
    return f"{application_id}{REFERENCE_SEPARATOR}{STATUS_REFERENCE_PREFIX}{position}"


def job_reference(application_id: str, field_name: str) -> str:
    """一个岗位字段的引用标识。岗位是投递快照的一部分，必须带投递 ID。"""
    return f"{application_id}{REFERENCE_SEPARATOR}{JOB_REFERENCE_PREFIX}{field_name}"


def application_note_reference(application_id: str) -> str:
    """投递备注的引用标识。备注属于具体投递，不能共用一个裸 "note"。"""
    return f"{application_id}{REFERENCE_SEPARATOR}{NOTE_REFERENCE_KEY}"


def split_reference(reference: str) -> tuple[str, str]:
    """拆成 (投递 ID, 局部键)；简历类引用没有投递 ID 时返回 ("", 原文)。"""
    application_id, separator, local = reference.partition(REFERENCE_SEPARATOR)
    if not separator:
        return "", reference
    return application_id, local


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

    引用键必须**全局唯一**，否则复盘多条投递时会互相覆盖：

    - feedback：直接使用全局唯一的 feedback_id；
    - status_history：<application_id>#status-<该投递内下标>；
    - job：<application_id>#job.<字段名>；
    - application：<application_id>#note；
    - resume：标准字段路径（简历只有一份，天然唯一）。

    索引里的文本与**实际发送给模型的内容一致**：反馈按提示词截断规则处理，
    原因为空的状态变化不进入索引。模型没看到的截断部分无法通过核对。
    """
    index: dict[ReviewEvidenceSource, dict[str, list[str]]] = {
        ReviewEvidenceSource.FEEDBACK: {},
        ReviewEvidenceSource.STATUS_HISTORY: {},
        ReviewEvidenceSource.JOB: {},
        ReviewEvidenceSource.RESUME: {},
        ReviewEvidenceSource.APPLICATION: {},
    }

    for application in input_data.applications:
        application_id = application.application_id
        for feedback in input_data.feedbacks.get(application_id, []):
            index[ReviewEvidenceSource.FEEDBACK][feedback.feedback_id] = [
                prompt_feedback_text(feedback.content)
            ]

        events = input_data.status_history.get(application_id, [])
        for position, event in enumerate(events):
            if is_system_status_reason(event.reason):
                # 空原因与系统流程日志都不可引用：前者没有文本，后者不是真实反馈。
                # 这类事件仍进入确定性统计与页面展示，只是不能当作复盘依据。
                continue
            index[ReviewEvidenceSource.STATUS_HISTORY][
                status_reference(application_id, position)
            ] = [prompt_status_reason(event.reason)]

        job = _job_from_snapshot(application)
        for field_name in JOB_EVIDENCE_FIELDS:
            index[ReviewEvidenceSource.JOB][
                job_reference(application_id, field_name)
            ] = [_job_field_text(job, field_name)]
        note = prompt_note_text(application.note)
        if note:
            index[ReviewEvidenceSource.APPLICATION][
                application_note_reference(application_id)
            ] = [note]

    if input_data.resume is not None:
        for field_name in RESUME_EVIDENCE_FIELDS:
            index[ReviewEvidenceSource.RESUME][field_name] = [
                _resume_field_text(input_data.resume, field_name)
            ]
    return index


# 系统/页面自动写入的状态原因：它们只是流程日志，不是招聘方或用户的真实反馈。
# 判断必须精确到这些已知字面量，不能靠"包含某个词"这种模糊规则，否则会误伤
# 用户自己填写的真实原因。
SYSTEM_STATUS_REASON_PREFIXES = (
    "页面手动推进",          # career/pages/application.py 的状态推进按钮
    "本地模拟投递审批通过",   # career/workflows/binding.py 的 approval_event_reason
)


def is_system_status_reason(reason: str) -> bool:
    """这条状态原因是否由系统自动写入（而不是招聘方/用户的真实反馈）。

    这类原因仍然进入确定性统计与页面展示（它就是真实发生的状态变化），
    但**不能**被当作复盘的分析素材：否则"页面手动推进"会被当成招聘方反馈，
    让数据不足的复盘看起来有内容。
    """
    text = (reason or "").strip()
    if not text:
        return True
    return text.startswith(SYSTEM_STATUS_REASON_PREFIXES)


def prompt_feedback_text(content: str) -> str:
    """反馈正文在提示词中的**实际形态**。

    证据索引必须与模型看到的文本一致：模型只看到截断后的内容，因此截断后的
    尾部片段不能通过核对（它确实没有出现在发送给模型的文本里）。
    原记录不受影响，这里只影响外发内容与可引用范围。
    """
    text = content or ""
    if len(text) > MAX_FEEDBACK_CHARS_IN_PROMPT:
        return text[:MAX_FEEDBACK_CHARS_IN_PROMPT] + TRUNCATION_MARK
    return text


def prompt_status_reason(reason: str) -> str:
    """状态原因在提示词中的实际形态（与 _prompt_payload 保持一致）。"""
    return (reason or "").strip()


def prompt_note_text(note: str) -> str:
    """投递备注在提示词中的实际形态；空备注不进入索引。"""
    return (note or "").strip()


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

    missing_information = [
        item for item in analysis.missing_information if item.strip()
    ]

    # 只要发生任何剔除，模型原始 summary 就不再采用：它可能继续引用已被剔除的
    # 虚构结论（与 L2 匹配解释同一处理思想）。改为由程序按校验结果重建摘要，
    # 且重建说明本身计入 issues，保证摘要与 issues 条数一致。
    if issues:
        issues.append("模型总结可能引用被剔除的内容，已由程序重建")
        summary = _rebuilt_summary(
            findings, hypotheses, resume_advice, suggestions, missing_information, issues
        )
    else:
        summary = analysis.summary

    checked = ReviewAnalysis(
        summary=summary,
        findings=findings,
        hypotheses=hypotheses,
        resume_advice=resume_advice,
        search_suggestions=suggestions,
        missing_information=missing_information,
    )
    return ValidatedAnalysis(analysis=checked, issues=issues)


def _rebuilt_summary(
    findings: list[ReviewFinding],
    hypotheses: list[ReviewHypothesis],
    resume_advice: list[ResumeAdvice],
    suggestions: list[SearchSuggestion],
    missing_information: list[str],
    issues: list[str],
) -> str:
    """有内容被剔除时改用程序总结：模型原文可能继续引用已剔除的结论。

    总结里只写"通过核对后还剩什么"，不复述任何模型措辞。
    """
    return (
        "本次复盘有内容未通过依据核对，模型原始总结已弃用。"
        f"通过核对的有依据发现 {len(findings)} 条、假设 {len(hypotheses)} 条、"
        f"简历建议 {len(resume_advice)} 条、搜索建议 {len(suggestions)} 条、"
        f"待补充信息 {len(missing_information)} 条；"
        f"共 {len(issues)} 条核对提示（详见 issues）。"
        "总结由程序按核对结果生成，不代表模型原始判断。"
    )


# 这些字段是"分析结论"。missing_information 只是"还需要补充什么"，
# 它不能单独支撑一次成功的复盘。
CONCLUSION_FIELDS = ("findings", "hypotheses", "resume_advice", "search_suggestions")


def has_usable_content(analysis: ReviewAnalysis) -> bool:
    """模型输出是否还有**可展示的分析结论**。

    只看结论类字段，不看 summary：summary 是自由文本，没有依据可核对，
    仅凭它非空就判成功，等于让被剔除的内容借摘要继续呈现给用户。
    """
    return any(getattr(analysis, name) for name in CONCLUSION_FIELDS)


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
    "CONCLUSION_FIELDS",
    "JOB_EVIDENCE_FIELDS",
    "NOTE_REFERENCE_KEY",
    "REFERENCE_SEPARATOR",
    "RESUME_EVIDENCE_FIELDS",
    "STATUS_REFERENCE_PREFIX",
    "SYSTEM_STATUS_REASON_PREFIXES",
    "ReviewInput",
    "ValidatedAnalysis",
    "application_note_reference",
    "build_evidence_index",
    "build_statistics",
    "feedback_source_label",
    "has_usable_content",
    "is_system_status_reason",
    "job_reference",
    "prompt_feedback_text",
    "prompt_note_text",
    "prompt_status_reason",
    "split_reference",
    "status_label",
    "status_reference",
    "validate_analysis",
    "validate_evidence_ref",
]
