"""岗位匹配编排：把已确认简历与岗位列表变成可解释的匹配结果。

这里只做确定性硬条件筛选与偏好判定：不调用模型、不读数据库、不写文件、不联网。
``match`` 永远不会隐式调用模型，因此批量筛选的成本与结果都是可预期的。

模型解释是独立入口 ``MatchExplanationService.explain``；因此本模块产出的
``explanation`` 恒为空字符串 —— 解释与判定分开存放，模型失败才不会污染判定。
"""
from datetime import date, datetime, timezone

from career.jobs.models import Job
from career.matching.criteria import (
    build_gaps,
    evaluate_criteria,
    evaluate_preferences,
    is_hard_pass,
)
from career.matching.models import JobMatch, MatchBatch
from career.schemas import ConfirmedResume

DEFAULT_MAX_CANDIDATES = 50


def deduplicate_jobs(jobs: list[Job]) -> list[Job]:
    """按 ``identity``（``source:source_job_id``）去重，保留首次出现的顺序。

    岗位身份只由来源与来源内 ID 决定；公司、标题、城市相同不代表同一个岗位。
    """
    seen: set[str] = set()
    unique: list[Job] = []
    for job in jobs:
        if job.identity in seen:
            continue
        seen.add(job.identity)
        unique.append(job)
    return unique


class MatchingService:
    """岗位匹配服务。

    不接收 ``model`` 参数：本服务的职责是确定性判定。需要模型解释时用
    ``MatchExplanationService``，两者不共用状态，模型调用也不会混进批量筛选。
    """

    def __init__(self) -> None:
        pass

    def match(
        self,
        resume: ConfirmedResume,
        jobs: list[Job],
        *,
        as_of: date,
        max_candidates: int = DEFAULT_MAX_CANDIDATES,
    ) -> MatchBatch:
        """对岗位列表做硬条件筛选与偏好判定。

        ``as_of`` 是截止日期判定的参照日，必须由调用方显式传入，保证结果可复现；
        默认取 ``date.today()`` 会让同一批输入在跨日时给出不同结果。
        """
        if max_candidates < 0:
            raise ValueError("max_candidates 不能为负数")

        unique_jobs = deduplicate_jobs(jobs)
        candidates = unique_jobs[:max_candidates]
        now = datetime.now(timezone.utc)

        matches: list[JobMatch] = []
        for job in candidates:
            matches.append(self._build_match(resume, job, as_of=as_of, matched_at=now))

        return MatchBatch(
            resume_confirmed_at=resume.confirmed_at,
            matches=matches,
            total_candidates=len(candidates),
        )

    def match_one(
        self, resume: ConfirmedResume, job: Job, *, as_of: date
    ) -> JobMatch:
        """单个岗位的匹配结果。"""
        return self._build_match(
            resume, job, as_of=as_of, matched_at=datetime.now(timezone.utc)
        )

    def _build_match(
        self,
        resume: ConfirmedResume,
        job: Job,
        *,
        as_of: date,
        matched_at: datetime,
    ) -> JobMatch:
        criteria = evaluate_criteria(resume, job, as_of=as_of)
        return JobMatch(
            job=job,
            criteria=criteria,
            hard_pass=is_hard_pass(criteria),
            preference_mismatches=evaluate_preferences(resume, job),
            explanation="",
            gaps=build_gaps(criteria, job),
            matched_at=matched_at,
        )
