"""A3 依赖装配：默认内存，可用 CAREERFLOW_STORAGE_BACKEND=mysql 切到 A2 MySQL。"""
from __future__ import annotations

from dataclasses import dataclass
import os

from fastapi import Request

from career.api.services import FavoriteService
from career.db.memory_repository import (
    MemoryApplicationRepository,
    MemoryDatabase,
    MemoryFavoriteRepository,
    MemoryMaterialRepository,
)
from career.db.repositories import ApplicationRepository, FavoriteRepository, MaterialRepository
from career.db.service import ApplicationService, MaterialRecordService


@dataclass(frozen=True)
class ApiServices:
    applications: ApplicationService
    materials: MaterialRecordService
    favorites: FavoriteService


def _services_for_repositories(
    application_repo: ApplicationRepository,
    material_repo: MaterialRepository,
    favorite_repo: FavoriteRepository,
) -> ApiServices:
    return ApiServices(
        applications=ApplicationService(application_repo),
        materials=MaterialRecordService(material_repo, application_repo),
        favorites=FavoriteService(favorite_repo),
    )


def build_services(*, storage_backend: str | None = None) -> ApiServices:
    """按环境构造服务；每个应用实例独立持有自己的内存库或 MySQL 配置。"""
    raw_backend = (
        storage_backend
        if storage_backend is not None
        else os.environ.get("CAREERFLOW_STORAGE_BACKEND", "memory")
    )
    backend = raw_backend.strip().lower() or "memory"
    if backend == "memory":
        database = MemoryDatabase()
        return _services_for_repositories(
            MemoryApplicationRepository(database),
            MemoryMaterialRepository(database),
            MemoryFavoriteRepository(database),
        )
    if backend == "mysql":
        # 延迟导入，保持默认内存演示不依赖数据库启动。
        from career.db.mysql_repository import (
            MySQLApplicationRepository,
            MySQLFavoriteRepository,
            MySQLMaterialRepository,
        )
        from career.db.session import MySQLConfig, MySQLDatabase

        database = MySQLDatabase(MySQLConfig.from_env())
        return _services_for_repositories(
            MySQLApplicationRepository(database),
            MySQLMaterialRepository(database),
            MySQLFavoriteRepository(database),
        )
    raise ValueError("CAREERFLOW_STORAGE_BACKEND 只能是 memory 或 mysql")


def _services(request: Request) -> ApiServices:
    services = getattr(request.app.state, "services", None)
    if not isinstance(services, ApiServices):
        raise RuntimeError("应用未装配 ApiServices")
    return services


def get_application_service(request: Request) -> ApplicationService:
    return _services(request).applications


def get_material_service(request: Request) -> MaterialRecordService:
    return _services(request).materials


def get_favorite_service(request: Request) -> FavoriteService:
    return _services(request).favorites

