"""日程仓储抽象与内存实现。

Repository 只负责保存和取回 ``ScheduleItem``，不做冲突或空闲计算。
内存实现用深拷贝隔离调用方与库内对象，避免外部原地修改绕过更新语义。
"""
from abc import ABC, abstractmethod
import threading

from career.schedule.models import (
    ScheduleConflictError,
    ScheduleItem,
)


class ScheduleRepository(ABC):
    """日程存储的最小接口，供服务层隔离具体存储实现。"""

    @abstractmethod
    def create(self, item: ScheduleItem) -> ScheduleItem:
        """新增日程；同一 item_id 已存在时抛出 ScheduleConflictError，拒绝覆盖。"""

    @abstractmethod
    def update(self, item: ScheduleItem) -> ScheduleItem:
        """按 item_id 整体替换已有日程；不存在时抛出 KeyError。"""

    @abstractmethod
    def delete(self, item_id: str) -> bool:
        """删除日程并返回是否确实删除了已有记录。"""

    @abstractmethod
    def get(self, item_id: str) -> ScheduleItem | None:
        """按 item_id 读取日程；不存在时返回 None。"""

    @abstractmethod
    def list_all(self) -> list[ScheduleItem]:
        """返回全部日程的副本，保持实现自身的稳定顺序。"""


class MemoryScheduleRepository(ScheduleRepository):
    """进程内字典存储；不持久化，不提供并发事务语义。"""

    def __init__(self) -> None:
        self._items: dict[str, ScheduleItem] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _copy(item: ScheduleItem) -> ScheduleItem:
        return item.model_copy(deep=True)

    def create(self, item: ScheduleItem) -> ScheduleItem:
        with self._lock:
            if item.item_id in self._items:
                raise ScheduleConflictError(f"日程已存在：{item.item_id}")
            self._items[item.item_id] = self._copy(item)
            return self._copy(item)

    def update(self, item: ScheduleItem) -> ScheduleItem:
        with self._lock:
            if item.item_id not in self._items:
                raise KeyError(f"日程不存在：{item.item_id}")
            self._items[item.item_id] = self._copy(item)
            return self._copy(item)

    def delete(self, item_id: str) -> bool:
        with self._lock:
            return self._items.pop(item_id, None) is not None

    def get(self, item_id: str) -> ScheduleItem | None:
        with self._lock:
            item = self._items.get(item_id)
            return None if item is None else self._copy(item)

    def list_all(self) -> list[ScheduleItem]:
        with self._lock:
            return [self._copy(item) for item in self._items.values()]


def build_schedule_repository(*, storage_backend: str | None = None, mysql_config=None) -> ScheduleRepository:
    """按 I2 的 CAREERFLOW_STORAGE_BACKEND / MySQLConfig 装配；失败不静默降级。"""
    from career.business_services import (
        _current_settings,
        _normalize_storage_backend,
        mysql_config_from_settings,
    )
    from career.db.session import MySQLDatabase

    raw = (
        _current_settings().careerflow_storage_backend
        if storage_backend is None
        else storage_backend
    )
    backend = _normalize_storage_backend(raw)
    if backend == "memory":
        return MemoryScheduleRepository()
    if mysql_config is None:
        mysql_config = mysql_config_from_settings(_current_settings())
    from career.schedule.mysql_repository import MySQLScheduleRepository

    return MySQLScheduleRepository(MySQLDatabase(mysql_config))
