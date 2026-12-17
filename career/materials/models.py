"""求职材料生成的数据模型与错误层次（契约二）。

本模块只定义数据与校验，不调用模型、不访问网络。所有服务入口的错误都是
MaterialError 的子类，便于页面、接口和测试统一区分。
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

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
    """一次材料生成的完整工作区。"""

    model_config = ConfigDict(extra="forbid")

    material_type: MaterialType
    job_identity: str
    draft: MaterialDraft | None = None
    confirmed: ConfirmedMaterial | None = None
    revision: int = Field(default=0, ge=0)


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


# 内部结构化输出模型：模型只能提交分段文案与待校验的事实候选，
# 不能直接提交 user_supplied、unsupported_claims 或版本字段（由服务计算）。
class GeneratedMaterialFact(BaseModel):
    """模型输出的一条事实候选；来源标记由服务根据简历证据重新判定。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str = Field(min_length=1, description="完整的事实断言句子")
    resume_field: str = Field(default="", description="对应的 ConfirmedResume 字段路径")
    evidence: str = Field(default="", description="简历原文片段，必须逐字存在")
    is_placeholder: bool = Field(
        default=False,
        description="仅在 statement 是【请补充：…】占位提示时为 True，不得用于隐藏实际断言",
    )


class MaterialGenerationOutput(BaseModel):
    """模型一次结构化输出的完整内容。

    parts 用于区分普通文案与非事实内容（标题、问候语、连接语、建议、问题等）；
    事实断言必须放在 facts 中，正文由服务按固定顺序组装，避免模型遗漏或隐藏断言。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    parts: list[str] = Field(
        default_factory=list,
        description="非事实的普通文案段落：标题、问候语、连接语、建议、面试问题等",
    )
    facts: list[GeneratedMaterialFact] = Field(
        default_factory=list,
        description="材料中关于用户的事实断言候选；每条都必须能由简历证据或用户补充确认支撑",
    )


__all__ = [
    "ConfirmedMaterial",
    "GeneratedMaterialFact",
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
]
