"""课程表草稿与已确认课程表的仓储。

MySQL 实现把草稿、课程表、课程归属映射与正式日程放在同一个事务里；所有写事务
先获取既有的 schedule_write_locks 单行锁，再重新读取日程做校验与冲突检测。
内存实现复用 MemoryScheduleRepository 的锁内批量替换，供离线测试使用。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import threading
import uuid
from typing import Any

import pymysql

from career.db.schedule_lock import acquire_schedule_write_lock
from career.db.session import MySQLDatabase
from career.schedule.conflict import detect_conflicts
from career.schedule.course_models import (
    CourseConfirmationRequiredError,
    CourseDraft,
    CourseDraftExpiredError,
    CourseDraftStatus,
    CourseError,
    CourseNotFoundError,
    CourseReplacementRequiredError,
    CourseRevisionConflictError,
    CourseTable,
)
from career.schedule.models import ScheduleError, ScheduleItem
from career.schedule.mysql_repository import (
    _SCHEDULE_COLUMNS,
    _db_time,
    _insert_schedule,
    _row_to_item,
)
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService


@dataclass(frozen=True)
class OwnedCourseSchedule:
    item: ScheduleItem
    entry_id: str
    occurrence_date: date


def _dump(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_obj(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        return json.loads(value)
    return value


def _draft_from_row(row: dict[str, Any]) -> CourseDraft:
    payload = _json_obj(row["draft_json"])
    return CourseDraft.model_validate(payload)


def _table_from_row(row: dict[str, Any]) -> CourseTable:
    payload = _json_obj(row["table_json"])
    table = CourseTable.model_validate(payload)
    return table.model_copy(
        update={
            "revision": int(row["revision"]),
            "schedule_item_count": int(row.get("schedule_item_count") or 0),
            "created_at": row["created_at"].replace(tzinfo=timezone.utc),
            "updated_at": row["updated_at"].replace(tzinfo=timezone.utc),
        }
    )


class MemoryCourseStore:
    backend = "memory"

    def __init__(self, schedules: MemoryScheduleRepository) -> None:
        self._schedules = schedules
        self._drafts: dict[str, CourseDraft] = {}
        self._tables: dict[str, CourseTable] = {}
        self._owned: dict[str, list[OwnedCourseSchedule]] = {}
        self._lock = threading.RLock()

    def add_draft(self, draft: CourseDraft) -> CourseDraft:
        with self._lock:
            if draft.draft_id in self._drafts:
                raise CourseRevisionConflictError("课程导入草稿标识已存在")
            self._drafts[draft.draft_id] = draft.model_copy(deep=True)
            return draft.model_copy(deep=True)

    def get_draft(self, draft_id: str) -> CourseDraft | None:
        with self._lock:
            draft = self._drafts.get(draft_id)
            return None if draft is None else draft.model_copy(deep=True)

    def update_draft(self, draft: CourseDraft, *, expected_revision: int) -> CourseDraft:
        with self._lock:
            current = self._drafts.get(draft.draft_id)
            if current is None:
                raise CourseNotFoundError("课程导入草稿不存在")
            if current.status is not CourseDraftStatus.ACTIVE:
                raise CourseRevisionConflictError("当前草稿状态不可修改，请重新开始导入")
            if current.revision != expected_revision:
                raise CourseRevisionConflictError("草稿已被更新，请刷新后重新核验")
            saved = draft.model_copy(deep=True)
            saved.revision = expected_revision + 1
            self._drafts[draft.draft_id] = saved
            return saved.model_copy(deep=True)

    def cancel_draft(self, draft_id: str, *, expected_revision: int) -> CourseDraft:
        with self._lock:
            current = self._drafts.get(draft_id)
            if current is None:
                raise CourseNotFoundError("课程导入草稿不存在")
            if current.status is CourseDraftStatus.CANCELLED:
                return current.model_copy(deep=True)
            if current.status is CourseDraftStatus.CONFIRMED:
                raise CourseRevisionConflictError("已确认的课程表不能取消，请使用移除课程表")
            if current.revision != expected_revision:
                raise CourseRevisionConflictError("草稿已被更新，请刷新后重新操作")
            current.status = CourseDraftStatus.CANCELLED
            current.updated_at = datetime.now(timezone.utc)
            current.validation_errors = []
            return current.model_copy(deep=True)

    def confirm_draft(
        self,
        draft_id: str,
        *,
        expected_revision: int,
        normalized_draft: CourseDraft,
        table: CourseTable,
        schedules: list[OwnedCourseSchedule],
        now: datetime,
    ) -> tuple[CourseTable, bool]:
        with self._lock:
            with self._schedules._lock:
                current = self._drafts.get(draft_id)
                if current is None:
                    raise CourseNotFoundError("课程导入草稿不存在")
                if current.status is CourseDraftStatus.CONFIRMED:
                    if current.revision != expected_revision:
                        raise CourseRevisionConflictError("草稿已确认，确认版本不一致")
                    existing = self._tables.get(current.confirmed_table_id or "")
                    if existing is None:
                        raise CourseNotFoundError("已确认的课程表已被移除，不能重复恢复")
                    # 旧版本草稿没有 confirmed_table_revision；仅在课程表从未被替换（revision=1）时
                    # 按原始确认幂等返回，revision>1 时不能猜测它属于哪个新版本。
                    if current.confirmed_table_revision is None:
                        confirmed_revision = 1 if existing.revision == 1 else None
                    else:
                        confirmed_revision = current.confirmed_table_revision
                    if confirmed_revision is None or existing.revision != confirmed_revision:
                        raise CourseRevisionConflictError("该草稿确认的课程表版本已被后续替换，不能重复确认新版本；请刷新查看当前课程表。")
                    return existing.model_copy(deep=True), False
                if current.status is CourseDraftStatus.CANCELLED:
                    raise CourseError("已取消的导入不能确认，请重新开始导入")
                if current.is_expired(now):
                    raise CourseDraftExpiredError("导入草稿已过期，请重新导入课程表")
                if current.revision != expected_revision:
                    raise CourseRevisionConflictError("草稿已被更新，请刷新后重新核验")
                old_items = self._owned.get(table.table_id, []) if current.replace_table_id else []
                if current.replace_table_id:
                    existing = self._tables.get(current.replace_table_id)
                    if existing is None:
                        raise CourseNotFoundError("待替换的课程表已不存在，请重新开始导入")
                    if current.base_table_revision != existing.revision:
                        raise CourseRevisionConflictError("现行课程表已发生变化，请重新开始导入")
                elif self._tables:
                    raise CourseReplacementRequiredError("已有课程表，请明确选择替换课程表")
                new_items = [entry.item for entry in schedules]
                try:
                    ScheduleService._validate_stored_state([
                        *self._schedules.list_all(), *new_items
                    ])
                    detect_conflicts([*self._schedules.list_all(), *new_items], buffer_minutes=0)
                except ScheduleError as exc:
                    raise CourseError(f"课程时间与现有日程无法统一校验：{exc}") from exc
                self._schedules.replace_owned_schedules(
                    {entry.item.item_id for entry in old_items}, new_items
                )
                saved_table = table.model_copy(deep=True)
                saved_table.schedule_item_count = len(new_items)
                self._tables[saved_table.table_id] = saved_table
                self._owned[saved_table.table_id] = [entry for entry in schedules]
                confirmed = normalized_draft.model_copy(deep=True)
                confirmed.status = CourseDraftStatus.CONFIRMED
                confirmed.confirmed_table_id = saved_table.table_id
                confirmed.confirmed_table_revision = saved_table.revision
                confirmed.validation_errors = []
                confirmed.updated_at = now
                self._drafts[draft_id] = confirmed
                return saved_table.model_copy(deep=True), True

    def get_table(self) -> CourseTable | None:
        with self._lock:
            if not self._tables:
                return None
            return max(self._tables.values(), key=lambda table: table.updated_at).model_copy(deep=True)

    def list_tables(self) -> list[CourseTable]:
        with self._lock:
            return [table.model_copy(deep=True) for table in self._tables.values()]

    def delete_table(self, table_id: str, *, expected_revision: int) -> bool:
        with self._lock:
            with self._schedules._lock:
                table = self._tables.get(table_id)
                if table is None:
                    return False
                if table.revision != expected_revision:
                    raise CourseRevisionConflictError("课程表已被更新，请刷新后重新确认移除。")
                self._tables.pop(table_id)
                owned = self._owned.pop(table_id, [])
                self._schedules.remove_owned_schedules({entry.item.item_id for entry in owned})
                return True

    def owns_schedule(self, item_id: str) -> bool:
        with self._lock:
            return any(any(entry.item.item_id == item_id for entry in entries) for entries in self._owned.values())


class MySQLCourseStore:
    backend = "mysql"

    def __init__(self, database: MySQLDatabase) -> None:
        self._db = database

    def add_draft(self, draft: CourseDraft) -> CourseDraft:
        with self._db.transaction() as cursor:
            try:
                cursor.execute(
                    "INSERT INTO course_drafts (draft_id, revision, status, draft_json, created_at, updated_at, expires_at, confirmed_table_id) VALUES (%s, %s, %s, %s, %s, %s, %s, NULL)",
                    (draft.draft_id, draft.revision, draft.status.value, _dump(draft), _db_time(draft.created_at), _db_time(draft.updated_at), _db_time(draft.expires_at)),
                )
            except pymysql.err.IntegrityError as exc:
                raise CourseRevisionConflictError("课程导入草稿标识已存在") from exc
        return draft.model_copy(deep=True)

    def get_draft(self, draft_id: str) -> CourseDraft | None:
        with self._db.transaction() as cursor:
            cursor.execute("SELECT draft_json FROM course_drafts WHERE draft_id = %s", (draft_id,))
            row = cursor.fetchone()
            return None if row is None else _draft_from_row(row)

    def update_draft(self, draft: CourseDraft, *, expected_revision: int) -> CourseDraft:
        saved = draft.model_copy(deep=True)
        saved.revision = expected_revision + 1
        saved.validation_errors = []
        with self._db.transaction() as cursor:
            cursor.execute(
                "UPDATE course_drafts SET revision=%s, draft_json=%s, updated_at=%s WHERE draft_id=%s AND revision=%s AND status='active'",
                (saved.revision, _dump(saved), _db_time(saved.updated_at), saved.draft_id, expected_revision),
            )
            if cursor.rowcount != 1:
                cursor.execute("SELECT status, revision FROM course_drafts WHERE draft_id=%s", (draft.draft_id,))
                row = cursor.fetchone()
                if row is None:
                    raise CourseNotFoundError("课程导入草稿不存在")
                if row["status"] != CourseDraftStatus.ACTIVE.value:
                    raise CourseRevisionConflictError("当前草稿状态不可修改，请重新开始导入")
                raise CourseRevisionConflictError("草稿已被更新，请刷新后重新核验")
        return saved.model_copy(deep=True)

    def cancel_draft(self, draft_id: str, *, expected_revision: int) -> CourseDraft:
        with self._db.transaction() as cursor:
            cursor.execute("SELECT draft_json, status, revision FROM course_drafts WHERE draft_id=%s FOR UPDATE", (draft_id,))
            row = cursor.fetchone()
            if row is None:
                raise CourseNotFoundError("课程导入草稿不存在")
            draft = _draft_from_row(row)
            if row["status"] == CourseDraftStatus.CANCELLED.value:
                return draft
            if row["status"] == CourseDraftStatus.CONFIRMED.value:
                raise CourseRevisionConflictError("已确认的课程表不能取消，请使用移除课程表")
            if int(row["revision"]) != expected_revision:
                raise CourseRevisionConflictError("草稿已被更新，请刷新后重新操作")
            draft.status = CourseDraftStatus.CANCELLED
            draft.updated_at = datetime.now(timezone.utc)
            draft.validation_errors = []
            cursor.execute(
                "UPDATE course_drafts SET status='cancelled', draft_json=%s, updated_at=%s WHERE draft_id=%s",
                (_dump(draft), _db_time(draft.updated_at), draft_id),
            )
            return draft.model_copy(deep=True)

    def confirm_draft(
        self,
        draft_id: str,
        *,
        expected_revision: int,
        normalized_draft: CourseDraft,
        table: CourseTable,
        schedules: list[OwnedCourseSchedule],
        now: datetime,
    ) -> tuple[CourseTable, bool]:
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute("SELECT draft_json, status, revision, expires_at, confirmed_table_id FROM course_drafts WHERE draft_id=%s FOR UPDATE", (draft_id,))
            row = cursor.fetchone()
            if row is None:
                raise CourseNotFoundError("课程导入草稿不存在")
            current = _draft_from_row(row)
            if row["status"] == CourseDraftStatus.CONFIRMED.value:
                if int(row["revision"]) != expected_revision:
                    raise CourseRevisionConflictError("草稿已确认，确认版本不一致")
                cursor.execute("SELECT table_json, revision, schedule_item_count, created_at, updated_at FROM course_tables WHERE table_id=%s", (row.get("confirmed_table_id") or current.confirmed_table_id,))
                existing_row = cursor.fetchone()
                if existing_row is None:
                    raise CourseNotFoundError("已确认的课程表已被移除，不能重复恢复")
                confirmed_revision = (
                    current.confirmed_table_revision
                    if current.confirmed_table_revision is not None
                    else (1 if int(existing_row["revision"]) == 1 else None)
                )
                if (
                    confirmed_revision is None
                    or int(existing_row["revision"]) != confirmed_revision
                ):
                    raise CourseRevisionConflictError("该草稿确认的课程表版本已被后续替换，不能重复确认新版本；请刷新查看当前课程表。")
                return _table_from_row(existing_row), False
            if row["status"] == CourseDraftStatus.CANCELLED.value:
                raise CourseError("已取消的导入不能确认，请重新开始导入")
            if row["expires_at"] <= now.astimezone(timezone.utc).replace(tzinfo=None):
                raise CourseDraftExpiredError("导入草稿已过期，请重新导入课程表")
            if int(row["revision"]) != expected_revision:
                raise CourseRevisionConflictError("草稿已被更新，请刷新后重新核验")
            old_rows: list[dict[str, Any]] = []
            if current.replace_table_id:
                cursor.execute("SELECT table_json, revision, schedule_item_count, created_at, updated_at FROM course_tables WHERE table_id=%s FOR UPDATE", (current.replace_table_id,))
                replace_row = cursor.fetchone()
                if replace_row is None:
                    raise CourseNotFoundError("待替换的课程表已不存在，请重新开始导入")
                existing_table = _table_from_row(replace_row)
                if current.base_table_revision != existing_table.revision:
                    raise CourseRevisionConflictError("现行课程表已发生变化，请重新开始导入")
                cursor.execute("SELECT item_id FROM course_table_schedules WHERE table_id=%s FOR UPDATE", (current.replace_table_id,))
                old_rows = list(cursor.fetchall())
            else:
                cursor.execute("SELECT table_id FROM course_tables LIMIT 1")
                if cursor.fetchone() is not None:
                    raise CourseReplacementRequiredError("已有课程表，请明确选择替换课程表")
            cursor.execute(f"SELECT {_SCHEDULE_COLUMNS} FROM schedules ORDER BY created_at ASC, item_id ASC")
            snapshot = [_row_to_item(item) for item in cursor.fetchall()]
            new_items = [owned.item for owned in schedules]
            try:
                ScheduleService._validate_stored_state([*snapshot, *new_items])
                detect_conflicts([*snapshot, *new_items], buffer_minutes=0)
            except ScheduleError as exc:
                raise CourseError(f"课程时间与现有日程无法统一校验：{exc}") from exc
            old_ids = {row_item["item_id"] for row_item in old_rows}
            if current.replace_table_id:
                cursor.execute("DELETE FROM course_table_schedules WHERE table_id=%s", (current.replace_table_id,))
            if old_ids:
                placeholders = ",".join("%s" for _ in old_ids)
                cursor.execute(f"DELETE FROM schedules WHERE item_id IN ({placeholders})", tuple(old_ids))
            saved_table = table.model_copy(deep=True)
            saved_table.schedule_item_count = len(new_items)
            table_payload = _dump(saved_table)
            if current.replace_table_id:
                cursor.execute(
                    "UPDATE course_tables SET revision=%s, table_json=%s, schedule_item_count=%s, updated_at=%s WHERE table_id=%s",
                    (saved_table.revision, table_payload, saved_table.schedule_item_count, _db_time(saved_table.updated_at), saved_table.table_id),
                )
            else:
                cursor.execute(
                    "INSERT INTO course_tables (table_id, revision, table_json, schedule_item_count, created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s)",
                    (saved_table.table_id, saved_table.revision, table_payload, saved_table.schedule_item_count, _db_time(saved_table.created_at), _db_time(saved_table.updated_at)),
                )
            for owned in schedules:
                _insert_schedule(cursor, owned.item)
                cursor.execute(
                    "INSERT INTO course_table_schedules (table_id, item_id, entry_id, occurrence_date) VALUES (%s, %s, %s, %s)",
                    (saved_table.table_id, owned.item.item_id, owned.entry_id, owned.occurrence_date),
                )
            confirmed = normalized_draft.model_copy(deep=True)
            confirmed.status = CourseDraftStatus.CONFIRMED
            confirmed.confirmed_table_id = saved_table.table_id
            confirmed.confirmed_table_revision = saved_table.revision
            confirmed.validation_errors = []
            confirmed.updated_at = now
            cursor.execute(
                "UPDATE course_drafts SET status='confirmed', draft_json=%s, updated_at=%s, confirmed_table_id=%s WHERE draft_id=%s",
                (_dump(confirmed), _db_time(now), saved_table.table_id, draft_id),
            )
            return saved_table, True

    def get_table(self) -> CourseTable | None:
        with self._db.transaction() as cursor:
            cursor.execute("SELECT table_json, revision, schedule_item_count, created_at, updated_at FROM course_tables ORDER BY updated_at DESC LIMIT 1")
            row = cursor.fetchone()
            return None if row is None else _table_from_row(row)

    def list_tables(self) -> list[CourseTable]:
        with self._db.transaction() as cursor:
            cursor.execute("SELECT table_json, revision, schedule_item_count, created_at, updated_at FROM course_tables ORDER BY updated_at DESC")
            return [_table_from_row(row) for row in cursor.fetchall()]

    def delete_table(self, table_id: str, *, expected_revision: int) -> bool:
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute("SELECT revision FROM course_tables WHERE table_id=%s FOR UPDATE", (table_id,))
            table_row = cursor.fetchone()
            if table_row is None:
                return False
            if int(table_row["revision"]) != expected_revision:
                raise CourseRevisionConflictError("课程表已被更新，请刷新后重新确认移除。")
            cursor.execute("SELECT item_id FROM course_table_schedules WHERE table_id=%s FOR UPDATE", (table_id,))
            old_ids = {row["item_id"] for row in cursor.fetchall()}
            cursor.execute("DELETE FROM course_tables WHERE table_id=%s", (table_id,))
            if old_ids:
                placeholders = ",".join("%s" for _ in old_ids)
                cursor.execute(f"DELETE FROM schedules WHERE item_id IN ({placeholders})", tuple(old_ids))
            return True

    def owns_schedule(self, item_id: str) -> bool:
        with self._db.transaction() as cursor:
            cursor.execute("SELECT 1 AS owned FROM course_table_schedules WHERE item_id=%s LIMIT 1", (item_id,))
            return cursor.fetchone() is not None


__all__ = ["MemoryCourseStore", "MySQLCourseStore", "OwnedCourseSchedule"]