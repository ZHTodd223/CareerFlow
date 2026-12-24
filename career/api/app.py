"""A3 FastAPI 应用工厂。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from career.api.deps import ApiServices, build_services
from career.api.errors import register_exception_handlers
from career.api.routers import applications, approvals, assistant, dashboard as dashboard_router, favorites, health, jobs_exploration, materials, resumes, review as review_router, schedule as schedule_router, settings as settings_router
from career.applications.workspace import ApplicationManagementService
from career.business_services import (
    build_course_schedule_service,
    build_planning_store,
    build_schedule_repository,
)
from career.dashboard.service import DashboardWorkspaceService
from career.jobs.exploration_service import JobExplorationService
from career.jobs.snapshot_update import read_snapshot_status
from career.assistant.service import AssistantService
from career.assistant.store import AssistantStore
from career.resume.service import ResumeService
from career.resume.store import ResumeStore
from career.resume.workspace import ResumeWorkspaceService
from career.review.service import JobSearchReviewService
from career.review.workspace_service import ReviewWorkspaceService
from career.reminders.service import ReminderService
from career.mail.event_repository import MailEventRepository
from career.mail.schedule_service import MailScheduleService
from career.schedule import ScheduleService
from career.schedule.planning_workspace_service import SchedulePlanningWorkspaceService
from career.schedule.workspace_service import ScheduleWorkspaceService
from career.api.trusted_inputs import ToolSessionMaterialContextProvider, TrustedMaterialContextProvider
from career.settings.service import SettingsService
from config import settings

DESCRIPTION = (
    "CareerFlow 本地后端 API。投递记录仅做本地模拟，不执行真实投递；"
    "材料确认必须显式 acknowledged=true，材料生成必须显式 consented=true。"
)

TAGS_METADATA = [
    {"name": "系统", "description": "健康检查"},
    {"name": "我的简历", "description": "PDF 解析、授权 AI 提取、人工核验、确认快照与版本记录"},
    {"name": "求职材料", "description": "服务端材料草稿与确认快照"},
    {"name": "投递记录", "description": "本地模拟投递记录与状态机"},
    {"name": "岗位收藏", "description": "岗位收藏的幂等增删查"},
    {"name": "岗位探索", "description": "真实岗位搜索、可信岗位登记、规则批量匹配与手动导入"},
    {"name": "AI 助手", "description": "真实 Agent 会话、SSE、实时授权与可信上下文"},
    {"name": "人工审批", "description": "正式本地模拟投递审批任务、决定、恢复与回执"},
    {"name": "智能日程", "description": "真实日程、课程表导入核验、只读招聘邮件与 LangGraph 规划工作流"},
    {"name": "求职复盘", "description": "真实投递统计、反馈记录、授权复盘与证据核对"},
    {"name": "求职工作台", "description": "真实统计、只读待办、月历与投递进度聚合"},
    {"name": "系统设置", "description": "受本地保护的配置中心：密钥不回显、候选检测、原子持久化与生效状态"},
]


def create_app(
    *,
    services: ApiServices | None = None,
    storage_backend: str | None = None,
    trusted_material_provider: TrustedMaterialContextProvider | None = None,
    assistant_service: AssistantService | None = None,
    assistant_store_path: str | None = None,
    host_token: str | None = None,
    resume_workspace: ResumeWorkspaceService | None = None,
    resume_store_path: str | None = None,
    resume_service: ResumeService | None = None,
    application_management_service: ApplicationManagementService | None = None,
    mail_event_repository: MailEventRepository | None = None,
    schedule_workspace: ScheduleWorkspaceService | None = None,
    review_workspace: ReviewWorkspaceService | None = None,
    dashboard_workspace: DashboardWorkspaceService | None = None,
    settings_service: SettingsService | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        # 重启后按持久化确认记录恢复各会话可信简历；不会恢复授权。
        assistant_service.sync_confirmed_resume()
        # 首次导入向量库较慢，放到后台，不阻塞 API 启动。
        asyncio.get_running_loop().run_in_executor(None, settings_service.preload_vector_library)
        settings_service.start_jobradar_schedule()
        try:
            yield
        finally:
            settings_service.stop_jobradar_schedule()
            await assistant_service.shutdown()
            # 邮件仓储由日程模块统一持有并关闭；应用关闭不重复创建或关闭同一连接。
            workspace_service.mail.close()

    app = FastAPI(
        title="CareerFlow API",
        version="0.1.0",
        description=DESCRIPTION,
        openapi_tags=TAGS_METADATA,
        lifespan=lifespan,
    )
    services = services if services is not None else build_services(storage_backend=storage_backend)
    app.state.services = services
    if resume_workspace is None:
        resume_store = ResumeStore(resume_store_path)
        resume_workspace = ResumeWorkspaceService(resume_store, resume_service=resume_service)
    else:
        resume_store = resume_workspace.store
    app.state.resume_workspace = resume_workspace
    app.state.resume_store = resume_store
    if (
        review_workspace is None
        and services.feedbacks is not None
        and services.application_repository is not None
        and services.feedback_repository is not None
    ):
        review_workspace = ReviewWorkspaceService(
            applications=services.application_repository,
            feedbacks=services.feedbacks,
            resume_provider=resume_workspace,
            reviewer=JobSearchReviewService(
                services.application_repository,
                services.feedback_repository,
            ),
        )
    app.state.review_workspace = review_workspace
    # 可信上下文接口只接受带宿主令牌的本地宿主进程；未配置令牌时一律拒绝。
    app.state.trusted_host_token = (
        host_token if host_token is not None else settings.careerflow_host_token.get_secret_value()
    ).strip()
    if schedule_workspace is None:
        course_service, schedule_repository = build_course_schedule_service(
            storage_backend=storage_backend
        )
        schedule_service = ScheduleService(schedule_repository)
        mail_service = MailScheduleService()
        planning_service = SchedulePlanningWorkspaceService(
            build_planning_store(storage_backend=storage_backend),
            schedule_repository,
            mail_service=mail_service,
        )
        workspace_service = ScheduleWorkspaceService(
            schedule_service, course_service, mail_service, planning_service
        )
    else:
        workspace_service = schedule_workspace
    app.state.schedule_workspace = workspace_service
    assistant_was_injected = assistant_service is not None
    if assistant_service is None:
        shared_store = None
        if trusted_material_provider is not None:
            shared_store = getattr(trusted_material_provider, "session_store", None)
            if shared_store is None:
                shared_store = getattr(trusted_material_provider, "_session_store", None)
        schedule_service = workspace_service.schedule
        assistant_service = AssistantService(
            services=services,
            store=AssistantStore(assistant_store_path) if assistant_store_path is not None else None,
            session_store=shared_store,
            schedule_service=schedule_service,
            confirmed_resume_provider=resume_store.get_active_confirmed,
        )
    else:
        schedule_service = getattr(assistant_service, "schedule_service", None)
        if schedule_service is None:
            schedule_service = workspace_service.schedule
    app.state.assistant_service = assistant_service
    app.state.schedule_service = schedule_service
    resume_workspace.add_confirmed_listener(assistant_service.sync_confirmed_resume)
    if trusted_material_provider is None:
        canonical_resume_enabled = (
            not assistant_was_injected
            or getattr(assistant_service, "confirmed_resume_provider", None) is not None
        )
        trusted_material_provider = ToolSessionMaterialContextProvider(
            assistant_service.session_store,
            confirmed_resume_provider=resume_store.get_active_confirmed if canonical_resume_enabled else None,
        )
    app.state.trusted_material_provider = trusted_material_provider
    app.state.job_exploration_service = JobExplorationService(
        favorite_service=services.favorites,
        assistant_service=assistant_service,
        confirmed_resume_provider=resume_store.get_active_confirmed,
        snapshot_status_reader=read_snapshot_status,
    )
    app.state.application_management_service = (
        application_management_service
        if application_management_service is not None
        else ApplicationManagementService(
            applications=services.applications,
            materials=services.materials,
            feedbacks=services.feedbacks,
            assistant_service=assistant_service,
            job_exploration_service=app.state.job_exploration_service,
            resume_provider=resume_store.get_active_confirmed,
            schedule_service=schedule_service,
            mail_events=mail_event_repository,
            mail_events_reader=(
                (lambda: app.state.schedule_workspace.mail.list_events())
                if mail_event_repository is None
                else None
            ),
        )
    )
    if dashboard_workspace is None:
        planning_service = getattr(workspace_service, "planning", None)
        reminder_service = ReminderService(
            schedule_service=workspace_service.schedule,
            approval_service=getattr(services, "approvals", None),
            planning_store=getattr(planning_service, "store", None),
            planning_workflow=getattr(planning_service, "workflow", None),
            clock=workspace_service.now,
        )
        dashboard_workspace = DashboardWorkspaceService(
            applications=services.applications,
            favorites=services.favorites,
            reminders=reminder_service,
            schedule_service=workspace_service.schedule,
            schedule_workspace=workspace_service,
            clock=workspace_service.now,
        )
    app.state.dashboard_workspace = dashboard_workspace
    if settings_service is None:
        def _invalidate_agent_configuration() -> None:
            invalidate = getattr(assistant_service, "invalidate_configuration_cache", None)
            if callable(invalidate):
                invalidate()

        def _reload_mail_configuration() -> None:
            mail = getattr(workspace_service, "mail", None)
            reload_mail = getattr(mail, "reload_from_settings", None)
            if callable(reload_mail):
                reload_mail()
            invalidate_mail = getattr(assistant_service, "invalidate_mail_source", None)
            if callable(invalidate_mail):
                invalidate_mail()

        settings_service = SettingsService(
            on_agent_configuration_changed=_invalidate_agent_configuration,
            on_mail_configuration_changed=_reload_mail_configuration,
        )
    app.state.settings_service = settings_service
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(resumes.router)
    app.include_router(materials.router)
    app.include_router(applications.router)
    app.include_router(favorites.router)
    app.include_router(assistant.router)
    app.include_router(approvals.router)
    app.include_router(jobs_exploration.router)
    app.include_router(schedule_router.router)
    app.include_router(review_router.router)
    app.include_router(dashboard_router.router)
    app.include_router(settings_router.router)
    return app


app = create_app()
