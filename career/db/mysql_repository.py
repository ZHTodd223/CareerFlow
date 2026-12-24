"""A2 MySQL Repository：PyMySQL + 参数化 SQL，四张表与内存实现同语义。

标识列在 schema.sql 中使用 utf8mb4_0900_bin，唯一键/主键与 Python 字符串一样区分大小写。
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from uuid import uuid4

import pymysql

from career.db.errors import (
    ApplicationDuplicateError,
    ApplicationNotFoundError,
    ApplicationTransitionError,
    MaterialNotFoundError,
    RepositoryError,
)
from career.db.memory_repository import ALLOWED_TRANSITIONS
from career.db.models import (
    Application,
    ApplicationSource,
    ApplicationStatus,
    ApplicationStatusEvent,
    JobFavorite,
    JobSnapshot,
    StoredMaterial,
    parse_job_identity,
    to_utc,
    validate_list_args,
)
from career.db.repositories import (
    ApplicationRepository,
    FavoriteRepository,
    MaterialRepository,
    ensure_material_expected_state,
)
from career.db.session import MySQLDatabase
from career.materials.models import MaterialRecord

_APP_COLUMNS = (
    "application_id, user_id, job_source, job_source_job_id, job_title, job_company, "
    "job_snapshot_json, status, source, resume_confirmed_at, note, created_at, updated_at"
)
_MATERIAL_COLUMNS = (
    "material_id, application_id, material_type, version, status, record_json, created_at, updated_at"
)
_FAVORITE_COLUMNS = "user_id, job_source, job_source_job_id, job_snapshot_json, created_at"


def _db_time(value: datetime) -> datetime:
    """MySQL DATETIME(6) 存 UTC 的 naive 值；调用前保证输入带时区。"""
    return to_utc(value).replace(tzinfo=None)


def _utc_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _json_load(value) -> dict:
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise RepositoryError("数据库 JSON 字段不是对象")
    return value


def _json_dump(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _row_to_application(row: dict) -> Application:
    resume_at = row["resume_confirmed_at"]
    return Application(
        application_id=row["application_id"],
        user_id=row["user_id"],
        job=JobSnapshot.model_validate(_json_load(row["job_snapshot_json"])),
        status=ApplicationStatus(row["status"]),
        source=ApplicationSource(row["source"]),
        resume_confirmed_at=_utc_time(resume_at) if resume_at is not None else None,
        note=row["note"],
        created_at=_utc_time(row["created_at"]),
        updated_at=_utc_time(row["updated_at"]),
    )


def _row_to_stored_material(row: dict) -> StoredMaterial:
    record = MaterialRecord.model_validate_json(row["record_json"])
    expected_status = "confirmed" if record.confirmed is not None else "draft"
    if (
        row["material_type"] != record.material_type.value
        or int(row["version"]) != record.revision
        or row["status"] != expected_status
    ):
        raise RepositoryError("材料行的类型、版本或状态与 record_json 不一致")
    return StoredMaterial(
        **record.model_dump(),
        material_id=row["material_id"],
        application_id=row["application_id"],
        created_at=_utc_time(row["created_at"]),
        updated_at=_utc_time(row["updated_at"]),
    )


def _row_to_favorite(row: dict) -> JobFavorite:
    return JobFavorite(
        user_id=row["user_id"],
        job=JobSnapshot.model_validate(_json_load(row["job_snapshot_json"])),
        created_at=_utc_time(row["created_at"]),
    )


def _record_only(material: MaterialRecord) -> MaterialRecord:
    return MaterialRecord.model_validate(
        material.model_dump(include=set(MaterialRecord.model_fields))
    )


class MySQLApplicationRepository(ApplicationRepository):
    def __init__(self, database: MySQLDatabase) -> None:
        self._db = database

    def create(self, application: Application) -> Application:
        if not isinstance(application, Application):
            raise TypeError("application 必须是 Application")
        app = Application.model_validate(application.model_dump())
        job = app.job
        with self._db.transaction() as cursor:
            try:
                cursor.execute(
                    "INSERT INTO applications (application_id, user_id, job_source, "
                    "job_source_job_id, job_title, job_company, job_snapshot_json, status, "
                    "source, resume_confirmed_at, note, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        app.application_id,
                        app.user_id,
                        job.source,
                        job.source_job_id,
                        job.title,
                        job.company,
                        _json_dump(job.model_dump(mode="json")),
                        app.status.value,
                        app.source.value,
                        _db_time(app.resume_confirmed_at) if app.resume_confirmed_at is not None else None,
                        app.note,
                        _db_time(app.created_at),
                        _db_time(app.updated_at),
                    ),
                )
            except pymysql.err.IntegrityError as exc:
                if "uk_application_job" in str(exc):
                    raise ApplicationDuplicateError(
                        "同一用户已经为该岗位创建过投递记录"
                    ) from exc
                if "applications.PRIMARY" in str(exc) or "applications.PRIMARY" in repr(exc):
                    raise RepositoryError("投递记录主键已存在") from exc
                raise RepositoryError("投递记录写入失败：数据库约束不满足") from exc
            cursor.execute(
                f"SELECT {_APP_COLUMNS} FROM applications WHERE application_id = %s",
                (app.application_id,),
            )
            return _row_to_application(cursor.fetchone())

    def get(self, application_id: str, *, user_id: str = "local") -> Application | None:
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_APP_COLUMNS} FROM applications WHERE application_id = %s AND user_id = %s",
                (application_id, user_id),
            )
            row = cursor.fetchone()
            return _row_to_application(row) if row is not None else None

    def list_by_user(
        self,
        *,
        user_id: str = "local",
        status: ApplicationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Application]:
        validate_list_args(limit, offset)
        if status is not None and not isinstance(status, ApplicationStatus):
            raise ValueError("status 必须是 ApplicationStatus 或 None")
        sql = f"SELECT {_APP_COLUMNS} FROM applications WHERE user_id = %s"
        params: list[object] = [user_id]
        if status is not None:
            sql += " AND status = %s"
            params.append(status.value)
        sql += " ORDER BY updated_at DESC, application_id ASC LIMIT %s OFFSET %s"
        params.extend([limit, offset])
        with self._db.transaction() as cursor:
            cursor.execute(sql, params)
            return [_row_to_application(row) for row in cursor.fetchall()]

    def update_status(
        self,
        application_id: str,
        to_status: ApplicationStatus,
        *,
        reason: str = "",
        occurred_at: datetime,
    ) -> Application:
        if not isinstance(to_status, ApplicationStatus):
            raise ValueError("to_status 必须是 ApplicationStatus")
        occurred_utc = to_utc(occurred_at)
        db_occurred = _db_time(occurred_utc)
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_APP_COLUMNS} FROM applications WHERE application_id = %s FOR UPDATE",
                (application_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
            current = ApplicationStatus(row["status"])
            if current is to_status:
                return _row_to_application(row)
            if to_status not in ALLOWED_TRANSITIONS[current]:
                raise ApplicationTransitionError(
                    f"不允许从 {current.value} 转换到 {to_status.value}"
                )
            event = ApplicationStatusEvent(
                application_id=application_id,
                from_status=current,
                to_status=to_status,
                reason=reason,
                occurred_at=occurred_utc,
            )
            cursor.execute(
                "UPDATE applications SET status = %s, updated_at = %s WHERE application_id = %s",
                (to_status.value, db_occurred, application_id),
            )
            cursor.execute(
                "INSERT INTO application_status_events "
                "(application_id, from_status, to_status, reason, occurred_at) "
                "VALUES (%s, %s, %s, %s, %s)",
                (
                    application_id,
                    current.value,
                    to_status.value,
                    event.reason,
                    db_occurred,
                ),
            )
            updated_row = dict(row)
            updated_row["status"] = to_status.value
            updated_row["updated_at"] = db_occurred
            return _row_to_application(updated_row)

    def find_by_job(self, job_identity: str, *, user_id: str = "local") -> Application | None:
        source, source_job_id = parse_job_identity(job_identity)
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_APP_COLUMNS} FROM applications "
                "WHERE user_id = %s AND job_source = %s AND job_source_job_id = %s",
                (user_id, source, source_job_id),
            )
            row = cursor.fetchone()
            return _row_to_application(row) if row is not None else None

    def list_status_events(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationStatusEvent]:
        """只读状态历史；记录不存在或不属于该用户时返回空列表。"""
        with self._db.transaction() as cursor:
            cursor.execute(
                "SELECT application_id FROM applications "
                "WHERE application_id = %s AND user_id = %s",
                (application_id, user_id),
            )
            if cursor.fetchone() is None:
                return []
            cursor.execute(
                "SELECT application_id, from_status, to_status, reason, occurred_at "
                "FROM application_status_events WHERE application_id = %s "
                "ORDER BY occurred_at ASC, event_id ASC",
                (application_id,),
            )
            return [
                ApplicationStatusEvent(
                    application_id=row["application_id"],
                    from_status=(
                        ApplicationStatus(row["from_status"])
                        if row["from_status"]
                        else None
                    ),
                    to_status=ApplicationStatus(row["to_status"]),
                    reason=row["reason"],
                    occurred_at=_utc_time(row["occurred_at"]),
                )
                for row in cursor.fetchall()
            ]

    def list_status_events_for_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationStatusEvent]]:
        """单条 IN 查询批量读取状态历史，避免每条投递一次往返。"""
        unique_ids = list(dict.fromkeys(application_ids))
        result: dict[str, list[ApplicationStatusEvent]] = {
            application_id: [] for application_id in unique_ids
        }
        if not unique_ids:
            return result
        placeholders = ", ".join(["%s"] * len(unique_ids))
        with self._db.transaction() as cursor:
            cursor.execute(
                "SELECT e.application_id, e.from_status, e.to_status, "
                "e.reason, e.occurred_at "
                "FROM application_status_events e "
                "JOIN applications a "
                "ON a.application_id = e.application_id "
                f"WHERE a.user_id = %s AND e.application_id IN ({placeholders}) "
                "ORDER BY e.application_id ASC, e.occurred_at ASC, e.event_id ASC",
                [user_id, *unique_ids],
            )
            for row in cursor.fetchall():
                result[row["application_id"]].append(
                    ApplicationStatusEvent(
                        application_id=row["application_id"],
                        from_status=(
                            ApplicationStatus(row["from_status"])
                            if row["from_status"]
                            else None
                        ),
                        to_status=ApplicationStatus(row["to_status"]),
                        reason=row["reason"],
                        occurred_at=_utc_time(row["occurred_at"]),
                    )
                )
        return result


class MySQLMaterialRepository(MaterialRepository):
    def __init__(self, database: MySQLDatabase) -> None:
        self._db = database

    @staticmethod
    def _check_application_job(cursor, application_id: str, job_identity: str) -> None:
        cursor.execute(
            "SELECT job_source, job_source_job_id FROM applications WHERE application_id = %s",
            (application_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
        if f"{row['job_source']}:{row['job_source_job_id']}" != job_identity:
            raise RepositoryError("材料岗位与所属投递记录的岗位不一致")

    @staticmethod
    def _payload(record: MaterialRecord) -> tuple[str, str]:
        status = "confirmed" if record.confirmed is not None else "draft"
        return _json_dump(record.model_dump(mode="json")), status

    def _update_in_transaction(
        self,
        cursor,
        stored: StoredMaterial,
        *,
        application_id: str,
        now: datetime,
        expected: tuple[int, datetime | None, bool] | None = None,
    ) -> StoredMaterial:
        db_now = _db_time(now)
        cursor.execute(
            f"SELECT {_MATERIAL_COLUMNS} FROM materials "
            "WHERE material_id = %s FOR UPDATE",
            (stored.material_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise MaterialNotFoundError(f"材料记录不存在：{stored.material_id}")
        if row["application_id"] != application_id:
            raise RepositoryError("材料记录不得重新绑定到其他投递记录")
        if expected is not None:
            expected_revision, expected_confirmed_at, idempotent_confirmed = expected
            existing = _row_to_stored_material(row)
            if ensure_material_expected_state(
                existing,
                expected_revision=expected_revision,
                expected_confirmed_at=expected_confirmed_at,
                idempotent_confirmed=idempotent_confirmed,
            ):
                return existing
        record = _record_only(stored)
        payload, status = self._payload(record)
        self._check_application_job(cursor, application_id, record.job_identity)
        cursor.execute(
            "UPDATE materials SET material_type = %s, version = %s, status = %s, "
            "record_json = %s, updated_at = %s WHERE material_id = %s",
            (
                record.material_type.value,
                record.revision,
                status,
                payload,
                db_now,
                stored.material_id,
            ),
        )
        return StoredMaterial(
            **record.model_dump(),
            material_id=stored.material_id,
            application_id=application_id,
            created_at=_utc_time(row["created_at"]),
            updated_at=now,
        )

    def save(self, material: MaterialRecord, *, application_id: str) -> StoredMaterial:
        if not isinstance(material, MaterialRecord):
            raise TypeError("material 必须是 MaterialRecord")
        now = datetime.now(timezone.utc)
        db_now = _db_time(now)
        if isinstance(material, StoredMaterial):
            stored = StoredMaterial.model_validate(material.model_dump())
            if stored.application_id != application_id:
                raise RepositoryError("材料记录不得重新绑定到其他投递记录")
            with self._db.transaction() as cursor:
                return self._update_in_transaction(
                    cursor, stored, application_id=application_id, now=now
                )

        record = MaterialRecord.model_validate(material.model_dump())
        payload, status = self._payload(record)
        material_id = str(uuid4())
        with self._db.transaction() as cursor:
            self._check_application_job(cursor, application_id, record.job_identity)
            cursor.execute(
                "INSERT INTO materials (material_id, application_id, material_type, version, "
                "status, record_json, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    material_id,
                    application_id,
                    record.material_type.value,
                    record.revision,
                    status,
                    payload,
                    db_now,
                    db_now,
                ),
            )
        return StoredMaterial(
            **record.model_dump(),
            material_id=material_id,
            application_id=application_id,
            created_at=now,
            updated_at=now,
        )

    def update_checked(
        self,
        material: StoredMaterial,
        *,
        expected_revision: int,
        expected_confirmed_at: datetime | None,
        idempotent_confirmed: bool = False,
    ) -> StoredMaterial:
        if not isinstance(material, StoredMaterial):
            raise TypeError("material 必须是 StoredMaterial")
        stored = StoredMaterial.model_validate(material.model_dump())
        now = datetime.now(timezone.utc)
        with self._db.transaction() as cursor:
            return self._update_in_transaction(
                cursor,
                stored,
                application_id=stored.application_id,
                now=now,
                expected=(expected_revision, expected_confirmed_at, idempotent_confirmed),
            )

    def get(self, material_id: str) -> StoredMaterial | None:
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_MATERIAL_COLUMNS} FROM materials WHERE material_id = %s",
                (material_id,),
            )
            row = cursor.fetchone()
            return _row_to_stored_material(row) if row is not None else None

    def list_by_application(self, application_id: str) -> list[StoredMaterial]:
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_MATERIAL_COLUMNS} FROM materials WHERE application_id = %s "
                "ORDER BY updated_at DESC, material_id ASC",
                (application_id,),
            )
            return [_row_to_stored_material(row) for row in cursor.fetchall()]


class MySQLFavoriteRepository(FavoriteRepository):
    def __init__(self, database: MySQLDatabase) -> None:
        self._db = database

    def add(self, favorite: JobFavorite) -> JobFavorite:
        if not isinstance(favorite, JobFavorite):
            raise TypeError("favorite 必须是 JobFavorite")
        fav = JobFavorite.model_validate(favorite.model_dump())
        job = fav.job
        with self._db.transaction() as cursor:
            cursor.execute(
                "INSERT INTO job_favorites (user_id, job_source, job_source_job_id, "
                "job_snapshot_json, created_at) VALUES (%s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE created_at = created_at",
                (
                    fav.user_id,
                    job.source,
                    job.source_job_id,
                    _json_dump(job.model_dump(mode="json")),
                    _db_time(fav.created_at),
                ),
            )
            cursor.execute(
                f"SELECT {_FAVORITE_COLUMNS} FROM job_favorites "
                "WHERE user_id = %s AND job_source = %s AND job_source_job_id = %s",
                (fav.user_id, job.source, job.source_job_id),
            )
            return _row_to_favorite(cursor.fetchone())

    def get(self, job_identity: str, *, user_id: str = "local") -> JobFavorite | None:
        source, source_job_id = parse_job_identity(job_identity)
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_FAVORITE_COLUMNS} FROM job_favorites "
                "WHERE user_id = %s AND job_source = %s AND job_source_job_id = %s",
                (user_id, source, source_job_id),
            )
            row = cursor.fetchone()
            return _row_to_favorite(row) if row is not None else None

    def remove(self, job_identity: str, *, user_id: str = "local") -> bool:
        source, source_job_id = parse_job_identity(job_identity)
        with self._db.transaction() as cursor:
            cursor.execute(
                "DELETE FROM job_favorites WHERE user_id = %s AND job_source = %s "
                "AND job_source_job_id = %s",
                (user_id, source, source_job_id),
            )
            return cursor.rowcount > 0

    def list_by_user(self, *, user_id: str = "local", limit: int = 50) -> list[JobFavorite]:
        validate_list_args(limit)
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_FAVORITE_COLUMNS} FROM job_favorites WHERE user_id = %s "
                "ORDER BY created_at DESC, job_source ASC, job_source_job_id ASC LIMIT %s",
                (user_id, limit),
            )
            return [_row_to_favorite(row) for row in cursor.fetchall()]


__all__ = [
    "MySQLApplicationRepository",
    "MySQLFavoriteRepository",
    "MySQLMaterialRepository",
]
