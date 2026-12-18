from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from career.api.deps import get_application_service
from career.api.errors import ERROR_RESPONSES
from career.api.schemas import (
    ApplicationCreateRequest,
    ApplicationResponse,
    ApplicationStatusUpdateRequest,
)
from career.db.errors import ApplicationNotFoundError
from career.db.models import ApplicationStatus
from career.db.service import ApplicationService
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
