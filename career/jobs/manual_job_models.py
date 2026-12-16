"""P2-02-F 手动 JD 的结构化输出、证据校验、确认草稿与会话岗位。"""
from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from uuid import uuid4
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from career.jobs.models import Job, JobFreshness, JobStatus, RecruitType


class EvidenceField(BaseModel):
    """模型提取的一项字段：值必须在证据中，证据必须在原始 JD 中逐字出现。"""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    value: str = Field(default="", description="原始 JD 的逐字连续片段；缺失时为空字符串")
    evidence: str = Field(default="", description="包含 value 的原始 JD 逐字连续片段；缺失时为空字符串")


class TextEvidence(EvidenceField):
    """非空字符串类字段的原文事实。"""


class ListEvidence(EvidenceField):
    """每个列表项分别校验；evidence 是该字段全部项的原文依据。"""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class JobExtraction(BaseModel):
    """模型一次输出。全部字段可空，缺信息保持空，不由程序补写。"""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: EvidenceField = Field(default_factory=EvidenceField)
    company: EvidenceField = Field(default_factory=EvidenceField)
    cities: list[ListEvidence] = Field(default_factory=list)
    recruit_labels: list[ListEvidence] = Field(default_factory=list)
    description: TextEvidence = Field(default_factory=TextEvidence)
    requirements: TextEvidence = Field(default_factory=TextEvidence)
    degree_min: EvidenceField = Field(default_factory=EvidenceField)
    grad_year: EvidenceField = Field(default_factory=EvidenceField)
    published_at: EvidenceField = Field(default_factory=EvidenceField)
    deadline: EvidenceField = Field(default_factory=EvidenceField)
    validity_note: EvidenceField = Field(default_factory=EvidenceField)


class ImportIssue(BaseModel):
    """证据问题；原始模型输出只在 issue 中保留供核对，不进入已采信草稿。"""

    field: str
    message: str
    value: str = ""
    evidence: str = ""


class JobDraft(BaseModel):
    """待确认的可编辑岗位字段，不包含身份、时间与状态推断。"""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str = ""
    company: str = ""
    cities: list[str] = Field(default_factory=list)
    recruit_types: list[RecruitType] = Field(default_factory=list)
    recruit_labels: list[str] = Field(default_factory=list)
    description: str | None = None
    requirements: str | None = None
    degree_min: str | None = None
    grad_year: int | None = None
    published_at: date | None = None
    deadline: date | None = None
    validity_note: str | None = None
    source_url: str | None = None
    origin: str | None = None
    # 仅标记哪些字段最初来自模型且有原文证据；用户改动后移除旧证据。
    # 空字段不代表没有模型输出，仅表示该位置当前没有模型来源内容。
    evidence: dict[str, str] = Field(default_factory=dict)
    evidence_fields: set[str] = Field(default_factory=set)

    @field_validator("description", "requirements", "degree_min", "validity_note", "source_url", "origin")
    @classmethod
    def _blank_to_none(cls, value):
        return value if value is not None and str(value).strip() else None

    @field_validator("cities", "recruit_labels")
    @classmethod
    def _no_blank_items(cls, values):
        for item in values:
            if not item.strip():
                raise ValueError("列表不能为空字符串")
        return values

    @field_validator("recruit_types")
    @classmethod
    def _dedupe_types(cls, values):
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def _common_requirement(self):
        if self.deadline and self.published_at and self.deadline < self.published_at:
            raise ValueError("截止日期不能早于发布日期")
        return self


class ConfirmedImportJob(BaseModel):
    """用户确认后的独立快照；确认后修改草稿会清除确认，需重新确认。"""

    model_config = ConfigDict(extra="forbid")

    job: Job
    jd_text: str
    draft: JobDraft
    confirmed_at: datetime


class ImportRecord(BaseModel):
    """当前会话内的一条手动 JD 工作区，从粘贴、草稿到确认快照分开保留。"""

    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(default_factory=lambda: str(uuid4()))
    raw_text: str = ""
    cleaned_text: str = ""
    user_title: str = ""
    user_company: str = ""
    user_source: str = ""
    user_url: str = ""
    draft: JobDraft = Field(default_factory=JobDraft)
    issues: list[ImportIssue] = Field(default_factory=list)
    extracted: bool = False
    confirmed: ConfirmedImportJob | None = None
    revision: int = 0
    version: int = 0


