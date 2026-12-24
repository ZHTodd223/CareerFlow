"""A2 持久化对外导出：Repository 接口、错误类与内存实现。"""
from career.db.errors import (
    ApplicationDuplicateError,
    ApplicationNotFoundError,
    ApplicationTransitionError,
    MaterialConflictError,
    MaterialNotFoundError,
    RepositoryError,
    RepositoryUnavailableError,
)
from career.db.memory_repository import (
    MemoryApplicationRepository,
    MemoryDatabase,
    MemoryFavoriteRepository,
    MemoryMaterialRepository,
)
from career.db.repositories import ApplicationRepository, FavoriteRepository, MaterialRepository

__all__ = [
    "ApplicationDuplicateError",
    "ApplicationNotFoundError",
    "ApplicationRepository",
    "ApplicationTransitionError",
    "FavoriteRepository",
    "MaterialConflictError",
    "MaterialNotFoundError",
    "MaterialRepository",
    "MemoryApplicationRepository",
    "MemoryDatabase",
    "MemoryFavoriteRepository",
    "MemoryMaterialRepository",
    "RepositoryError",
    "RepositoryUnavailableError",
]
