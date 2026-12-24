from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from career.api.deps import (
    get_material_service,
    get_trusted_material_context,
    get_trusted_material_draft_context,
)
from career.api.errors import ERROR_RESPONSES
from career.api.schemas import (
    MaterialConfirmRequest,
    MaterialDraftUpdateRequest,
    MaterialGenerateRequest,
    MaterialResponse,
)
from career.db.errors import MaterialNotFoundError
from career.materials.records import MaterialRecordService
from career.api.trusted_inputs import TrustedMaterialContext

router = APIRouter(
    prefix="/api/materials",
    tags=["求职材料"],
    responses=ERROR_RESPONSES,
)
MaterialId = Annotated[str, Path(min_length=1, max_length=36)]


@router.post(
    "/generate",
    response_model=MaterialResponse,
    status_code=201,
    summary="生成材料草稿（须显式授权，不确认、不投递）",
)
def generate_material(
    payload: MaterialGenerateRequest,
    context: TrustedMaterialContext = Depends(get_trusted_material_context),
    service: MaterialRecordService = Depends(get_material_service),
) -> MaterialResponse:
    return service.generate(
        payload.application_id,
        context.resume,
        context.job,
        payload.material_type,
        consented=payload.consented,
    )


@router.get("/{material_id}", response_model=MaterialResponse, summary="查询服务端材料记录")
def get_material(
    material_id: MaterialId,
    service: MaterialRecordService = Depends(get_material_service),
) -> MaterialResponse:
    material = service.get(material_id)
    if material is None:
        raise MaterialNotFoundError(f"材料记录不存在：{material_id}")
    return material


@router.patch(
    "/{material_id}/draft",
    response_model=MaterialResponse,
    summary="保存人工修改并重新核验（须携带用户看到的版本与确认状态）",
)
def update_material_draft(
    material_id: MaterialId,
    payload: MaterialDraftUpdateRequest,
    context: TrustedMaterialContext = Depends(get_trusted_material_draft_context),
    service: MaterialRecordService = Depends(get_material_service),
) -> MaterialResponse:
    return service.update_draft(
        material_id,
        payload.content,
        resume=context.resume,
        expected_revision=payload.expected_revision,
        expected_confirmed_at=payload.expected_confirmed_at,
    )


@router.post(
    "/{material_id}/confirm",
    response_model=MaterialResponse,
    summary="确认服务端草稿并生成快照（须显式确认，并携带用户看到的版本与确认状态）",
)
def confirm_material(
    material_id: MaterialId,
    payload: MaterialConfirmRequest,
    service: MaterialRecordService = Depends(get_material_service),
) -> MaterialResponse:
    return service.confirm(
        material_id,
        acknowledged=payload.acknowledged,
        expected_revision=payload.expected_revision,
        expected_confirmed_at=payload.expected_confirmed_at,
    )
