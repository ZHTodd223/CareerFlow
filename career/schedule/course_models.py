"""课程表导入草稿、核验规则与正式课程表模型。

草稿字段刻意保持可编辑：解析器遇到非法行时不猜测或丢弃整份文件，而是把
原始值留在草稿中，由 ``course_rules`` 给出逐项可读问题；只有人工确认并通过
校验的内容才会转换成正式日程。
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from enum import StrEnum
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid.uuid4())


class CourseError(ValueError):
    """课程表业务错误基类。"""


class CourseNotFoundError(CourseError):
    """课程草稿或课程表不存在。"""


class CourseRevisionConflictError(CourseError):
    """草稿或课程表已被其他操作更新。"""


class CourseDraftExpiredError(CourseError):
    """草稿超过有效期，必须重新导入。"""


class CourseDraftInvalidError(CourseError):
    """草稿仍有未修正的错误，不能确认。"""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        detail = "；".join(self.errors[:3]) if self.errors else ""
        suffix = "等" if len(self.errors) > 3 else ""
        super().__init__(
            f"课程表仍有待修正的内容（{detail}{suffix}），未写入正式日程。"
            if detail
            else "课程表仍有待修正的内容，未写入正式日程。"
        )


class CourseConfirmationRequiredError(CourseError):
    """确认课程表必须由用户显式确认。"""


class CourseReplacementRequiredError(CourseError):
    """已有课程表时必须显式选择替换，避免重复生成课程日程。"""


class CourseFileError(CourseError):
    """上传的课程表文件类型、大小或结构不合法。"""


class CourseScreenshotUnavailableError(CourseError):
    """当前模型不支持视觉输入或未配置模型。"""


class CourseScreenshotConsentRequiredError(CourseError):
    """未获得把截图发送给模型的明确授权。"""


class CourseKind(StrEnum):
    """用于 UI 的服务端领域类别；写入 ScheduleKind 时 other 表示准备任务。"""

    COURSE = "course"
    INTERVIEW = "interview"
    WRITTEN_TEST = "written_test"
    PREPARATION = "preparation"
    PERSONAL = "personal"


class WeekPattern(StrEnum):
    ALL = "all"
    ODD = "odd"
    EVEN = "even"
    SPECIFIC = "specific"


class CourseSource(StrEnum):
    CSV = "csv"
    XLSX = "xlsx"
    SCREENSHOT = "screenshot"
    MANUAL = "manual"


class CourseDraftStatus(StrEnum):
    ACTIVE = "active"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class PeriodTime(BaseModel):
    """节次与实际本地时间的映射，由课程表自行提供，不内置学校作息。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    period: int = Field(ge=1, le=20)
    start_time: str = Field(default="", max_length=8)
    end_time: str = Field(default="", max_length=8)


class CourseEntryDraft(BaseModel):
    """可编辑的课程行。字段可暂缺；确认前由规则统一校验并解析时间。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    entry_id: str = Field(default_factory=_new_id, min_length=1, max_length=64)
    course_name: str = Field(default="", max_length=120)
    weekday: int | None = None
    start_time: str = Field(default="", max_length=8)
    end_time: str = Field(default="", max_length=8)
    start_period: int | None = None
    end_period: int | None = None
    location: str = Field(default="", max_length=200)
    start_week: int | None = None
    end_week: int | None = None
    week_pattern: WeekPattern | None = WeekPattern.ALL
    specific_weeks: list[int] = Field(default_factory=list, max_length=60)


class CourseDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    draft_id: str = Field(default_factory=_new_id, min_length=1, max_length=64)
    revision: int = Field(default=0, ge=0)
    status: CourseDraftStatus = CourseDraftStatus.ACTIVE
    source: CourseSource = CourseSource.MANUAL
    file_name: str = Field(default="", max_length=255)
    term_name: str = Field(default="", max_length=120)
    first_week_start: date | None = None
    timezone: str = Field(default="Asia/Shanghai", min_length=1, max_length=64)
    period_times: list[PeriodTime] = Field(default_factory=list, max_length=40)
    entries: list[CourseEntryDraft] = Field(default_factory=list, max_length=300)
    parse_messages: list[str] = Field(default_factory=list, max_length=200)
    replace_table_id: str | None = Field(default=None, max_length=64)
    base_table_revision: int | None = Field(default=None, ge=0)
    confirmed_table_id: str | None = Field(default=None, max_length=64)
    confirmed_table_revision: int | None = Field(default=None, ge=1)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime = Field(default_factory=utc_now)
    validation_errors: list[str] = Field(default_factory=list)

    @field_validator("created_at", "updated_at", "expires_at")
    @classmethod
    def _require_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("草稿时间必须带时区")
        return value

    @model_validator(mode="after")
    def _unique_entry_ids(self):
        ids = [entry.entry_id for entry in self.entries]
        if len(ids) != len(set(ids)):
            raise ValueError("课程行标识不能重复")
        return self

    def is_expired(self, now: datetime) -> bool:
        return self.status is CourseDraftStatus.ACTIVE and self.expires_at <= now


class CourseTable(BaseModel):
    """经人工确认的课程表元数据及已解析课程行。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    table_id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)
    term_name: str = Field(min_length=1, max_length=120)
    first_week_start: date
    timezone: str = Field(min_length=1, max_length=64)
    period_times: list[PeriodTime] = Field(default_factory=list)
    entries: list[CourseEntryDraft] = Field(min_length=1)
    schedule_item_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def _require_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("课程表时间必须带时区")
        return value


class CourseDraftPatch(BaseModel):
    """人工核验可修改的字段；不存在的字段保持不变。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    term_name: str | None = Field(default=None, max_length=120)
    first_week_start: date | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    period_times: list[PeriodTime] | None = Field(default=None, max_length=40)
    entries: list[CourseEntryDraft] | None = Field(default=None, max_length=300)


__all__ = [
    "CourseConfirmationRequiredError",
    "CourseDraft",
    "CourseDraftExpiredError",
    "CourseDraftInvalidError",
    "CourseDraftPatch",
    "CourseDraftStatus",
    "CourseEntryDraft",
    "CourseError",
    "CourseFileError",
    "CourseKind",
    "CourseNotFoundError",
    "CourseReplacementRequiredError",
    "CourseRevisionConflictError",
    "CourseScreenshotConsentRequiredError",
    "CourseScreenshotUnavailableError",
    "CourseSource",
    "CourseTable",
    "PeriodTime",
    "WeekPattern",
]