"""P6-C7 求职复盘 HTTP 请求模型：严格布尔授权与白名单字段。"""
from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool

from career.db.models import ApplicationStatus
from career.feedback.models import MAX_FEEDBACK_CONTENT_CHARS, FeedbackSource


class ReviewPrepareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(
        min_length=1, max_length=200
    )


class ReviewRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(
        min_length=1, max_length=200
    )
    consented: StrictBool
    consent_digest: str = Field(min_length=32, max_length=128)


class FeedbackCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=MAX_FEEDBACK_CONTENT_CHARS)
    source: FeedbackSource
    related_status: ApplicationStatus | None = None
    occurred_at: AwareDatetime | None = None


__all__ = [
    "FeedbackCreateRequest",
    "ReviewPrepareRequest",
    "ReviewRunRequest",
]
