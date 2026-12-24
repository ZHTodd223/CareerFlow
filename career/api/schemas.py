"""A3 请求与响应模型；响应模型只暴露白名单字段，不输出 A1 内部字段。"""
from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, ValidationError

from career.applications.contracts import (
    ApplicationActionResponse,
    ApplicationAssistantHandoffRequest,
    ApplicationAssistantHandoffResponse,
    ApplicationDetailResponse,
    ApplicationFeedbackResponse,
    ApplicationListItemResponse,
    ApplicationRecruitmentEventResponse,
    ApplicationResponse,
    ApplicationStatusEventResponse,
    ApplicationSummaryResponse,
    ApplicationTrustedCreateRequest,
    ApplicationTrustedJobReferenceResponse,
    ApplicationWorkspaceResponse,
    ConfirmedMaterialResponse,
    MaterialDraftResponse,
    MaterialFactResponse,
    MaterialResponse,
)
from career.db.models import ApplicationStatus, JobSnapshot
from career.jobs.models import Job
from career.materials.models import MaterialType


def _job_snapshot_bounds(job: Job) -> Job:
    """在 HTTP 边界提前套用 A2 JobSnapshot 的长度约束，避免服务层模型校验成为 500。"""
    try:
        JobSnapshot.from_job(job)
    except ValidationError as exc:
        raise ValueError(
            "岗位字段超过服务端快照限制：source 最多 64 字符，source_job_id/title/company 最多 255 字符"
        ) from exc
    return job


# 请求中的 Job 在进入 Service 前就必须能安全构造成 A2 JobSnapshot。
BoundedJob = Annotated[Job, AfterValidator(_job_snapshot_bounds)]


class ApplicationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job: BoundedJob
    note: str = Field(default="", max_length=2000)
    resume_confirmed_at: AwareDatetime | None = None


class ApplicationStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ApplicationStatus
    reason: str = Field(default="", max_length=500)


class MaterialGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=200)
    application_id: str = Field(min_length=1, max_length=36)
    material_type: MaterialType
    # 严格布尔且必填：不接受 1/"true" 或省略来冒充授权。
    consented: StrictBool
    # 用户实际看到的已确认简历版本与可信岗位快照标识；服务端在模型调用前核对一致。
    expected_resume_confirmed_at: AwareDatetime
    expected_job_snapshot_hash: str = Field(min_length=1, max_length=128)


class MaterialDraftUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=200)
    # 必填且可为 null：null 表示用户看到的是未确认草稿。
    expected_confirmed_at: AwareDatetime | None
    expected_revision: int = Field(ge=0)
    content: str


class MaterialConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_confirmed_at: AwareDatetime | None
    expected_revision: int = Field(ge=0)
    acknowledged: StrictBool


class FavoriteCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job: BoundedJob


class JobFavoriteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job: JobSnapshot
    created_at: AwareDatetime


class FavoriteRemovedResponse(BaseModel):
    job_identity: str
    removed: bool


class HealthResponse(BaseModel):
    status: str


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    detail: ErrorDetail


__all__ = [
    "ApplicationActionResponse",
    "ApplicationAssistantHandoffRequest",
    "ApplicationAssistantHandoffResponse",
    "ApplicationCreateRequest",
    "ApplicationDetailResponse",
    "ApplicationFeedbackResponse",
    "ApplicationListItemResponse",
    "ApplicationRecruitmentEventResponse",
    "ApplicationResponse",
    "ApplicationStatusEventResponse",
    "ApplicationStatusUpdateRequest",
    "ApplicationSummaryResponse",
    "ApplicationTrustedCreateRequest",
    "ApplicationTrustedJobReferenceResponse",
    "ApplicationWorkspaceResponse",
    "ConfirmedMaterialResponse",
    "FavoriteCreateRequest",
    "FavoriteRemovedResponse",
    "HealthResponse",
    "JobFavoriteResponse",
    "MaterialConfirmRequest",
    "MaterialDraftResponse",
    "MaterialDraftUpdateRequest",
    "MaterialFactResponse",
    "MaterialGenerateRequest",
    "MaterialResponse",
]
