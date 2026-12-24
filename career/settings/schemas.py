"""设置中心请求模型：字段白名单由 Pydantic extra=forbid 保证。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KnowledgeIndexRequest(_Strict):
    expected_revision: int = Field(ge=0, strict=True)
    consented: bool = Field(strict=True)


class AiCandidate(_Strict):
    base_url: str = Field(default="", max_length=2048)
    model_name: str = Field(default="", max_length=200)
    api_key: str = Field(default="", max_length=4096)
    clear_secret: bool = False
    confirm_secret_reuse: bool = False


class AiSave(AiCandidate):
    expected_revision: int = Field(ge=0)


class MailCandidate(_Strict):
    username: str = Field(default="", max_length=320)
    host: str = Field(default="", max_length=255)
    port: int = Field(default=993, ge=1, le=65535)
    mailbox: str = Field(default="INBOX", max_length=512)
    password: str = Field(default="", max_length=4096)
    clear_secret: bool = False
    confirm_secret_reuse: bool = False


class MailSave(MailCandidate):
    expected_revision: int = Field(ge=0)


class OfferDaoCandidate(_Strict):
    api_key: str = Field(default="", max_length=4096)
    clear_secret: bool = False


class OfferDaoSave(OfferDaoCandidate):
    expected_revision: int = Field(ge=0)


class JobRadarCandidate(_Strict):
    home: str = Field(default="", max_length=4096)


class JobRadarUpdate(_Strict):
    expected_revision: int = Field(ge=0, strict=True)


class JobRadarSave(JobRadarCandidate):
    auto_update: bool | None = Field(default=None, strict=True)
    hour: int | None = Field(default=None, strict=True, ge=0, le=23)
    minute: int | None = Field(default=None, strict=True, ge=0, le=59)
    expected_revision: int = Field(ge=0)


class EmbeddingCandidate(_Strict):
    base_url: str = Field(default="", max_length=2048)
    model_name: str = Field(default="", max_length=200)
    api_key: str = Field(default="", max_length=4096)
    clear_secret: bool = False
    confirm_secret_reuse: bool = False


class EmbeddingSave(EmbeddingCandidate):
    expected_revision: int = Field(ge=0)


class MemorySave(_Strict):
    long_term_memory_enabled: bool
    expected_revision: int = Field(ge=0)


class DatabaseCandidate(_Strict):
    storage_backend: Literal["memory", "mysql"] | None = None
    host: str = Field(default="", max_length=255)
    port: int = Field(default=3306, ge=1, le=65535)
    database: str = Field(default="", max_length=128)
    user: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=4096)
    clear_secret: bool = False
    confirm_secret_reuse: bool = False


class DatabaseSave(DatabaseCandidate):
    expected_revision: int = Field(ge=0)
    acknowledge_no_migration: bool = False


__all__ = [
    "AiCandidate",
    "AiSave",
    "MailCandidate",
    "MailSave",
    "OfferDaoCandidate",
    "OfferDaoSave",
    "JobRadarCandidate",
    "JobRadarSave",
    "JobRadarUpdate",
    "KnowledgeIndexRequest",
    "EmbeddingCandidate",
    "EmbeddingSave",
    "MemorySave",
    "DatabaseCandidate",
    "DatabaseSave",
]