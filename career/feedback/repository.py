"""P6-B1 投递反馈仓储：内存实现与 MySQL 实现共用同一业务语义。

为什么单独一个模块而不是塞进 ``memory_repository.py``：反馈是 P6-B 新增的
独立持久化结构，与 A2 的投递/材料/收藏四张表没有共享逻辑；单独成文件便于审查，
也不会让人误以为它属于 A2 的状态机。

三条不变量（内存与 MySQL 必须一致）：

1. **反馈不改变投递状态**：本仓储没有、也不应该有更新 ``applications.status``
   的方法。要改状态只能走 ``ApplicationRepository.update_status``。
2. **反馈不写状态事件**：``application_status_events`` 只由状态机写入。
3. **反馈必须属于已存在的投递记录**：写入前检查归属，内存抛
   ``ApplicationNotFoundError``，MySQL 由外键与显式查询共同保证。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from uuid import uuid4

from career.db.errors import ApplicationNotFoundError, RepositoryError
from career.db.models import ApplicationStatus, to_utc
from career.feedback.models import (
    MAX_FEEDBACK_CONTENT_CHARS,
    ApplicationFeedback,
    FeedbackSource,
    FeedbackValidationError,
)


class FeedbackRepository(ABC):
    """投递反馈的最小存储接口：只追加与读取，不修改、不删除。"""

    @abstractmethod
    def add(self, feedback: ApplicationFeedback) -> ApplicationFeedback:
        """写入一条反馈；投递记录不存在时抛 ApplicationNotFoundError。"""

    @abstractmethod
    def list_by_application(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationFeedback]:
        """按发生时间升序返回该投递的全部反馈。"""

    def list_by_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationFeedback]]:
        """批量读取多条投递的反馈（默认兼容实现；内存/MySQL 覆写为单次读取）。"""
        unique_ids = list(dict.fromkeys(application_ids))
        return {
            application_id: self.list_by_application(
                application_id, user_id=user_id
            )
            for application_id in unique_ids
        }


def _normalize(feedback: ApplicationFeedback) -> ApplicationFeedback:
    """校验并归一为 UTC；内存与 MySQL 共用同一规则。"""
    if not isinstance(feedback, ApplicationFeedback):
        raise TypeError("feedback 必须是 ApplicationFeedback")
    value = ApplicationFeedback.model_validate(feedback.model_dump())
    if not value.content.strip():
        raise FeedbackValidationError("反馈内容不能为空；没有反馈时请不要创建记录。")
    if len(value.content) > MAX_FEEDBACK_CONTENT_CHARS:
        raise FeedbackValidationError(
            f"反馈内容超过 {MAX_FEEDBACK_CONTENT_CHARS} 字符上限。"
        )
    return value.model_copy(
        update={
            "occurred_at": to_utc(value.occurred_at),
            "created_at": to_utc(value.created_at),
        }
    )


class MemoryFeedbackRepository(FeedbackRepository):
    """与 A2 内存库共用同一个 ``MemoryDatabase``，从而与投递记录同源。"""

    def __init__(self, database) -> None:
        self._db = database

    def add(self, feedback: ApplicationFeedback) -> ApplicationFeedback:
        value = _normalize(feedback)
        with self._db.lock:
            application = self._db.applications.get(value.application_id)
            if application is None or application.user_id != value.user_id:
                raise ApplicationNotFoundError(
                    f"投递记录不存在：{value.application_id}"
                )
            if value.feedback_id in self._db.feedbacks:
                raise RepositoryError(f"反馈记录主键已存在：{value.feedback_id}")
            self._db.feedbacks[value.feedback_id] = value.model_copy(deep=True)
            return value.model_copy(deep=True)

    def list_by_application(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationFeedback]:
        with self._db.lock:
            application = self._db.applications.get(application_id)
            if application is None or application.user_id != user_id:
                return []
            rows = [
                item
                for item in self._db.feedbacks.values()
                if item.application_id == application_id and item.user_id == user_id
            ]
        # 同一时刻写入的多条反馈（Windows 时钟精度约 15ms，连续写入常得到相同的
        # datetime）必须保持写入顺序：dict 保序，这里只按发生时间稳定排序，
        # 与 MySQL 的 ORDER BY occurred_at, seq 一致。
        rows.sort(key=lambda item: item.occurred_at)
        return [item.model_copy(deep=True) for item in rows]

    def list_by_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationFeedback]]:
        """一次持锁读取全部所需反馈；排序与逐条读取保持完全一致。"""
        unique_ids = list(dict.fromkeys(application_ids))
        result: dict[str, list[ApplicationFeedback]] = {
            application_id: [] for application_id in unique_ids
        }
        if not unique_ids:
            return result
        with self._db.lock:
            owned = {
                application_id
                for application_id in unique_ids
                if (
                    (application := self._db.applications.get(application_id))
                    is not None
                    and application.user_id == user_id
                )
            }
            rows = [
                item
                for item in self._db.feedbacks.values()
                if item.application_id in owned and item.user_id == user_id
            ]
        grouped: dict[str, list[ApplicationFeedback]] = {
            application_id: [] for application_id in unique_ids
        }
        for item in rows:
            grouped[item.application_id].append(item)
        for application_id in unique_ids:
            if application_id not in owned:
                continue
            grouped[application_id].sort(key=lambda item: item.occurred_at)
            result[application_id] = [
                item.model_copy(deep=True) for item in grouped[application_id]
            ]
        return result


def _db_time(value: datetime) -> datetime:
    """MySQL DATETIME(6) 存 UTC 的 naive 值。"""
    return to_utc(value).replace(tzinfo=None)


def _utc_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


_FEEDBACK_COLUMNS = (
    "feedback_id, application_id, user_id, source, content, "
    "related_status, occurred_at, created_at"
)


def _row_to_feedback(row: dict) -> ApplicationFeedback:
    related = row.get("related_status")
    return ApplicationFeedback(
        feedback_id=row["feedback_id"],
        application_id=row["application_id"],
        user_id=row["user_id"],
        source=FeedbackSource(row["source"]),
        content=row["content"],
        related_status=ApplicationStatus(related) if related else None,
        occurred_at=_utc_time(row["occurred_at"]),
        created_at=_utc_time(row["created_at"]),
    )


class MySQLFeedbackRepository(FeedbackRepository):
    """每次操作一个 A2 MySQLDatabase 事务；失败整体回滚，不静默降级。"""

    def __init__(self, database) -> None:
        self._db = database

    def add(self, feedback: ApplicationFeedback) -> ApplicationFeedback:
        value = _normalize(feedback)
        with self._db.transaction() as cursor:
            cursor.execute(
                "SELECT application_id FROM applications "
                "WHERE application_id = %s AND user_id = %s",
                (value.application_id, value.user_id),
            )
            if cursor.fetchone() is None:
                raise ApplicationNotFoundError(
                    f"投递记录不存在：{value.application_id}"
                )
            cursor.execute(
                "INSERT INTO application_feedback "
                "(feedback_id, application_id, user_id, source, content, "
                "related_status, occurred_at, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    value.feedback_id,
                    value.application_id,
                    value.user_id,
                    value.source.value,
                    value.content,
                    (
                        value.related_status.value
                        if value.related_status is not None
                        else None
                    ),
                    _db_time(value.occurred_at),
                    _db_time(value.created_at),
                ),
            )
        return value

    def list_by_application(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationFeedback]:
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_FEEDBACK_COLUMNS} FROM application_feedback "
                "WHERE application_id = %s AND user_id = %s "
                "ORDER BY occurred_at ASC, seq ASC",
                (application_id, user_id),
            )
            return [_row_to_feedback(row) for row in cursor.fetchall()]

    def list_by_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationFeedback]]:
        """单条 IN 查询批量读取反馈，避免每条投递一次往返。"""
        unique_ids = list(dict.fromkeys(application_ids))
        result: dict[str, list[ApplicationFeedback]] = {
            application_id: [] for application_id in unique_ids
        }
        if not unique_ids:
            return result
        placeholders = ", ".join(["%s"] * len(unique_ids))
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_FEEDBACK_COLUMNS} FROM application_feedback "
                f"WHERE user_id = %s AND application_id IN ({placeholders}) "
                "ORDER BY application_id ASC, occurred_at ASC, seq ASC",
                [user_id, *unique_ids],
            )
            for row in cursor.fetchall():
                result[row["application_id"]].append(_row_to_feedback(row))
        return result


def build_feedback_id() -> str:
    """反馈主键：与投递记录一样用 UUID 字符串。"""
    return str(uuid4())


__all__ = [
    "FeedbackRepository",
    "MemoryFeedbackRepository",
    "MySQLFeedbackRepository",
    "build_feedback_id",
]
