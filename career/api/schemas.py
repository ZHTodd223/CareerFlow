"""A3 请求与响应模型；响应模型只暴露白名单字段，不输出 A1 内部字段。"""
from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, ValidationError

from career.db.models import ApplicationSource, ApplicationStatus, JobSnapshot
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


class MaterialConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acknowledged: StrictBool


class FavoriteCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job: BoundedJob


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


class JobFavoriteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job: JobSnapshot
    created_at: AwareDatetime


class FavoriteRemovedResponse(BaseModel):
    job_identity: str
    removed: bool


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


class HealthResponse(BaseModel):
    status: str


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    detail: ErrorDetail
