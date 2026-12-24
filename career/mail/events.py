"""招聘邮件事件模型、结构化输出草稿与错误层次。

邮件正文只作为待识别数据；本模块不执行正文中的任何要求，也不发送、回复或删除邮件。
JobMailEvent 的字段与 docs/ARCHITECTURE.md 第 6.5 节一致；去重键为
(mailbox, source_message_id, event_index, event_type)，不能用 source_message_id + event_type。
"""
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.mail.models import MailboxKey


class MailEventError(ValueError):
    """招聘邮件事件模块可向调用方说明的错误基类。"""


class MailEventExtractionError(MailEventError):
    """模型配置、调用或结构化输出不符合约定。"""


class MailEventStorageError(MailEventError):
    """事件持久化读写失败，调用方可重试本次抽取。"""


class MailEventType(StrEnum):
    """最小事件集合：六类，不提前加入 OFFER/REJECTION。"""

    INTERVIEW = "interview"
    WRITTEN_TEST = "written_test"
    DEADLINE = "deadline"
    RESCHEDULE = "reschedule"
    CANCELLATION = "cancellation"
    UNKNOWN = "unknown"


class MailEventStatus(StrEnum):
    EXTRACTED = "extracted"
    NEEDS_REVIEW = "needs_review"
    LINKED = "linked"


class JobMailEvent(BaseModel):
    """一封邮件识别出的一个招聘事件。

    同一封邮件可产生多个同类型事件，因此 event_index 是该邮件内从 0 开始的
    稳定序号；重复处理同一邮件时复用同一事件的 event_id。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_id: str = Field(description="UUID 字符串，事件级唯一")
    mailbox: MailboxKey = Field(description="来源邮件所在文件夹")
    source_message_id: str = Field(description="来源邮件的 MailMessage.message_id")
    event_index: int = Field(
        ge=0,
        description="该邮件内的事件序号，从 0 开始，按抽取顺序分配",
    )
    event_type: MailEventType
    status: MailEventStatus = MailEventStatus.EXTRACTED

    company: str = Field(default="", description="公司；无法确定时为空")
    position: str = Field(default="", description="岗位；无法确定时为空")
    event_time: AwareDatetime | None = Field(
        default=None, description="面试/笔试等活动时间；带时区，未知时为 None"
    )
    location: str = Field(default="", description="地点原文；可为线上")
    deadline: AwareDatetime | None = Field(default=None, description="截止时间；带时区")

    evidence: dict[str, str] = Field(
        default_factory=dict, description="字段名 → 邮件正文逐字原文片段"
    )
    warnings: list[str] = Field(
        default_factory=list, description="歧义、时区未知、信息缺失等提示"
    )
    extracted_at: AwareDatetime


class MailEventDraft(BaseModel):
    """模型结构化输出的单个事件草稿；时间先保留字符串，再由程序解析校验。"""

    model_config = ConfigDict(extra="forbid")

    event_type: MailEventType = MailEventType.UNKNOWN
    company: str = ""
    position: str = ""
    event_time: str | None = None
    location: str = ""
    deadline: str | None = None
    evidence: dict[str, str] = Field(default_factory=dict)


class MailEventExtraction(BaseModel):
    """一封邮件的模型输出包装：0..N 个事件草稿。"""

    model_config = ConfigDict(extra="forbid")

    events: list[MailEventDraft] = Field(default_factory=list)


class MailEventClassification(BaseModel):
    """classify 的轻量结构化输出：只给类型与支持类型的原文证据。"""

    model_config = ConfigDict(extra="forbid")

    event_type: MailEventType = MailEventType.UNKNOWN
    evidence: str = ""
