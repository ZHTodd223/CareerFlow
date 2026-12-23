"""P6-C8 求职工作台只读 DTO：真实统计、待办、月历与求职进度。"""
from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.db.models import ApplicationStatus
from career.schedule.models import ScheduleKind

DashboardMetricId = Literal["applications", "interviewing", "favorites", "pending"]
DashboardTone = Literal["indigo", "teal", "amber", "rose"]
DashboardBadgeTone = Literal["brand", "amber", "rose"]
DashboardIconKey = Literal[
    "send", "interview", "bookmark", "pending", "clipboard", "warning", "mail"
]


class DashboardMetric(BaseModel):
    """一张统计卡。value=None 表示该数据源读取失败，不能伪装成 0。"""

    model_config = ConfigDict(extra="forbid")

    id: DashboardMetricId
    label: str = Field(min_length=1, max_length=40)
    value: int | None = Field(default=None, ge=0)
    description: str = Field(default="", max_length=240)
    available: bool = True
    incomplete: bool = False


class DashboardPendingSource(BaseModel):
    """待办数据源状态；available=False 时 message 解释读取失败或部分失败。"""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)
    available: bool = True
    message: str = Field(default="", max_length=800)
    count: int = Field(default=0, ge=0)
    incomplete: bool = False


class DashboardPendingItem(BaseModel):
    """从现有提醒规则整理出的一条待办，不携带完整业务对象。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=160)
    kind: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=800)
    status_label: str = Field(min_length=1, max_length=24)
    status_tone: DashboardBadgeTone = "brand"
    icon: DashboardIconKey = "pending"
    icon_tone: DashboardTone = "indigo"
    target: str = Field(min_length=1, max_length=320)
    due_at: AwareDatetime | None = None
    reference_id: str = Field(default="", max_length=64)
    source: str = Field(default="", max_length=200)
    audit_detail: str = Field(
        default="",
        max_length=800,
        description="仅供服务端/审计消费者保留的原始提醒详情，不在首页默认渲染。",
    )


class DashboardPending(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool = True
    message: str = Field(default="", max_length=800)
    items: list[DashboardPendingItem] = Field(default_factory=list)
    sources: list[DashboardPendingSource] = Field(default_factory=list)
    incomplete: bool = False


class DashboardProgressSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ApplicationStatus
    label: str = Field(min_length=1, max_length=24)
    count: int = Field(ge=0)


class DashboardProgress(BaseModel):
    """当前投递状态分布，不表示历史转化率或 Offer 概率。"""

    model_config = ConfigDict(extra="forbid")

    available: bool = True
    message: str = Field(default="", max_length=400)
    total: int | None = Field(default=None, ge=0)
    segments: list[DashboardProgressSegment] = Field(default_factory=list)
    truncated: bool = False


class DashboardScheduleItem(BaseModel):
    """月历所需的最小日程字段；真实起止时间为带时区的 ISO 8601。"""

    model_config = ConfigDict(extra="forbid")

    item_id: str
    title: str
    kind: ScheduleKind
    start: AwareDatetime
    end: AwareDatetime
    location: str = ""
    linked_application_id: str | None = None


class DashboardSchedule(BaseModel):
    """与请求月历网格相交的真实日程；未提供数据时不伪造空月份。"""

    model_config = ConfigDict(extra="forbid")

    available: bool = True
    message: str = Field(default="", max_length=400)
    month: str
    timezone: str
    range_start: AwareDatetime
    range_end: AwareDatetime
    items: list[DashboardScheduleItem] = Field(default_factory=list)
    truncated: bool = False


class DashboardOverview(BaseModel):
    """GET /api/dashboard/overview 的完整只读响应。"""

    model_config = ConfigDict(extra="forbid")

    generated_at: AwareDatetime
    timezone: str
    month: str
    metrics: list[DashboardMetric]
    pending: DashboardPending
    schedule: DashboardSchedule
    progress: DashboardProgress
    warnings: list[str] = Field(default_factory=list)


__all__ = [
    "DashboardBadgeTone",
    "DashboardIconKey",
    "DashboardMetric",
    "DashboardMetricId",
    "DashboardOverview",
    "DashboardPending",
    "DashboardPendingItem",
    "DashboardPendingSource",
    "DashboardProgress",
    "DashboardProgressSegment",
    "DashboardSchedule",
    "DashboardScheduleItem",
    "DashboardTone",
]
