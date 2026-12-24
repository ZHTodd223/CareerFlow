"""邮件持久化：SQLite 保存已解析邮件与每个文件夹的处理进度。

邮件去重键为 (account_id, mailbox, message_id)，游标主键为 (account_id, mailbox)。
邮件与游标在同一 SQLite 事务中提交，进程重启后从已提交游标继续。
"""
from abc import ABC, abstractmethod
import json
from pathlib import Path
import sqlite3
import threading

from career.mail.models import (
    MailboxKey,
    MailCursor,
    MailCursorError,
    MailMessage,
    MailSyncFailure,
)


class MailStorageError(RuntimeError):
    """邮件库读写失败；调用方保留旧游标并在下次重试。"""


class MailRepository(ABC):
    """同步服务依赖的邮件与游标存取接口。"""

    @abstractmethod
    def get_cursor(self, mailbox: MailboxKey) -> MailCursor | None:
        """读取一个文件夹的已提交游标；从未成功同步时返回 None。"""

    @abstractmethod
    def commit_sync(
        self,
        messages: list[MailMessage],
        cursor: MailCursor | None,
        *,
        failure_updates: list[MailSyncFailure] | None = None,
        resolved_failure_uids: list[int] | None = None,
    ) -> int:
        """同一事务写入新邮件、更新游标与失败记录，返回实际新插入的邮件数。"""

    @abstractmethod
    def list_messages(
        self,
        mailbox: MailboxKey | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[MailMessage]:
        """供 B2/调用方读取已落库邮件；可按文件夹过滤，按账户/文件夹/UID 排序。"""

    def list_failures(
        self,
        mailbox: MailboxKey | None = None,
        *,
        uid_validity: int | None = None,
    ) -> list[MailSyncFailure]:
        """读取待重试的解析失败记录；旧的自定义仓储默认无持久化失败记录。"""
        return []


class SqliteMailRepository(MailRepository):
    """单文件 SQLite 实现；标准库 sqlite3，无额外依赖。"""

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
                CREATE TABLE IF NOT EXISTS mail_cursors (
                    account_id TEXT NOT NULL,
                    mailbox TEXT NOT NULL,
                    uid_validity INTEGER NOT NULL,
                    last_uid INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (account_id, mailbox)
                );
                CREATE TABLE IF NOT EXISTS mail_messages (
                    account_id TEXT NOT NULL,
                    mailbox TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    uid INTEGER NOT NULL,
                    uid_validity INTEGER NOT NULL,
                    subject TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    body_text TEXT NOT NULL,
                    has_attachments INTEGER NOT NULL,
                    is_read INTEGER NOT NULL,
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (account_id, mailbox, message_id)
                );
                CREATE INDEX IF NOT EXISTS idx_mail_messages_scope_uid
                ON mail_messages (account_id, mailbox, uid);
                CREATE TABLE IF NOT EXISTS mail_sync_failures (
                    account_id TEXT NOT NULL,
                    mailbox TEXT NOT NULL,
                    uid_validity INTEGER NOT NULL,
                    uid INTEGER NOT NULL,
                    error TEXT NOT NULL,
                    attempts INTEGER NOT NULL,
                    first_failed_at TEXT NOT NULL,
                    last_failed_at TEXT NOT NULL,
                    PRIMARY KEY (account_id, mailbox, uid_validity, uid)
                );
                """
            )
        except sqlite3.Error as exc:
            raise MailStorageError("无法初始化邮件持久化存储") from exc

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> "SqliteMailRepository":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def get_cursor(self, mailbox: MailboxKey) -> MailCursor | None:
        with self._lock:
            try:
                row = self._connection.execute(
                    """
                    SELECT account_id, mailbox, uid_validity, last_uid, updated_at
                    FROM mail_cursors WHERE account_id = ? AND mailbox = ?
                    """,
                    (mailbox.account_id, mailbox.mailbox),
                ).fetchone()
            except sqlite3.Error as exc:
                raise MailStorageError("读取邮件处理进度失败") from exc
        if row is None:
            return None
        try:
            return MailCursor(
                mailbox=MailboxKey(
                    account_id=row["account_id"], mailbox=row["mailbox"]
                ),
                uid_validity=row["uid_validity"],
                last_uid=row["last_uid"],
                updated_at=row["updated_at"],
            )
        except (ValueError, TypeError) as exc:
            raise MailCursorError("持久化的邮件游标已损坏") from exc

    def commit_sync(
        self,
        messages: list[MailMessage],
        cursor: MailCursor | None,
        *,
        failure_updates: list[MailSyncFailure] | None = None,
        resolved_failure_uids: list[int] | None = None,
    ) -> int:
        inserted = 0
        with self._lock:
            try:
                with self._connection:
                    for message in messages:
                        result = self._connection.execute(
                            """
                            INSERT OR IGNORE INTO mail_messages (
                                account_id, mailbox, message_id, uid, uid_validity,
                                subject, sender, received_at, body_text,
                                has_attachments, is_read, warnings_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                message.mailbox.account_id,
                                message.mailbox.mailbox,
                                message.message_id,
                                message.uid,
                                message.uid_validity,
                                message.subject,
                                message.sender,
                                message.received_at.isoformat(),
                                message.body_text,
                                int(message.has_attachments),
                                int(message.is_read),
                                json.dumps(message.warnings, ensure_ascii=False),
                            ),
                        )
                        if result.rowcount > 0:
                            inserted += 1
                    if cursor is not None:
                        # 旧 UIDVALIDITY 的失败记录不再可解释，随新游标一起清理。
                        self._connection.execute(
                            """
                            DELETE FROM mail_sync_failures
                            WHERE account_id = ? AND mailbox = ? AND uid_validity != ?
                            """,
                            (
                                cursor.mailbox.account_id,
                                cursor.mailbox.mailbox,
                                cursor.uid_validity,
                            ),
                        )
                        resolved = sorted(set(resolved_failure_uids or ()))
                        if resolved:
                            placeholders = ",".join("?" for _ in resolved)
                            self._connection.execute(
                                f"""
                                DELETE FROM mail_sync_failures
                                WHERE account_id = ? AND mailbox = ?
                                  AND uid_validity = ? AND uid IN ({placeholders})
                                """,
                                (
                                    cursor.mailbox.account_id,
                                    cursor.mailbox.mailbox,
                                    cursor.uid_validity,
                                    *resolved,
                                ),
                            )
                    for failure in failure_updates or []:
                        self._connection.execute(
                            """
                            INSERT INTO mail_sync_failures (
                                account_id, mailbox, uid_validity, uid, error,
                                attempts, first_failed_at, last_failed_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(account_id, mailbox, uid_validity, uid)
                            DO UPDATE SET
                                error = excluded.error,
                                attempts = excluded.attempts,
                                first_failed_at = excluded.first_failed_at,
                                last_failed_at = excluded.last_failed_at
                            """,
                            (
                                failure.mailbox.account_id,
                                failure.mailbox.mailbox,
                                failure.uid_validity,
                                failure.uid,
                                failure.error,
                                failure.attempts,
                                failure.first_failed_at.isoformat(),
                                failure.last_failed_at.isoformat(),
                            ),
                        )
                    if cursor is not None:
                        self._connection.execute(
                            """
                            INSERT INTO mail_cursors (
                                account_id, mailbox, uid_validity, last_uid, updated_at
                            ) VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(account_id, mailbox) DO UPDATE SET
                                uid_validity = excluded.uid_validity,
                                last_uid = excluded.last_uid,
                                updated_at = excluded.updated_at
                            """,
                            (
                                cursor.mailbox.account_id,
                                cursor.mailbox.mailbox,
                                cursor.uid_validity,
                                cursor.last_uid,
                                cursor.updated_at.isoformat(),
                            ),
                        )
            except sqlite3.Error as exc:
                raise MailStorageError("写入邮件或处理进度失败") from exc
        return inserted

    def list_failures(
        self,
        mailbox: MailboxKey | None = None,
        *,
        uid_validity: int | None = None,
    ) -> list[MailSyncFailure]:
        if uid_validity is not None and (
            isinstance(uid_validity, bool)
            or not isinstance(uid_validity, int)
            or uid_validity < 1
        ):
            raise ValueError("uid_validity 必须是正整数或 None")
        clauses: list[str] = []
        params: list[object] = []
        if mailbox is not None:
            clauses.append("account_id = ? AND mailbox = ?")
            params.extend((mailbox.account_id, mailbox.mailbox))
        if uid_validity is not None:
            clauses.append("uid_validity = ?")
            params.append(uid_validity)
        sql = (
            "SELECT account_id, mailbox, uid_validity, uid, error, attempts, "
            "first_failed_at, last_failed_at FROM mail_sync_failures"
        )
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY account_id, mailbox, uid_validity, uid"
        with self._lock:
            try:
                rows = self._connection.execute(sql, params).fetchall()
            except sqlite3.Error as exc:
                raise MailStorageError("读取邮件失败记录失败") from exc
        failures: list[MailSyncFailure] = []
        for row in rows:
            try:
                failures.append(
                    MailSyncFailure(
                        mailbox=MailboxKey(
                            account_id=row["account_id"], mailbox=row["mailbox"]
                        ),
                        uid=row["uid"],
                        uid_validity=row["uid_validity"],
                        error=row["error"],
                        attempts=row["attempts"],
                        first_failed_at=row["first_failed_at"],
                        last_failed_at=row["last_failed_at"],
                    )
                )
            except (ValueError, TypeError) as exc:
                raise MailStorageError("已保存邮件失败记录无法读取") from exc
        return failures

    def list_messages(
        self,
        mailbox: MailboxKey | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[MailMessage]:
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset 必须是非负整数")
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
        ):
            raise ValueError("limit 必须是正整数或 None")

        clauses: list[str] = []
        params: list[object] = []
        if mailbox is not None:
            clauses.append("account_id = ? AND mailbox = ?")
            params.extend((mailbox.account_id, mailbox.mailbox))
        sql = (
            "SELECT account_id, mailbox, message_id, uid, uid_validity, subject, "
            "sender, received_at, body_text, has_attachments, is_read, warnings_json "
            "FROM mail_messages"
        )
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY account_id, mailbox, uid, message_id"
        params_for_query: list[object] = list(params)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params_for_query.extend((limit, offset))
        elif offset:
            sql += " LIMIT -1 OFFSET ?"
            params_for_query.append(offset)

        with self._lock:
            try:
                rows = self._connection.execute(sql, params_for_query).fetchall()
            except sqlite3.Error as exc:
                raise MailStorageError("读取已保存邮件失败") from exc
        messages: list[MailMessage] = []
        for row in rows:
            try:
                messages.append(
                    MailMessage(
                        mailbox=MailboxKey(
                            account_id=row["account_id"], mailbox=row["mailbox"]
                        ),
                        message_id=row["message_id"],
                        uid=row["uid"],
                        uid_validity=row["uid_validity"],
                        subject=row["subject"],
                        sender=row["sender"],
                        received_at=row["received_at"],
                        body_text=row["body_text"],
                        has_attachments=bool(row["has_attachments"]),
                        is_read=bool(row["is_read"]),
                        warnings=json.loads(row["warnings_json"]),
                    )
                )
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                raise MailStorageError("已保存邮件记录无法读取") from exc
        return messages

    def count_messages(self, mailbox: MailboxKey | None = None) -> int:
        sql = "SELECT COUNT(*) AS total FROM mail_messages"
        params: tuple[object, ...] = ()
        if mailbox is not None:
            sql += " WHERE account_id = ? AND mailbox = ?"
            params = (mailbox.account_id, mailbox.mailbox)
        with self._lock:
            try:
                row = self._connection.execute(sql, params).fetchone()
            except sqlite3.Error as exc:
                raise MailStorageError("统计已保存邮件失败") from exc
        return int(row["total"])
