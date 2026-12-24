"""A2 领域模型：按 docs/ARCHITECTURE.md 契约三实现，不修改 A1 的材料模型。"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.jobs.models import Job
from career.materials.models import MaterialRecord


class ApplicationStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    INTERVIEWING = "interviewing"
    OFFERED = "offered"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class ApplicationSource(StrEnum):
    MANUAL = "manual"
    SIMULATED = "simulated"
    EXTERNAL = "external"


class JobSnapshot(BaseModel):
    """投递或收藏时的岗位快照；只由服务端统一 Job 生成。"""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=64)
    source_job_id: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    company: str = Field(min_length=1, max_length=255)
    cities: list[str] = Field(default_factory=list)
    source_url: str | None = None

    @property
    def identity(self) -> str:
        return f"{self.source}:{self.source_job_id}"

    @classmethod
    def from_job(cls, job: Job) -> "JobSnapshot":
        """从统一 Job 取白名单字段，不复制整份 JD 或来源内部字段。"""
        return cls(
            source=job.source,
            source_job_id=job.source_job_id,
            title=job.title,
            company=job.company,
            cities=list(job.cities),
            source_url=job.source_url,
        )


class Application(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    application_id: str = Field(min_length=1, max_length=36)
    user_id: str = Field(default="local", min_length=1, max_length=64)
    job: JobSnapshot
    status: ApplicationStatus = ApplicationStatus.DRAFT
    source: ApplicationSource = ApplicationSource.MANUAL
    resume_confirmed_at: AwareDatetime | None = None
    note: str = Field(default="", max_length=2000)
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ApplicationStatusEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str = Field(min_length=1, max_length=36)
    from_status: ApplicationStatus | None
    to_status: ApplicationStatus
    reason: str = Field(default="", max_length=500)
    occurred_at: AwareDatetime


class JobFavorite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(default="local", min_length=1, max_length=64)
    job: JobSnapshot
    created_at: AwareDatetime


class StoredMaterial(MaterialRecord):
    """服务端材料工作区：A1 的 MaterialRecord 加上 A2 的身份与时间。"""

    material_id: str = Field(min_length=1, max_length=36)
    application_id: str = Field(min_length=1, max_length=36)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @property
    def is_confirmed(self) -> bool:
        return self.confirmed is not None


def to_utc(value: datetime) -> datetime:
    """要求带时区时间并归一为 UTC；DATETIME(6) 与内存实现共用同一规则。"""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间必须带时区")
    return value.astimezone(timezone.utc)


def parse_job_identity(job_identity: str) -> tuple[str, str]:
    """把 ``<source>:<source_job_id>`` 拆成唯一键两列。"""
    source, separator, source_job_id = job_identity.partition(":")
    if not separator or not source or not source_job_id:
        raise ValueError("job_identity 必须为 <source>:<source_job_id>")
    return source, source_job_id


def validate_list_args(limit: int, offset: int = 0) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit 必须是正整数")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset 必须是非负整数")


__all__ = [
    "Application",
    "ApplicationSource",
    "ApplicationStatus",
    "ApplicationStatusEvent",
    "JobFavorite",
    "JobSnapshot",
    "StoredMaterial",
    "parse_job_identity",
    "to_utc",
    "validate_list_args",
]
