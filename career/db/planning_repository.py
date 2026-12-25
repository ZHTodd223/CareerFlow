"""L5-C 规划业务事实持久化：任务/邮件关联、回复消费与最终登记记录。

MemoryPlanningStore 供离线/单测使用；MySQLPlanningStore 复用 I2 的 MySQLDatabase。
回复消费记录以 operation_id 为主键，并以 (账户, 文件夹, 事件 ID) 唯一约束防止同一
邮件事件被重复用于其他任务或其他方案版本。登记记录在日程被手动修改/删除后保留。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import threading

import pymysql

from career.db.errors import RepositoryError
from career.db.schedule_lock import acquire_schedule_write_lock
from career.db.session import MySQLDatabase
from career.schedule.mail_models import MailScheduleConflictError, ScheduleMailSource
from career.workflows.planning_errors import PlanningReplyAlreadyConsumedError
from career.workflows.planning_ids import planning_task_id_for_parts
from career.workflows.planning_state import (
    PlanningRegistration,
    PlanningReplyConsumption,
    PlanningTask,
    PlanningTaskLink,
    PlanningTaskRecord,
    ReplyConsumptionStatus,
    RegistrationSlot,
    TimeRange,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _db_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("持久化时间必须带时区")
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _utc_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _json_dump(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_text(value) -> str:
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        return value
    return _json_dump(value)


def _json_load(value) -> dict:
    text = _json_text(value)
    loaded = json.loads(text)
    if not isinstance(loaded, dict):
        raise RepositoryError("数据库 JSON 字段不是对象")
    return loaded


def _task_from_json(value) -> PlanningTask:
    return PlanningTask.model_validate_json(_json_text(value))


def _reply_from_row(row: dict) -> PlanningReplyConsumption:
    raw_proposed = row.get("proposed_time_json")
    return PlanningReplyConsumption(
        operation_id=row["operation_id"],
        content_fingerprint=row["content_fingerprint"],
        task_id=row["task_id"],
        plan_version=int(row["plan_version"]),
        communication_id=row["communication_id"],
        source_account_id=row["source_account_id"],
        source_mailbox=row["source_mailbox"],
        source_event_id=row["source_event_id"],
        source_message_id=row.get("source_message_id") or "",
        reply_type=row["reply_type"],
        proposed_time=TimeRange.model_validate(_json_load(raw_proposed)) if raw_proposed else None,
        status=ReplyConsumptionStatus(row["status"]),
        result_stage=row.get("result_stage") or "",
        result_plan_version=(int(row["result_plan_version"]) if row.get("result_plan_version") is not None else None),
        result_waiting_type=row.get("result_waiting_type") or "",
        result_outcome=row.get("result_outcome") or "",
        created_at=_utc_time(row["created_at"]),
        updated_at=_utc_time(row["updated_at"]),
    )


def _registration_from_row(row: dict) -> PlanningRegistration:
    return PlanningRegistration(
        task_id=row["task_id"],
        schedule_item_id=row["schedule_item_id"],
        plan_version=int(row["plan_version"]),
        registration_source=row["registration_source"],
        slot=RegistrationSlot.model_validate(_json_load(row["slot_json"])),
        registered_at=_utc_time(row["registered_at"]),
        created_at=_utc_time(row["created_at"]),
    )


EventKey = tuple[str, str, str]


@dataclass
class PlanningEventLinks:
    direct: set[EventKey] = field(default_factory=set)
    tasks: dict[EventKey, PlanningTaskRecord] = field(default_factory=dict)
    replies: set[EventKey] = field(default_factory=set)


class PlanningStore(ABC):
    """规划业务事实仓储接口；Memory 与 MySQL 同语义。"""

    backend: str

    @abstractmethod
    def add_task(self, task: PlanningTask, *, link: PlanningTaskLink | None = None) -> PlanningTask: ...

    @abstractmethod
    def get_task(self, task_id: str) -> PlanningTask | None: ...

    @abstractmethod
    def get_task_record(self, task_id: str) -> PlanningTaskRecord | None: ...

    @abstractmethod
    def get_task_link(self, task_id: str) -> PlanningTaskLink | None: ...

    @abstractmethod
    def list_task_records(self, *, limit: int = 50) -> list[PlanningTaskRecord]: ...

    @abstractmethod
    def event_links(self, keys: set[EventKey]) -> PlanningEventLinks: ...

    @abstractmethod
    def find_task_by_event(self, account_id: str, mailbox: str, event_id: str) -> str | None: ...

    @abstractmethod
    def set_task_link(self, task_id: str, link: PlanningTaskLink) -> PlanningTaskLink: ...

    @abstractmethod
    def reserve_reply(self, consumption: PlanningReplyConsumption) -> PlanningReplyConsumption: ...

    @abstractmethod
    def get_reply(self, operation_id: str) -> PlanningReplyConsumption | None: ...

    @abstractmethod
    def get_reply_by_event(self, account_id: str, mailbox: str, event_id: str) -> PlanningReplyConsumption | None: ...

    @abstractmethod
    def list_replies(self, *, task_id: str | None = None, status: ReplyConsumptionStatus | None = None, limit: int = 100) -> list[PlanningReplyConsumption]: ...

    @abstractmethod
    def update_reply_result(self, operation_id: str, *, status: ReplyConsumptionStatus, result_stage: str = "", result_plan_version: int | None = None, result_waiting_type: str = "", result_outcome: str = "") -> PlanningReplyConsumption: ...

    @abstractmethod
    def record_registration(self, registration: PlanningRegistration) -> PlanningRegistration: ...

    @abstractmethod
    def get_registration(self, task_id: str) -> PlanningRegistration | None: ...

    @abstractmethod
    def list_registrations(self, *, limit: int = 100) -> list[PlanningRegistration]: ...

    @abstractmethod
    def record_direct_schedule(self, source: ScheduleMailSource) -> ScheduleMailSource: ...

    @abstractmethod
    def get_direct_schedule_source(self, account_id: str, mailbox: str, event_id: str) -> ScheduleMailSource | None: ...

    @abstractmethod
    def get_direct_schedule_source_by_item(self, item_id: str) -> ScheduleMailSource | None: ...

    @abstractmethod
    def list_direct_schedule_sources(self) -> list[ScheduleMailSource]: ...

    @abstractmethod
    def remove_direct_schedule_source(self, item_id: str) -> bool: ...


class MemoryPlanningStore(PlanningStore):
    """进程内离线实现；同一 Streamlit 会话共享一个实例。"""

    backend = "memory"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, PlanningTaskRecord] = {}
        self._replies: dict[str, PlanningReplyConsumption] = {}
        self._registrations: dict[str, PlanningRegistration] = {}
        self._direct_by_event: dict[tuple[str, str, str], ScheduleMailSource] = {}
        self._direct_by_item: dict[str, ScheduleMailSource] = {}

    @staticmethod
    def _copy(model):
        return model.model_copy(deep=True)

    def add_task(self, task: PlanningTask, *, link: PlanningTaskLink | None = None) -> PlanningTask:
        if not isinstance(task, PlanningTask):
            raise TypeError("task 必须是 PlanningTask")
        link = PlanningTaskLink.model_validate(link) if link is not None else None
        with self._lock:
            if task.task_id in self._records:
                raise ValueError(f"规划任务已存在：{task.task_id}")
            if task.task_id in self._registrations:
                raise ValueError("该规划任务已有登记记录，不能重新创建")
            if link is not None:
                event_key = (link.account_id, link.mailbox, link.event_id)
                if event_key in self._direct_by_event:
                    raise MailScheduleConflictError("该邮件事件已有直接登记日程，不能同时进入规划")
                for existing in self._records.values():
                    if existing.link and (existing.link.account_id, existing.link.mailbox, existing.link.event_id) == event_key:
                        raise ValueError("该邮件事件已有规划任务")
            now = _utc_now()
            record = PlanningTaskRecord(task=self._copy(task), link=self._copy(link) if link else None, created_at=now, updated_at=now)
            self._records[task.task_id] = record
            return self._copy(task)

    def get_task(self, task_id: str) -> PlanningTask | None:
        with self._lock:
            record = self._records.get(task_id)
            return None if record is None else self._copy(record.task)

    def get_task_record(self, task_id: str) -> PlanningTaskRecord | None:
        with self._lock:
            record = self._records.get(task_id)
            return self._copy(record) if record is not None else None

    def get_task_link(self, task_id: str) -> PlanningTaskLink | None:
        with self._lock:
            record = self._records.get(task_id)
            return None if record is None or record.link is None else self._copy(record.link)

    def list_task_records(self, *, limit: int = 50) -> list[PlanningTaskRecord]:
        with self._lock:
            ordered = sorted(self._records.values(), key=lambda r: (r.updated_at, r.task.task_id), reverse=True)
            return [self._copy(record) for record in ordered[:limit]]

    def event_links(self, keys: set[EventKey]) -> PlanningEventLinks:
        result = PlanningEventLinks()
        if not keys:
            return result
        with self._lock:
            result.direct = keys.intersection(self._direct_by_event)
            result.replies = keys.intersection(reply.event_key for reply in self._replies.values())
            for record in self._records.values():
                link = record.link
                if link:
                    key = (link.account_id, link.mailbox, link.event_id)
                    if key in keys:
                        result.tasks[key] = self._copy(record)
        return result

    def find_task_by_event(self, account_id: str, mailbox: str, event_id: str) -> str | None:
        with self._lock:
            for record in self._records.values():
                if record.link and (record.link.account_id, record.link.mailbox, record.link.event_id) == (account_id, mailbox, event_id):
                    return record.task.task_id
            return None

    def set_task_link(self, task_id: str, link: PlanningTaskLink) -> PlanningTaskLink:
        link = PlanningTaskLink.model_validate(link)
        with self._lock:
            record = self._records.get(task_id)
            if record is None:
                raise KeyError(f"规划任务不存在：{task_id}")
            event_key = (link.account_id, link.mailbox, link.event_id)
            if record.link is not None:
                if (record.link.account_id, record.link.mailbox, record.link.event_id) != event_key:
                    raise ValueError("规划任务已绑定其他邮件事件，拒绝覆盖")
                return self._copy(record.link)
            if event_key in self._direct_by_event:
                raise MailScheduleConflictError("该邮件事件已有直接登记日程，不能同时进入规划")
            for other in self._records.values():
                if other.task.task_id != task_id and other.link and (other.link.account_id, other.link.mailbox, other.link.event_id) == event_key:
                    raise ValueError("该邮件事件已绑定其他规划任务")
            updated = record.model_copy(update={"link": self._copy(link), "updated_at": _utc_now()})
            self._records[task_id] = updated
            return self._copy(link)

    def reserve_reply(self, consumption: PlanningReplyConsumption) -> PlanningReplyConsumption:
        consumption = PlanningReplyConsumption.model_validate(consumption)
        with self._lock:
            existing = self._replies.get(consumption.operation_id)
            if existing is not None:
                if existing.event_key == consumption.event_key and existing.content_fingerprint == consumption.content_fingerprint:
                    return self._copy(existing)
                raise PlanningReplyAlreadyConsumedError("该回复操作标识已存在且内容不同，不能重复消费")
            for existing in self._replies.values():
                if existing.event_key == consumption.event_key:
                    raise PlanningReplyAlreadyConsumedError("该邮件事件已有回复消费记录，不能重复用于其他任务或方案版本")
            self._replies[consumption.operation_id] = self._copy(consumption)
            return self._copy(consumption)

    def get_reply(self, operation_id: str) -> PlanningReplyConsumption | None:
        with self._lock:
            record = self._replies.get(operation_id)
            return None if record is None else self._copy(record)

    def get_reply_by_event(self, account_id: str, mailbox: str, event_id: str) -> PlanningReplyConsumption | None:
        with self._lock:
            for record in self._replies.values():
                if record.event_key == (account_id, mailbox, event_id):
                    return self._copy(record)
            return None

    def list_replies(self, *, task_id: str | None = None, status: ReplyConsumptionStatus | None = None, limit: int = 100) -> list[PlanningReplyConsumption]:
        with self._lock:
            items = list(self._replies.values())
            if task_id is not None:
                items = [item for item in items if item.task_id == task_id]
            if status is not None:
                items = [item for item in items if item.status is status]
            items.sort(key=lambda item: (item.created_at, item.operation_id))
            return [self._copy(item) for item in items[:limit]]

    def update_reply_result(self, operation_id: str, *, status: ReplyConsumptionStatus, result_stage: str = "", result_plan_version: int | None = None, result_waiting_type: str = "", result_outcome: str = "") -> PlanningReplyConsumption:
        if not isinstance(status, ReplyConsumptionStatus):
            raise ValueError("status 必须是 ReplyConsumptionStatus")
        with self._lock:
            existing = self._replies.get(operation_id)
            if existing is None:
                raise KeyError(f"回复消费记录不存在：{operation_id}")
            updated = existing.model_copy(update={"status": status, "result_stage": result_stage, "result_plan_version": result_plan_version, "result_waiting_type": result_waiting_type, "result_outcome": result_outcome, "updated_at": _utc_now()})
            self._replies[operation_id] = updated
            return self._copy(updated)

    def record_registration(self, registration: PlanningRegistration) -> PlanningRegistration:
        registration = PlanningRegistration.model_validate(registration)
        with self._lock:
            existing = self._registrations.get(registration.task_id)
            if existing is not None:
                if existing.schedule_item_id == registration.schedule_item_id:
                    return self._copy(existing)
                raise ValueError("该任务已有其他登记记录，拒绝覆盖")
            for other in self._registrations.values():
                if other.schedule_item_id == registration.schedule_item_id and other.task_id != registration.task_id:
                    raise ValueError("该日程 ID 已被其他规划任务登记")
            self._registrations[registration.task_id] = self._copy(registration)
            return self._copy(registration)

    def get_registration(self, task_id: str) -> PlanningRegistration | None:
        with self._lock:
            record = self._registrations.get(task_id)
            return None if record is None else self._copy(record)

    def list_registrations(self, *, limit: int = 100) -> list[PlanningRegistration]:
        with self._lock:
            items = sorted(self._registrations.values(), key=lambda r: (r.created_at, r.task_id))
            return [self._copy(item) for item in items[:limit]]

    def record_direct_schedule(self, source: ScheduleMailSource) -> ScheduleMailSource:
        source = ScheduleMailSource.model_validate(source)
        event_key = (source.account_id, source.mailbox, source.event_id)
        task_id = planning_task_id_for_parts(*event_key)
        with self._lock:
            if event_key in self._direct_by_event or source.item_id in self._direct_by_item:
                raise MailScheduleConflictError("该邮件事件已直接登记日程，不能重复登记")
            for record in self._records.values():
                if record.link and (record.link.account_id, record.link.mailbox, record.link.event_id) == event_key:
                    raise MailScheduleConflictError("该邮件事件已有规划任务，不能直接登记")
            if task_id in self._registrations:
                raise MailScheduleConflictError("该邮件事件已有规划登记记录，不能直接登记")
            stored = self._copy(source)
            self._direct_by_event[event_key] = stored
            self._direct_by_item[source.item_id] = stored
            return self._copy(source)

    def get_direct_schedule_source(self, account_id: str, mailbox: str, event_id: str) -> ScheduleMailSource | None:
        with self._lock:
            source = self._direct_by_event.get((account_id, mailbox, event_id))
            return None if source is None else self._copy(source)

    def get_direct_schedule_source_by_item(self, item_id: str) -> ScheduleMailSource | None:
        with self._lock:
            source = self._direct_by_item.get(item_id)
            return None if source is None else self._copy(source)

    def list_direct_schedule_sources(self) -> list[ScheduleMailSource]:
        with self._lock:
            return [self._copy(source) for source in self._direct_by_item.values()]

    def remove_direct_schedule_source(self, item_id: str) -> bool:
        with self._lock:
            source = self._direct_by_item.pop(item_id, None)
            if source is None:
                return False
            self._direct_by_event.pop((source.account_id, source.mailbox, source.event_id), None)
            return True


# ---- MySQL implementation -------------------------------------------------

_TASK_COLUMNS = "task_id, task_json, source_account_id, source_mailbox, source_event_id, source_message_id, event_index, event_type, created_at, updated_at"
_REPLY_COLUMNS = "operation_id, content_fingerprint, task_id, plan_version, communication_id, source_account_id, source_mailbox, source_event_id, source_message_id, reply_type, proposed_time_json, status, result_stage, result_plan_version, result_waiting_type, result_outcome, created_at, updated_at"
_REGISTRATION_COLUMNS = "task_id, schedule_item_id, plan_version, registration_source, slot_json, registered_at, created_at"
_MAIL_SOURCE_COLUMNS = "item_id, source_account_id, source_mailbox, source_event_id, source_message_id, created_at"


def _mail_source_from_row(row: dict) -> ScheduleMailSource:
    return ScheduleMailSource(
        item_id=row["item_id"],
        account_id=row["source_account_id"],
        mailbox=row["source_mailbox"],
        event_id=row["source_event_id"],
        source_message_id=row.get("source_message_id") or "",
        created_at=_utc_time(row["created_at"]),
    )


def _link_from_row(row: dict) -> PlanningTaskLink | None:
    if not row.get("source_account_id") or not row.get("source_mailbox") or not row.get("source_event_id"):
        return None
    return PlanningTaskLink(
        account_id=row["source_account_id"],
        mailbox=row["source_mailbox"],
        event_id=row["source_event_id"],
        source_message_id=row.get("source_message_id") or "",
        event_index=int(row.get("event_index") or 0),
        event_type=row.get("event_type") or "",
    )


def _task_record_from_row(row: dict) -> PlanningTaskRecord:
    return PlanningTaskRecord(
        task=_task_from_json(row["task_json"]),
        link=_link_from_row(row),
        created_at=_utc_time(row["created_at"]),
        updated_at=_utc_time(row["updated_at"]),
    )


class MySQLPlanningStore(PlanningStore):
    backend = "mysql"

    def __init__(self, database: MySQLDatabase) -> None:
        self._db = database

    def add_task(self, task: PlanningTask, *, link: PlanningTaskLink | None = None) -> PlanningTask:
        if not isinstance(task, PlanningTask):
            raise TypeError("task 必须是 PlanningTask")
        link = PlanningTaskLink.model_validate(link) if link is not None else None
        now = _utc_now()
        with self._db.transaction() as cursor:
            # 与 MySQLScheduleRepository 的所有日程写入口共用同一把行锁；先锁再检查互斥。
            acquire_schedule_write_lock(cursor)
            if link is not None:
                event_key = (link.account_id, link.mailbox, link.event_id)
                cursor.execute("SELECT item_id FROM schedule_mail_sources WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", event_key)
                if cursor.fetchone() is not None:
                    raise MailScheduleConflictError("该邮件事件已有直接登记日程，不能同时进入规划")
                cursor.execute("SELECT task_id FROM planning_tasks WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", event_key)
                if cursor.fetchone() is not None:
                    raise ValueError("该邮件事件已有规划任务")
            cursor.execute("SELECT task_id FROM planning_registrations WHERE task_id = %s", (task.task_id,))
            if cursor.fetchone() is not None:
                raise ValueError("该规划任务已有登记记录，不能重新创建")
            try:
                cursor.execute(
                    "INSERT INTO planning_tasks (task_id, task_json, source_account_id, source_mailbox, source_event_id, source_message_id, event_index, event_type, created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (task.task_id, _json_dump(task.model_dump(mode="json")), link.account_id if link else None, link.mailbox if link else None, link.event_id if link else None, link.source_message_id if link else None, link.event_index if link else 0, link.event_type if link else "", _db_time(now), _db_time(now)),
                )
            except pymysql.err.IntegrityError as exc:
                raise ValueError("规划任务或来源邮件事件已存在，拒绝重复创建") from exc
        return task.model_copy(deep=True)

    def get_task(self, task_id: str) -> PlanningTask | None:
        with self._db.transaction() as cursor:
            cursor.execute("SELECT task_json FROM planning_tasks WHERE task_id = %s", (task_id,))
            row = cursor.fetchone()
            return None if row is None else _task_from_json(row["task_json"])

    def get_task_record(self, task_id: str) -> PlanningTaskRecord | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_TASK_COLUMNS} FROM planning_tasks WHERE task_id = %s", (task_id,))
            row = cursor.fetchone()
            return None if row is None else _task_record_from_row(row)

    def get_task_link(self, task_id: str) -> PlanningTaskLink | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_TASK_COLUMNS} FROM planning_tasks WHERE task_id = %s", (task_id,))
            row = cursor.fetchone()
            return None if row is None else _link_from_row(row)

    def list_task_records(self, *, limit: int = 50) -> list[PlanningTaskRecord]:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_TASK_COLUMNS} FROM planning_tasks ORDER BY updated_at DESC, task_id ASC LIMIT %s", (limit,))
            return [_task_record_from_row(row) for row in cursor.fetchall()]

    def event_links(self, keys: set[EventKey]) -> PlanningEventLinks:
        """按完整来源键分批查询，同一事务内读取登记、任务和回复。"""
        result = PlanningEventLinks()
        if not keys:
            return result
        columns = "source_account_id, source_mailbox, source_event_id"
        ordered = sorted(keys)
        with self._db.transaction() as cursor:
            for offset in range(0, len(ordered), 300):
                batch = ordered[offset:offset + 300]
                placeholders = ", ".join(["(%s, %s, %s)"] * len(batch))
                where = f" WHERE ({columns}) IN ({placeholders})"
                params = tuple(value for key in batch for value in key)
                for table, target in (
                    ("schedule_mail_sources", result.direct),
                    ("planning_reply_consumptions", result.replies),
                ):
                    cursor.execute(f"SELECT {columns} FROM {table}" + where, params)
                    for row in cursor.fetchall():
                        key = (row["source_account_id"], row["source_mailbox"], row["source_event_id"])
                        if key in keys:
                            target.add(key)
                cursor.execute(f"SELECT {_TASK_COLUMNS} FROM planning_tasks" + where, params)
                for row in cursor.fetchall():
                    key = (row["source_account_id"], row["source_mailbox"], row["source_event_id"])
                    if key in keys:
                        result.tasks[key] = _task_record_from_row(row)
        return result

    def find_task_by_event(self, account_id: str, mailbox: str, event_id: str) -> str | None:
        with self._db.transaction() as cursor:
            cursor.execute("SELECT task_id FROM planning_tasks WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", (account_id, mailbox, event_id))
            row = cursor.fetchone()
            return None if row is None else row["task_id"]

    def set_task_link(self, task_id: str, link: PlanningTaskLink) -> PlanningTaskLink:
        link = PlanningTaskLink.model_validate(link)
        event_key = (link.account_id, link.mailbox, link.event_id)
        now = _utc_now()
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute(f"SELECT {_TASK_COLUMNS} FROM planning_tasks WHERE task_id = %s FOR UPDATE", (task_id,))
            row = cursor.fetchone()
            if row is None:
                raise KeyError(f"规划任务不存在：{task_id}")
            existing_link = _link_from_row(row)
            if existing_link is not None:
                if (existing_link.account_id, existing_link.mailbox, existing_link.event_id) != event_key:
                    raise ValueError("规划任务已绑定其他邮件事件，拒绝覆盖")
                return existing_link
            cursor.execute("SELECT item_id FROM schedule_mail_sources WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", event_key)
            if cursor.fetchone() is not None:
                raise MailScheduleConflictError("该邮件事件已有直接登记日程，不能同时进入规划")
            cursor.execute("SELECT task_id FROM planning_tasks WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s AND task_id <> %s", (*event_key, task_id))
            if cursor.fetchone() is not None:
                raise ValueError("该邮件事件已绑定其他规划任务")
            cursor.execute("UPDATE planning_tasks SET source_account_id = %s, source_mailbox = %s, source_event_id = %s, source_message_id = %s, event_index = %s, event_type = %s, updated_at = %s WHERE task_id = %s", (link.account_id, link.mailbox, link.event_id, link.source_message_id, link.event_index, link.event_type, _db_time(now), task_id))
            return link

    def reserve_reply(self, consumption: PlanningReplyConsumption) -> PlanningReplyConsumption:
        consumption = PlanningReplyConsumption.model_validate(consumption)
        event_key = consumption.event_key
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_REPLY_COLUMNS} FROM planning_reply_consumptions WHERE operation_id = %s FOR UPDATE", (consumption.operation_id,))
            existing = cursor.fetchone()
            if existing is not None:
                existing_record = _reply_from_row(existing)
                if existing_record.event_key == event_key and existing_record.content_fingerprint == consumption.content_fingerprint:
                    return existing_record
                raise PlanningReplyAlreadyConsumedError("该回复操作标识已存在且内容不同，不能重复消费")
            cursor.execute(f"SELECT {_REPLY_COLUMNS} FROM planning_reply_consumptions WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s FOR UPDATE", event_key)
            if cursor.fetchone() is not None:
                raise PlanningReplyAlreadyConsumedError("该邮件事件已有回复消费记录，不能重复用于其他任务或方案版本")
            proposed_json = _json_dump(consumption.proposed_time.model_dump(mode="json")) if consumption.proposed_time is not None else None
            try:
                cursor.execute(
                    "INSERT INTO planning_reply_consumptions (operation_id, content_fingerprint, task_id, plan_version, communication_id, source_account_id, source_mailbox, source_event_id, source_message_id, reply_type, proposed_time_json, status, result_stage, result_plan_version, result_waiting_type, result_outcome, created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (consumption.operation_id, consumption.content_fingerprint, consumption.task_id, consumption.plan_version, consumption.communication_id, consumption.source_account_id, consumption.source_mailbox, consumption.source_event_id, consumption.source_message_id, consumption.reply_type.value, proposed_json, consumption.status.value, consumption.result_stage, consumption.result_plan_version, consumption.result_waiting_type, consumption.result_outcome, _db_time(consumption.created_at), _db_time(consumption.updated_at)),
                )
            except pymysql.err.IntegrityError as exc:
                raise PlanningReplyAlreadyConsumedError("该邮件事件已有回复消费记录，不能重复使用") from exc
            return consumption.model_copy(deep=True)

    def get_reply(self, operation_id: str) -> PlanningReplyConsumption | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_REPLY_COLUMNS} FROM planning_reply_consumptions WHERE operation_id = %s", (operation_id,))
            row = cursor.fetchone()
            return None if row is None else _reply_from_row(row)

    def get_reply_by_event(self, account_id: str, mailbox: str, event_id: str) -> PlanningReplyConsumption | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_REPLY_COLUMNS} FROM planning_reply_consumptions WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", (account_id, mailbox, event_id))
            row = cursor.fetchone()
            return None if row is None else _reply_from_row(row)

    def list_replies(self, *, task_id: str | None = None, status: ReplyConsumptionStatus | None = None, limit: int = 100) -> list[PlanningReplyConsumption]:
        sql = f"SELECT {_REPLY_COLUMNS} FROM planning_reply_consumptions WHERE 1=1"
        params: list[object] = []
        if task_id is not None:
            sql += " AND task_id = %s"
            params.append(task_id)
        if status is not None:
            if not isinstance(status, ReplyConsumptionStatus):
                raise ValueError("status 必须是 ReplyConsumptionStatus 或 None")
            sql += " AND status = %s"
            params.append(status.value)
        sql += " ORDER BY created_at ASC, operation_id ASC LIMIT %s"
        params.append(limit)
        with self._db.transaction() as cursor:
            cursor.execute(sql, params)
            return [_reply_from_row(row) for row in cursor.fetchall()]

    def update_reply_result(self, operation_id: str, *, status: ReplyConsumptionStatus, result_stage: str = "", result_plan_version: int | None = None, result_waiting_type: str = "", result_outcome: str = "") -> PlanningReplyConsumption:
        if not isinstance(status, ReplyConsumptionStatus):
            raise ValueError("status 必须是 ReplyConsumptionStatus")
        now = _utc_now()
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_REPLY_COLUMNS} FROM planning_reply_consumptions WHERE operation_id = %s FOR UPDATE", (operation_id,))
            row = cursor.fetchone()
            if row is None:
                raise KeyError(f"回复消费记录不存在：{operation_id}")
            cursor.execute("UPDATE planning_reply_consumptions SET status = %s, result_stage = %s, result_plan_version = %s, result_waiting_type = %s, result_outcome = %s, updated_at = %s WHERE operation_id = %s", (status.value, result_stage, result_plan_version, result_waiting_type, result_outcome, _db_time(now), operation_id))
            cursor.execute(f"SELECT {_REPLY_COLUMNS} FROM planning_reply_consumptions WHERE operation_id = %s", (operation_id,))
            return _reply_from_row(cursor.fetchone())

    def record_registration(self, registration: PlanningRegistration) -> PlanningRegistration:
        registration = PlanningRegistration.model_validate(registration)
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_REGISTRATION_COLUMNS} FROM planning_registrations WHERE task_id = %s FOR UPDATE", (registration.task_id,))
            existing_row = cursor.fetchone()
            if existing_row is not None:
                existing = _registration_from_row(existing_row)
                if existing.schedule_item_id == registration.schedule_item_id:
                    return existing
                raise ValueError("该任务已有其他登记记录，拒绝覆盖")
            cursor.execute("SELECT task_id FROM planning_registrations WHERE schedule_item_id = %s", (registration.schedule_item_id,))
            if cursor.fetchone() is not None:
                raise ValueError("该日程 ID 已被其他规划任务登记")
            try:
                cursor.execute("INSERT INTO planning_registrations (task_id, schedule_item_id, plan_version, registration_source, slot_json, registered_at, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)", (registration.task_id, registration.schedule_item_id, registration.plan_version, registration.registration_source, _json_dump(registration.slot.model_dump(mode="json")), _db_time(registration.registered_at), _db_time(registration.created_at)))
            except pymysql.err.IntegrityError as exc:
                raise ValueError("规划登记记录唯一约束冲突") from exc
            return registration.model_copy(deep=True)

    def get_registration(self, task_id: str) -> PlanningRegistration | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_REGISTRATION_COLUMNS} FROM planning_registrations WHERE task_id = %s", (task_id,))
            row = cursor.fetchone()
            return None if row is None else _registration_from_row(row)

    def list_registrations(self, *, limit: int = 100) -> list[PlanningRegistration]:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_REGISTRATION_COLUMNS} FROM planning_registrations ORDER BY created_at ASC, task_id ASC LIMIT %s", (limit,))
            return [_registration_from_row(row) for row in cursor.fetchall()]

    def record_direct_schedule(self, source: ScheduleMailSource) -> ScheduleMailSource:
        source = ScheduleMailSource.model_validate(source)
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
            try:
                cursor.execute("INSERT INTO schedule_mail_sources (item_id, source_account_id, source_mailbox, source_event_id, source_message_id, created_at) VALUES (%s, %s, %s, %s, %s, %s)", (source.item_id, source.account_id, source.mailbox, source.event_id, source.source_message_id, _db_time(source.created_at)))
            except pymysql.err.IntegrityError as exc:
                raise MailScheduleConflictError("该邮件事件或日程已直接登记，不能重复登记") from exc
            return source.model_copy(deep=True)

    def get_direct_schedule_source(self, account_id: str, mailbox: str, event_id: str) -> ScheduleMailSource | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_MAIL_SOURCE_COLUMNS} FROM schedule_mail_sources WHERE source_account_id = %s AND source_mailbox = %s AND source_event_id = %s", (account_id, mailbox, event_id))
            row = cursor.fetchone()
            return None if row is None else _mail_source_from_row(row)

    def get_direct_schedule_source_by_item(self, item_id: str) -> ScheduleMailSource | None:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_MAIL_SOURCE_COLUMNS} FROM schedule_mail_sources WHERE item_id = %s", (item_id,))
            row = cursor.fetchone()
            return None if row is None else _mail_source_from_row(row)

    def list_direct_schedule_sources(self) -> list[ScheduleMailSource]:
        with self._db.transaction() as cursor:
            cursor.execute(f"SELECT {_MAIL_SOURCE_COLUMNS} FROM schedule_mail_sources ORDER BY created_at ASC, item_id ASC")
            return [_mail_source_from_row(row) for row in cursor.fetchall()]

    def remove_direct_schedule_source(self, item_id: str) -> bool:
        with self._db.transaction() as cursor:
            acquire_schedule_write_lock(cursor)
            cursor.execute("DELETE FROM schedule_mail_sources WHERE item_id = %s", (item_id,))
            return cursor.rowcount > 0


__all__ = [
    "MemoryPlanningStore",
    "MySQLPlanningStore",
    "PlanningStore",
]
