"""A3 FastAPI 应用工厂。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from career.api.deps import ApiServices, build_services
from career.api.errors import register_exception_handlers
from career.api.routers import applications, approvals, assistant, favorites, health, materials
from career.assistant.service import AssistantService
from career.assistant.store import AssistantStore
from career.schedule import ScheduleService
from career.schedule.repository import build_schedule_repository
from career.api.trusted_inputs import ToolSessionMaterialContextProvider, TrustedMaterialContextProvider
from config import settings

DESCRIPTION = (
    "CareerFlow 本地后端 API。投递记录仅做本地模拟，不执行真实投递；"
    "材料确认必须显式 acknowledged=true，材料生成必须显式 consented=true。"
)

TAGS_METADATA = [
    {"name": "系统", "description": "健康检查"},
    {"name": "求职材料", "description": "服务端材料草稿与确认快照"},
    {"name": "投递记录", "description": "本地模拟投递记录与状态机"},
    {"name": "岗位收藏", "description": "岗位收藏的幂等增删查"},
    {"name": "AI 助手", "description": "真实 Agent 会话、SSE、实时授权与可信上下文"},
    {"name": "人工审批", "description": "正式本地模拟投递审批任务、决定、恢复与回执"},
]


def create_app(
    *,
    services: ApiServices | None = None,
    storage_backend: str | None = None,
    trusted_material_provider: TrustedMaterialContextProvider | None = None,
    assistant_service: AssistantService | None = None,
    assistant_store_path: str | None = None,
    host_token: str | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        yield
        await assistant_service.shutdown()

    app = FastAPI(
        title="CareerFlow API",
        version="0.1.0",
        description=DESCRIPTION,
        openapi_tags=TAGS_METADATA,
        lifespan=lifespan,
    )
    services = services if services is not None else build_services(storage_backend=storage_backend)
    app.state.services = services
    # 可信上下文接口只接受带宿主令牌的本地宿主进程；未配置令牌时一律拒绝。
    app.state.trusted_host_token = (
        host_token if host_token is not None else settings.careerflow_host_token.get_secret_value()
    ).strip()
    if assistant_service is None:
        shared_store = None
        if trusted_material_provider is not None:
            shared_store = getattr(trusted_material_provider, "session_store", None)
            if shared_store is None:
                shared_store = getattr(trusted_material_provider, "_session_store", None)
        schedule_service = ScheduleService(build_schedule_repository(storage_backend=storage_backend))
        assistant_service = AssistantService(
            services=services,
            store=AssistantStore(assistant_store_path) if assistant_store_path is not None else None,
            session_store=shared_store,
            schedule_service=schedule_service,
        )
    app.state.assistant_service = assistant_service
    app.state.trusted_material_provider = (
        trusted_material_provider
        if trusted_material_provider is not None
        else ToolSessionMaterialContextProvider(assistant_service.session_store)
    )
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(materials.router)
    app.include_router(applications.router)
    app.include_router(favorites.router)
    app.include_router(assistant.router)
    app.include_router(approvals.router)
    return app


app = create_app()
