"""P6-C7 求职复盘页面 DTO：概览、授权准备、证据详情与运行结果。"""
from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.db.models import ApplicationStatus
from career.feedback.models import FeedbackSource
from career.review.models import JobSearchReview, ReviewEvidenceSource

ReviewRange = Literal["7d", "30d", "all"]


class ReviewResumeSummary(BaseModel):
    """当前已确认简历的版本摘要；页面不能提交简历对象本身。"""

    model_config = ConfigDict(extra="forbid")

    version_id: str
    version_number: int = Field(ge=1)
    filename: str = ""
    confirmed_at: AwareDatetime
    skill_count: int = Field(ge=0)
    project_count: int = Field(ge=0)


class ReviewApplicationOption(BaseModel):
    """可作为复盘范围的投递记录白名单摘要。"""

    model_config = ConfigDict(extra="forbid")

    application_id: str
    job_title: str
    company: str
    cities: list[str] = Field(default_factory=list)
    status: ApplicationStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime
    resume_confirmed_at: AwareDatetime | None = None
    note: str = ""
    feedback_count: int = Field(ge=0)
    status_event_count: int = Field(ge=0)
    has_usable_evidence: bool = False


class ReviewFeedbackItem(BaseModel):
    """复盘页反馈列表条目：自带所属投递的岗位与企业，不在前端拼接。"""

    model_config = ConfigDict(extra="forbid")

    feedback_id: str
    application_id: str
    job_title: str
    company: str
    application_status: ApplicationStatus
    source: FeedbackSource
    content: str
    related_status: ApplicationStatus | None = None
    occurred_at: AwareDatetime
    created_at: AwareDatetime


class ReviewOverviewStatistics(BaseModel):
    """按记录创建时间筛选后，由程序确定性计算的统计。"""

    model_config = ConfigDict(extra="forbid")

    application_count: int = Field(ge=0)
    status_counts: dict[str, int] = Field(default_factory=dict)
    interviewing_count: int = Field(ge=0)
    offered_count: int = Field(ge=0)
    feedback_count: int = Field(ge=0)
    recruiter_feedback_count: int = Field(ge=0)
    feedback_source_counts: dict[str, int] = Field(default_factory=dict)
    applications_without_feedback: int = Field(ge=0)
    status_change_count: int = Field(ge=0)


class ReviewOverview(BaseModel):
    """求职复盘页首次加载所需的真实数据（只读）。"""

    model_config = ConfigDict(extra="forbid")

    range: ReviewRange
    range_start: AwareDatetime | None = None
    range_end: AwareDatetime
    generated_at: AwareDatetime
    statistics: ReviewOverviewStatistics = Field(
        description="仅统计 range 内创建的投递；状态为其当前状态"
    )
    applications: list[ReviewApplicationOption] = Field(
        default_factory=list,
        description="全部投递（可选复盘范围，不受统计时间范围影响）",
    )
    feedbacks: list[ReviewFeedbackItem] = Field(
        default_factory=list,
        description="全部投递的反馈记录（不受统计时间范围影响）",
    )
    active_resume: ReviewResumeSummary | None = None
    total_application_count: int = Field(ge=0)
    warnings: list[str] = Field(default_factory=list)
    applications_truncated: bool = False
    feedbacks_truncated: bool = False


class ReviewSelectionItem(BaseModel):
    """本次选择中的一条投递摘要与可分析素材计数。"""

    model_config = ConfigDict(extra="forbid")

    application_id: str
    job_title: str
    company: str
    status: ApplicationStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime
    resume_confirmed_at: AwareDatetime | None = None
    feedback_count: int = Field(ge=0)
    status_event_count: int = Field(ge=0)
    has_usable_evidence: bool = False


class ReviewPreparation(BaseModel):
    """授权前由服务端计算的数据范围与摘要；摘要与当前数据严格对应。"""

    model_config = ConfigDict(extra="forbid")

    application_ids: list[str] = Field(default_factory=list)
    items: list[ReviewSelectionItem] = Field(default_factory=list)
    active_resume: ReviewResumeSummary | None = None
    consent_digest: str
    application_count: int = Field(ge=0)
    feedback_count: int = Field(ge=0)
    status_history_count: int = Field(ge=0)
    note_count: int = Field(ge=0)
    usable_evidence_count: int = Field(ge=0)
    insufficient_data: bool = False
    insufficient_reason: str | None = None
    generated_at: AwareDatetime


class ReviewEvidenceDetail(BaseModel):
    """可展开查看的一条证据：来源、原文与所属记录。reference 仅用于前端映射。"""

    model_config = ConfigDict(extra="forbid")

    source: ReviewEvidenceSource
    reference: str
    source_label: str
    record_title: str
    original_text: str
    context_label: str = ""
    occurred_at: AwareDatetime | None = None
    is_current_resume: bool = False
    note: str = ""


class ReviewRunResponse(BaseModel):
    """一次复盘结果 + 证据详情 + 是否仍对应当前可信数据。"""

    model_config = ConfigDict(extra="forbid")

    review: JobSearchReview
    consent_digest: str
    resume: ReviewResumeSummary | None = None
    is_current: bool = True
    stale_reasons: list[str] = Field(default_factory=list)
    evidence: list[ReviewEvidenceDetail] = Field(default_factory=list)
    verified_at: AwareDatetime


__all__ = [
    "ReviewApplicationOption",
    "ReviewEvidenceDetail",
    "ReviewFeedbackItem",
    "ReviewOverview",
    "ReviewOverviewStatistics",
    "ReviewPreparation",
    "ReviewRange",
    "ReviewResumeSummary",
    "ReviewRunResponse",
    "ReviewSelectionItem",
]
