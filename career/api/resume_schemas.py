"""「我的简历」HTTP 请求与白名单响应模型。"""
from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool

from career.schemas import JobPreferences, ResumeIssue, ResumeProfile


class ResumeExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    # 上传不等于外发授权；必须由用户主动勾选后显式传 true。
    consented: StrictBool


class ResumeDraftUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    profile: ResumeProfile
    preferences: JobPreferences


class ResumeConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    acknowledged: StrictBool


class ResumeSnapshotResponse(BaseModel):
    profile: ResumeProfile
    preferences: JobPreferences
    user_fields: list[str]
    confirmed_at: AwareDatetime


class ResumeVersionSummaryResponse(BaseModel):
    version_id: str
    version_number: int
    filename: str
    confirmed_at: AwareDatetime
    is_active: bool
    skill_count: int
    project_count: int


class ResumeVersionDetailResponse(ResumeVersionSummaryResponse):
    page_count: int
    source_revision: int
    snapshot: ResumeSnapshotResponse


class ResumeDraftResponse(BaseModel):
    filename: str
    page_count: int
    revision: int
    extracted: bool
    updated_at: AwareDatetime
    profile: ResumeProfile
    preferences: JobPreferences
    issues: list[ResumeIssue]
    user_fields: list[str]
    matches_active: bool


class ResumeWorkspaceResponse(BaseModel):
    draft: ResumeDraftResponse | None
    active: ResumeVersionDetailResponse | None
    draft_matches_active: bool
    version_count: int


class ResumePageResponse(BaseModel):
    page: int
    total_pages: int
    text: str


__all__ = [
    "ResumeConfirmRequest",
    "ResumeDraftResponse",
    "ResumeDraftUpdateRequest",
    "ResumeExtractRequest",
    "ResumePageResponse",
    "ResumeSnapshotResponse",
    "ResumeVersionDetailResponse",
    "ResumeVersionSummaryResponse",
    "ResumeWorkspaceResponse",
]
