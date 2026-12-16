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
from career.jobs.job_radar import JobRadarProvider
from career.jobs.offerdao import OfferDaoProvider

__all__ = [
    "Job",
    "JobFreshness",
    "JobProvider",
    "JobRadarProvider",
    "OfferDaoProvider",
    "JobQuery",
    "JobSearchResult",
    "JobSearchStatus",
    "JobStatus",
    "RecruitType",
]
