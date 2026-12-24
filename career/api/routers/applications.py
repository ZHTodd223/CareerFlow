from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query

from career.api.deps import (
    get_application_management_service,
    get_application_service,
    get_feedback_service,
)
from career.api.errors import ERROR_RESPONSES
from career.api.schemas import (
    ApplicationAssistantHandoffRequest,
    ApplicationAssistantHandoffResponse,
    ApplicationCreateRequest,
    ApplicationDetailResponse,
    ApplicationFeedbackResponse,
    ApplicationResponse,
    ApplicationStatusUpdateRequest,
    ApplicationTrustedCreateRequest,
    ApplicationWorkspaceResponse,
)
from career.api.review_schemas import FeedbackCreateRequest
from career.applications.workspace import ApplicationManagementService
from career.db.errors import ApplicationNotFoundError
from career.db.models import ApplicationStatus
from career.applications.service import ApplicationService
from career.workflows.errors import ApplicationApprovalRequiredError

router = APIRouter(
    prefix="/api/applications",
    tags=["投递记录"],
    responses=ERROR_RESPONSES,
)
ApplicationId = Annotated[str, Path(min_length=1, max_length=36)]


@router.post(
    "",
    response_model=ApplicationResponse,
    status_code=201,
    summary="创建投递记录（本地模拟，不执行真实投递）",
)
def create_application(
    payload: ApplicationCreateRequest,
    service: ApplicationService = Depends(get_application_service),
) -> ApplicationResponse:
    return service.create(
        payload.job,
        note=payload.note,
        resume_confirmed_at=payload.resume_confirmed_at,
    )


@router.get(
    "/workspace",
    response_model=ApplicationWorkspaceResponse,
    summary="投递管理页聚合：真实统计、筛选、排序与下一步行动",
)
def application_workspace(
    keyword: str = Query(default="", max_length=100),
    status: ApplicationStatus | None = Query(default=None),
    sort: Literal["updated_desc", "created_desc", "created_asc"] = Query(
        default="updated_desc"
    ),
    service: ApplicationManagementService = Depends(get_application_management_service),
) -> ApplicationWorkspaceResponse:
    return service.workspace(keyword=keyword, status=status, sort=sort)


@router.post(
    "/from-trusted-job",
    response_model=ApplicationResponse,
    status_code=201,
    summary="由服务端可信岗位引用创建本地草稿（不接受浏览器完整岗位对象）",
)
def create_application_from_trusted_job(
    payload: ApplicationTrustedCreateRequest,
    service: ApplicationManagementService = Depends(get_application_management_service),
) -> ApplicationResponse:
    return service.create_from_trusted_job(payload)


@router.get("", response_model=list[ApplicationResponse], summary="列表（可按状态筛选）")
def list_applications(
    status: ApplicationStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    service: ApplicationService = Depends(get_application_service),
) -> list[ApplicationResponse]:
    return service.list_by_user(status=status, limit=limit, offset=offset)


@router.get("/{application_id}", response_model=ApplicationResponse, summary="投递详情")
def get_application(
    application_id: ApplicationId,
    service: ApplicationService = Depends(get_application_service),
) -> ApplicationResponse:
    application = service.get(application_id)
    if application is None:
        raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
    return application


@router.get(
    "/{application_id}/detail",
    response_model=ApplicationDetailResponse,
    summary="投递详情抽屉：真实历史、材料、审批、反馈、招聘事件与合法转换",
)
def get_application_detail(
    application_id: ApplicationId,
    service: ApplicationManagementService = Depends(get_application_management_service),
) -> ApplicationDetailResponse:
    return service.detail(application_id)


@router.post(
    "/{application_id}/feedback",
    response_model=ApplicationFeedbackResponse,
    status_code=201,
    summary="新增一条投递反馈（不改变投递状态与状态历史）",
)
def add_application_feedback(
    application_id: ApplicationId,
    payload: FeedbackCreateRequest,
    service=Depends(get_feedback_service),
) -> ApplicationFeedbackResponse:
    return service.record(
        application_id,
        content=payload.content,
        source=payload.source,
        related_status=payload.related_status,
        occurred_at=payload.occurred_at,
    )


@router.post(
    "/{application_id}/assistant-handoff",
    response_model=ApplicationAssistantHandoffResponse,
    summary="按服务端投递与可信岗位绑定助手上下文；不发送消息也不调用模型",
)
def handoff_application_to_assistant(
    application_id: ApplicationId,
    payload: ApplicationAssistantHandoffRequest,
    service: ApplicationManagementService = Depends(get_application_management_service),
) -> ApplicationAssistantHandoffResponse:
    return service.handoff_to_assistant(application_id, payload)


@router.patch(
    "/{application_id}/status",
    response_model=ApplicationResponse,
    summary="推进状态（仅本地模拟记录）",
)
def update_application_status(
    application_id: ApplicationId,
    payload: ApplicationStatusUpdateRequest,
    service: ApplicationService = Depends(get_application_service),
) -> ApplicationResponse:
    if payload.status is ApplicationStatus.SUBMITTED:
        current = service.get(application_id)
        if current is not None and current.status is ApplicationStatus.DRAFT:
            raise ApplicationApprovalRequiredError(
                "draft → submitted 必须通过正式模拟投递审批流程；"
                "普通状态更新入口不能绕过审批。"
            )
    return service.transition(application_id, payload.status, reason=payload.reason)