class ManualJobNotice(StrEnum):
    """用户可见提示原因，页面只依据本枚举决定文案。"""

    EMPTY_TEXT = "empty_text"
    TOO_LONG = "too_long"
    BAD_URL = "bad_url"
    NOT_AUTHORIZED = "not_authorized"
    CONFIRMATION_REQUIRED = "confirmation_required"
    MODEL_FAILED = "model_failed"
    INVALID_OUTPUT = "invalid_output"
    NEEDS_TITLE_COMPANY = "needs_title_company"
    NOT_EXTRACTED = "not_extracted"
    NO_CHANGES = "no_changes"
    INVALID_DRAFT = "invalid_draft"
    SAVED = "saved"
    INVALIDATED_CONFIRMATION = "invalidated_confirmation"
    CONFIRMED = "confirmed"
    NOT_FOUND = "not_found"
    TEMP_ONLY = "temp_only"


class ImportNotice(ValueError):
    """可预期的流程拒绝/输入错误，页面只显示受控中文消息。"""

    def __init__(self, reason: ManualJobNotice, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


INVALID_TEXT = "导入内容不符合要求。"

# 与来源无关的明确标签归一：不从头衔或毕业届次推断用工类型。
LABEL_MAP = {
    "实习": RecruitType.INTERN,
    "实习生": RecruitType.INTERN,
    "intern": RecruitType.INTERN,
    "internship": RecruitType.INTERN,
    "校招": RecruitType.CAMPUS,
    "校园招聘": RecruitType.CAMPUS,
    "campus": RecruitType.CAMPUS,
    "社招": RecruitType.SOCIAL,
    "社会招聘": RecruitType.SOCIAL,
    "social": RecruitType.SOCIAL,
    "全职": RecruitType.FULL_TIME,
    "正式": RecruitType.FULL_TIME,
    "full-time": RecruitType.FULL_TIME,
    "full time": RecruitType.FULL_TIME,
    "full_time": RecruitType.FULL_TIME,
    "兼职": RecruitType.PART_TIME,
    "part-time": RecruitType.PART_TIME,
    "part time": RecruitType.PART_TIME,
    "part_time": RecruitType.PART_TIME,
}


class ManualJobStore:
    """当前 Streamlit 会话的已确认快照库；不写入文件或数据库，不作为远程来源。"""

    def __init__(self, snapshots: list[ConfirmedImportJob] | None = None):
        self._snapshots: list[ConfirmedImportJob] = []
        self._ids: set[str] = set()
        for snapshot in snapshots or []:
            self.upsert(snapshot)

    def all(self) -> list[ConfirmedImportJob]:
        """确认快照的深拷贝；调用方改写不会影响已保存快照。"""
        return [snapshot.model_copy(deep=True) for snapshot in self._snapshots]

    @property
    def jobs(self) -> list[Job]:
        """下一阶段匹配模块的统一 Job 读取；每次返回新列表和 Job 深拷贝。"""
        return [snapshot.job.model_copy(deep=True) for snapshot in self._snapshots]

    @property
    def snapshots(self) -> list[ConfirmedImportJob]:
        return self.all()

    def get(self, job_id: str) -> ConfirmedImportJob | None:
        found = next((item for item in self._snapshots if item.job.source_job_id == job_id), None)
        return found.model_copy(deep=True) if found is not None else None

    @staticmethod
    def _validated(snapshot: ConfirmedImportJob) -> None:
        if not isinstance(snapshot, ConfirmedImportJob):
            raise ValueError("只能保存手动导入的确认快照")
        job = snapshot.job
        if not isinstance(job, Job) or job.source != "manual" or not isinstance(job.source_job_id, str):
            raise ValueError("只能保存手动导入的统一 Job")
        try:
            parsed = str(UUID(job.source_job_id))
        except (ValueError, AttributeError):
            raise ValueError("manual 岗位标识必须是本地 UUID") from None
        if parsed != job.source_job_id:
            raise ValueError("manual 岗位 UUID 无效或重复")

    def upsert(self, snapshot: ConfirmedImportJob) -> ConfirmedImportJob:
        """重新确认同一本地 UUID 时只替换该岗位的快照，不产生重复条目。"""
        self._validated(snapshot)
        stored = snapshot.model_copy(deep=True)
        job_id = stored.job.source_job_id
        if job_id in self._ids:
            self._snapshots = [stored if item.job.source_job_id == job_id else item
                               for item in self._snapshots]
        else:
            self._snapshots.append(stored)
            self._ids.add(job_id)
        return stored.model_copy(deep=True)

    def remove(self, job_id: str) -> bool:
        before = len(self._snapshots)
        self._snapshots = [item for item in self._snapshots if item.job.source_job_id != job_id]
        self._ids.discard(job_id)
        return len(self._snapshots) != before
