"""P6-C7 求职复盘 HTTP 接口：概览、授权准备与受约束的复盘运行。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from career.api.deps import get_review_workspace
from career.api.errors import ERROR_RESPONSES
from career.api.review_schemas import ReviewPrepareRequest, ReviewRunRequest
from career.review.workspace_models import (
    ReviewOverview,
    ReviewPreparation,
    ReviewRange,
    ReviewRunResponse,
)
from career.review.workspace_service import ReviewWorkspaceService

router = APIRouter(
    prefix="/api/review",
    tags=["求职复盘"],
    responses=ERROR_RESPONSES,
)


@router.get(
    "/overview",
    response_model=ReviewOverview,
    summary="求职复盘页概览：按投递记录创建时间筛选的真实统计、状态分布与反馈",
)
def review_overview(
    range_key: ReviewRange = Query(default="7d", alias="range"),
    service: ReviewWorkspaceService = Depends(get_review_workspace),
) -> ReviewOverview:
    return service.overview(range_key)


@router.post(
    "/prepare",
    response_model=ReviewPreparation,
    summary="按所选投递装载服务端可信数据并返回授权摘要（不调用模型）",
)
def prepare_review(
    payload: ReviewPrepareRequest,
    service: ReviewWorkspaceService = Depends(get_review_workspace),
) -> ReviewPreparation:
    return service.prepare(payload.application_ids)


@router.post(
    "/run",
    response_model=ReviewRunResponse,
    summary="明确授权且摘要一致时调用一次模型；返回证据详情与是否仍为当前数据",
)
def run_review(
    payload: ReviewRunRequest,
    service: ReviewWorkspaceService = Depends(get_review_workspace),
) -> ReviewRunResponse:
    return service.run_review(
        payload.application_ids,
        consented=payload.consented,
        consent_digest=payload.consent_digest,
    )


__all__ = ["router"]
