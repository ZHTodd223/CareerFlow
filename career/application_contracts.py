"""投递管理域响应契约；不依赖 FastAPI 路由或 API 包，避免应用服务导入循环。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.db.models import ApplicationSource, ApplicationStatus, JobSnapshot
from career.feedback.models import FeedbackSource
from career.mail.events import MailEventStatus, MailEventType
from career.materials.models import MaterialType


class ApplicationResponse(BaseModel):
    """投递记录 HTTP 输出；不暴露 user_id，也不接受客户端构造。"""

    model_config = ConfigDict(from_attributes=True)

    application_id: str
    job: JobSnapshot
    status: ApplicationStatus
    source: ApplicationSource
    resume_confirmed_at: AwareDatetime | None
    note: str
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ApplicationTrustedCreateRequest(BaseModel):
    """从服务端可信岗位引用创建本地草稿；浏览器不提交完整 Job 对象。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    job_identity: str = Field(min_length=1, max_length=320)
    snapshot_hash: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")
    note: str = Field(default="", max_length=2000)


ApplicationAssistantPurpose = Literal["analysis", "materials", "approval"]


class ApplicationAssistantHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str | None = Field(default=None, min_length=1, max_length=200)
    purpose: ApplicationAssistantPurpose = "analysis"


class ApplicationAssistantHandoffResponse(BaseModel):
    session_id: str
    application_id: str
    purpose: ApplicationAssistantPurpose = "analysis"
    reused: bool = False
    job_identity: str
    snapshot_hash: str
    stored_count: int
    session_job_count: int
    context_source: Literal["trusted_registry"]


class ApplicationActionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["approval", "schedule", "mail_event"]
    title: str
    detail: str = ""
    due_at: AwareDatetime | None = None
    source: str
    reference_id: str


class ApplicationSummaryResponse(BaseModel):
    total: int = Field(ge=0)
    counts: dict[str, int]


class ApplicationStatusEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_status: ApplicationStatus | None
    to_status: ApplicationStatus
    reason: str
    occurred_at: AwareDatetime


class ApplicationFeedbackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    feedback_id: str
    source: FeedbackSource
    content: str
    related_status: ApplicationStatus | None
    occurred_at: AwareDatetime
    created_at: AwareDatetime


class ApplicationRecruitmentEventResponse(BaseModel):
    event_id: str
    event_type: MailEventType
    status: MailEventStatus
    company: str
    position: str
    event_time: AwareDatetime | None
    location: str
    deadline: AwareDatetime | None
    warnings: list[str]
    extracted_at: AwareDatetime


class ApplicationTrustedJobReferenceResponse(BaseModel):
    job_identity: str
    snapshot_hash: str
    source_label: str
    origin: str
    snapshot_kind: str
    recorded_at: AwareDatetime
    current_snapshot: JobSnapshot | None = None
    matches_application_snapshot: bool | None = None


class MaterialFactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    statement: str
    resume_field: str
    evidence: str
    user_supplied: bool
    is_placeholder: bool


class MaterialDraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    material_type: MaterialType
    content: str
    facts: list[MaterialFactResponse]
    unsupported_claims: list[MaterialFactResponse]
    resume_confirmed_at: AwareDatetime
    revision: int


class ConfirmedMaterialResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    material_type: MaterialType
    content: str
    facts: list[MaterialFactResponse]
    confirmed_at: AwareDatetime
    resume_confirmed_at: AwareDatetime
    job_identity: str


class MaterialResponse(BaseModel):
    """A3 材料输出：保留全部 unsupported_claims，不输出 A1 服务端内部字段。"""

    model_config = ConfigDict(from_attributes=True)

    material_id: str
    application_id: str
    material_type: MaterialType
    job_identity: str
    draft: MaterialDraftResponse | None
    confirmed: ConfirmedMaterialResponse | None
    revision: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ApplicationListItemResponse(BaseModel):
    application: ApplicationResponse
    next_action: ApplicationActionResponse | None = None
    recruitment_candidate_count: int = Field(default=0, ge=0)


class ApplicationWorkspaceResponse(BaseModel):
    summary: ApplicationSummaryResponse
    items: list[ApplicationListItemResponse]
    total_filtered: int = Field(ge=0)
    keyword: str = ""
    status: ApplicationStatus | None = None
    sort: Literal["updated_desc", "created_desc", "created_asc"] = "updated_desc"
    generated_at: AwareDatetime
    warnings: list[str] = Field(default_factory=list)
    existing_job_identities: list[str] = Field(default_factory=list)


class ApplicationDetailResponse(BaseModel):
    application: ApplicationResponse
    next_actions: list[ApplicationActionResponse] = Field(default_factory=list)
    status_events: list[ApplicationStatusEventResponse] = Field(default_factory=list)
    materials: list[MaterialResponse] = Field(default_factory=list)
    approvals: list[dict[str, Any]] = Field(default_factory=list)
    feedbacks: list[ApplicationFeedbackResponse] = Field(default_factory=list)
    recruitment_events: list[ApplicationRecruitmentEventResponse] = Field(default_factory=list)
    recruitment_candidates: list[ApplicationActionResponse] = Field(default_factory=list)
    direct_transitions: list[ApplicationStatus] = Field(default_factory=list)
    requires_approval_to_submit: bool = False
    trusted_job: ApplicationTrustedJobReferenceResponse | None = None
    assistant_handoff_available: bool = False
    assistant_handoff_reason: str = ""
    warnings: list[str] = Field(default_factory=list)
    generated_at: AwareDatetime


__all__ = [
    "ApplicationActionResponse",
    "ApplicationAssistantHandoffRequest",
    "ApplicationAssistantHandoffResponse",
    "ApplicationAssistantPurpose",
    "ApplicationDetailResponse",
    "ApplicationFeedbackResponse",
    "ApplicationListItemResponse",
    "ApplicationRecruitmentEventResponse",
    "ApplicationResponse",
    "ApplicationStatusEventResponse",
    "ApplicationSummaryResponse",
    "ApplicationTrustedCreateRequest",
    "ApplicationTrustedJobReferenceResponse",
    "ApplicationWorkspaceResponse",
    "ConfirmedMaterialResponse",
    "MaterialDraftResponse",
    "MaterialFactResponse",
    "MaterialResponse",
]
