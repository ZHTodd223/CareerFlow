"""智能日程 REST 请求模型；响应直接复用服务端领域模型。"""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

from career.schedule.course_models import (
    CourseDraftPatch,
    CourseEntryDraft,
    CourseTable,
    PeriodTime,
)
from career.schedule.models import ScheduleFlexibility, ScheduleKind, TimeRange


class ScheduleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    kind: ScheduleKind
    flexibility: ScheduleFlexibility = ScheduleFlexibility.NEGOTIABLE
    start: AwareDatetime
    end: AwareDatetime
    location: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=1000)
    linked_application_id: str | None = Field(default=None, max_length=128)


class ScheduleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    kind: ScheduleKind | None = None
    flexibility: ScheduleFlexibility | None = None
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    location: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)
    linked_application_id: str | None = Field(default=None, max_length=128)
    expected_updated_at: AwareDatetime | None = None


class ScheduleRemovedResponse(BaseModel):
    removed: bool


class ConflictCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: AwareDatetime
    end: AwareDatetime
    buffer_minutes: int = Field(default=0, ge=0)


class FreeSlotsRequest(ConflictCheckRequest):
    min_minutes: int = Field(default=30, ge=1, le=24 * 60 * 31)


class CourseManualDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term_name: str = Field(default="", max_length=120)
    first_week_start: date | None = None
    timezone: str = Field(default="Asia/Shanghai", max_length=64)
    period_times: list[PeriodTime] = Field(default_factory=list, max_length=40)
    entries: list[CourseEntryDraft] = Field(default_factory=list, max_length=300)
    replace_table_id: str | None = Field(default=None, max_length=64)


class CourseDraftUpdateRequest(CourseDraftPatch):
    expected_revision: int = Field(ge=0)


class CourseConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    acknowledged: StrictBool


class CourseConfirmResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table: CourseTable
    created: bool


class CourseCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)


class CourseTableRemoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    acknowledged: StrictBool


class MailExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str = Field(min_length=1, max_length=512)
    consented: StrictBool
    account_id: str = Field(min_length=1, max_length=128)
    mailbox: str = Field(min_length=1, max_length=128)
    source_version: str = Field(min_length=1, max_length=128)


class PlanningCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    event_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    start: AwareDatetime
    end: AwareDatetime
    candidate_windows: list[TimeRange] = Field(min_length=1, max_length=20)
    buffer_minutes: int = Field(default=0, ge=0)
    confirmed: StrictBool


class PlanningChooseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_version: int = Field(ge=1)
    candidate_id: str = Field(min_length=1, max_length=200)
    confirmed: StrictBool


class PlanningDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_version: int = Field(ge=1)
    decision: Literal["approved", "rejected"]
    acknowledged: StrictBool


class PlanningReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_version: int = Field(ge=1)
    communication_id: str = Field(min_length=1, max_length=512)
    reply_type: Literal["accept", "reject", "propose_new_time"]
    proposed_time: TimeRange | None = None
    confirmed: StrictBool

    @model_validator(mode="after")
    def _proposed_time_required_only_for_new_time(self):
        if self.reply_type == "propose_new_time" and self.proposed_time is None:
            raise ValueError("提出新时段时必须填写 proposed_time。")
        if self.reply_type != "propose_new_time" and self.proposed_time is not None:
            raise ValueError("只有提出新时段时才可填写 proposed_time。")
        return self


class PlanningResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool


class PreparationPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=512)
    start: AwareDatetime
    end: AwareDatetime
    session_minutes: int = Field(default=45, ge=15, le=240)
    max_sessions: int = Field(default=3, ge=1, le=6)
    buffer_minutes: int = Field(default=0, ge=0, le=240)


class AssistantHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    item_id: str | None = Field(default=None, max_length=512)
    task_id: str | None = Field(default=None, max_length=512)
    request: str = Field(default="", max_length=1000)


__all__ = [
    "AssistantHandoffRequest",
    "ConflictCheckRequest",
    "CourseCancelRequest",
    "CourseConfirmRequest",
    "CourseConfirmResponse",
    "CourseDraftUpdateRequest",
    "CourseManualDraftRequest",
    "CourseTableRemoveRequest",
    "FreeSlotsRequest",
    "MailExtractRequest",
    "PlanningChooseRequest",
    "PlanningCreateRequest",
    "PlanningDecisionRequest",
    "PlanningReplyRequest",
    "PlanningResumeRequest",
    "PreparationPlanRequest",
    "ScheduleCreateRequest",
    "ScheduleRemovedResponse",
    "ScheduleUpdateRequest",
]