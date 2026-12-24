"""A3 依赖装配：默认内存，可用 CAREERFLOW_STORAGE_BACKEND=mysql 切到 A2 MySQL。"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Path, Request

from career.business_services import (
    BusinessServices,
    FavoriteService,
    build_business_services,
)
from career.assistant.service import AssistantService
from career.api.errors import (
    TrustedMaterialContextConflictError,
    TrustedMaterialContextMissingError,
)
from career.api.schemas import MaterialDraftUpdateRequest, MaterialGenerateRequest
from career.api.trusted_inputs import TrustedMaterialContext, TrustedMaterialContextProvider
from career.feedback.service import ApplicationFeedbackService
from career.jobs.exploration_service import JobExplorationService
from career.applications.workspace import ApplicationManagementService
from career.dashboard.service import DashboardWorkspaceService
from career.review.workspace_service import ReviewWorkspaceService
from career.db.models import JobSnapshot
from career.applications.service import ApplicationService
from career.materials.records import MaterialRecordService
from career.db.errors import ApplicationNotFoundError, MaterialNotFoundError
from career.jobs.exploration_models import job_snapshot_hash
from career.materials.service import MaterialInputError
from career.resume.workspace import ResumeWorkspaceService


# A3 既有名称保留为同一数据类的别名，create_app(services=...) 等调用方不变。
ApiServices = BusinessServices


def build_services(*, storage_backend: str | None = None) -> ApiServices:
    """委托公共入口装配；每个应用实例独立持有自己的内存库或 MySQL 配置。"""
    return build_business_services(storage_backend=storage_backend)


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


def get_trusted_material_provider(request: Request) -> TrustedMaterialContextProvider:
    provider = getattr(request.app.state, "trusted_material_provider", None)
    if provider is None:
        raise RuntimeError("应用未装配可信材料上下文 provider")
    return provider


def get_assistant_service(request: Request):
    service = getattr(request.app.state, "assistant_service", None)
    if service is None:
        raise RuntimeError("应用未装配 AssistantService")
    return service


def get_resume_workspace(request: Request) -> ResumeWorkspaceService:
    service = getattr(request.app.state, "resume_workspace", None)
    if service is None:
        raise RuntimeError("应用未装配简历工作区服务")
    return service


def get_job_exploration_service(request: Request) -> JobExplorationService:
    service = getattr(request.app.state, "job_exploration_service", None)
    if service is None:
        raise RuntimeError("应用未装配岗位探索服务")
    return service


def get_schedule_workspace(request: Request):
    service = getattr(request.app.state, "schedule_workspace", None)
    if service is None:
        raise RuntimeError("应用未装配智能日程工作区服务")
    return service


def get_application_management_service(request: Request) -> ApplicationManagementService:
    service = getattr(request.app.state, "application_management_service", None)
    if service is None:
        raise RuntimeError("应用未装配投递管理服务")
    return service


def get_feedback_service(request: Request) -> ApplicationFeedbackService:
    service = _services(request).feedbacks
    if service is None:
        raise RuntimeError("应用未装配投递反馈服务")
    return service


def get_review_workspace(request: Request) -> ReviewWorkspaceService:
    service = getattr(request.app.state, "review_workspace", None)
    if service is None:
        raise RuntimeError("应用未装配求职复盘工作区服务")
    return service


def get_dashboard_workspace(request: Request) -> DashboardWorkspaceService:
    service = getattr(request.app.state, "dashboard_workspace", None)
    if service is None:
        raise RuntimeError("应用未装配求职工作台聚合服务")
    return service


def _verify_material_session_binding(
    assistant_service: AssistantService,
    *,
    session_id: str,
    application,
    context: TrustedMaterialContext,
) -> None:
    """材料和投递必须绑定同一会话归属与同一可信岗位快照，拒绝串用其他投递会话。"""
    binding = assistant_service.verify_application_session_binding(
        session_id,
        application.application_id,
        allowed_purposes=("analysis", "materials"),
    )
    if binding["job_identity"] != application.job.identity:
        raise TrustedMaterialContextConflictError(
            "当前会话绑定的岗位与投递记录不一致，请重新从投递管理交接后再操作。"
        )
    if (
        binding["snapshot_hash"] != job_snapshot_hash(context.job)
        or JobSnapshot.from_job(context.job) != application.job
    ):
        raise TrustedMaterialContextConflictError(
            "当前会话绑定的可信岗位快照与投递记录不一致，请重新从投递管理核对并交接后再操作。"
        )


def get_trusted_material_context(
    payload: MaterialGenerateRequest,
    applications: ApplicationService = Depends(get_application_service),
    provider: TrustedMaterialContextProvider = Depends(get_trusted_material_provider),
    assistant_service: AssistantService = Depends(get_assistant_service),
) -> TrustedMaterialContext:
    """先按 application_id 找服务端投递，再按会话与该岗位 identity 取可信简历/岗位。"""
    application = applications.get(payload.application_id)
    if application is None:
        raise ApplicationNotFoundError(f"投递记录不存在：{payload.application_id}")
    context = provider.resolve(
        session_id=payload.session_id,
        job_identity=application.job.identity,
    )
    if context is None:
        raise TrustedMaterialContextMissingError(
            "当前会话缺少服务端已确认简历或可信岗位，请先在会话中完成简历确认并保存岗位。"
        )
    _verify_material_session_binding(
        assistant_service,
        session_id=payload.session_id,
        application=application,
        context=context,
    )
    # 模型调用前的授权与快照一致性校验：用户所见版本必须与可信上下文及投递快照完全一致。
    resume_confirmed_at = context.resume.confirmed_at
    if resume_confirmed_at.tzinfo is None or resume_confirmed_at.utcoffset() is None:
        raise MaterialInputError("已确认简历缺少带时区的确认时间，无法校验版本一致性；请重新确认简历后再授权生成。")
    if resume_confirmed_at != payload.expected_resume_confirmed_at:
        raise TrustedMaterialContextConflictError(
            "已确认简历版本已变化，请重新查看当前简历与岗位快照并重新授权生成。"
        )
    if job_snapshot_hash(context.job) != payload.expected_job_snapshot_hash:
        raise TrustedMaterialContextConflictError(
            "可信岗位快照已变化，请重新查看当前岗位快照并重新授权生成。"
        )
    if JobSnapshot.from_job(context.job) != application.job:
        raise TrustedMaterialContextConflictError(
            "当前会话可信岗位与投递记录岗位快照不一致，请重新交接该岗位后再授权生成。"
        )
    return context


def get_trusted_material_draft_context(
    material_id: Annotated[str, Path(min_length=1, max_length=36)],
    payload: MaterialDraftUpdateRequest,
    materials: MaterialRecordService = Depends(get_material_service),
    applications: ApplicationService = Depends(get_application_service),
    provider: TrustedMaterialContextProvider = Depends(get_trusted_material_provider),
    assistant_service: AssistantService = Depends(get_assistant_service),
) -> TrustedMaterialContext:
    """编辑草稿时按材料所属投递定位岗位，并从服务端可信会话读取已确认简历。"""
    material = materials.get(material_id)
    if material is None:
        raise MaterialNotFoundError(f"材料记录不存在：{material_id}")
    application = applications.get(material.application_id)
    if application is None:
        raise ApplicationNotFoundError(f"投递记录不存在：{material.application_id}")
    context = provider.resolve(
        session_id=payload.session_id,
        job_identity=application.job.identity,
    )
    if context is None:
        raise TrustedMaterialContextMissingError(
            "当前会话缺少服务端已确认简历或可信岗位，请先在会话中完成简历确认并保存岗位。"
        )
    _verify_material_session_binding(
        assistant_service,
        session_id=payload.session_id,
        application=application,
        context=context,
    )
    return context
