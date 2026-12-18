"""招聘邮件事件的幂等持久化接口与内存/SQLite 实现。

事件保存以一封邮件为原子单元：同一 mailbox + source_message_id 已有事件时直接
返回已有记录，不覆盖、不新增；模型失败或入库失败不会留下半批事件。
去重键为 (account_id, mailbox, source_message_id, event_index, event_type)。
"""
from abc import ABC, abstractmethod
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import threading

from career.mail.events import (
    JobMailEvent,
    MailEventStatus,
    MailEventStorageError,
    MailEventType,
)
from career.mail.models import MailboxKey, MailMessage

_EVENT_COLUMNS = (
    "account_id, mailbox, source_message_id, event_index, event_type, "
    "event_id, status, company, position, event_time, location, deadline, "
    "evidence_json, warnings_json, extracted_at"
)


def _check_events_for_message(message: MailMessage, events: list[JobMailEvent]) -> None:
    """保存前防御性校验：事件必须属于该邮件，且批内去重键与 event_id 唯一。"""
    if not events:
        raise ValueError("保存事件前至少需要一个事件")
    keys: set[tuple[int, MailEventType]] = set()
    ids: set[str] = set()
    for event in events:
        if event.mailbox != message.mailbox or event.source_message_id != message.message_id:
            raise ValueError("事件必须属于待保存的来源邮件")
        key = (event.event_index, event.event_type)
        if key in keys:
            raise ValueError("同一邮件的 event_index 与 event_type 不能重复")
        if event.event_id in ids:
            raise ValueError("同一批事件的 event_id 不能重复")
        keys.add(key)
        ids.add(event.event_id)


class MailEventRepository(ABC):
    """事件存储抽象：读事件、按邮件读取、原子且幂等地保存一批抽取结果。"""

    @abstractmethod
    def list_events(
        self,
        mailbox: MailboxKey | None = None,
        *,
        source_message_id: str | None = None,
    ) -> list[JobMailEvent]:
        """列出事件；可按文件夹与来源邮件过滤，返回稳定顺序的副本。"""

    @abstractmethod
    def get_message_events(
        self, mailbox: MailboxKey, source_message_id: str
    ) -> list[JobMailEvent]:
        """读取一封邮件已保存的全部事件；未处理过返回空列表。"""

    @abstractmethod
    def save_extraction(
        self, message: MailMessage, events: list[JobMailEvent]
    ) -> list[JobMailEvent]:
        """原子保存一封邮件的抽取结果；该邮件已有事件时返回已有事件。

        实现必须保证重复调用不会产生重复事件，也不会部分写入。
        """


class MemoryMailEventRepository(MailEventRepository):
    """不依赖外部文件的默认实现；按邮件整体幂等保存。"""

    def __init__(self) -> None:
        self._events: dict[tuple[str, str, str], list[JobMailEvent]] = {}
        self._lock = threading.RLock()

    def list_events(
        self,
        mailbox: MailboxKey | None = None,
        *,
        source_message_id: str | None = None,
    ) -> list[JobMailEvent]:
        result: list[JobMailEvent] = []
        with self._lock:
            for stored in self._events.values():
                for event in stored:
                    if mailbox is not None and event.mailbox != mailbox:
                        continue
                    if (
                        source_message_id is not None
                        and event.source_message_id != source_message_id
                    ):
                        continue
                    result.append(event.model_copy(deep=True))
        result.sort(
            key=lambda item: (
                item.mailbox.account_id,
                item.mailbox.mailbox,
                item.source_message_id,
                item.event_index,
                item.event_type.value,
            )
        )
        return result

    def get_message_events(
        self, mailbox: MailboxKey, source_message_id: str
    ) -> list[JobMailEvent]:
        key = (mailbox.account_id, mailbox.mailbox, source_message_id)
        with self._lock:
            stored = self._events.get(key, [])
            return [event.model_copy(deep=True) for event in stored]

    def save_extraction(
        self, message: MailMessage, events: list[JobMailEvent]
    ) -> list[JobMailEvent]:
        _check_events_for_message(message, events)
        key = (
            message.mailbox.account_id,
            message.mailbox.mailbox,
            message.message_id,
        )
        with self._lock:
            existing = self._events.get(key)
            if existing is not None:
                return [event.model_copy(deep=True) for event in existing]
            stored = [event.model_copy(deep=True) for event in events]
            stored.sort(key=lambda item: (item.event_index, item.event_type.value))
            self._events[key] = stored
            return [event.model_copy(deep=True) for event in stored]


