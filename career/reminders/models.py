"""P6-B4 轻量提醒的只读模型。

提醒**不是业务对象**：没有主键、不写数据库、不能被标记完成，也没有自己的状态机。
它们只是在页面读取当前业务状态时，由服务即时算出的展示条目。
"""
from __future__ import annotations

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class ReminderKind(StrEnum):
    """五类提醒。取值与任务书一一对应。"""

    UPCOMING_INTERVIEW = "upcoming_interview"    # 未来 24 小时内的面试及笔试
    PENDING_APPROVAL = "pending_approval"        # 等待人工审批的模拟投递
    PLANNING_CONFIRMATION = "planning_confirmation"  # 等待用户确认的日程规划
    RECRUITER_REPLY = "recruiter_reply"          # 等待招聘方回复的规划任务
    PLANNING_MANUAL = "planning_manual"          # 需要人工介入处理的规划任务


class ReminderSeverity(StrEnum):
    INFO = "info"
    ATTENTION = "attention"


class ReminderItem(BaseModel):
    """一条提醒。detail 与 source 都来自真实业务记录，不推断、不补写。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: ReminderKind
    severity: ReminderSeverity = ReminderSeverity.INFO
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=600)
    reference_id: str = Field(
        default="", max_length=64, description="对应业务记录的标识（item_id/task_id 等）"
    )
    due_at: AwareDatetime | None = Field(
        default=None, description="相关时间（面试开始时间等）；没有则为 None"
    )
    source: str = Field(
        default="",
        max_length=200,
        description="数据来源说明，例如“日程服务 / ScheduleService”",
    )
    # 以下为可选的可信展示元数据：提醒服务已经从真实业务记录中读到，
    # 供首页等只读页面组织用户文案；detail 仍保留原始审计信息。
    task_label: str = Field(default="", max_length=40)
    business_name: str = Field(default="", max_length=200)
    action_hint: str = Field(default="", max_length=200)
    application_id: str = Field(default="", max_length=64)
    ends_at: AwareDatetime | None = None
    location: str = Field(default="", max_length=200)


class ReminderGroup(BaseModel):
    """一类提醒的汇总。数据源不可用时 available=False，**不伪装成无待办**。"""

    model_config = ConfigDict(extra="forbid")

    kind: ReminderKind
    available: bool = True
    truncated: bool = False
    message: str = Field(default="", max_length=600)
    items: list[ReminderItem] = Field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.items)


class ReminderSummary(BaseModel):
    """一次只读提醒汇总。checked_at 是页面读取时的观测时间。"""

    model_config = ConfigDict(extra="forbid")

    checked_at: AwareDatetime
    window_hours: int = Field(default=24, ge=1, le=168)
    groups: list[ReminderGroup] = Field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(group.count for group in self.groups)

    @property
    def unavailable_kinds(self) -> list[ReminderKind]:
        return [group.kind for group in self.groups if not group.available]


__all__ = [
    "ReminderGroup",
    "ReminderItem",
    "ReminderKind",
    "ReminderSeverity",
    "ReminderSummary",
]
