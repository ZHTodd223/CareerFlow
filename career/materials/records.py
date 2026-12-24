"""材料记录只按 material_id 读取和更新服务端可信版本。"""
from __future__ import annotations

from datetime import datetime

from career.db.errors import ApplicationNotFoundError, MaterialNotFoundError, RepositoryError
from career.db.models import JobSnapshot, StoredMaterial
from career.db.repositories import ApplicationRepository, MaterialRepository, ensure_material_expected_state
from career.jobs.models import Job
from career.materials.models import MaterialType
from career.materials.service import MaterialService
from career.schemas import ConfirmedResume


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
