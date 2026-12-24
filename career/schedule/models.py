"""日程、冲突与空闲区间的数据模型。

这里只描述事实与结构，不读取当前时间、不访问存储、不调用模型。
可移动性（``ScheduleFlexibility``）只是用户标注，本模块不会据此决定移动谁。
"""
from datetime import datetime, timezone
from enum import StrEnum

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)


class ScheduleError(ValueError):
    """日程模块可向调用方说明的错误基类。"""


class ScheduleValidationError(ScheduleError):
    """输入不满足确定性时间规则：时区不一致、非整秒或数值参数非法。"""


class ScheduleConflictError(ScheduleError):
    """写入日程与已有记录发生身份冲突（重复 item_id）。

    这不是时间冲突：时间上的重叠/缓冲不足是事实，用 ``ConflictResult`` 返回。
    """


class ScheduleConcurrencyError(ScheduleError):
    """编辑所基于的日程版本已过期（在仓储锁/事务内比较发现）。"""


class ScheduleKind(StrEnum):
    """日程类型。只列当前真实需要的。"""

    COURSE = "course"
    EXAM = "exam"
    INTERVIEW = "interview"
    PERSONAL = "personal"
    OTHER = "other"


class ScheduleFlexibility(StrEnum):
    """可移动性。用于后续决策，本模块只记录不判断。"""

    FIXED = "fixed"
    NEGOTIABLE = "negotiable"
    PREFERRED = "preferred"


class TimeRange(BaseModel):
    """左闭右开区间 [start, end)，所有时间必须带时区。"""

    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def _check_order(self):
        for value in (self.start, self.end):
            if not 1900 <= value.year <= 2200:
                raise ValueError("时间必须在 1900–2200 年范围内")
        # 按真实时刻比较：夏令时回拨时同一墙钟时间可对应两个不同时刻。
        if self.start.astimezone(timezone.utc) >= self.end.astimezone(timezone.utc):
            raise ValueError("开始时间必须早于结束时间")
        return self


class ScheduleItem(BaseModel):
    """一条日程。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    item_id: str = Field(description="UUID 字符串")
    title: str = Field(min_length=1, max_length=200)
    kind: ScheduleKind = ScheduleKind.OTHER
    flexibility: ScheduleFlexibility = ScheduleFlexibility.NEGOTIABLE
    time_range: TimeRange
    location: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=1000)
    linked_application_id: str | None = Field(
        default=None, description="关联的投递记录；由负责人工作流设置，本模块不推断"
    )
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ConflictKind(StrEnum):
    """冲突的两种成因。二者是不同的业务事实，不能混为一谈。"""

    OVERLAP = "overlap"
    BUFFER_VIOLATION = "buffer_violation"


class ConflictResult(BaseModel):
    """两段日程的冲突。

    两种成因：
    - OVERLAP：区间真实重叠，overlap_seconds > 0，缓冲不足字段为 0。
    - BUFFER_VIOLATION：区间不重叠（overlap_seconds == 0），
      但两段之间的间隔小于 buffer_minutes，buffer_shortfall_seconds > 0。
    不会出现"既不重叠、缓冲也足够"却仍判为冲突的情况。
    """

    model_config = ConfigDict(extra="forbid")

    kind: ConflictKind
    first_item_id: str
    second_item_id: str

    # --- 实际重叠（仅 OVERLAP 有值）---
    overlap_start: AwareDatetime | None = Field(
        default=None, description="实际重叠区间起点；无重叠时为 None，不伪造"
    )
    overlap_end: AwareDatetime | None = Field(
        default=None, description="实际重叠区间终点；无重叠时为 None，不伪造"
    )
    overlap_seconds: int = Field(
        ge=0,
        description=(
            "实际重叠的秒数。用秒而非分钟，避免不足一分钟的重叠被整数截断成 0 而漏判；"
            "OVERLAP 时 > 0，BUFFER_VIOLATION 时恒为 0"
        ),
    )

    # --- 缓冲不足（仅 BUFFER_VIOLATION 有值）---
    gap_start: AwareDatetime | None = Field(
        default=None, description="两段之间的间隔区间起点（较早一段的结束）；无间隔时为 None"
    )
    gap_end: AwareDatetime | None = Field(
        default=None, description="两段之间的间隔区间终点（较晚一段的开始）；无间隔时为 None"
    )
    gap_seconds: int = Field(
        ge=0, description="两段之间的实际间隔秒数；OVERLAP 时恒为 0"
    )
    required_buffer_seconds: int = Field(
        ge=0, description="判定时要求的缓冲秒数；OVERLAP 时仍回显本次使用的配置值"
    )
    buffer_shortfall_seconds: int = Field(
        ge=0,
        description=(
            "缓冲不足的秒数 = required_buffer_seconds - gap_seconds；"
            "OVERLAP 时恒为 0，BUFFER_VIOLATION 时 > 0"
        ),
    )

    @model_validator(mode="after")
    def _check_kind_invariants(self):
        """拒绝自相矛盾的冲突事实，避免下游把两种成因混用。"""
        if self.kind is ConflictKind.OVERLAP:
            if self.overlap_seconds <= 0:
                raise ValueError("OVERLAP 的 overlap_seconds 必须大于 0")
            if self.overlap_start is None or self.overlap_end is None:
                raise ValueError("OVERLAP 必须给出实际重叠区间")
            if self.gap_seconds != 0 or self.buffer_shortfall_seconds != 0:
                raise ValueError("OVERLAP 的间隔与缓冲不足秒数必须为 0")
            if self.gap_start is not None or self.gap_end is not None:
                raise ValueError("OVERLAP 没有间隔区间")
        else:
            if self.overlap_seconds != 0:
                raise ValueError("BUFFER_VIOLATION 的 overlap_seconds 必须为 0")
            if self.overlap_start is not None or self.overlap_end is not None:
                raise ValueError("BUFFER_VIOLATION 不得伪造重叠区间")
            if self.gap_start is None or self.gap_end is None:
                raise ValueError("BUFFER_VIOLATION 必须给出真实间隔区间")
            if self.buffer_shortfall_seconds <= 0:
                raise ValueError("BUFFER_VIOLATION 的缓冲不足秒数必须大于 0")
            if (
                self.required_buffer_seconds - self.gap_seconds
                != self.buffer_shortfall_seconds
            ):
                raise ValueError("缓冲不足秒数必须等于要求缓冲秒数减去实际间隔秒数")
        return self


class FreeSlot(BaseModel):
    """一段空闲时间。"""

    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime
    duration_seconds: int = Field(
        ge=1, description="空闲时长（秒），避免不足一分钟的区间被截断为 0"
    )


class ConflictCheckResult(BaseModel):
    """一次冲突检测的完整结果。"""

    model_config = ConfigDict(extra="forbid")

    has_conflict: bool
    conflicts: list[ConflictResult] = Field(default_factory=list)
    checked_at: AwareDatetime
    buffer_minutes: int = Field(default=0, ge=0, description="判定时使用的缓冲时间")

    @model_validator(mode="after")
    def _check_result_consistency(self):
        if self.has_conflict != bool(self.conflicts):
            raise ValueError("has_conflict 必须与 conflicts 是否非空一致")
        required_seconds = self.buffer_minutes * 60
        if any(
            conflict.required_buffer_seconds != required_seconds
            for conflict in self.conflicts
        ):
            raise ValueError("冲突的要求缓冲秒数必须等于本次使用的 buffer_minutes × 60")
        return self
