"""统一岗位模型、查询结果与数据源接口的公共入口。"""
from career.jobs.models import (
    Job,
    JobFreshness,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobStatus,
    RecruitType,
)
from career.jobs.provider import JobProvider

__all__ = [
    "Job",
    "JobFreshness",
    "JobProvider",
    "JobQuery",
    "JobSearchResult",
    "JobSearchStatus",
    "JobStatus",
    "RecruitType",
]
