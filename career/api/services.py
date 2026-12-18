"""A3 应用服务补充：收藏的构造与查询，不把客户端对象直接写入仓储。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from career.db.models import JobFavorite, JobSnapshot
from career.db.repositories import FavoriteRepository
from career.jobs.models import Job


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class FavoriteService:
    """收藏岗位：岗位快照与收藏时间由服务端从统一 Job 构造。"""

    def __init__(
        self,
        repository: FavoriteRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock or _utc_now

    def add(self, job: Job) -> JobFavorite:
        if not isinstance(job, Job):
            raise TypeError("job 必须是 career.jobs.models.Job")
        favorite = JobFavorite(
            job=JobSnapshot.from_job(job),
            created_at=self._clock(),
        )
        return self._repository.add(favorite)

    def remove(self, job_identity: str, *, user_id: str = "local") -> bool:
        return self._repository.remove(job_identity, user_id=user_id)

    def list_by_user(self, *, user_id: str = "local", limit: int = 50) -> list[JobFavorite]:
        return self._repository.list_by_user(user_id=user_id, limit=limit)


__all__ = ["FavoriteService"]
