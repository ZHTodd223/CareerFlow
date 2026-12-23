"""P6-B2 求职复盘的数据模型与错误层次。

三条结构性约束（不是提示词承诺，而是类型层面保证）：

1. **事实与假设分开。** ``ReviewFinding`` 必须带至少一条 ``ReviewEvidenceRef`，
   程序会逐条核对它是否真的指向某条反馈/某次状态变化/某个岗位字段；
   ``ReviewHypothesis`` **没有** evidence 字段，只有 basis 与验证方式。
   模型无法把"猜测"写进事实列表。
2. **客观统计不由模型产出。** ``ReviewStatistics`` 只由程序计算并直接放进结果，
   模型输出结构里根本没有数量字段。
3. **搜索建议只有正向条件。** ``SearchSuggestion`` 只有 keyword / cities /
   recruit_types 三个正向字段，没有"排除/黑名单"字段，因此一次拒绝无法在结构上
   变成对某个方向或城市的永久排除。
"""
from __future__ import annotations

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.jobs.models import RecruitType

# 与岗位关键词上限一致（JobQuery.keyword 为 1–200 字符）。
MAX_REVIEW_KEYWORD_CHARS = 200
MAX_REVIEW_SUMMARY_CHARS = 1200
MAX_REVIEW_ITEMS = 10


class ReviewError(ValueError):
    """求职复盘流程可向调用方说明的错误基类。"""


class ReviewInputError(ReviewError):
    """输入不足：没有选中投递记录、简历未确认、数据不足以复盘。"""


class ReviewConsentRequired(ReviewError):
    """未获得把投递、反馈与简历内容发送给外部模型的明确授权。"""


class ReviewInputChangedError(ReviewError):
    """授权对应的数据摘要与当前可信数据不一致（记录或简历版本发生变化）。"""


class ReviewRunInProgressError(ReviewError):
    """已有一轮复盘正在调用模型；本次请求不并发调用模型。"""


class ReviewStatus(StrEnum):
    """一次复盘的四种互斥结果。"""

    OK = "ok"                          # 结构与依据校验全部通过
    NEEDS_REVIEW = "needs_review"       # 有内容被剔除或需人工核对
    INSUFFICIENT_DATA = "insufficient_data"  # 数据不足，未调用模型
    FAILED = "failed"                   # 模型失败或输出非法


class ReviewEvidenceSource(StrEnum):
    """证据可以回指的业务记录类型。"""

    FEEDBACK = "feedback"              # 一条用户记录的反馈
    STATUS_HISTORY = "status_history"  # 一次状态变化
    JOB = "job"                        # 已保存的岗位信息
    RESUME = "resume"                  # 当前已确认简历的字段
    APPLICATION = "application"        # 投递记录自身的备注


class ReviewEvidenceRef(BaseModel):
    """一条可核对的依据。reference 的取值由 source 决定（见 rules 模块）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: ReviewEvidenceSource
    reference: str = Field(
        min_length=1,
        max_length=200,
        description=(
            "必须原样照抄输入数据里给出的标识，不要自己拼接："
            "feedback 用该条反馈的 feedback_id；"
            "status_history 用 status_history 条目里的 reference"
            "（形如 <application_id>#status-<下标>，下标只在该投递内部有效）；"
            "job 用该投递 job.references 里的值（形如 <application_id>#job.title）；"
            "resume 用 profile.skills / profile.projects / profile.work_experience_years；"
            "application 用该投递的 note_reference（形如 <application_id>#note）。"
            "不同投递的同名字段是不同记录，不能混用。"
        ),
    )
    quote: str = Field(
        min_length=1,
        max_length=500,
        description="对应记录中逐字出现的片段，程序会逐字核对",
    )


class ReviewFinding(BaseModel):
    """有实际依据的问题与发现。每条都必须能回指具体反馈或业务记录。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str = Field(min_length=1, max_length=600)
    evidence: list[ReviewEvidenceRef] = Field(min_length=1, max_length=6)


class ReviewHypothesis(BaseModel):
    """尚未得到证实的可能原因。没有 evidence 字段，因为它本来就还没有依据。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str = Field(min_length=1, max_length=600)
    basis: str = Field(
        min_length=1,
        max_length=400,
        description="为什么这是一个可能的原因（一般性推理，不是已证实的事实）",
    )
    how_to_verify: str = Field(
        min_length=1,
        max_length=400,
        description="用户可以怎样确认或排除这个猜测",
    )


class ResumeAdvice(BaseModel):
    """简历或技能改进建议。不声称用户具备简历里没有的能力。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    advice: str = Field(min_length=1, max_length=400)
    reason: str = Field(default="", max_length=400)