class SqliteMailEventRepository(MailEventRepository):
    """标准库 SQLite 实现；默认与 B1 邮件库位于同一本地 .runtime/mail.db。"""

    def __init__(self, path: str | Path = ".runtime/mail.db") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        self._lock = threading.RLock()
        try:
            self._connection = sqlite3.connect(
                self.path, timeout=5.0, check_same_thread=False
            )
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA busy_timeout = 5000")
            if self.path != ":memory:":
                self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS mail_events (
                    account_id TEXT NOT NULL,
                    mailbox TEXT NOT NULL,
                    source_message_id TEXT NOT NULL,
                    event_index INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    event_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    company TEXT NOT NULL,
                    position TEXT NOT NULL,
                    event_time TEXT,
                    location TEXT NOT NULL,
                    deadline TEXT,
                    evidence_json TEXT NOT NULL,
                    warnings_json TEXT NOT NULL,
                    extracted_at TEXT NOT NULL,
                    PRIMARY KEY (
                        account_id, mailbox, source_message_id, event_index, event_type
                    )
                );
                CREATE INDEX IF NOT EXISTS idx_mail_events_message
                ON mail_events (account_id, mailbox, source_message_id);
                """
            )
        except sqlite3.Error as exc:
            # 初始化中途失败时不能把已打开的连接留给 GC（Windows 上会锁住文件，
            # 也让查询工具无法真正保证连接生命周期）；仅清理资源后按原错误抛出。
            connection = getattr(self, "_connection", None)
            if connection is not None:
                try:
                    connection.close()
                except sqlite3.Error:
                    pass
            raise MailEventStorageError("无法初始化招聘邮件事件存储") from exc

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> "SqliteMailEventRepository":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _row_to_event(self, row: sqlite3.Row) -> JobMailEvent:
        event_time = row["event_time"]
        deadline = row["deadline"]
        return JobMailEvent(
            event_id=row["event_id"],
            mailbox=MailboxKey(
                account_id=row["account_id"], mailbox=row["mailbox"]
            ),
            source_message_id=row["source_message_id"],
            event_index=row["event_index"],
            event_type=MailEventType(row["event_type"]),
            status=MailEventStatus(row["status"]),
            company=row["company"],
            position=row["position"],
            event_time=datetime.fromisoformat(event_time) if event_time else None,
            location=row["location"],
            deadline=datetime.fromisoformat(deadline) if deadline else None,
            evidence=json.loads(row["evidence_json"]),
            warnings=json.loads(row["warnings_json"]),
            extracted_at=datetime.fromisoformat(row["extracted_at"]),
        )

    def _parse_rows(self, rows: list[sqlite3.Row]) -> list[JobMailEvent]:
        try:
            return [self._row_to_event(row) for row in rows]
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise MailEventStorageError("已保存招聘邮件事件无法读取") from exc

    def _select_message_rows(
        self, mailbox: MailboxKey, source_message_id: str
    ) -> list[sqlite3.Row]:
        return self._connection.execute(
            f"SELECT {_EVENT_COLUMNS} FROM mail_events "
            "WHERE account_id = ? AND mailbox = ? AND source_message_id = ? "
            "ORDER BY event_index, event_type",
            (mailbox.account_id, mailbox.mailbox, source_message_id),
        ).fetchall()

    def list_events(
        self,
        mailbox: MailboxKey | None = None,
        *,
        source_message_id: str | None = None,
    ) -> list[JobMailEvent]:
        clauses: list[str] = []
        params: list[object] = []
        if mailbox is not None:
            clauses.append("account_id = ? AND mailbox = ?")
            params.extend((mailbox.account_id, mailbox.mailbox))
        if source_message_id is not None:
            clauses.append("source_message_id = ?")
            params.append(source_message_id)
        sql = f"SELECT {_EVENT_COLUMNS} FROM mail_events"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY account_id, mailbox, source_message_id, event_index, event_type"
        with self._lock:
            try:
                rows = self._connection.execute(sql, params).fetchall()
            except sqlite3.Error as exc:
                raise MailEventStorageError("读取招聘邮件事件失败") from exc
            return self._parse_rows(rows)

    def get_message_events(
        self, mailbox: MailboxKey, source_message_id: str
    ) -> list[JobMailEvent]:
        with self._lock:
            try:
                rows = self._select_message_rows(mailbox, source_message_id)
            except sqlite3.Error as exc:
                raise MailEventStorageError("读取招聘邮件事件失败") from exc
            return self._parse_rows(rows)

    def save_extraction(
        self, message: MailMessage, events: list[JobMailEvent]
    ) -> list[JobMailEvent]:
        _check_events_for_message(message, events)
        with self._lock:
            try:
                with self._connection:
                    existing = self._select_message_rows(
                        message.mailbox, message.message_id
                    )
                    if not existing:
                        for event in events:
                            self._connection.execute(
                                "INSERT INTO mail_events ("
                                "account_id, mailbox, source_message_id, event_index, "
                                "event_type, event_id, status, company, position, "
                                "event_time, location, deadline, evidence_json, "
                                "warnings_json, extracted_at"
                                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                (
                                    message.mailbox.account_id,
                                    message.mailbox.mailbox,
                                    message.message_id,
                                    event.event_index,
                                    event.event_type.value,
                                    event.event_id,
                                    event.status.value,
                                    event.company,
                                    event.position,
                                    event.event_time.isoformat() if event.event_time else None,
                                    event.location,
                                    event.deadline.isoformat() if event.deadline else None,
                                    json.dumps(event.evidence, ensure_ascii=False),
                                    json.dumps(event.warnings, ensure_ascii=False),
                                    event.extracted_at.isoformat(),
                                ),
                            )
                    rows = self._select_message_rows(
                        message.mailbox, message.message_id
                    )
            except sqlite3.Error as exc:
                raise MailEventStorageError("保存招聘邮件事件失败") from exc
            return self._parse_rows(rows)
