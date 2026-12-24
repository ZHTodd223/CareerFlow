"""A2/A3 业务服务的公共装配入口（不依赖 Streamlit 或 FastAPI）。

Streamlit 页面与 FastAPI 都从 ``build_business_services()`` 取得同一套 A2
Repository 与对应 Service：

- ``memory``（默认）：每次装配创建一份独立 ``MemoryDatabase``，同一次装配中的
  applications / materials / favorites 共用它；不同 Streamlit 会话或不同进程
  的 memory 数据不共享。
- ``mysql``：复用 A2 ``MySQLConfig``、``MySQLDatabase`` 和三个 MySQL Repository，
  配置从 ``config.Settings`` 读取（环境变量优先，其次项目根目录 .env），
  两个启动入口使用同一加载口径；连接或查询失败按 Repository 错误抛出，
  不回退到内存仓储。

这里只装配，不执行 DDL，也不管理跨进程的 ToolSessionStore。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable

from career.db.memory_repository import (
    MemoryApplicationRepository,
    MemoryDatabase,
    MemoryFavoriteRepository,
    MemoryMaterialRepository,
)
from career.db.approval_repository import MemoryApprovalStore, MySQLApprovalStore
from career.db.models import JobFavorite, JobSnapshot
from career.db.repositories import (
    ApplicationRepository,
    FavoriteRepository,
    MaterialRepository,
)
from career.applications.service import ApplicationService
from career.materials.records import MaterialRecordService
from career.feedback.repository import (
    FeedbackRepository,
    MemoryFeedbackRepository,
    MySQLFeedbackRepository,
)
from career.feedback.service import ApplicationFeedbackService
from career.jobs.models import Job
from career.materials.service import MaterialService
from career.workflows.application_approval import ApplicationApprovalService
from career.workflows.checkpoint import default_checkpoint_path

if TYPE_CHECKING:
    from career.db.session import MySQLConfig
    from career.schedule.repository import ScheduleRepository


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class FavoriteService:
    """收藏岗位：岗位快照与收藏时间由服务端从统一 Job 构造。"""

    def __init__(
        self,
        repository: FavoriteRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock or _utc_now

    def add(self, job: Job) -> JobFavorite:
        if not isinstance(job, Job):
            raise TypeError("job 必须是 career.jobs.models.Job")
        favorite = JobFavorite(
            job=JobSnapshot.from_job(job),
            created_at=self._clock(),
        )
        return self._repository.add(favorite)

    def get(self, job_identity: str, *, user_id: str = "local") -> JobFavorite | None:
        return self._repository.get(job_identity, user_id=user_id)

    def remove(self, job_identity: str, *, user_id: str = "local") -> bool:
        return self._repository.remove(job_identity, user_id=user_id)

    def list_by_user(self, *, user_id: str = "local", limit: int = 50) -> list[JobFavorite]:
        return self._repository.list_by_user(user_id=user_id, limit=limit)


@dataclass(frozen=True)
class BusinessServices:
    applications: ApplicationService
    materials: MaterialRecordService
    favorites: FavoriteService
    approvals: ApplicationApprovalService | None = None
    feedbacks: ApplicationFeedbackService | None = None
    # 复盘等上层装配显式依赖仓储时使用；自定义 ApiServices 替身可不提供。
    application_repository: ApplicationRepository | None = None
    feedback_repository: FeedbackRepository | None = None


def _normalize_storage_backend(value: str | None) -> str:
    backend = (value or "").strip().lower() or "memory"
    if backend not in {"memory", "mysql"}:
        raise ValueError("CAREERFLOW_STORAGE_BACKEND 只能是 memory 或 mysql")
    return backend


def _current_settings():
    """延迟导入，避免组合入口在导入时触发完整应用配置或可选依赖。"""
    from config import settings

    return settings


def mysql_config_from_settings(settings) -> MySQLConfig:
    """从 config.Settings 取得与 MySQLConfig.from_env() 相同的配置字段。"""
    from career.db.session import MySQLConfig

    password = settings.careerflow_mysql_password
    if hasattr(password, "get_secret_value"):
        password = password.get_secret_value()
    return MySQLConfig(
        host=settings.careerflow_mysql_host,
        port=settings.careerflow_mysql_port,
        user=settings.careerflow_mysql_user,
        password=password,
        database=settings.careerflow_mysql_database,
    )


def _repositories_for(
    backend: str,
    *,
    mysql_config: MySQLConfig | None,
) -> tuple[
    object,
    tuple[
        ApplicationRepository,
        MaterialRepository,
        FavoriteRepository,
        FeedbackRepository,
    ],
]:
    if backend == "memory":
        database = MemoryDatabase()
        return (
            database,
            (
                MemoryApplicationRepository(database),
                MemoryMaterialRepository(database),
                MemoryFavoriteRepository(database),
                MemoryFeedbackRepository(database),
            ),
        )

    # 延迟导入：默认 memory 演示与测试不依赖数据库驱动。MySQL 失败直接抛出，
    # 不在这里捕获并回退到 MemoryDatabase。
    from career.db.mysql_repository import (
        MySQLApplicationRepository,
        MySQLFavoriteRepository,
        MySQLMaterialRepository,
    )
    from career.db.session import MySQLDatabase

    if mysql_config is None:
        mysql_config = mysql_config_from_settings(_current_settings())
    database = MySQLDatabase(mysql_config)
    return (
        database,
        (
            MySQLApplicationRepository(database),
            MySQLMaterialRepository(database),
            MySQLFavoriteRepository(database),
            MySQLFeedbackRepository(database),
        ),
    )


def build_business_services(
    *,
    storage_backend: str | None = None,
    material_service: MaterialService | None = None,
    mysql_config: MySQLConfig | None = None,
    approval_checkpoint_path=None,
) -> BusinessServices:
    """按统一配置装配 A2/A3 服务与正式审批仓储；MySQL 使用同一 MySQLDatabase。"""
    if storage_backend is None:
        raw_backend = _current_settings().careerflow_storage_backend
    else:
        raw_backend = storage_backend
    backend = _normalize_storage_backend(raw_backend)
    database, repositories = _repositories_for(backend, mysql_config=mysql_config)
    (
        application_repository,
        material_repository,
        favorite_repository,
        feedback_repository,
    ) = repositories
    approval_store = (
        MemoryApprovalStore(database)
        if backend == "memory"
        else MySQLApprovalStore(database)
    )
    approval_service = ApplicationApprovalService(
        approval_store,
        checkpoint_path=approval_checkpoint_path or default_checkpoint_path(),
    )
    return BusinessServices(
        applications=ApplicationService(application_repository),
        materials=MaterialRecordService(
            material_repository,
            application_repository,
            material_service=material_service,
        ),
        favorites=FavoriteService(favorite_repository),
        application_repository=application_repository,
        feedback_repository=feedback_repository,
        approvals=approval_service,
        feedbacks=ApplicationFeedbackService(
            feedback_repository, application_repository
        ),
    )


def build_schedule_repository(
    *, storage_backend: str | None = None, mysql_config=None
) -> ScheduleRepository:
    """按统一配置装配日程仓储；memory 与 mysql 各自独立实例，失败不降级。"""
    from career.schedule.repository import MemoryScheduleRepository

    backend, mysql_config = _resolve_backend(storage_backend, mysql_config)
    if backend == "memory":
        return MemoryScheduleRepository()
    from career.db.session import MySQLDatabase
    from career.schedule.mysql_repository import MySQLScheduleRepository

    return MySQLScheduleRepository(MySQLDatabase(mysql_config))


def build_course_schedule_service(
    *,
    storage_backend: str | None = None,
    mysql_config=None,
    clock=None,
    screenshot_recognizer=None,
) -> tuple[object, ScheduleRepository]:
    """课程服务与日程服务共用同一仓储实例，保证确认后所有读写入口可见。"""
    from career.schedule.course_repository import MemoryCourseStore, MySQLCourseStore
    from career.schedule.course_service import CourseScheduleService
    from career.schedule.repository import MemoryScheduleRepository

    backend, mysql_config = _resolve_backend(storage_backend, mysql_config)
    if backend == "memory":
        schedules = MemoryScheduleRepository()
        store = MemoryCourseStore(schedules)
    else:
        from career.db.session import MySQLDatabase
        from career.schedule.mysql_repository import MySQLScheduleRepository

        database = MySQLDatabase(mysql_config)
        schedules = MySQLScheduleRepository(database)
        store = MySQLCourseStore(database)
    return (
        CourseScheduleService(
            store, schedules, clock=clock, screenshot_recognizer=screenshot_recognizer
        ),
        schedules,
    )


def build_planning_store(*, storage_backend: str | None = None, mysql_config=None):
    """按统一配置装配规划业务仓储；失败不降级。"""
    from career.db.planning_repository import MemoryPlanningStore

    backend, mysql_config = _resolve_backend(storage_backend, mysql_config)
    if backend == "memory":
        return MemoryPlanningStore()
    from career.db.planning_repository import MySQLPlanningStore
    from career.db.session import MySQLDatabase

    return MySQLPlanningStore(MySQLDatabase(mysql_config))


def _resolve_backend(storage_backend: str | None, mysql_config):
    raw = (
        _current_settings().careerflow_storage_backend
        if storage_backend is None
        else storage_backend
    )
    backend = _normalize_storage_backend(raw)
    if backend == "mysql" and mysql_config is None:
        mysql_config = mysql_config_from_settings(_current_settings())
    return backend, mysql_config


__all__ = [
    "BusinessServices",
    "FavoriteService",
    "build_business_services",
    "build_course_schedule_service",
    "build_planning_store",
    "build_schedule_repository",
    "mysql_config_from_settings",
]
