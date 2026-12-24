"""A2 内存 Repository：与 MySQL 实现共用状态机、唯一约束和 UTC 语义。

共享 ``MemoryDatabase`` 时材料/收藏的外键与投递记录真实关联；只传一个仓库时它
自带一个独立数据库。所有存取都做深拷贝，避免调用方原地修改绕过保存。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from career.db.errors import (
    ApplicationDuplicateError,
    ApplicationNotFoundError,
    ApplicationTransitionError,
    MaterialNotFoundError,
    RepositoryError,
)
from career.db.models import (
    Application,
    ApplicationSource,
    ApplicationStatus,
    ApplicationStatusEvent,
    JobFavorite,
    StoredMaterial,
    parse_job_identity,
    to_utc,
    validate_list_args,
)
from career.db.repositories import (
    ApplicationRepository,
    FavoriteRepository,
    MaterialRepository,
    ensure_material_expected_state,
)
from career.materials.models import MaterialRecord

ALLOWED_TRANSITIONS: dict[ApplicationStatus, frozenset[ApplicationStatus]] = {
    ApplicationStatus.DRAFT: frozenset({ApplicationStatus.SUBMITTED, ApplicationStatus.CANCELLED}),
    ApplicationStatus.SUBMITTED: frozenset(
        {ApplicationStatus.INTERVIEWING, ApplicationStatus.REJECTED, ApplicationStatus.CANCELLED}
    ),
    ApplicationStatus.INTERVIEWING: frozenset(
        {ApplicationStatus.OFFERED, ApplicationStatus.REJECTED, ApplicationStatus.CANCELLED}
    ),
    ApplicationStatus.OFFERED: frozenset(),
    ApplicationStatus.REJECTED: frozenset(),
    ApplicationStatus.CANCELLED: frozenset(),
}

class MemoryDatabase:
    """A2 内存库；多个 Repository 共用同一实例即可模拟同一关系库。"""

    def __init__(self) -> None:
        self.lock = RLock()
        self.applications: dict[str, Application] = {}
        self.application_jobs: dict[tuple[str, str, str], str] = {}
        self.status_events: dict[str, list[ApplicationStatusEvent]] = defaultdict(list)
        # P6-B1 投递反馈：与 applications 同库同锁，但不参与状态机。
        self.feedbacks: dict[str, object] = {}
        self.materials: dict[str, StoredMaterial] = {}
        self.favorites: dict[tuple[str, str, str], JobFavorite] = {}
        # L4-C 正式审批任务/模拟回执与 applications/materials 同属一个内存业务库。
        # 类型由 approval_repository 的模型约束，这里只提供共享容器与同一把锁。
        self.application_approval_tasks = {}
        self.application_approval_receipts = {}


def _normalize_application(application: Application) -> Application:
    if not isinstance(application, Application):
        raise TypeError("application 必须是 Application")
    normalized = Application.model_validate(application.model_dump())
    return normalized.model_copy(
        update={
            "created_at": to_utc(normalized.created_at),
            "updated_at": to_utc(normalized.updated_at),
            "resume_confirmed_at": (
                to_utc(normalized.resume_confirmed_at)
                if normalized.resume_confirmed_at is not None
                else None
            ),
        }
    )


def _record_from_stored(material: StoredMaterial) -> MaterialRecord:
    """只取 A1 字段，避免把 A2 元数据写进 record_json。"""
    return MaterialRecord.model_validate(
        material.model_dump(include=set(MaterialRecord.model_fields))
    )


def _stored_from_record(
    record: MaterialRecord,
    *,
    material_id: str,
    application_id: str,
    created_at: datetime,
    updated_at: datetime,
) -> StoredMaterial:
    return StoredMaterial(
        **record.model_dump(),
        material_id=material_id,
        application_id=application_id,
        created_at=to_utc(created_at),
        updated_at=to_utc(updated_at),
    )


class MemoryApplicationRepository(ApplicationRepository):
    def __init__(self, database: MemoryDatabase | None = None) -> None:
        self._db = database if database is not None else MemoryDatabase()

    @property
    def _lock(self) -> RLock:
        return self._db.lock

    def create(self, application: Application) -> Application:
        stored = _normalize_application(application)
        job_key = (
            stored.user_id,
            stored.job.source,
            stored.job.source_job_id,
        )
        with self._lock:
            if stored.application_id in self._db.applications:
                raise RepositoryError(f"投递记录主键已存在：{stored.application_id}")
            if job_key in self._db.application_jobs:
                raise ApplicationDuplicateError("同一用户已经为该岗位创建过投递记录")
            self._db.applications[stored.application_id] = stored.model_copy(deep=True)
            self._db.application_jobs[job_key] = stored.application_id
        return stored.model_copy(deep=True)

    def get(self, application_id: str, *, user_id: str = "local") -> Application | None:
        with self._lock:
            stored = self._db.applications.get(application_id)
            if stored is None or stored.user_id != user_id:
                return None
            return stored.model_copy(deep=True)

    def list_by_user(
        self,
        *,
        user_id: str = "local",
        status: ApplicationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Application]:
        validate_list_args(limit, offset)
        if status is not None and not isinstance(status, ApplicationStatus):
            raise ValueError("status 必须是 ApplicationStatus 或 None")
        with self._lock:
            rows = [
                item
                for item in self._db.applications.values()
                if item.user_id == user_id and (status is None or item.status is status)
            ]
        rows.sort(key=lambda item: item.application_id)
        rows.sort(key=lambda item: item.updated_at, reverse=True)
        return [item.model_copy(deep=True) for item in rows[offset : offset + limit]]

    def update_status(
        self,
        application_id: str,
        to_status: ApplicationStatus,
        *,
        reason: str = "",
        occurred_at: datetime,
    ) -> Application:
        if not isinstance(to_status, ApplicationStatus):
            raise ValueError("to_status 必须是 ApplicationStatus")
        occurred_utc = to_utc(occurred_at)
        with self._lock:
            current = self._db.applications.get(application_id)
            if current is None:
                raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
            if current.status is to_status:
                return current.model_copy(deep=True)
            if to_status not in ALLOWED_TRANSITIONS[current.status]:
                raise ApplicationTransitionError(
                    f"不允许从 {current.status.value} 转换到 {to_status.value}"
                )
            # 事件先构造并校验，校验失败时不改变任何现有记录。
            event = ApplicationStatusEvent(
                application_id=application_id,
                from_status=current.status,
                to_status=to_status,
                reason=reason,
                occurred_at=occurred_utc,
            )
            updated = Application.model_validate(
                {**current.model_dump(), "status": to_status, "updated_at": occurred_utc}
            )
            self._db.applications[application_id] = updated
            self._db.status_events[application_id].append(event.model_copy(deep=True))
            return updated.model_copy(deep=True)

    def find_by_job(self, job_identity: str, *, user_id: str = "local") -> Application | None:
        source, source_job_id = parse_job_identity(job_identity)
        with self._lock:
            application_id = self._db.application_jobs.get((user_id, source, source_job_id))
            if application_id is None:
                return None
            return self._db.applications[application_id].model_copy(deep=True)

    def list_status_events(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationStatusEvent]:
        """按发生时间升序返回状态历史；记录不存在或不属于该用户时返回空列表。"""
        with self._lock:
            application = self._db.applications.get(application_id)
            if application is None or application.user_id != user_id:
                return []
            events = [
                event.model_copy(deep=True)
                for event in self._db.status_events.get(application_id, [])
            ]
        # 只按发生时间稳定排序：同一时刻的多条事件保持写入顺序，与 MySQL 的
        # ORDER BY occurred_at, event_id 一致（内存里没有 event_id，用插入顺序代替）。
        events.sort(key=lambda event: event.occurred_at)
        return events

    def list_status_events_for_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationStatusEvent]]:
        """一次持锁读取多条投递的状态历史，避免逐条读取造成 N+1。"""
        unique_ids = list(dict.fromkeys(application_ids))
        result: dict[str, list[ApplicationStatusEvent]] = {
            application_id: [] for application_id in unique_ids
        }
        if not unique_ids:
            return result
        with self._lock:
            for application_id in unique_ids:
                application = self._db.applications.get(application_id)
                if application is None or application.user_id != user_id:
                    continue
                events = [
                    event.model_copy(deep=True)
                    for event in self._db.status_events.get(application_id, [])
                ]
                events.sort(key=lambda event: event.occurred_at)
                result[application_id] = events
        return result

    # 仅测试/内部诊断可读事件；与 list_status_events 同一份数据。
    def _events_for(self, application_id: str) -> list[ApplicationStatusEvent]:
        return self.list_status_events(application_id)


class MemoryMaterialRepository(MaterialRepository):
    def __init__(self, database: MemoryDatabase | None = None) -> None:
        self._db = database if database is not None else MemoryDatabase()

    def _check_application_job(self, application_id: str, job_identity: str) -> Application:
        application = self._db.applications.get(application_id)
        if application is None:
            raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
        if application.job.identity != job_identity:
            raise RepositoryError("材料岗位与所属投递记录的岗位不一致")
        return application

    def _update_locked(
        self,
        stored: StoredMaterial,
        application_id: str,
        *,
        now: datetime,
        expected: tuple[int, datetime | None, bool] | None = None,
    ) -> StoredMaterial:
        if stored.application_id != application_id:
            raise RepositoryError("材料记录不得重新绑定到其他投递记录")
        existing = self._db.materials.get(stored.material_id)
        if existing is None:
            raise MaterialNotFoundError(f"材料记录不存在：{stored.material_id}")
        if existing.application_id != application_id:
            raise RepositoryError("材料记录不得重新绑定到其他投递记录")
        if expected is not None:
            expected_revision, expected_confirmed_at, idempotent_confirmed = expected
            if ensure_material_expected_state(
                existing,
                expected_revision=expected_revision,
                expected_confirmed_at=expected_confirmed_at,
                idempotent_confirmed=idempotent_confirmed,
            ):
                return existing.model_copy(deep=True)
        self._check_application_job(application_id, stored.job_identity)
        record = _record_from_stored(stored)
        updated = _stored_from_record(
            record,
            material_id=existing.material_id,
            application_id=existing.application_id,
            created_at=existing.created_at,
            updated_at=now,
        )
        self._db.materials[updated.material_id] = updated
        return updated.model_copy(deep=True)

    def save(self, material: MaterialRecord, *, application_id: str) -> StoredMaterial:
        if not isinstance(material, MaterialRecord):
            raise TypeError("material 必须是 MaterialRecord")
        now = datetime.now(timezone.utc)
        with self._db.lock:
            if isinstance(material, StoredMaterial):
                stored = StoredMaterial.model_validate(material.model_dump())
                return self._update_locked(stored, application_id, now=now)

            record = MaterialRecord.model_validate(material.model_dump())
            self._check_application_job(application_id, record.job_identity)
            stored = _stored_from_record(
                record,
                material_id=str(uuid4()),
                application_id=application_id,
                created_at=now,
                updated_at=now,
            )
            self._db.materials[stored.material_id] = stored
            return stored.model_copy(deep=True)

    def update_checked(
        self,
        material: StoredMaterial,
        *,
        expected_revision: int,
        expected_confirmed_at: datetime | None,
        idempotent_confirmed: bool = False,
    ) -> StoredMaterial:
        if not isinstance(material, StoredMaterial):
            raise TypeError("material 必须是 StoredMaterial")
        stored = StoredMaterial.model_validate(material.model_dump())
        now = datetime.now(timezone.utc)
        with self._db.lock:
            return self._update_locked(
                stored,
                stored.application_id,
                now=now,
                expected=(expected_revision, expected_confirmed_at, idempotent_confirmed),
            )

    def get(self, material_id: str) -> StoredMaterial | None:
        with self._db.lock:
            stored = self._db.materials.get(material_id)
            return stored.model_copy(deep=True) if stored is not None else None

    def list_by_application(self, application_id: str) -> list[StoredMaterial]:
        with self._db.lock:
            rows = [
                item
                for item in self._db.materials.values()
                if item.application_id == application_id
            ]
        rows.sort(key=lambda item: item.material_id)
        rows.sort(key=lambda item: item.updated_at, reverse=True)
        return [item.model_copy(deep=True) for item in rows]


class MemoryFavoriteRepository(FavoriteRepository):
    def __init__(self, database: MemoryDatabase | None = None) -> None:
        self._db = database if database is not None else MemoryDatabase()

    @staticmethod
    def _normalize(favorite: JobFavorite) -> JobFavorite:
        if not isinstance(favorite, JobFavorite):
            raise TypeError("favorite 必须是 JobFavorite")
        value = JobFavorite.model_validate(favorite.model_dump())
        return value.model_copy(update={"created_at": to_utc(value.created_at)})

    def add(self, favorite: JobFavorite) -> JobFavorite:
        value = self._normalize(favorite)
        key = (value.user_id, value.job.source, value.job.source_job_id)
        with self._db.lock:
            existing = self._db.favorites.get(key)
            if existing is not None:
                return existing.model_copy(deep=True)
            self._db.favorites[key] = value.model_copy(deep=True)
            return value.model_copy(deep=True)

    def get(self, job_identity: str, *, user_id: str = "local") -> JobFavorite | None:
        source, source_job_id = parse_job_identity(job_identity)
        with self._db.lock:
            existing = self._db.favorites.get((user_id, source, source_job_id))
            return existing.model_copy(deep=True) if existing is not None else None

    def remove(self, job_identity: str, *, user_id: str = "local") -> bool:
        source, source_job_id = parse_job_identity(job_identity)
        with self._db.lock:
            return self._db.favorites.pop((user_id, source, source_job_id), None) is not None

    def list_by_user(self, *, user_id: str = "local", limit: int = 50) -> list[JobFavorite]:
        validate_list_args(limit)
        with self._db.lock:
            rows = [item for item in self._db.favorites.values() if item.user_id == user_id]
        rows.sort(key=lambda item: (item.job.source, item.job.source_job_id))
        rows.sort(key=lambda item: item.created_at, reverse=True)
        return [item.model_copy(deep=True) for item in rows[:limit]]


__all__ = [
    "ALLOWED_TRANSITIONS",
    "MemoryApplicationRepository",
    "MemoryDatabase",
    "MemoryFavoriteRepository",
    "MemoryMaterialRepository",
]
