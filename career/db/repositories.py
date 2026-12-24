"""A2 Repository 抽象接口：返回值一律是领域模型，不暴露数据库行。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from career.db.errors import MaterialConflictError
from career.db.models import (
    Application,
    ApplicationStatus,
    ApplicationStatusEvent,
    JobFavorite,
    StoredMaterial,
    to_utc,
)
from career.materials.models import MaterialRecord, confirmed_matches_draft


class ApplicationRepository(ABC):
    @abstractmethod
    def create(self, application: Application) -> Application: ...

    @abstractmethod
    def get(self, application_id: str, *, user_id: str = "local") -> Application | None: ...

    @abstractmethod
    def list_by_user(
        self,
        *,
        user_id: str = "local",
        status: ApplicationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Application]: ...

    @abstractmethod
    def update_status(
        self,
        application_id: str,
        to_status: ApplicationStatus,
        *,
        reason: str = "",
        occurred_at: datetime,
    ) -> Application:
        """原子更新状态并写事件；非法转换抛 ApplicationTransitionError。"""

    @abstractmethod
    def find_by_job(self, job_identity: str, *, user_id: str = "local") -> Application | None: ...

    @abstractmethod
    def list_status_events(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationStatusEvent]:
        """按发生时间升序读取状态历史（只读）。

        P6-B1 新增的读取入口：反馈页面需要展示"状态变化时间及原因"。
        它只读 ``application_status_events``，不新增写入路径 —— 状态事件仍只由
        ``update_status`` 与正式模拟投递审批事务写入。记录不存在或不属于该用户时
        返回空列表，由调用方区分"没有历史"与"记录不存在"。
        """

    def list_status_events_for_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationStatusEvent]]:
        """批量读取多条投递的状态历史（默认兼容实现；内存/MySQL 覆写为单次读取）。"""
        unique_ids = list(dict.fromkeys(application_ids))
        return {
            application_id: self.list_status_events(
                application_id, user_id=user_id
            )
            for application_id in unique_ids
        }


def material_confirmation_state(material: MaterialRecord) -> datetime | None:
    """把确认状态归一为快照确认时间；未确认返回 None。"""
    if material.confirmed is None:
        return None
    return to_utc(material.confirmed.confirmed_at)


def ensure_material_expected_state(
    material: MaterialRecord,
    *,
    expected_revision: int,
    expected_confirmed_at: datetime | None,
    idempotent_confirmed: bool = False,
) -> bool:
    """在锁内校验调用方看到的版本与确认状态。

    返回 True 表示当前已存在与草稿一致的确认快照，重复确认可直接返回该快照。
    版本或确认状态不一致时抛出 MaterialConflictError。
    """
    if material.revision != expected_revision:
        raise MaterialConflictError("材料版本已更新，请重新加载后再操作。")
    if idempotent_confirmed and confirmed_matches_draft(material):
        return True
    expected = to_utc(expected_confirmed_at) if expected_confirmed_at is not None else None
    if material_confirmation_state(material) != expected:
        raise MaterialConflictError("材料确认状态已变化，请重新加载后再操作。")
    return False


class MaterialRepository(ABC):
    @abstractmethod
    def save(self, material: MaterialRecord, *, application_id: str) -> StoredMaterial:
        """新建工作区（普通 MaterialRecord）或更新已有 StoredMaterial。"""

    @abstractmethod
    def update_checked(
        self,
        material: StoredMaterial,
        *,
        expected_revision: int,
        expected_confirmed_at: datetime | None,
        idempotent_confirmed: bool = False,
    ) -> StoredMaterial:
        """在锁/行锁内比较版本与确认状态后更新已有记录；过期则抛 MaterialConflictError。"""

    @abstractmethod
    def get(self, material_id: str) -> StoredMaterial | None: ...

    @abstractmethod
    def list_by_application(self, application_id: str) -> list[StoredMaterial]: ...


class FavoriteRepository(ABC):
    @abstractmethod
    def add(self, favorite: JobFavorite) -> JobFavorite: ...

    @abstractmethod
    def get(self, job_identity: str, *, user_id: str = "local") -> JobFavorite | None: ...

    @abstractmethod
    def remove(self, job_identity: str, *, user_id: str = "local") -> bool: ...

    @abstractmethod
    def list_by_user(self, *, user_id: str = "local", limit: int = 50) -> list[JobFavorite]: ...


__all__ = [
    "ApplicationRepository",
    "FavoriteRepository",
    "MaterialRepository",
    "ensure_material_expected_state",
    "material_confirmation_state",
]
