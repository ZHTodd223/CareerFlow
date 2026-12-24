"""岗位探索 API 的请求/响应模型与服务端可信岗位记录。"""
from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from career.jobs.manual_job_models import ImportIssue, JobDraft
from career.jobs.models import Job, RecruitType
from career.matching.models import CriterionResult, PreferenceMismatch

SOURCE_LABELS = {"job_radar": "Job Radar", "offerdao": "OfferDao", "manual": "手动导入"}
MATCH_CATEGORY_ORDER = ("condition_match", "needs_review", "hard_mismatch", "unmatched")
MATCH_CATEGORY_LABELS = {
    "condition_match": "条件匹配",
    "needs_review": "存在待核对项",
    "hard_mismatch": "硬性条件不符",
    "unmatched": "尚未匹配",
}


def job_snapshot_hash(job: Job) -> str:
    """对岗位事实字段做稳定摘要；仅作服务端可信记录的版本校验，不作为评分。"""
    payload = job.model_dump(mode="json")
    encoded = hashlib.sha256(
        repr(sorted(payload.items())).encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest()
    return encoded


class TrustedJobRecord(BaseModel):
    """服务端可信岗位记录：明确来源、身份、快照摘要、写入时间与有效性。"""

    model_config = ConfigDict(extra="forbid")

    job: Job
    snapshot_hash: str
    origin: Literal["search", "manual_import", "favorite"]
    recorded_at: datetime
    source_label: str
    snapshot_kind: Literal["live_search", "historical_snapshot", "manual_import"]

    @property
    def identity(self) -> str:
        return self.job.identity


class JobReference(BaseModel):
    """前端只提交服务端已保存岗位的身份与快照摘要，不提交 Job 对象。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    job_identity: str = Field(min_length=1, max_length=320)
    snapshot_hash: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")


class JobExplorationItem(BaseModel):
    """岗位列表/详情的统一展示模型；缺失字段保持 None，不补造。"""

    model_config = ConfigDict(extra="forbid")

    job: Job
    snapshot_hash: str
    origin: Literal["search", "manual_import", "favorite"]
    source_label: str
    snapshot_kind: Literal["live_search", "historical_snapshot", "manual_import"]
    source_status: Literal["ok", "empty", "failed", "unavailable", "saved"] = "ok"
    source_message: str = ""
    recorded_at: datetime
    skill_tags: list[str] = Field(default_factory=list)
    match_category: str = "unmatched"
    match_label: str = "尚未匹配"
    trusted: bool = True
    risk_flags: list[str] = Field(default_factory=list)


class SourceSearchStatus(BaseModel):
    """单个数据源的真实执行状态与查询边界。"""

    model_config = ConfigDict(extra="forbid")

    source: str
    source_label: str
    status: Literal["ok", "empty", "failed", "unavailable"]
    message: str = ""
    requested_cities: list[str] = Field(default_factory=list)
    covered_cities: list[str] = Field(default_factory=list)
    uncovered_cities: list[str] = Field(default_factory=list)
    limit: int
    offset: int = 0
    result_count: int = 0


class JobExplorationSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    keyword: str | None = Field(default=None, max_length=200)
    cities: list[str] = Field(default_factory=list, max_length=400)
    recruit_types: list[RecruitType] = Field(default_factory=list)
    sources: list[Literal["job_radar", "offerdao"]] = Field(
        default_factory=lambda: ["job_radar", "offerdao"], max_length=2
    )
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=4900)

    @field_validator("keyword")
    @classmethod
    def _blank_keyword_to_none(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None

    @field_validator("cities")
    @classmethod
    def _clean_cities(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for city in values:
            city = city.strip()
            if not city:
                raise ValueError("城市不能为空字符串；不限城市请传空列表")
            if len(city) > 50:
                raise ValueError("城市名称过长")
            if city not in cleaned:
                cleaned.append(city)
        return cleaned


class JobExplorationSearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jobs: list[JobExplorationItem]
    source_statuses: list[SourceSearchStatus]
    warnings: list[str]
    searched_at: datetime
    keyword: str | None = None
    cities: list[str]
    recruit_types: list[RecruitType]
    limit: int
    offset: int
    deduplicated_count: int = 0
    snapshot_time: str | None = None


class JobMatchItem(BaseModel):
    """单岗位匹配结果；category 由后端确定性语义映射，前端不重判。"""

    model_config = ConfigDict(extra="forbid")

    item: JobExplorationItem
    hard_pass: bool
    criteria: list[CriterionResult]
    preference_mismatches: list[PreferenceMismatch]
    gaps: list[str]
    category: Literal["condition_match", "needs_review", "hard_mismatch"]
    label: str
    matched_at: datetime
    pass_criteria_count: int
    unknown_criteria_count: int
    review_criteria_count: int = 0
    unverifiable_criteria_count: int = 0
    preference_alignment: int = 0
    skill_evidence_count: int = 0
    classification_note: str = ""
    risk_flags: list[str] = Field(default_factory=list)
    original_index: int = 0


class JobExplorationMatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["search", "favorites"]
    job_refs: list[JobReference] = Field(min_length=1, max_length=100)
    confirmed: StrictBool
    as_of: date | None = None


class MatchBatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    scope: Literal["search", "favorites"]
    resume_confirmed_at: datetime
    as_of: date
    matched_at: datetime
    counts: dict[str, int]
    matches: list[JobMatchItem]
    job_refs: list[JobReference] = Field(default_factory=list)
    is_current: bool = True
    stale_reason: str | None = None


class TrustedJobHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=200)
    job_identity: str = Field(min_length=1, max_length=320)
    snapshot_hash: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")


class TrustedJobHandoffResponse(BaseModel):
    """服务端保存的目标岗位交接结果；前端只按 identity 与 hash 引用。"""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    job_identity: str
    snapshot_hash: str
    target_prompt_ref: str
    origin: str
    source_label: str
    stored_count: int
    session_job_count: int
    is_current: bool = True
    message: str = ""


class ManualImportDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    raw_text: str = Field(min_length=1, max_length=30000)
    title: str = Field(default="", max_length=200)
    company: str = Field(default="", max_length=200)
    origin: str = Field(default="", max_length=200)
    source_url: str = Field(default="", max_length=2048)


class ManualImportExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(min_length=1, max_length=64)
    consented: StrictBool
    expected_revision: int = Field(ge=0)


class ManualImportLocalDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(min_length=1, max_length=64)
    draft: JobDraft
    expected_revision: int = Field(ge=0)


class ManualImportConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(min_length=1, max_length=64)
    draft: JobDraft
    title: str = Field(default="", max_length=200)
    company: str = Field(default="", max_length=200)
    origin: str = Field(default="", max_length=200)
    source_url: str | None = Field(default=None, max_length=2048)
    acknowledged: StrictBool
    expected_revision: int = Field(ge=0)


class ManualImportRecordResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str
    cleaned_text: str
    draft: JobDraft
    issues: list[ImportIssue]
    extracted: bool
    confirmed_item: JobExplorationItem | None = None
    used_model: bool = False
    revision: int = 0