class SearchSuggestion(BaseModel):
    """后续岗位搜索策略建议。只有正向条件，没有排除字段。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    suggestion_id: str = Field(
        default="",
        max_length=32,
        description="由程序按顺序分配的稳定标识；模型输出中该字段会被忽略",
    )
    keyword: str | None = Field(default=None, max_length=MAX_REVIEW_KEYWORD_CHARS)
    cities: list[str] = Field(default_factory=list, max_length=10)
    recruit_types: list[RecruitType] = Field(default_factory=list)
    rationale: str = Field(default="", max_length=400)
    evidence: list[ReviewEvidenceRef] = Field(default_factory=list, max_length=4)


class ReviewAnalysis(BaseModel):
    """模型一次结构化输出的完整内容。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    summary: str = Field(
        min_length=1,
        max_length=MAX_REVIEW_SUMMARY_CHARS,
        description="求职记录摘要（定性描述，不写数量；数量由程序单独计算展示）",
    )
    findings: list[ReviewFinding] = Field(default_factory=list, max_length=MAX_REVIEW_ITEMS)
    hypotheses: list[ReviewHypothesis] = Field(default_factory=list, max_length=MAX_REVIEW_ITEMS)
    resume_advice: list[ResumeAdvice] = Field(default_factory=list, max_length=MAX_REVIEW_ITEMS)
    search_suggestions: list[SearchSuggestion] = Field(
        default_factory=list, max_length=6
    )
    missing_information: list[str] = Field(default_factory=list, max_length=MAX_REVIEW_ITEMS)


class ReviewStatistics(BaseModel):
    """程序确定性计算的客观统计。不来自模型，也不接受模型修改。"""

    model_config = ConfigDict(extra="forbid")

    application_count: int = Field(ge=0)
    status_counts: dict[str, int] = Field(
        default_factory=dict, description="当前状态 → 投递条数"
    )
    status_change_count: int = Field(
        ge=0, description="所选投递的状态变化事件总数"
    )
    feedback_count: int = Field(ge=0)
    feedback_source_counts: dict[str, int] = Field(
        default_factory=dict, description="反馈来源 → 条数"
    )
    applications_without_feedback: int = Field(ge=0)


class JobSearchReview(BaseModel):
    """一次求职复盘的完整结果。失败时也不破坏原有投递记录。"""

    model_config = ConfigDict(extra="forbid")

    status: ReviewStatus
    message: str = ""
    application_ids: list[str] = Field(default_factory=list)
    statistics: ReviewStatistics
    resume_confirmed_at: AwareDatetime | None = Field(
        default=None,
        description=(
            "本次分析使用的**当前**已确认简历版本；没有已确认简历时为 None，"
            "不能用一个时间戳冒充简历版本"
        ),
    )
    resume_version_notes: list[str] = Field(
        default_factory=list,
        description="逐条说明历史投递时的简历版本与当前版本的关系，避免把当前简历当成历史简历",
    )
    analysis: ReviewAnalysis | None = None
    issues: list[str] = Field(default_factory=list)
    reviewed_at: AwareDatetime | None = None
    disclaimer: str = Field(
        default=(
            "AI 生成复盘，请核对。事实与假设分开列出；没有依据的内容不会出现在事实区。"
            "复盘不修改任何投递记录、反馈、简历或搜索偏好。"
        )
    )


__all__ = [
    "JobSearchReview",
    "MAX_REVIEW_ITEMS",
    "MAX_REVIEW_KEYWORD_CHARS",
    "MAX_REVIEW_SUMMARY_CHARS",
    "ReviewAnalysis",
    "ReviewConsentRequired",
    "ReviewError",
    "ReviewEvidenceRef",
    "ReviewEvidenceSource",
    "ReviewFinding",
    "ReviewHypothesis",
    "ReviewInputChangedError",
    "ReviewInputError",
    "ReviewRunInProgressError",
    "ReviewStatistics",
    "ReviewStatus",
    "ResumeAdvice",
    "SearchSuggestion",
]
