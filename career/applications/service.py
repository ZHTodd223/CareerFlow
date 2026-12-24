"""管理投递草稿与状态变更。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from career.db.errors import ApplicationNotFoundError
from career.db.models import Application, ApplicationSource, ApplicationStatus, ApplicationStatusEvent, JobSnapshot
from career.db.repositories import ApplicationRepository
from career.jobs.models import Job
from career.workflows.errors import ApplicationApprovalRequiredError


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ApplicationService:
    """创建草稿与推进投递状态；不触达任何外部招聘平台。"""

    def __init__(
        self,
        repository: ApplicationRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock or _utc_now

    def create(
        self,
        job: Job,
        *,
        note: str = "",
        resume_confirmed_at: datetime | None = None,
    ) -> Application:
        """创建 draft 记录；同岗位重复由 Repository 抛 ApplicationDuplicateError。"""
        if not isinstance(job, Job):
            raise TypeError("job 必须是 career.jobs.models.Job")
        now = self._clock()
        application = Application(
            application_id=str(uuid4()),
            job=JobSnapshot.from_job(job),
            status=ApplicationStatus.DRAFT,
            source=ApplicationSource.MANUAL,
            resume_confirmed_at=resume_confirmed_at,
            note=note,
            created_at=now,
            updated_at=now,
        )
        return self._repository.create(application)

    def submit(self, application_id: str) -> Application:
        """已禁用普通直接提交：submitted 只能由人工审批的模拟投递执行流程写入。"""
        return self.transition(application_id, ApplicationStatus.SUBMITTED)

    def transition(
        self,
        application_id: str,
        to_status: ApplicationStatus,
        *,
        reason: str = "",
    ) -> Application:
        if not isinstance(to_status, ApplicationStatus):
            raise ValueError("to_status 必须是 ApplicationStatus")
        if to_status is ApplicationStatus.SUBMITTED:
            existing = self._repository.get(application_id)
            if existing is None:
                raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
            if existing.status is ApplicationStatus.SUBMITTED:
                return existing
            raise ApplicationApprovalRequiredError(
                "submitted 只能由经过人工审批的模拟投递执行流程写入；普通状态转换入口不能直接进入该状态。"
            )
        return self._repository.update_status(
            application_id,
            to_status,
            reason=reason,
            occurred_at=self._clock(),
        )

    def get(self, application_id: str, *, user_id: str = "local") -> Application | None:
        """A3 读取单条投递；不存在返回 None（路由映射 404）。"""
        return self._repository.get(application_id, user_id=user_id)

    def list_by_user(
        self,
        *,
        user_id: str = "local",
        status: ApplicationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Application]:
        """A3 列表查询；过滤、分页与排序由 Repository 定义。"""
        return self._repository.list_by_user(
            user_id=user_id, status=status, limit=limit, offset=offset
        )

    def list_status_events_for_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationStatusEvent]]:
        """批量读取多条投递的状态历史（一次仓储读取，供只读统计使用）。"""
        return self._repository.list_status_events_for_applications(
            application_ids, user_id=user_id
        )
