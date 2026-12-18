"""A3 FastAPI 应用工厂。"""
from __future__ import annotations

from fastapi import FastAPI

from career.api.deps import ApiServices, build_services
from career.api.errors import register_exception_handlers
from career.api.routers import applications, favorites, health, materials
from career.api.trusted_inputs import ToolSessionMaterialContextProvider, TrustedMaterialContextProvider

DESCRIPTION = (
    "CareerFlow 本地后端 API。投递记录仅做本地模拟，不执行真实投递；"
    "材料确认必须显式 acknowledged=true，材料生成必须显式 consented=true。"
)

TAGS_METADATA = [
    {"name": "系统", "description": "健康检查"},
    {"name": "求职材料", "description": "服务端材料草稿与确认快照"},
    {"name": "投递记录", "description": "本地模拟投递记录与状态机"},
    {"name": "岗位收藏", "description": "岗位收藏的幂等增删查"},
]


def create_app(
    *,
    services: ApiServices | None = None,
    storage_backend: str | None = None,
    trusted_material_provider: TrustedMaterialContextProvider | None = None,
) -> FastAPI:
    app = FastAPI(
        title="CareerFlow API",
        version="0.1.0",
        description=DESCRIPTION,
        openapi_tags=TAGS_METADATA,
    )
    app.state.services = services if services is not None else build_services(storage_backend=storage_backend)
    app.state.trusted_material_provider = (
        trusted_material_provider
        if trusted_material_provider is not None
        else ToolSessionMaterialContextProvider()
    )
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(materials.router)
    app.include_router(applications.router)
    app.include_router(favorites.router)
    return app


app = create_app()
