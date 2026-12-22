"""正式模拟投递审批任务的查询、决定与中断恢复 HTTP 接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from career.api.assistant_schemas import ApprovalDecisionRequest
from career.api.deps import get_assistant_service
from career.api.errors import ERROR_RESPONSES

router = APIRouter(
    prefix="/api/approvals",
    tags=["人工审批"],
    responses=ERROR_RESPONSES,
)


@router.get("/candidates", summary="可发起模拟投递审批的草稿投递及已确认材料")
def approval_candidates(service=Depends(get_assistant_service)):
    return service.approval_candidates()


@router.get("", summary="查询正式模拟投递审批任务")
def list_approvals(
    application_id: str | None = Query(default=None, max_length=36),
    limit: int = Query(default=50, ge=1, le=100),
    service=Depends(get_assistant_service),
):
    return service.list_approvals(application_id=application_id, limit=limit)


@router.get("/{task_id}", summary="查询单个审批任务、图状态与业务回执")
def get_approval(task_id: str, service=Depends(get_assistant_service)):
    return service.get_approval(task_id)


@router.post("/{task_id}/decision", summary="确认或拒绝真实审批任务（首次决定生效，重复请求幂等）")
def decide_approval(
    task_id: str,
    payload: ApprovalDecisionRequest,
    service=Depends(get_assistant_service),
):
    return service.decide_approval(task_id, payload.decision)


@router.post("/{task_id}/resume", summary="受控恢复已批准但执行中断的任务（复用既有回执）")
def resume_approval(task_id: str, service=Depends(get_assistant_service)):
    return service.resume_approval(task_id)


__all__ = ["router"]