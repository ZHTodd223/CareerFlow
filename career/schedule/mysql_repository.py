"""B3 日程仓储的 MySQL 实现（复用 I2 MySQLDatabase）。

所有写操作（create/update/delete、最终规划登记、邮件直接登记）都在同一事务内
先锁 schedule_write_locks 的单例行，保证最终登记的冲突检查与写入之间没有未受保护
的新增日程竞争窗口；读操作不加写锁。标识列 utf8mb4_0900_bin 区分大小写。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo

import pymysql

from career.db.errors import RepositoryError
from career.db.schedule_lock import acquire_schedule_write_lock
from career.db.session import MySQLDatabase
from career.schedule.conflict import detect_conflicts, validate_schedule_items
from career.schedule.mail_models import MailScheduleConflictError, ScheduleMailSource
from career.schedule.models import (
    ScheduleConcurrencyError,
    ScheduleConflictError,
    ScheduleError,
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)
from career.schedule.repository import ScheduleRepository
from career.workflows.planning_ids import planning_task_id_for_parts

_SCHEDULE_COLUMNS = "item_id, title, kind, flexibility, start_at, end_at, start_tz, end_tz, location, note, linked_application_id, created_at, updated_at"


def _utc_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _db_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("日程时间必须带时区")
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _json_dump(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _encode_timezone(value: datetime) -> str:
    tz = value.tzinfo
    key = getattr(tz, "key", None)
    if key:
        return "iana:" + str(key)
    offset = value.utcoffset()
    if offset is None:
        raise ValueError("日程时间必须带时区")
    return f"offset:{int(offset.total_seconds())}"


def _decode_timezone(encoded: str | None, fallback: datetime):
    text = encoded or ""
    if text.startswith("iana:"):
        return ZoneInfo(text[5:])
    if text.startswith("offset:"):
        try:
            return timezone(timedelta(seconds=int(text[7:])))
        except ValueError:
            pass
    return fallback.tzinfo or timezone.utc


def _row_to_item(row: dict) -> ScheduleItem:
    start_utc = _utc_time(row["start_at"])
    end_utc = _utc_time(row["end_at"])
    return ScheduleItem(
        item_id=row["item_id"],
        title=row["title"],
        kind=ScheduleKind(row["kind"]),
        flexibility=ScheduleFlexibility(row["flexibility"]),
        time_range=TimeRange(
            start=start_utc.astimezone(_decode_timezone(row.get("start_tz"), start_utc)),
            end=end_utc.astimezone(_decode_timezone(row.get("end_tz"), end_utc)),
        ),
        location=row["location"],
        note=row["note"],
        linked_application_id=row["linked_application_id"],
        created_at=_utc_time(row["created_at"]),
        updated_at=_utc_time(row["updated_at"]),
    )


def _same_schedule_content(existing: ScheduleItem, desired: ScheduleItem) -> bool:
    return (
        existing.title == desired.title
        and existing.kind == desired.kind
        and existing.flexibility == desired.flexibility
        and existing.time_range == desired.time_range
        and existing.location == desired.location
        and existing.note == desired.note
        and existing.linked_application_id == desired.linked_application_id
    )


def _insert_schedule(cursor, item: ScheduleItem) -> None:
    cursor.execute(
        "INSERT INTO schedules (item_id, title, kind, flexibility, start_at, end_at, start_tz, end_tz, location, note, linked_application_id, created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (item.item_id, item.title, item.kind.value, item.flexibility.value, _db_time(item.time_range.start), _db_time(item.time_range.end), _encode_timezone(item.time_range.start), _encode_timezone(item.time_range.end), item.location, item.note, item.linked_application_id, _db_time(item.created_at), _db_time(item.updated_at)),
    )


def _insert_registration(cursor, *, task_id: str, schedule_item_id: str, plan_version: int, registration_source: str, slot: dict, registered_at: datetime, created_at: datetime) -> None:
    cursor.execute(
        "INSERT INTO planning_registrations (task_id, schedule_item_id, plan_version, registration_source, slot_json, registered_at, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (task_id, schedule_item_id, plan_version, registration_source, _json_dump(slot), _db_time(registered_at), _db_time(created_at)),
    )


class MySQLScheduleRepository(ScheduleRepository):
    def __init__(self, database: MySQLDatabase) -> None:
        self._db = database

    def create(self, item: ScheduleItem) -> ScheduleItem:
        if not isinstance(item, ScheduleItem):
            raise TypeError("item 必须是 ScheduleItem")
        item = ScheduleItem.model_validate(item.model_dump())
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            try:
                _insert_schedule(cursor, item)
            except pymysql.err.IntegrityError as exc:
                raise ScheduleConflictError(f"日程已存在：{item.item_id}") from exc
        return item.model_copy(deep=True)

    def update(
        self, item: ScheduleItem, *, expected_updated_at: datetime | None = None
    ) -> ScheduleItem:
        if not isinstance(item, ScheduleItem):
            raise TypeError("item 必须是 ScheduleItem")
        item = ScheduleItem.model_validate(item.model_dump())
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute(
                "SELECT updated_at FROM schedules WHERE item_id = %s FOR UPDATE",
                (item.item_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(f"日程不存在：{item.item_id}")
            existing_updated_at = _utc_time(row["updated_at"])
            if (
                expected_updated_at is not None
                and existing_updated_at != expected_updated_at
            ):
                raise ScheduleConcurrencyError("日程已被其他操作更新，请刷新后重试。")
            cursor.execute(
                "UPDATE schedules SET title = %s, kind = %s, flexibility = %s, start_at = %s, end_at = %s, start_tz = %s, end_tz = %s, location = %s, note = %s, linked_application_id = %s, created_at = %s, updated_at = %s WHERE item_id = %s",
                (item.title, item.kind.value, item.flexibility.value, _db_time(item.time_range.start), _db_time(item.time_range.end), _encode_timezone(item.time_range.start), _encode_timezone(item.time_range.end), item.location, item.note, item.linked_application_id, _db_time(item.created_at), _db_time(item.updated_at), item.item_id),
            )
        return item.model_copy(deep=True)

    def delete(self, item_id: str, *, expected_updated_at: datetime | None = None) -> bool:
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute(
                "SELECT updated_at FROM schedules WHERE item_id = %s FOR UPDATE",
                (item_id,),
            )
            row = cursor.fetchone()
            if row is None:
                return False
            existing_updated_at = _utc_time(row["updated_at"])
            if (
                expected_updated_at is not None
                and existing_updated_at != expected_updated_at
            ):
                raise ScheduleConcurrencyError("日程已被其他操作更新，请刷新后重试。")
            cursor.execute("DELETE FROM schedules WHERE item_id = %s", (item_id,))
            return cursor.rowcount > 0

    def get(self, item_id: str) -> ScheduleItem | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_SCHEDULE_COLUMNS} FROM schedules WHERE item_id = %s", (item_id,))
            row = cursor.fetchone()
            return None if row is None else _row_to_item(row)

    def list_all(self) -> list[ScheduleItem]:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_SCHEDULE_COLUMNS} FROM schedules ORDER BY created_at ASC, item_id ASC")
            return [_row_to_item(row) for row in cursor.fetchall()]

    def register_planned_schedule(
        self,
        *,
        task_id: str,
        plan_version: int,
        registration_source: str,
        slot: dict,
        desired: ScheduleItem,
        buffer_minutes: int,
    ) -> tuple[str, ScheduleItem | None, str]:
        """在同一事务内：锁所有写入口 → 查登记记录 → 重读日程 → B3 冲突检查 → 写日程+登记。

        返回 (status, item, reason)：status 为 registered / registered_existing / conflict /
        manual_review。新冲突返回 conflict，由现有 replan 路由处理。
        """
        if not isinstance(desired, ScheduleItem):
            raise TypeError("desired 必须是 ScheduleItem")
        desired = ScheduleItem.model_validate(desired.model_dump())
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute("SELECT schedule_item_id FROM planning_registrations WHERE task_id = %s FOR UPDATE", (task_id,))
            registered = cursor.fetchone()
            if registered is not None:
                cursor.execute(f"SELECT {_SCHEDULE_COLUMNS} FROM schedules WHERE item_id = %s", (registered["schedule_item_id"],))
                row = cursor.fetchone()
                return ("registered_existing", _row_to_item(row) if row is not None else None, "")
            cursor.execute(f"SELECT {_SCHEDULE_COLUMNS} FROM schedules WHERE item_id = %s FOR UPDATE", (desired.item_id,))
            existing_row = cursor.fetchone()
            if existing_row is not None:
                existing = _row_to_item(existing_row)
                if _same_schedule_content(existing, desired):
                    try:
                        _insert_registration(cursor, task_id=task_id, schedule_item_id=desired.item_id, plan_version=plan_version, registration_source=registration_source, slot=slot, registered_at=existing.created_at, created_at=existing.created_at)
                    except pymysql.err.IntegrityError as exc:
                        raise RepositoryError("规划登记记录唯一约束冲突") from exc
                    return ("registered", existing, "")
                return ("manual_review", None, f"稳定日程 ID {desired.item_id} 已存在且内容不一致，拒绝覆盖，转人工处理。")
            cursor.execute(f"SELECT {_SCHEDULE_COLUMNS} FROM schedules ORDER BY created_at ASC, item_id ASC")
            snapshot = [_row_to_item(row) for row in cursor.fetchall()]
            try:
                # 复用日程纯校验与冲突算法；不反向调用 Service 私有方法。
                validate_schedule_items([*snapshot, desired])
                conflicts = detect_conflicts([*snapshot, desired], buffer_minutes=buffer_minutes)
            except ScheduleError as exc:
                return ("manual_review", None, f"日程登记校验失败：{exc}")
            if any(desired.item_id in (conflict.first_item_id, conflict.second_item_id) for conflict in conflicts):
                return ("conflict", None, "")
            try:
                _insert_schedule(cursor, desired)
                _insert_registration(cursor, task_id=task_id, schedule_item_id=desired.item_id, plan_version=plan_version, registration_source=registration_source, slot=slot, registered_at=desired.created_at, created_at=desired.created_at)
            except pymysql.err.IntegrityError as exc:
                raise RepositoryError("最终登记写入唯一约束冲突") from exc
            return ("registered", desired.model_copy(deep=True), "")

    def create_mail_schedule(self, item: ScheduleItem, source: ScheduleMailSource) -> ScheduleItem:
        """直接邮件草稿登记：同一事务内检查规划互斥/事件唯一约束并写日程+来源关联。"""
        if not isinstance(item, ScheduleItem):
            raise TypeError("item 必须是 ScheduleItem")
        if not isinstance(source, ScheduleMailSource):
            raise TypeError("source 必须是 ScheduleMailSource")
        if source.item_id != item.item_id:
            raise ValueError("来源事件关联的 item_id 与日程不一致")
        item = ScheduleItem.model_validate(item.model_dump())
        event_key = (source.account_id, source.mailbox, source.event_id)
        task_id = planning_task_id_for_parts(*event_key)
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute("SELECT task_id FROM planning_tasks WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", event_key)
            if cursor.fetchone() is not None:
                raise MailScheduleConflictError("该邮件事件已有规划任务，不能直接登记")
            cursor.execute("SELECT task_id FROM planning_registrations WHERE task_id = %s", (task_id,))
            if cursor.fetchone() is not None:
                raise MailScheduleConflictError("该邮件事件已有规划登记记录，不能直接登记")
            cursor.execute("SELECT item_id FROM schedule_mail_sources WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", event_key)
            if cursor.fetchone() is not None:
                raise MailScheduleConflictError("该邮件事件已直接登记日程，不能重复登记")
            cursor.execute(f"SELECT {_SCHEDULE_COLUMNS} FROM schedules ORDER BY created_at ASC, item_id ASC")
            snapshot = [_row_to_item(row) for row in cursor.fetchall()]
            try:
                validate_schedule_items([*snapshot, item])
            except ScheduleError as exc:
                raise ScheduleConflictError(f"日程登记校验失败：{exc}") from exc
            try:
                _insert_schedule(cursor, item)
                cursor.execute(
                    "INSERT INTO schedule_mail_sources (item_id, source_account_id, source_mailbox, source_event_id, source_message_id, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
                    (source.item_id, source.account_id, source.mailbox, source.event_id, source.source_message_id, _db_time(source.created_at)),
                )
            except pymysql.err.IntegrityError as exc:
                raise MailScheduleConflictError("该邮件事件或日程已直接登记，不能重复登记") from exc
        return item.model_copy(deep=True)


__all__ = ["MySQLScheduleRepository"]
