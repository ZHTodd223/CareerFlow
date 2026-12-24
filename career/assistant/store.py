"""助手会话、消息、请求事件与实时授权的 SQLite 持久化。

只存助手 UI 需要的会话状态；MySQL 继续保存投递、材料与审批业务数据，LangGraph
检查点仍在原有 SQLite 文件中。这里不复制业务对象，也不保存模型内部思考。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

from config import ROOT
from career.assistant.scopes import DATA_SCOPE_ORDER, SCOPE_META

DEFAULT_ASSISTANT_DB = ROOT / ".runtime" / "assistant.db"
UNSET = object()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _message_from_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "role": row["role"],
        "createdAt": row["created_at"],
        "status": row["status"],
        "blocks": json.loads(row["blocks_json"]),
        "errorMessage": row["error_message"],
        "retryContext": json.loads(row["retry_json"]) if row["retry_json"] else None,
    }


def _session_from_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _text_from_blocks(blocks: list[dict]) -> str:
    return "\n\n".join(
        str(block.get("content", ""))
        for block in blocks
        if block.get("type") == "text" and block.get("content")
    ).strip()


@dataclass
class SessionHistory:
    session: dict
    messages: list[dict] = field(default_factory=list)
    authorizations: dict[str, dict] = field(default_factory=dict)
    pending: dict | None = None


class AssistantStore:
    """线程安全的本地 SQLite 存储；每次操作打开独立连接，适配 Agent 工作线程。"""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is not None:
            self.path = Path(path)
        else:
            from config import settings

            configured = settings.careerflow_assistant_db.strip()
            self.path = Path(configured) if configured else DEFAULT_ASSISTANT_DB
        self._init_lock = RLock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            with self._connection() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS assistant_sessions (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL DEFAULT 'local',
                        title TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS assistant_messages (
                        id TEXT PRIMARY KEY,
                        session_id TEXT NOT NULL REFERENCES assistant_sessions(id) ON DELETE CASCADE,
                        role TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        status TEXT NOT NULL,
                        blocks_json TEXT NOT NULL DEFAULT '[]',
                        error_message TEXT,
                        retry_json TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_assistant_messages_session
                        ON assistant_messages(session_id);
                    CREATE TABLE IF NOT EXISTS assistant_requests (
                        request_id TEXT PRIMARY KEY,
                        session_id TEXT NOT NULL REFERENCES assistant_sessions(id) ON DELETE CASCADE,
                        user_message_id TEXT,
                        assistant_message_id TEXT NOT NULL,
                        prompt_hash TEXT NOT NULL,
                        status TEXT NOT NULL,
                        error_code TEXT,
                        error_message TEXT,
                        created_at TEXT NOT NULL,
                        completed_at TEXT,
                        request_kind TEXT NOT NULL DEFAULT 'message',
                        retry_message_id TEXT,
                        continuation_scope TEXT,
                        auth_snapshot_json TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_assistant_requests_session
                        ON assistant_requests(session_id);
                    CREATE TABLE IF NOT EXISTS assistant_request_events (
                        request_id TEXT NOT NULL REFERENCES assistant_requests(request_id) ON DELETE CASCADE,
                        seq INTEGER NOT NULL,
                        event_type TEXT NOT NULL,
                        data_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        PRIMARY KEY (request_id, seq)
                    );
                    CREATE TABLE IF NOT EXISTS assistant_authorizations (
                        session_id TEXT NOT NULL REFERENCES assistant_sessions(id) ON DELETE CASCADE,
                        scope TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'none',
                        revision INTEGER NOT NULL DEFAULT 0,
                        requested_at TEXT,
                        decided_at TEXT,
                        resume_confirmed_at TEXT,
                        PRIMARY KEY (session_id, scope)
                    );
                    CREATE TABLE IF NOT EXISTS assistant_pending_authorizations (
                        session_id TEXT NOT NULL REFERENCES assistant_sessions(id) ON DELETE CASCADE,
                        scope TEXT NOT NULL,
                        assistant_message_id TEXT NOT NULL,
                        source_request_id TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        PRIMARY KEY (session_id, scope)
                    );
                    CREATE TABLE IF NOT EXISTS assistant_application_bindings (
                        application_id TEXT NOT NULL,
                        purpose TEXT NOT NULL,
                        session_id TEXT NOT NULL UNIQUE REFERENCES assistant_sessions(id) ON DELETE CASCADE,
                        job_identity TEXT NOT NULL,
                        snapshot_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (application_id, purpose)
                    );
                    CREATE INDEX IF NOT EXISTS idx_assistant_application_bindings_session
                        ON assistant_application_bindings(session_id);
                    """
                )
                self._ensure_request_columns(connection)
            self._initialized = True

    @staticmethod
    def _ensure_request_columns(connection: sqlite3.Connection) -> None:
        """给既有助手 SQLite 库补列：请求类型、重试目标、继续授权范围与授权快照。"""
        columns = {row[1] for row in connection.execute("PRAGMA table_info(assistant_requests)")}
        additions = (
            ("request_kind", "TEXT NOT NULL DEFAULT 'message'"),
            ("retry_message_id", "TEXT"),
            ("continuation_scope", "TEXT"),
            ("auth_snapshot_json", "TEXT"),
        )
        for name, ddl in additions:
            if name not in columns:
                connection.execute(f"ALTER TABLE assistant_requests ADD COLUMN {name} {ddl}")

    # ---- 会话 ----------------------------------------------------------

    def create_session(self, *, title: str = "新对话", user_id: str = "local") -> dict:
        now = utc_now()
        session = {
            "id": str(uuid4()),
            "title": title.strip()[:40] or "新对话",
            "createdAt": now,
            "updatedAt": now,
        }
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO assistant_sessions (id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (session["id"], user_id, session["title"], now, now),
            )
            for scope in DATA_SCOPE_ORDER:
                connection.execute(
                    "INSERT INTO assistant_authorizations (session_id, scope, status, revision) VALUES (?, ?, 'none', 0)",
                    (session["id"], scope),
                )
        return session

    def get_session(self, session_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM assistant_sessions WHERE id = ? AND user_id = 'local'", (session_id,)
            ).fetchone()
        return _session_from_row(row) if row is not None else None

    def list_sessions(self) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM assistant_sessions WHERE user_id = 'local' ORDER BY updated_at DESC, rowid DESC"
            ).fetchall()
        return [_session_from_row(row) for row in rows]

    def read_history(self, session_id: str | None = None) -> list[SessionHistory]:
        """一次读取本地会话及其历史，保证四组查询使用同一个 SQLite 快照。"""
        where = " WHERE s.user_id = 'local'"
        params = ()
        if session_id is not None:
            where += " AND s.id = ?"
            params = (session_id,)
        with self._connection() as connection:
            connection.execute("BEGIN")
            sessions = connection.execute(
                "SELECT s.* FROM assistant_sessions s" + where + " ORDER BY s.updated_at DESC, s.rowid DESC",
                params,
            )
            history = {row["id"]: SessionHistory(_session_from_row(row)) for row in sessions}
            if not history:
                return []
            for row in connection.execute(
                "SELECT m.* FROM assistant_messages m JOIN assistant_sessions s ON s.id = m.session_id"
                + where + " ORDER BY m.rowid", params,
            ):
                history[row["session_id"]].messages.append(_message_from_row(row))
            for row in connection.execute(
                "SELECT a.* FROM assistant_authorizations a JOIN assistant_sessions s ON s.id = a.session_id"
                + where, params,
            ):
                history[row["session_id"]].authorizations[row["scope"]] = dict(row)
            for row in connection.execute(
                "SELECT p.* FROM assistant_pending_authorizations p JOIN assistant_sessions s ON s.id = p.session_id"
                + where + " ORDER BY p.created_at", params,
            ):
                item = history[row["session_id"]]
                if item.pending is None:
                    item.pending = dict(row)
        return list(history.values())

    def touch_session(self, session_id: str, updated_at: str | None = None) -> bool:
        now = updated_at or utc_now()
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE assistant_sessions SET updated_at = ? WHERE id = ?", (now, session_id)
            )
            return cursor.rowcount == 1

    def rename_session(self, session_id: str, title: str) -> dict | None:
        cleaned = title.strip()[:40]
        if not cleaned:
            return None
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE assistant_sessions SET title = ?, updated_at = ? WHERE id = ?",
                (cleaned, utc_now(), session_id),
            )
            if cursor.rowcount != 1:
                return None
        return self.get_session(session_id)

    def auto_title(self, session_id: str, prompt: str) -> str | None:
        single_line = " ".join(prompt.split()).strip()
        if not single_line:
            return None
        title = single_line[:22] + ("…" if len(single_line) > 22 else "")
        with self._connection() as connection:
            connection.execute(
                "UPDATE assistant_sessions SET title = ?, updated_at = ? "
                "WHERE id = ? AND title = '新对话'",
                (title, utc_now(), session_id),
            )
            row = connection.execute("SELECT title FROM assistant_sessions WHERE id = ?", (session_id,)).fetchone()
        return row["title"] if row is not None else None

    def delete_session(self, session_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM assistant_sessions WHERE id = ?", (session_id,))
            return cursor.rowcount == 1

    # ---- 投递与会话的稳定绑定 -------------------------------------------

    @staticmethod
    def _binding_from_row(row: sqlite3.Row | None) -> dict | None:
        return dict(row) if row is not None else None

    def get_application_binding(self, application_id: str, purpose: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM assistant_application_bindings WHERE application_id = ? AND purpose = ?",
                (application_id, purpose),
            ).fetchone()
        return self._binding_from_row(row)

    def get_binding_for_session(self, session_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM assistant_application_bindings WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return self._binding_from_row(row)

    def bind_application_session(
        self,
        *,
        application_id: str,
        purpose: str,
        session_id: str,
        job_identity: str,
        snapshot_hash: str,
    ) -> dict | None:
        """按投递 ID + 用途记录唯一会话绑定；返回 None 表示会话不存在或已绑定其他投递/用途。"""
        now = utc_now()
        with self._connection() as connection:
            owner = connection.execute(
                "SELECT application_id, purpose FROM assistant_application_bindings WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if owner is not None and (
                owner["application_id"] != application_id or owner["purpose"] != purpose
            ):
                return None
            session_row = connection.execute(
                "SELECT 1 FROM assistant_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if session_row is None:
                return None
            try:
                connection.execute(
                    "DELETE FROM assistant_application_bindings WHERE application_id = ? AND purpose = ?",
                    (application_id, purpose),
                )
                connection.execute(
                    "INSERT INTO assistant_application_bindings "
                    "(application_id, purpose, session_id, job_identity, snapshot_hash, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (application_id, purpose, session_id, job_identity, snapshot_hash, now, now),
                )
            except sqlite3.IntegrityError:
                return None
        return self.get_binding_for_session(session_id)

    # ---- 消息 ----------------------------------------------------------

    def add_message(
        self,
        session_id: str,
        *,
        role: str,
        blocks: list[dict] | None = None,
        status: str = "complete",
        error_message: str | None = None,
        retry_context: dict | None = None,
        message_id: str | None = None,
        created_at: str | None = None,
    ) -> dict:
        now = created_at or utc_now()
        message_id = message_id or str(uuid4())
        blocks = blocks or []
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO assistant_messages "
                "(id, session_id, role, created_at, status, blocks_json, error_message, retry_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    message_id, session_id, role, now, status, _json(blocks),
                    error_message, _json(retry_context) if retry_context is not None else None,
                ),
            )
            connection.execute(
                "UPDATE assistant_sessions SET updated_at = ? WHERE id = ?", (now, session_id)
            )
        return self.get_message(message_id)

    def get_message(self, message_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM assistant_messages WHERE id = ?", (message_id,)).fetchone()
        return _message_from_row(row) if row is not None else None

    def get_message_session_id(self, message_id: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute("SELECT session_id FROM assistant_messages WHERE id = ?", (message_id,)).fetchone()
        return row["session_id"] if row is not None else None

    def list_messages(self, session_id: str) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM assistant_messages WHERE session_id = ? ORDER BY rowid ASC", (session_id,)
            ).fetchall()
        return [_message_from_row(row) for row in rows]

    def update_message(
        self,
        message_id: str,
        *,
        blocks: Any = UNSET,
        status: Any = UNSET,
        error_message: Any = UNSET,
        retry_context: Any = UNSET,
        touch: bool = True,
    ) -> bool:
        assignments: list[str] = []
        values: list[Any] = []
        if blocks is not UNSET:
            assignments.append("blocks_json = ?")
            values.append(_json(blocks))
        if status is not UNSET:
            assignments.append("status = ?")
            values.append(status)
        if error_message is not UNSET:
            assignments.append("error_message = ?")
            values.append(error_message)
        if retry_context is not UNSET:
            assignments.append("retry_json = ?")
            values.append(_json(retry_context) if retry_context is not None else None)
        if not assignments:
            return self.get_message(message_id) is not None
        with self._connection() as connection:
            row = connection.execute(
                "SELECT session_id FROM assistant_messages WHERE id = ?", (message_id,)
            ).fetchone()
            if row is None:
                return False
            values.append(message_id)
            connection.execute(
                f"UPDATE assistant_messages SET {', '.join(assignments)} WHERE id = ?", values
            )
            if touch:
                connection.execute(
                    "UPDATE assistant_sessions SET updated_at = ? WHERE id = ?", (utc_now(), row["session_id"])
                )
        return True

    def _history_turn_allowed(self, assistant_message_id: str, authorized: dict[str, int]) -> bool:
        """判断一条历史回答是否仍可用于再次发给模型。

        历史展示与发送给模型是两件事：只有生成该回答时所用授权快照的每个 revision
        至今仍然有效，才把它继续作为模型上下文。撤销、简历版本替换或重启清空授权后
        旧回答仍展示在界面，但不会再被发送给模型。
        """
        with self._connection() as connection:
            row = connection.execute(
                "SELECT auth_snapshot_json FROM assistant_requests "
                "WHERE assistant_message_id = ? AND status = 'completed' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (assistant_message_id,),
            ).fetchone()
        if row is None or row["auth_snapshot_json"] is None:
            # 旧库遗留记录没有授权快照，无法证明仍可外发；保守地不再作为模型上下文。
            return False
        try:
            snapshot = json.loads(row["auth_snapshot_json"])
        except (TypeError, ValueError):
            return False
        if not isinstance(snapshot, dict):
            return False
        for scope, revision in snapshot.items():
            if authorized.get(scope) != revision:
                return False
        return True

    def history_for_model(
        self, session_id: str, limit: int, *, authorized: dict[str, int] | None = None
    ) -> list[dict]:
        """把已完成问答还原为模型消息；失败/取消的半轮不进入历史。

        ``authorized`` 为当前仍有效授权 scope → revision；传入时只保留其授权快照
        仍完全有效的回答。为 None 时不按授权过滤（仅用于历史展示测试等不发送模型场景）。
        """
        turns: list[tuple[str, str]] = []
        pending_question: str | None = None
        pending_answer: str | None = None
        for message in self.list_messages(session_id):
            if message["role"] == "user":
                if pending_question is not None and pending_answer is not None:
                    turns.append((pending_question, pending_answer))
                pending_question = _text_from_blocks(message["blocks"])
                pending_answer = None
            elif message["role"] == "assistant" and message["status"] == "complete":
                text = _text_from_blocks(message["blocks"])
                if pending_question is not None and text:
                    # 同一用户提示后可能有拒绝回答 + 授权后续答；只保留最后完整答复。
                    # 无当前有效授权支撑的旧回答只展示，不再进入模型上下文。
                    if authorized is None or self._history_turn_allowed(message["id"], authorized):
                        pending_answer = text
        if pending_question is not None and pending_answer is not None:
            turns.append((pending_question, pending_answer))
        recent = turns[-max(0, limit):] if limit > 0 else []
        messages: list[dict] = []
        for question, answer in recent:
            messages.append({"role": "user", "content": question})
            messages.append({"role": "assistant", "content": answer})
        return messages

    # ---- 请求与事件 ----------------------------------------------------

    def create_request(
        self,
        *,
        request_id: str,
        session_id: str,
        assistant_message_id: str,
        user_message_id: str | None,
        prompt_hash: str,
        created_at: str | None = None,
        request_kind: str = "message",
        retry_message_id: str | None = None,
        continuation_scope: str | None = None,
        auth_snapshot: dict[str, int] | None = None,
    ) -> dict:
        now = created_at or utc_now()
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO assistant_requests "
                "(request_id, session_id, user_message_id, assistant_message_id, prompt_hash, status, created_at, "
                "request_kind, retry_message_id, continuation_scope, auth_snapshot_json) "
                "VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)",
                (
                    request_id, session_id, user_message_id, assistant_message_id, prompt_hash, now,
                    request_kind, retry_message_id, continuation_scope,
                    json.dumps(auth_snapshot or {}, ensure_ascii=False, separators=(",", ":")),
                ),
            )
        return self.get_request(request_id) or {}

    def get_request(self, request_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM assistant_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def update_request_status(
        self,
        request_id: str,
        *,
        status: str,
        error_code: str | None = None,
        error_message: str | None = None,
        completed_at: str | None = None,
    ) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE assistant_requests SET status = ?, error_code = ?, error_message = ?, completed_at = ? "
                "WHERE request_id = ?",
                (status, error_code, error_message, completed_at or utc_now(), request_id),
            )
            return cursor.rowcount == 1

    def append_request_event(self, request_id: str, event_type: str, data: dict) -> int:
        now = utc_now()
        with self._connection() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM assistant_request_events WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            seq = int(row["next_seq"])
            connection.execute(
                "INSERT INTO assistant_request_events (request_id, seq, event_type, data_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (request_id, seq, event_type, _json(data), now),
            )
        return seq

    def list_request_events(self, request_id: str) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT seq, event_type, data_json, created_at FROM assistant_request_events "
                "WHERE request_id = ? ORDER BY seq ASC",
                (request_id,),
            ).fetchall()
        return [
            {
                "seq": int(row["seq"]),
                "type": row["event_type"],
                "data": json.loads(row["data_json"]),
                "createdAt": row["created_at"],
            }
            for row in rows
        ]

    # ---- 实时授权 ------------------------------------------------------

    def ensure_authorizations(self, session_id: str) -> list[dict]:
        with self._connection() as connection:
            exists = connection.execute(
                "SELECT 1 FROM assistant_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if exists is None:
                return []
            for scope in DATA_SCOPE_ORDER:
                connection.execute(
                    "INSERT OR IGNORE INTO assistant_authorizations (session_id, scope, status, revision) "
                    "VALUES (?, ?, 'none', 0)",
                    (session_id, scope),
                )
            rows = connection.execute(
                "SELECT * FROM assistant_authorizations WHERE session_id = ?", (session_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def get_authorization_rows(self, session_id: str) -> dict[str, dict]:
        rows = self.ensure_authorizations(session_id)
        return {row["scope"]: row for row in rows}

    def set_authorization(
        self,
        session_id: str,
        scope: str,
        *,
        status: str,
        bump: bool = True,
        requested_at: str | None | object = UNSET,
        decided_at: str | None | object = UNSET,
        resume_confirmed_at: str | None | object = UNSET,
    ) -> dict:
        self.ensure_authorizations(session_id)
        assignments = ["status = ?"]
        values: list[Any] = [status]
        if bump:
            assignments.append("revision = revision + 1")
        if requested_at is not UNSET:
            assignments.append("requested_at = ?")
            values.append(requested_at)
        if decided_at is not UNSET:
            assignments.append("decided_at = ?")
            values.append(decided_at)
        if resume_confirmed_at is not UNSET:
            assignments.append("resume_confirmed_at = ?")
            values.append(resume_confirmed_at)
        values.extend([session_id, scope])
        with self._connection() as connection:
            connection.execute(
                f"UPDATE assistant_authorizations SET {', '.join(assignments)} "
                "WHERE session_id = ? AND scope = ?",
                values,
            )
            row = connection.execute(
                "SELECT * FROM assistant_authorizations WHERE session_id = ? AND scope = ?",
                (session_id, scope),
            ).fetchone()
        return dict(row)

    def set_pending_authorization(
        self, session_id: str, scope: str, assistant_message_id: str, source_request_id: str
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO assistant_pending_authorizations "
                "(session_id, scope, assistant_message_id, source_request_id, created_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(session_id, scope) DO UPDATE SET "
                "assistant_message_id = excluded.assistant_message_id, "
                "source_request_id = excluded.source_request_id, created_at = excluded.created_at",
                (session_id, scope, assistant_message_id, source_request_id, utc_now()),
            )

    def get_pending_authorizations(self, session_id: str) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM assistant_pending_authorizations WHERE session_id = ? ORDER BY created_at ASC",
                (session_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_pending_authorization(self, session_id: str, scope: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM assistant_pending_authorizations WHERE session_id = ? AND scope = ?",
                (session_id, scope),
            )
            return cursor.rowcount == 1

    def clear_pending_authorizations(self, session_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM assistant_pending_authorizations WHERE session_id = ?", (session_id,)
            )

    # ---- 重启恢复 ------------------------------------------------------

    def recover_after_restart(self) -> list[dict]:
        """中止遗留 running 请求并清除所有实时授权；历史消息仍保留。"""
        now = utc_now()
        recovered: list[dict] = []
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM assistant_requests WHERE status = 'running'"
            ).fetchall()
            for row in rows:
                request = dict(row)
                connection.execute(
                    "UPDATE assistant_requests SET status = 'failed', error_code = 'server_restarted', "
                    "error_message = ?, completed_at = ? WHERE request_id = ?",
                    ("服务重启，未完成的本轮请求已中止；请重新发送。", now, request["request_id"]),
                )
                connection.execute(
                    "UPDATE assistant_messages SET status = 'failed', error_message = ? "
                    "WHERE id = ? AND status = 'generating'",
                    ("服务重启，未完成的本轮请求已中止；请重试。", request["assistant_message_id"]),
                )
                recovered.append(request)
            connection.execute(
                "UPDATE assistant_authorizations SET status = 'none', revision = revision + 1, "
                "requested_at = NULL, decided_at = NULL "
                "WHERE status IN ('authorized', 'pending')"
            )
            connection.execute("DELETE FROM assistant_pending_authorizations")
        return recovered

    def scope_meta(self, scope: str) -> dict:
        return SCOPE_META[scope]


__all__ = [
    "AssistantStore",
    "DEFAULT_ASSISTANT_DB",
    "UNSET",
    "utc_now",
]
