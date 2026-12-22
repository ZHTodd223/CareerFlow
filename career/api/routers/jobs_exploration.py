"""岗位探索：真实搜索、可信岗位登记、规则批量匹配、收藏详情与手动导入。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from career.api.deps import get_job_exploration_service
from career.api.errors import ERROR_RESPONSES
from career.jobs.exploration_models import (
    JobExplorationMatchRequest,
    JobExplorationSearchRequest,
    JobExplorationSearchResponse,
    ManualImportConfirmRequest,
    ManualImportDraftRequest,
    ManualImportExtractRequest,
    ManualImportLocalDraftRequest,
    ManualImportRecordResponse,
    MatchBatchResponse,
    TrustedJobHandoffRequest,
    TrustedJobHandoffResponse,
    JobReference,
)
from career.jobs.exploration_models import JobExplorationItem

router = APIRouter(
    prefix="/api/jobs",
    tags=["岗位探索"],
    responses=ERROR_RESPONSES,
)


@router.post("/search", response_model=JobExplorationSearchResponse, summary="按真实数据源搜索岗位")
def search_jobs(
    payload: JobExplorationSearchRequest,
    service=Depends(get_job_exploration_service),
):
    return service.search(payload)


@router.post("/favorites", response_model=JobExplorationItem, summary="按服务端可信岗位引用收藏岗位")
def add_favorite_job(
    payload: JobReference,
    service=Depends(get_job_exploration_service),
):
    return service.add_favorite_by_reference(payload)


@router.get("/favorites", response_model=list[JobExplorationItem], summary="查询收藏岗位（区分可信记录与历史摘要）")
def list_favorite_jobs(
    limit: int = Query(default=100, ge=1, le=100),
    service=Depends(get_job_exploration_service),
):
    return service.list_favorites(limit=limit)


@router.get("/trusted", response_model=list[JobExplorationItem], summary="查询服务端已登记的可信岗位")
def list_trusted_jobs(
    limit: int = Query(default=100, ge=1, le=500),
    service=Depends(get_job_exploration_service),
):
    return service.list_trusted(limit=limit)


@router.post("/match/batch", response_model=MatchBatchResponse, summary="用户确认后对可信岗位做确定性规则匹配")
def match_jobs_batch(
    payload: JobExplorationMatchRequest,
    service=Depends(get_job_exploration_service),
):
    return service.match_batch(payload)


@router.get("/match/{batch_id}", response_model=MatchBatchResponse, summary="查询匹配批次及其当前有效性")
def get_match_batch(
    batch_id: str,
    service=Depends(get_job_exploration_service),
):
    return service.get_match_batch(batch_id)


@router.post("/trusted-handoff", response_model=TrustedJobHandoffResponse, summary="按服务端可信岗位引用绑定助手会话上下文")
def trusted_job_handoff(
    payload: TrustedJobHandoffRequest,
    service=Depends(get_job_exploration_service),
):
    return service.handoff_job(payload)


@router.post("/import/draft", response_model=ManualImportRecordResponse, summary="生成手动导入工作记录（不调用模型）")
def prepare_import_draft(
    payload: ManualImportDraftRequest,
    service=Depends(get_job_exploration_service),
):
    return service.prepare_import(payload)


@router.post("/import/extract", response_model=ManualImportRecordResponse, summary="明确授权后调用模型结构化提取 JD")
def extract_import_draft(
    payload: ManualImportExtractRequest,
    service=Depends(get_job_exploration_service),
):
    return service.extract_import(payload)


@router.post("/import/local-draft", response_model=ManualImportRecordResponse, summary="保存人工填写的待确认草稿（不调用模型）")
def save_local_import_draft(
    payload: ManualImportLocalDraftRequest,
    service=Depends(get_job_exploration_service),
):
    return service.local_draft_import(payload)


@router.post("/import/confirm", response_model=ManualImportRecordResponse, summary="人工核验确认导入并登记可信岗位")
def confirm_import_draft(
    payload: ManualImportConfirmRequest,
    service=Depends(get_job_exploration_service),
):
    return service.confirm_import(payload)


@router.get("/trusted-handoff/{session_id}", summary="查询会话精确目标岗位绑定与有效性")
def get_trusted_handoff_target(
    session_id: str,
    service=Depends(get_job_exploration_service),
):
    return service.get_handoff_target(session_id)


__all__ = ["router"]
