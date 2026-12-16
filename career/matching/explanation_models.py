"""L2 模型分析输出的结构，以及程序校验后的结果对象。

这些模型只描述"分析与解释"，**没有任何可以覆盖确定性判定的字段**：
没有 verdict、没有 hard_pass、没有 criteria、没有 score。模型若输出这些字段，
``extra="forbid"`` 会让整次分析判为失败，L1 判定不受影响。

``GapKind`` 只有两个取值，因此模型从类型层面就无法表达"明确不会某技能"：
只能表达"简历未体现"与"需要核实"。
"""
import hashlib
import json
from datetime import date
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from career.jobs.models import Job
from career.matching.models import JobMatch
from career.schemas import ConfirmedResume


class ExplanationStatus(StrEnum):
    """一次单岗位 AI 分析的结果状态。四态互斥，不允许用"空分析"冒充成功。"""

    NOT_REQUESTED = "not_requested"
    OK = "ok"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class MatchPointKind(StrEnum):
    """匹配点的两类依据。"""

    SKILL = "skill"
    PROJECT = "project"


class GapKind(StrEnum):
    """技能差距的两类语义，必须区分：没有证据证明掌握，不等于明确不会。"""

    NO_EVIDENCE = "no_evidence"
    NEEDS_VERIFICATION = "needs_verification"


class EvidenceSource(StrEnum):
    """证据来自简历还是岗位。"""

    RESUME = "resume"
    JOB = "job"


class EvidenceRef(BaseModel):
    """一条可核对的事实依据。

    字段留空不在这里报错，由程序校验逐条剔除并记 issue：单条坏数据不应让整次
    分析作废，但空白证据必须被拒绝。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: EvidenceSource
    field: str = Field(default="", description="字段键，如 resume.skills、job.requirements")
    quote: str = Field(default="", description="该字段中逐字出现的连续原文片段")


class MatchPoint(BaseModel):
    """候选人与岗位的一处匹配点。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: MatchPointKind
    subject: str = Field(default="", description="技能名或项目名，必须逐字来自已确认画像")
    claim: str = Field(default="", description="匹配说明；只是解释，不是资格判定")
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=6)


class SkillGap(BaseModel):
    """一处技能差距。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: GapKind
    skill: str = Field(default="", description="岗位要求但简历未体现或需核实的技能")
    note: str = Field(default="", description="说明；不得写成「不会」或「不具备」")
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=6)


class PreparationAdvice(BaseModel):
    """一条针对该岗位的准备建议，必须挂在某条校验通过的技能差距上。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: str = Field(default="")
    rationale: str = Field(default="")
    related_gap: str = Field(default="", description="必须等于某个 SkillGap.skill")


class MatchAnalysis(BaseModel):
    """模型一次结构化分析的完整输出，也是 Structured Output 的目标结构。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    summary: str = Field(min_length=1, max_length=600)
    match_points: list[MatchPoint] = Field(default_factory=list, max_length=8)
    gaps: list[SkillGap] = Field(default_factory=list, max_length=8)
    advice: list[PreparationAdvice] = Field(default_factory=list, max_length=6)


class JobMatchExplanation(BaseModel):
    """一次单岗位解释的完整结果。

    ``match`` 是本次解释重新执行的 L1 结果深拷贝：调用方拿到的判定与
    本次分析用的是同一份输入，且模型输出没有任何写回它的路径。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: ExplanationStatus
    match: JobMatch
    analysis: MatchAnalysis | None = None
    issues: list[str] = Field(default_factory=list)
    message: str = ""
    resume_confirmed_at: AwareDatetime
    job_identity: str
    job_fingerprint: str
    as_of: date
    analyzed_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _check_consistency(self) -> "JobMatchExplanation":
        if self.job_identity != self.match.job.identity:
            raise ValueError("job_identity 必须与 match.job.identity 一致")
        has_analysis = self.analysis is not None
        if self.status in (ExplanationStatus.OK, ExplanationStatus.NEEDS_REVIEW) and not has_analysis:
            raise ValueError("ok/needs_review 必须带 analysis")
        if self.status in (ExplanationStatus.NOT_REQUESTED, ExplanationStatus.FAILED) and has_analysis:
            raise ValueError("not_requested/failed 不得带 analysis")
        if has_analysis != (self.analyzed_at is not None):
            raise ValueError("analysis 与 analyzed_at 必须同时存在")
        if self.status is ExplanationStatus.NEEDS_REVIEW and not self.issues:
            raise ValueError("needs_review 必须列出 issues")
        if self.status is ExplanationStatus.OK and self.issues:
            raise ValueError("ok 不得带 issues")
        return self


# 岗位内容指纹覆盖的字段：影响分析与判定的内容，以及会改变硬条件的招聘状态。
# 不含 observed_at 与 freshness —— 数据时效变化不改变岗位内容，把它们计入会让
# 每次采集都让旧分析失效；也不含来源 ID、各类链接与发布日期。
FINGERPRINT_FIELDS = (
    "title",
    "company",
    "cities",
    "recruit_types",
    "description",
    "requirements",
    "degree_min",
    "grad_year",
    "deadline",
    "status",
)


def job_fingerprint(job: Job) -> str:
    """岗位内容指纹：用于判断旧分析是否仍然对应当前岗位内容。

    只比 ``job.identity`` 不够：同一个来源 ID 的正文可能被改写，届时旧分析
    引用的是已经不存在的原文。
    """
    payload = {name: getattr(job, name) for name in FINGERPRINT_FIELDS}
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_explanation_current(
    explanation: JobMatchExplanation, *, resume: ConfirmedResume, job: Job
) -> bool:
    """旧分析是否仍对应当前画像版本与当前岗位内容。

    三者都要一致：画像确认时间、岗位身份、岗位内容指纹。任一变化都视为过期，
    需要重新发起解释（而不是把旧结论挂到新画像上）。
    """
    return (
        explanation.resume_confirmed_at == resume.confirmed_at
        and explanation.job_identity == job.identity
        and explanation.job_fingerprint == job_fingerprint(job)
    )
