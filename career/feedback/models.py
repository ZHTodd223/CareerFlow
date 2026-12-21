"""求职反馈的数据模型与错误层次（P6-B1）。

为什么需要独立模型，而不是给 ``ApplicationStatusEvent`` 加字段：

- ``ApplicationStatusEvent`` 是**状态机的事实记录**：一次合法状态推进写一条，
  它和 ``Application.status`` 在同一事务里，是幂等与审计的依据。往里面塞
  "反馈来源" 会让状态事件承担两种语义，也会诱使后来的人为了补反馈而伪造一次
  状态推进。
- 反馈是**用户或招聘方的陈述**，可以晚于状态变化很久才补录，也可以在终态之后
  继续追加。它不改变投递状态，也不写状态事件。

因此这里只新增一张最小的反馈表/集合，``application_id`` 指向已有投递记录，
**不复制**状态历史。
"""
from __future__ import annotations

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.db.models import ApplicationStatus

# 反馈内容上限与投递备注保持同一量级，避免一条反馈把页面撑爆。
MAX_FEEDBACK_CONTENT_CHARS = 2000


class FeedbackSource(StrEnum):
    """反馈的来源。三者必须能分开显示，不能合并成"原因"。

    区分来源的意义：招聘方明确反馈是**外部事实**，用户自行复盘是**用户判断**，
    来源未知则只能当作线索。复盘分析里前两者可作为有依据的发现，未知来源只能
    提示"来源未确认"。
    """

    RECRUITER = "recruiter"      # 招聘方明确反馈（邮件、面试口头、拒信等）
    SELF_REVIEW = "self_review"  # 用户自行复盘
    UNKNOWN = "unknown"          # 来源未知或用户无法确认


class FeedbackError(ValueError):
    """反馈流程可向调用方说明的错误基类。"""


class FeedbackValidationError(FeedbackError):
    """反馈内容或来源不合法。"""


class ApplicationFeedback(BaseModel):
    """一条投递反馈。**不改变投递状态，也不写状态事件。**"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    feedback_id: str = Field(min_length=1, max_length=36)
    application_id: str = Field(min_length=1, max_length=36)
    user_id: str = Field(default="local", min_length=1, max_length=64)
    source: FeedbackSource = FeedbackSource.UNKNOWN
    content: str = Field(
        min_length=1,
        max_length=MAX_FEEDBACK_CONTENT_CHARS,
        description="反馈原文；没有反馈时不要创建记录，也不要求用户编造原因",
    )
    related_status: ApplicationStatus | None = Field(
        default=None,
        description=(
            "这条反馈对应的投递状态（通常是用户当时推进到的状态）。"
            "它只是展示用的关联标签，不代表状态曾经或将会因此改变"
        ),
    )
    occurred_at: AwareDatetime = Field(
        description="反馈发生/被记录的时间（带时区）；用于与状态历史按时间对照"
    )
    created_at: AwareDatetime = Field(description="写入时间（带时区）")


__all__ = [
    "ApplicationFeedback",
    "FeedbackError",
    "FeedbackSource",
    "FeedbackValidationError",
    "MAX_FEEDBACK_CONTENT_CHARS",
]
