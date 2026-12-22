"""简历结构化数据，以及待确认、已确认画像的会话内模型。"""
from datetime import datetime

from pydantic import BaseModel, Field


class EvidenceFact(BaseModel):
    """简历中的一项事实。缺失或未通过校验时，两个字段都留空。"""

    value: str = Field(default="", description="从简历中提取的字段值；缺失时为空字符串")
    evidence: str = Field(
        default="",
        description="清洗后简历中逐字出现的原文片段；缺失时为空字符串",
    )


class Skill(BaseModel):
    """简历明确列出的技能。"""

    name: str = Field(default="", description="技能名称，只写简历明确列出的技能")
    evidence: str = Field(
        default="",
        description="清洗后简历中逐字出现的技能原文片段",
    )


class ProjectExperience(BaseModel):
    """简历中的项目经历。"""

    name: str = Field(default="", description="项目名称；缺失时为空字符串")
    description: str = Field(default="", description="项目描述；不要推断或扩写")
    tech_stack: list[str] = Field(
        default_factory=list,
        description="项目明确提到的技术栈；没有则为空列表",
    )
    evidence: str = Field(
        default="",
        description="清洗后简历中逐字出现的项目原文片段，应覆盖名称、描述和技术栈",
    )


class ConflictStatement(BaseModel):
    """矛盾信息中的一种说法及其原文证据。"""

    value: str = Field(default="", description="简历中的一种说法")
    evidence: str = Field(default="", description="支持该说法的清洗后简历原文片段")


class ResumeConflict(BaseModel):
    """同一字段出现互相冲突的说法。程序只负责标记，不替用户选择。"""

    field: str = Field(
        default="",
        description="冲突字段名，例如 name、school、major、grade、work_experience_years",
    )
    statements: list[ConflictStatement] = Field(
        default_factory=list,
        description="至少两种互相冲突的说法及其原文证据",
    )
    note: str = Field(default="", description="对冲突的简短说明，不要擅自选择其中一种")


class ResumeProfile(BaseModel):
    """简历客观事实。缺失字段留空；矛盾字段留空并记录在 conflicts。"""

    name: EvidenceFact = Field(default_factory=EvidenceFact)
    school: EvidenceFact = Field(default_factory=EvidenceFact)
    major: EvidenceFact = Field(default_factory=EvidenceFact)
    grade: EvidenceFact = Field(default_factory=EvidenceFact)
    work_experience_years: EvidenceFact = Field(default_factory=EvidenceFact)
    skills: list[Skill] = Field(default_factory=list)
    projects: list[ProjectExperience] = Field(default_factory=list)
    conflicts: list[ResumeConflict] = Field(default_factory=list)


class JobPreferences(BaseModel):
    """用户主观求职意向，可由简历原文提取，也可由用户补充和修改。"""

    target_roles: list[str] = Field(
        default_factory=list,
        description="意向岗位；简历没有明确写出则为空列表",
    )
    target_cities: list[str] = Field(
        default_factory=list,
        description="意向城市；简历没有明确写出则为空列表",
    )
    availability: str = Field(
        default="",
        description="到岗时间；简历没有明确写出则为空字符串",
    )
    evidence: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "键只能是 target_roles、target_cities、availability，"
            "值为对应的清洗后简历原文片段；没有证据则不写该键"
        ),
    )


class ResumeExtraction(BaseModel):
    """模型一次结构化提取的完整输出。profile 与 preferences 必须同时出现。"""

    profile: ResumeProfile
    preferences: JobPreferences


class ResumeIssue(BaseModel):
    """证据校验发现的问题，供用户核对；问题不会悄悄变成已确认事实。"""

    path: str
    message: str
    value: str = ""
    evidence: str = ""


class ConfirmedResume(BaseModel):
    """用户确认后的画像快照，与可继续编辑的草稿分开。"""

    profile: ResumeProfile
    preferences: JobPreferences
    user_fields: set[str] = Field(default_factory=set)
    confirmed_at: datetime


class ResumeRecord(BaseModel):
    """当前浏览器会话中的简历工作区，不写入数据库。"""

    filename: str
    raw_text: str
    cleaned_text: str
    draft_profile: ResumeProfile = Field(default_factory=ResumeProfile)
    draft_preferences: JobPreferences = Field(default_factory=JobPreferences)
    issues: list[ResumeIssue] = Field(default_factory=list)
    user_fields: set[str] = Field(default_factory=set)
    extracted: bool = False
    confirmed: ConfirmedResume | None = None
    revision: int = 0
    # PDF 原件逐页解析出的文本（清洗后）；仅用于原文预览与页码定位，不参与模型提取。
    page_count: int = 0
    page_texts: list[str] = Field(default_factory=list)
