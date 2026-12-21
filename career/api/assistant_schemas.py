"""AI 助手与人工审批 HTTP 请求模型（响应为受控 DTO 字典）。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from career.jobs.models import Job
from career.schemas import ConfirmedResume

REQUEST_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class AssistantSessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="新对话", max_length=40)


class AssistantSessionRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=40)


class AssistantMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=4000)
    request_id: str = Field(min_length=1, max_length=64, pattern=REQUEST_ID_PATTERN)


class AssistantRetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=4000)
    request_id: str = Field(min_length=1, max_length=64, pattern=REQUEST_ID_PATTERN)


class AssistantContinueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=64, pattern=REQUEST_ID_PATTERN)


class AssistantAuthorizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["allowed", "denied", "revoked"]


class TrustedResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume: ConfirmedResume


class TrustedJobsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jobs: list[Job] = Field(max_length=50)


class ApprovalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str = Field(min_length=1, max_length=36)
    material_id: str = Field(min_length=1, max_length=36)


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]


__all__ = [
    "ApprovalCreateRequest",
    "ApprovalDecisionRequest",
    "AssistantAuthorizationRequest",
    "AssistantContinueRequest",
    "AssistantMessageRequest",
    "AssistantRetryRequest",
    "AssistantSessionCreateRequest",
    "AssistantSessionRenameRequest",
    "TrustedJobsRequest",
    "TrustedResumeRequest",
]