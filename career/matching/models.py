"""岗位匹配结果的数据模型。

这里只定义结构，不做判定、不访问网络、不调用模型。判定规则在 ``criteria.py``，
编排在 ``service.py``。

两个概念必须分清，混用会造成虚假的"不符合"：

- **招聘方硬性资格**（``CriterionKind``）：岗位明确要求的客观门槛，三态判定，
  参与 ``hard_pass``。
- **用户求职偏好**（``PreferenceKind``）：用户自己的筛选意愿，只用于提示，
  不产生 ``fail``，不影响 ``hard_pass``。
"""
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.jobs.models import Job


class MatchVerdict(StrEnum):
    """单条招聘方硬性资格的判定结果。"""

    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class CriterionKind(StrEnum):
    """招聘方硬性资格维度。只列出岗位侧能提供依据的维度。"""

    STATUS = "status"
    RECRUIT_TYPE = "recruit_type"
    DEGREE = "degree"
    GRAD_YEAR = "grad_year"
    DEADLINE = "deadline"


class PreferenceKind(StrEnum):
    """用户求职偏好维度。不产生 fail，只用于筛选与提示。"""

    CITY = "city"
    TARGET_ROLE = "target_role"


class CriterionResult(BaseModel):
    """一条招聘方硬性资格的判定，必须能回指依据。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: CriterionKind
    verdict: MatchVerdict
    requirement: str = Field(default="", description="岗位侧的要求原文或结构化值")
    candidate: str = Field(default="", description="简历侧的事实值；缺失时为空")
    reason: str = Field(default="", description="面向用户的简短解释")


class PreferenceMismatch(BaseModel):
    """用户偏好与岗位不一致。是筛选信息，不是资格不符。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: PreferenceKind
    preference: str = Field(description="用户的偏好值，例如 杭州")
    actual: str = Field(description="岗位的实际值，例如 成都")


class JobMatch(BaseModel):
    """一个岗位的匹配结果。不含材料、不含投递状态。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    job: Job
    criteria: list[CriterionResult] = Field(default_factory=list)
    hard_pass: bool = Field(
        description=(
            "仅表示未发现明确不符合的硬性资格（没有 verdict=fail 的 criterion）。"
            "不代表已确认满足全部招聘要求；unknown 项可能是不满足但信息不足。"
        )
    )
    preference_mismatches: list[PreferenceMismatch] = Field(
        default_factory=list,
        description="用户偏好不一致项；不影响 hard_pass",
    )
    explanation: str = Field(
        default="",
        description=(
            "模型给出的匹配说明；仅解释，不改判定。"
            "当前恒为空：L2 的 AI 分析结果放在独立的 JobMatchExplanation.analysis，"
            "不写回本字段，避免模型输出与确定性判定混在一起"
        ),
    )
    gaps: list[str] = Field(default_factory=list, description="明确的差距，来自 fail 或 unknown 条件")
    matched_at: AwareDatetime


class MatchBatch(BaseModel):
    """一次匹配的完整结果。"""

    model_config = ConfigDict(extra="forbid")

    resume_confirmed_at: AwareDatetime = Field(
        description="本次匹配使用的简历确认时间；用于判断结果是否过期"
    )
    matches: list[JobMatch] = Field(default_factory=list)
    total_candidates: int = Field(ge=0, description="参与匹配的岗位数（去重后）")
