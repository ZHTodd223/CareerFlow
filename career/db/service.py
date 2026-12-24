"""A2 应用服务：ApplicationService 与 A3 可信材料写入口 MaterialRecordService。

材料服务只按 material_id 读写服务端记录；请求体不能提供完整 MaterialRecord，
因此 A1 的确认前检查始终作用于数据库/服务端内存里的可信版本。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from career.db.errors import ApplicationNotFoundError, MaterialNotFoundError, RepositoryError
from career.db.models import (
    Application,
    ApplicationSource,
    ApplicationStatus,
    ApplicationStatusEvent,
    JobSnapshot,
    StoredMaterial,
)
from career.db.repositories import (
    ApplicationRepository,
    MaterialRepository,
    ensure_material_expected_state,
)
from career.jobs.models import Job
from career.materials.models import MaterialRecord, MaterialType
from career.materials.service import MaterialService
from career.schemas import ConfirmedResume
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


class MaterialRecordService:
    """服务端材料记录管理；A3 的材料生成/编辑/确认只通过本服务操作。"""

    def __init__(
        self,
        material_repository: MaterialRepository,
        application_repository: ApplicationRepository,
        *,
        material_service: MaterialService | None = None,
    ) -> None:
        self._materials = material_repository
        self._applications = application_repository
        self._material_service = material_service or MaterialService()

    def generate(
        self,
        application_id: str,
        resume: ConfirmedResume,
        job: Job,
        material_type: MaterialType,
        *,
        consented: bool = False,
    ) -> StoredMaterial:
        """在已存在投递记录下生成材料草稿并保存为新的服务端工作区。"""
        application = self._applications.get(application_id)
        if application is None:
            raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
        if isinstance(job, Job) and JobSnapshot.from_job(job) != application.job:
            raise RepositoryError("材料岗位与所属投递记录的岗位快照不一致")
        record = self._material_service.generate(
            resume, job, material_type, consented=consented
        )
        return self._materials.save(record, application_id=application_id)

    def get(self, material_id: str) -> StoredMaterial | None:
        return self._materials.get(material_id)

    def list_by_application(self, application_id: str) -> list[StoredMaterial]:
        return self._materials.list_by_application(application_id)

    def update_draft(
        self,
        material_id: str,
        content: str,
        *,
        resume: ConfirmedResume,
        expected_revision: int,
        expected_confirmed_at: datetime | None,
    ) -> StoredMaterial:
        stored = self._require(material_id)
        ensure_material_expected_state(
            stored,
            expected_revision=expected_revision,
            expected_confirmed_at=expected_confirmed_at,
        )
        updated = self._material_service.update_draft(
            stored, content, resume=resume
        )
        if not isinstance(updated, StoredMaterial):
            raise RepositoryError("材料服务返回了缺少服务端身份的记录，未保存")
        return self._materials.update_checked(
            updated,
            expected_revision=expected_revision,
            expected_confirmed_at=expected_confirmed_at,
        )

    def confirm(
        self,
        material_id: str,
        *,
        acknowledged: bool = False,
        expected_revision: int,
        expected_confirmed_at: datetime | None,
    ) -> StoredMaterial:
        stored = self._require(material_id)
        ensure_material_expected_state(
            stored,
            expected_revision=expected_revision,
            expected_confirmed_at=expected_confirmed_at,
            idempotent_confirmed=True,
        )
        updated = self._material_service.confirm(stored, acknowledged=acknowledged)
        if not isinstance(updated, StoredMaterial):
            raise RepositoryError("材料服务返回了缺少服务端身份的记录，未保存")
        return self._materials.update_checked(
            updated,
            expected_revision=expected_revision,
            expected_confirmed_at=expected_confirmed_at,
            idempotent_confirmed=True,
        )

    def _require(self, material_id: str) -> StoredMaterial:
        stored = self._materials.get(material_id)
        if stored is None:
            raise MaterialNotFoundError(f"材料记录不存在：{material_id}")
        return stored


__all__ = ["ApplicationService", "MaterialRecordService"]
