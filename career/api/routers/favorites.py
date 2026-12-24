from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from career.api.deps import get_favorite_service
from career.api.errors import ERROR_RESPONSES
from career.api.schemas import (
    FavoriteCreateRequest,
    FavoriteRemovedResponse,
    JobFavoriteResponse,
)
from career.business_services import FavoriteService

router = APIRouter(
    prefix="/api/favorites",
    tags=["岗位收藏"],
    responses=ERROR_RESPONSES,
)
JobIdentity = Annotated[
    str,
    Path(
        min_length=3,
        max_length=320,
        pattern=r"^[a-z][a-z0-9_]{0,63}:.{1,255}$",
        description="岗位身份 <source>:<source_job_id>",
    ),
]


@router.post("", response_model=JobFavoriteResponse, status_code=201, summary="收藏岗位（幂等）")
def add_favorite(
    payload: FavoriteCreateRequest,
    service: FavoriteService = Depends(get_favorite_service),
) -> JobFavoriteResponse:
    return service.add(payload.job)


@router.get("", response_model=list[JobFavoriteResponse], summary="收藏列表")
def list_favorites(
    limit: int = Query(default=50, ge=1, le=100),
    service: FavoriteService = Depends(get_favorite_service),
) -> list[JobFavoriteResponse]:
    return service.list_by_user(limit=limit)


@router.delete(
    "/{identity:path}",
    response_model=FavoriteRemovedResponse,
    summary="取消收藏（幂等，返回是否确实删除）",
)
def remove_favorite(
    identity: JobIdentity,
    request: Request,
    service: FavoriteService = Depends(get_favorite_service),
) -> FavoriteRemovedResponse:
    exploration = getattr(request.app.state, "job_exploration_service", None)
    removed = (
        exploration.remove_favorite(identity)
        if exploration is not None
        else service.remove(identity)
    )
    return FavoriteRemovedResponse(
        job_identity=identity,
        removed=removed,
    )
