"""求职材料生成的数据模型与错误层次（契约二）。

本模块只定义数据与校验，不调用模型、不访问网络。所有服务入口的错误都是
MaterialError 的子类，便于页面、接口和测试统一区分。
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class MaterialType(StrEnum):
    RESUME_SUGGESTION = "resume_suggestion"  # 简历优化建议
    COVER_LETTER = "cover_letter"  # 求职信
    GREETING = "greeting"  # 打招呼话术
    APPLICATION_EMAIL = "application_email"  # 投递邮件
    SELF_INTRO = "self_intro"  # 自我介绍
    INTERVIEW_PREP = "interview_prep"  # 面试准备建议


class MaterialFact(BaseModel):
    """材料中的一条事实断言及其依据。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str = Field(description="材料中的一句话")
    resume_field: str = Field(
        default="",
        description=(
            "该断言对应的 ConfirmedResume 字段路径，例如 profile.school、"
            "profile.skills、preferences.target_cities；无法定位时为空字符串"
        ),
    )
    evidence: str = Field(
        default="",
        description=(
            "简历原文片段，必须是 ConfirmedResume 中对应字段 evidence 的逐字子串；"
            "用户补充的事实为空字符串"
        ),
    )
    user_supplied: bool = Field(
        default=False,
        description="True 表示该事实来自用户填写并已在简历确认时确认，不是模型从原文抽取",
    )
    is_placeholder: bool = Field(
        default=False,
        description="True 表示这是让用户补充的占位提示，不是已声称的事实",
    )


class MaterialDraft(BaseModel):
    """模型生成经校验后的可编辑草稿。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    material_type: MaterialType
    content: str = Field(description="完整材料正文，Markdown 或纯文本")
    facts: list[MaterialFact] = Field(
        default_factory=list,
        description="正文中涉及用户事实的断言；每条都要有简历证据或用户确认标记",
    )
    unsupported_claims: list[MaterialFact] = Field(
        default_factory=list,
        description="校验发现的无依据断言；保留在草稿中供用户修改，非空时禁止确认",
    )
    resume_confirmed_at: AwareDatetime = Field(
        description="生成本草稿时使用的简历确认时间；用于判断材料是否基于过期简历"
    )
    revision: int = Field(default=0, ge=0)


class ConfirmedMaterial(BaseModel):
    """用户确认后的不可变快照。"""

    model_config = ConfigDict(extra="forbid")

    material_type: MaterialType
    content: str
    facts: list[MaterialFact]
    confirmed_at: AwareDatetime
    resume_confirmed_at: AwareDatetime = Field(
        description="继承自确认时的草稿；简历重新确认后此材料视为过期"
    )
    job_identity: str = Field(description="对应岗位的 Job.identity，格式 <source>:<source_job_id>")


class MaterialRecord(BaseModel):
    """一次材料生成的完整工作区。

    unsupported_statements 是服务在生成/修改时根据完整简历核验出的无依据断言
    （statement 列表），只由服务维护；确认时据此重新核对当前正文，防止调用方清空
    draft.unsupported_claims 后绕过确认门。它不是公共契约字段，不会写入快照。
    """

    model_config = ConfigDict(extra="forbid")

    material_type: MaterialType
    job_identity: str
    draft: MaterialDraft | None = None
    confirmed: ConfirmedMaterial | None = None
    revision: int = Field(default=0, ge=0)
    unsupported_statements: list[str] = Field(default_factory=list)


def confirmed_matches_draft(record: MaterialRecord) -> bool:
    """已确认快照是否与当前草稿保持一致（用于重复确认幂等判断）。"""
    draft = record.draft
    confirmed = record.confirmed
    if draft is None or confirmed is None:
        return False
    return (
        confirmed.material_type == draft.material_type
        and confirmed.content == draft.content
        and confirmed.facts == draft.facts
        and confirmed.resume_confirmed_at == draft.resume_confirmed_at
        and confirmed.job_identity == record.job_identity
    )


class MaterialError(ValueError):
    """材料流程可向用户说明的错误基类。"""


class MaterialInputError(MaterialError):
    """输入不足：简历未确认、岗位缺 title/company、材料类型未知。"""


class MaterialConsentRequired(MaterialError):
    """未获得向外部模型发送简历/个人信息的明确授权。"""


class MaterialGenerationError(MaterialError):
    """模型调用失败或输出不符合约定结构。"""


class MaterialConfirmationRequired(MaterialError):
    """未显式确认。"""


class MaterialUnresolvedClaims(MaterialError):
    """草稿仍存在无依据的事实断言，不允许确认。"""


class MaterialValidationError(MaterialError):
    """草稿内容不合法（例如 content 为空、超长）。"""


# 模型在结构化输出中可填写的 resume_field 取值（契约规定的标准路径）。
# 使用枚举约束，让结构化输出 schema 只暴露这些值，避免模型自造随机路径。
GeneratedResumeField = Literal[
    "profile.name",
    "profile.school",
    "profile.major",
    "profile.grade",
    "profile.work_experience_years",
    "profile.skills",
    "profile.projects",
    "preferences.target_roles",
    "preferences.target_cities",
    "preferences.availability",
    "",
]


# 内部结构化输出模型：模型只能提交按阅读顺序排列的内容块与待校验的事实候选，
# 不能直接提交 user_supplied、unsupported_claims 或版本字段（由服务计算）。
class GeneratedMaterialFact(BaseModel):
    """模型输出的一条事实候选；来源标记由服务根据简历证据重新判定。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str = Field(min_length=1, description="完整的事实断言句子")
    resume_field: GeneratedResumeField = Field(
        default="",
        description=(
            "对应的 ConfirmedResume 标准字段路径；只能从给定枚举值中选择，"
            "无法定位时留空字符串"
        ),
    )
    evidence: str = Field(default="", description="简历原文片段，必须逐字存在")
    is_placeholder: bool = Field(
        default=False,
        description="仅在 statement 是【请补充：…】占位提示时为 True，不得用于隐藏实际断言",
    )


class GeneratedMaterialBlock(BaseModel):
    """正文中的一个按阅读顺序排列的内容块。

    text 为普通文案（标题、称呼、建议、问题、连接语、落款等）；
    fact 为该位置上的事实断言候选。两者只能提供一个。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str | None = Field(default=None, description="普通文案；与 fact 二选一")
    fact: GeneratedMaterialFact | None = Field(
        default=None, description="事实断言候选；与 text 二选一"
    )


class MaterialGenerationOutput(BaseModel):
    """模型一次结构化输出的完整内容。

    blocks 按从开头到结尾的阅读顺序排列，每个位置可以是普通文案或一条事实；
    服务只负责校验并顺序拼接，不再把全部事实集中放到某一个固定位置。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    blocks: list[GeneratedMaterialBlock] = Field(
        default_factory=list,
        description="按阅读顺序排列的正文内容块；普通文案与事实候选交错出现",
    )


__all__ = [
    "ConfirmedMaterial",
    "GeneratedMaterialFact",
    "GeneratedResumeField",
    "MaterialConfirmationRequired",
    "MaterialConsentRequired",
    "MaterialDraft",
    "MaterialError",
    "MaterialFact",
    "MaterialGenerationError",
    "MaterialGenerationOutput",
    "MaterialInputError",
    "MaterialRecord",
    "MaterialType",
    "MaterialUnresolvedClaims",
    "MaterialValidationError",
    "confirmed_matches_draft",
]
