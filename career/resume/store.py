"""本地简历工作区与不可变确认版本的 SQLite 持久化。

不复制模型、匹配或材料规则：这里只保存 ``ResumeRecord`` 草稿、PDF 原件、
不可变 ``ConfirmedResume`` 快照及当前生效指针。单用户本地应用使用 WAL +
显式 ``BEGIN IMMEDIATE`` 事务，确认成功后才切换生效版本。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Callable, Iterator
from uuid import uuid4

from config import ROOT
from career.resume.service import (
    ResumeConflictError,
    ResumeNotFoundError,
    ResumePersistenceError,
    ResumeWorkflowError,
)
from career.schemas import ConfirmedResume, JobPreferences, ResumeProfile, ResumeRecord

DEFAULT_RESUME_DB = ROOT / ".runtime" / "resume.db"
WORKSPACE_ID = "local"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _from_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


def resume_content_fingerprint(
    profile: ResumeProfile,
    preferences: JobPreferences,
    user_fields: set[str] | list[str],
) -> str:
    """只对业务内容与来源标记做指纹；确认时间或草稿修订号不改变同一快照的幂等性。"""
    payload = {
        "profile": profile.model_dump(mode="json"),
        "preferences": preferences.model_dump(mode="json"),
        "user_fields": sorted(str(item) for item in user_fields),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def confirmed_resume_fingerprint(snapshot: ConfirmedResume) -> str:
    return resume_content_fingerprint(snapshot.profile, snapshot.preferences, snapshot.user_fields)


@dataclass(frozen=True)
class StoredResumeVersion:
    version_id: str
    version_number: int
    filename: str
    snapshot: ConfirmedResume
    source_revision: int
    source_digest: str
    content_fingerprint: str
    page_count: int
    confirmed_at: datetime
    created_at: datetime


@dataclass(frozen=True)
class StoredResumeWorkspace:
    record: ResumeRecord
    source_filename: str
    page_count: int
    source_digest: str
    updated_at: datetime
    active_version: StoredResumeVersion | None
    draft_matches_active: bool
    version_count: int


def _draft_json(record: ResumeRecord) -> str:
    # 确认快照只在不可变的 resume_versions 中保存；草稿行不复制第二份事实来源。
    draft = record.model_copy(deep=True, update={"confirmed": None})
    return draft.model_dump_json()


def _version_from_row(row: sqlite3.Row) -> StoredResumeVersion:
    snapshot = ConfirmedResume.model_validate_json(row["snapshot_json"])
    return StoredResumeVersion(
        version_id=row["id"],
        version_number=int(row["version_number"]),
        filename=row["filename"],
        snapshot=snapshot,
        source_revision=int(row["source_revision"]),
        source_digest=row["source_digest"] or "",
        content_fingerprint=row["content_fingerprint"],
        page_count=int(row["page_count"]),
        confirmed_at=_from_iso(row["confirmed_at"]),
        created_at=_from_iso(row["created_at"]),
    )


class ResumeStore:
    """线程安全的本地简历持久化；每次操作使用独立连接，支持服务重启恢复。"""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is not None:
            self.path = Path(path)
        else:
            from config import settings

            configured = str(getattr(settings, "careerflow_resume_db", "") or "").strip()
            self.path = Path(configured) if configured else DEFAULT_RESUME_DB
        self._init_lock = RLock()
        self._lock = RLock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        return connection

    def initialize(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            connection = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                connection = self._connect()
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS resume_workspaces (
                        id TEXT PRIMARY KEY,
                        draft_json TEXT NOT NULL,
                        draft_revision INTEGER NOT NULL,
                        source_pdf BLOB NOT NULL,
                        source_filename TEXT NOT NULL,
                        page_count INTEGER NOT NULL,
                        source_digest TEXT NOT NULL DEFAULT '',
                        active_version_id TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        FOREIGN KEY (active_version_id) REFERENCES resume_versions(id)
                    );
                    CREATE TABLE IF NOT EXISTS resume_versions (
                        id TEXT PRIMARY KEY,
                        workspace_id TEXT NOT NULL REFERENCES resume_workspaces(id) ON DELETE CASCADE,
                        version_number INTEGER NOT NULL UNIQUE,
                        filename TEXT NOT NULL,
                        snapshot_json TEXT NOT NULL,
                        source_revision INTEGER NOT NULL,
                        source_digest TEXT NOT NULL DEFAULT '',
                        content_fingerprint TEXT NOT NULL,
                        page_count INTEGER NOT NULL,
                        confirmed_at TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_resume_versions_workspace
                        ON resume_versions(workspace_id);
                    """
                )
                self._ensure_columns(connection)
            except (OSError, sqlite3.Error) as exc:
                raise ResumePersistenceError("简历存储暂不可用，请稍后重试。") from exc
            finally:
                if connection is not None:
                    connection.close()
            self._initialized = True

    @staticmethod
    def _ensure_columns(connection: sqlite3.Connection) -> None:
        """兼容已创建的本地简历库；不删除或重建任何草稿/确认快照。"""
        for table in ("resume_workspaces", "resume_versions"):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            if "source_digest" not in columns:
                connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN source_digest TEXT NOT NULL DEFAULT ''"
                )

    def _ensure_initialized(self) -> None:
        if not self._initialized:
            self.initialize()

    @contextmanager
    def _read_connection(self) -> Iterator[sqlite3.Connection]:
        self._ensure_initialized()
        connection = None
        try:
            connection = self._connect()
            yield connection
        except sqlite3.Error as exc:
            raise ResumePersistenceError("简历存储暂不可用，请稍后重试。") from exc
        finally:
            if connection is not None:
                connection.close()

    @contextmanager
    def _write_connection(self) -> Iterator[sqlite3.Connection]:
        self._ensure_initialized()
        connection = None
        try:
            connection = self._connect()
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except sqlite3.Error as exc:
            if connection is not None:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise ResumePersistenceError("简历存储暂不可用，请稍后重试。") from exc
        except BaseException:
            if connection is not None:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _load_workspace(connection: sqlite3.Connection) -> StoredResumeWorkspace | None:
        row = connection.execute(
            "SELECT draft_json, draft_revision, source_filename, page_count, source_digest, "
            "active_version_id, updated_at FROM resume_workspaces WHERE id = ?",
            (WORKSPACE_ID,),
        ).fetchone()
        if row is None:
            return None
        record = ResumeRecord.model_validate_json(row["draft_json"])
        record.revision = int(row["draft_revision"])
        record.page_count = int(row["page_count"])
        active_version = None
        active_id = row["active_version_id"]
        if active_id:
            version_row = connection.execute(
                "SELECT * FROM resume_versions WHERE id = ?", (active_id,)
            ).fetchone()
            if version_row is not None:
                active_version = _version_from_row(version_row)
        source_digest = row["source_digest"] or ""
        matches = bool(
            active_version is not None
            and resume_content_fingerprint(
                record.draft_profile, record.draft_preferences, record.user_fields
            )
            == active_version.content_fingerprint
            and active_version.source_digest == source_digest
        )
        record.confirmed = (
            active_version.snapshot.model_copy(deep=True) if matches and active_version else None
        )
        count_row = connection.execute(
            "SELECT COUNT(*) AS count FROM resume_versions WHERE workspace_id = ?",
            (WORKSPACE_ID,),
        ).fetchone()
        return StoredResumeWorkspace(
            record=record,
            source_filename=row["source_filename"],
            page_count=int(row["page_count"]),
            source_digest=source_digest,
            updated_at=_from_iso(row["updated_at"]),
            active_version=active_version,
            draft_matches_active=matches,
            version_count=int(count_row["count"]) if count_row is not None else 0,
        )

    def get_workspace(self) -> StoredResumeWorkspace | None:
        with self._lock, self._read_connection() as connection:
            return self._load_workspace(connection)

    def replace_workspace(self, record: ResumeRecord, source_pdf: bytes) -> StoredResumeWorkspace:
        """上传新文件只替换当前草稿，保留生效版本指针。修订号跨上传单调递增。"""
        if not isinstance(record, ResumeRecord):
            raise TypeError("record 必须是 ResumeRecord")
        if not isinstance(source_pdf, bytes) or not source_pdf:
            raise ResumeWorkflowError("PDF 原件为空，无法保存。")
        with self._lock, self._write_connection() as connection:
            existing = connection.execute(
                "SELECT draft_revision FROM resume_workspaces WHERE id = ?",
                (WORKSPACE_ID,),
            ).fetchone()
            revision = int(existing["draft_revision"]) + 1 if existing is not None else 0
            updated_record = record.model_copy(
                deep=True, update={"revision": revision, "confirmed": None}
            )
            source_digest = hashlib.sha256(source_pdf).hexdigest()
            now = _utc_now().isoformat()
            if existing is None:
                connection.execute(
                    "INSERT INTO resume_workspaces "
                    "(id, draft_json, draft_revision, source_pdf, source_filename, page_count, source_digest, "
                    "active_version_id, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                    (
                        WORKSPACE_ID,
                        _draft_json(updated_record),
                        revision,
                        sqlite3.Binary(source_pdf),
                        updated_record.filename,
                        int(updated_record.page_count),
                        source_digest,
                        now,
                        now,
                    ),
                )
            else:
                connection.execute(
                    "UPDATE resume_workspaces SET draft_json = ?, draft_revision = ?, source_pdf = ?, "
                    "source_filename = ?, page_count = ?, source_digest = ?, updated_at = ? WHERE id = ?",
                    (
                        _draft_json(updated_record),
                        revision,
                        sqlite3.Binary(source_pdf),
                        updated_record.filename,
                        int(updated_record.page_count),
                        source_digest,
                        now,
                        WORKSPACE_ID,
                    ),
                )
            stored = self._load_workspace(connection)
            if stored is None:
                raise ResumePersistenceError("简历草稿保存失败。")
            return stored

    def save_draft(self, record: ResumeRecord, *, expected_revision: int) -> StoredResumeWorkspace:
        """用乐观并发保存编辑/提取产生的下一个修订号，不覆盖新的上传或编辑。"""
        if not isinstance(record, ResumeRecord):
            raise TypeError("record 必须是 ResumeRecord")
        with self._lock, self._write_connection() as connection:
            row = connection.execute(
                "SELECT draft_revision FROM resume_workspaces WHERE id = ?", (WORKSPACE_ID,)
            ).fetchone()
            if row is None:
                raise ResumeNotFoundError("当前没有可保存的简历草稿。")
            current_revision = int(row["draft_revision"])
            if current_revision != expected_revision:
                raise ResumeConflictError("简历草稿已在其他操作中更新，请刷新后重试。")
            if record.revision != expected_revision + 1:
                raise ResumeConflictError("简历草稿修订号不一致，请刷新后重试。")
            now = _utc_now().isoformat()
            cursor = connection.execute(
                "UPDATE resume_workspaces SET draft_json = ?, draft_revision = ?, page_count = ?, "
                "updated_at = ? WHERE id = ? AND draft_revision = ?",
                (
                    _draft_json(record),
                    record.revision,
                    int(record.page_count),
                    now,
                    WORKSPACE_ID,
                    expected_revision,
                ),
            )
            if cursor.rowcount != 1:
                raise ResumeConflictError("简历草稿已更新，请刷新后重试。")
            stored = self._load_workspace(connection)
            if stored is None:
                raise ResumePersistenceError("简历草稿保存失败。")
            return stored

    @staticmethod
    def _insert_version_row(
        connection: sqlite3.Connection,
        *,
        version_id: str,
        version_number: int,
        filename: str,
        snapshot_json: str,
        source_revision: int,
        source_digest: str,
        content_fingerprint: str,
        page_count: int,
        confirmed_at: str,
        created_at: str,
    ) -> None:
        connection.execute(
            "INSERT INTO resume_versions "
            "(id, workspace_id, version_number, filename, snapshot_json, source_revision, source_digest, "
            "content_fingerprint, page_count, confirmed_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                version_id,
                WORKSPACE_ID,
                version_number,
                filename,
                snapshot_json,
                source_revision,
                source_digest,
                content_fingerprint,
                page_count,
                confirmed_at,
                created_at,
            ),
        )

    def confirm(
        self,
        expected_revision: int,
        *,
        confirm_fn: Callable[[ResumeRecord], ResumeRecord],
    ) -> tuple[StoredResumeWorkspace, bool]:
        """原子确认并切换当前生效版本；内容未变时幂等返回现有版本。"""
        with self._lock, self._write_connection() as connection:
            workspace = self._load_workspace(connection)
            if workspace is None:
                raise ResumeNotFoundError("当前没有可确认的简历草稿。")
            if workspace.record.revision != expected_revision:
                raise ResumeConflictError("简历草稿已更新，请刷新后重新核对并确认。")
            confirmed_record = confirm_fn(workspace.record.model_copy(deep=True))
            snapshot = confirmed_record.confirmed
            if not isinstance(snapshot, ConfirmedResume):
                raise ResumeWorkflowError("简历确认失败，未生成有效快照。")
            fingerprint = confirmed_resume_fingerprint(snapshot)
            if (
                workspace.active_version is not None
                and workspace.active_version.content_fingerprint == fingerprint
                and workspace.active_version.source_digest == workspace.source_digest
            ):
                return workspace, False

            sequence_row = connection.execute(
                "SELECT COALESCE(MAX(version_number), 0) + 1 AS next_number FROM resume_versions"
            ).fetchone()
            version_number = int(sequence_row["next_number"])
            version_id = str(uuid4())
            created_at = _utc_now().isoformat()
            confirmed_at = snapshot.confirmed_at.isoformat()
            self._insert_version_row(
                connection,
                version_id=version_id,
                version_number=version_number,
                filename=workspace.record.filename,
                snapshot_json=snapshot.model_dump_json(),
                source_revision=workspace.record.revision,
                source_digest=workspace.source_digest,
                content_fingerprint=fingerprint,
                page_count=int(workspace.record.page_count),
                confirmed_at=confirmed_at,
                created_at=created_at,
            )
            connection.execute(
                "UPDATE resume_workspaces SET active_version_id = ?, updated_at = ? WHERE id = ?",
                (version_id, created_at, WORKSPACE_ID),
            )
            stored = self._load_workspace(connection)
            if stored is None:
                raise ResumePersistenceError("简历确认快照保存失败。")
            return stored, True

    def list_versions(self) -> list[StoredResumeVersion]:
        with self._lock, self._read_connection() as connection:
            rows = connection.execute(
                "SELECT * FROM resume_versions WHERE workspace_id = ? "
                "ORDER BY version_number DESC",
                (WORKSPACE_ID,),
            ).fetchall()
            return [_version_from_row(row) for row in rows]

    def get_version(self, version_id: str) -> StoredResumeVersion | None:
        with self._lock, self._read_connection() as connection:
            row = connection.execute(
                "SELECT * FROM resume_versions WHERE id = ? AND workspace_id = ?",
                (version_id, WORKSPACE_ID),
            ).fetchone()
            return _version_from_row(row) if row is not None else None

    def get_active_version(self) -> StoredResumeVersion | None:
        with self._lock, self._read_connection() as connection:
            row = connection.execute(
                "SELECT version.* FROM resume_workspaces workspace "
                "JOIN resume_versions version ON version.id = workspace.active_version_id "
                "WHERE workspace.id = ?",
                (WORKSPACE_ID,),
            ).fetchone()
            return _version_from_row(row) if row is not None else None

    def get_active_confirmed(self) -> ConfirmedResume | None:
        """供助手服务读取的当前唯一可信简历快照；无已确认版本时返回 None。"""
        with self._lock, self._read_connection() as connection:
            row = connection.execute(
                "SELECT version.snapshot_json FROM resume_workspaces workspace "
                "JOIN resume_versions version ON version.id = workspace.active_version_id "
                "WHERE workspace.id = ?",
                (WORKSPACE_ID,),
            ).fetchone()
            if row is None:
                return None
            return ConfirmedResume.model_validate_json(row["snapshot_json"]).model_copy(deep=True)

    def get_source_pdf(self, *, expected_revision: int | None = None) -> tuple[str, bytes] | None:
        with self._lock, self._read_connection() as connection:
            row = connection.execute(
                "SELECT draft_revision, source_filename, source_pdf FROM resume_workspaces WHERE id = ?",
                (WORKSPACE_ID,),
            ).fetchone()
            if row is None:
                return None
            if expected_revision is not None and int(row["draft_revision"]) != expected_revision:
                raise ResumeConflictError("简历草稿已更新，请刷新后再查看 PDF 原件。")
            return str(row["source_filename"]), bytes(row["source_pdf"])


__all__ = [
    "DEFAULT_RESUME_DB",
    "ResumeStore",
    "StoredResumeVersion",
    "StoredResumeWorkspace",
    "confirmed_resume_fingerprint",
    "resume_content_fingerprint",
]
