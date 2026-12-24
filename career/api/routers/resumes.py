"""「我的简历」真实业务接口：PDF 上传解析、授权提取、编辑确认与版本查询。"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Path, Query, Response, UploadFile

from career.api.deps import get_resume_workspace as require_resume_workspace
from career.api.errors import ERROR_RESPONSES
from career.api.resume_schemas import (
    ResumeConfirmRequest,
    ResumeDraftResponse,
    ResumeDraftUpdateRequest,
    ResumeExtractRequest,
    ResumePageResponse,
    ResumeSnapshotResponse,
    ResumeVersionDetailResponse,
    ResumeVersionSummaryResponse,
    ResumeWorkspaceResponse,
)
from career.resume.service import MAX_RESUME_BYTES, ResumeFileError, ResumeNotFoundError
from career.resume.store import StoredResumeVersion, StoredResumeWorkspace
from career.resume.workspace import ResumeWorkspaceService
from career.schemas import ConfirmedResume

router = APIRouter(prefix="/api/resumes", tags=["我的简历"], responses=ERROR_RESPONSES)
VersionId = Annotated[str, Path(min_length=1, max_length=64)]


def _snapshot_response(snapshot: ConfirmedResume) -> ResumeSnapshotResponse:
    return ResumeSnapshotResponse(
        profile=snapshot.profile,
        preferences=snapshot.preferences,
        user_fields=sorted(snapshot.user_fields),
        confirmed_at=snapshot.confirmed_at,
    )


def _summary_response(version: StoredResumeVersion, *, active_version_id: str | None) -> ResumeVersionSummaryResponse:
    return ResumeVersionSummaryResponse(
        version_id=version.version_id,
        version_number=version.version_number,
        filename=version.filename,
        confirmed_at=version.confirmed_at,
        is_active=version.version_id == active_version_id,
        skill_count=len(version.snapshot.profile.skills),
        project_count=len(version.snapshot.profile.projects),
    )


def _detail_response(version: StoredResumeVersion, *, active_version_id: str | None) -> ResumeVersionDetailResponse:
    return ResumeVersionDetailResponse(
        version_id=version.version_id,
        version_number=version.version_number,
        filename=version.filename,
        confirmed_at=version.confirmed_at,
        is_active=version.version_id == active_version_id,
        skill_count=len(version.snapshot.profile.skills),
        project_count=len(version.snapshot.profile.projects),
        page_count=version.page_count,
        source_revision=version.source_revision,
        snapshot=_snapshot_response(version.snapshot),
    )


def _draft_response(workspace: StoredResumeWorkspace) -> ResumeDraftResponse:
    record = workspace.record
    return ResumeDraftResponse(
        filename=record.filename,
        page_count=workspace.page_count,
        revision=record.revision,
        extracted=record.extracted,
        updated_at=workspace.updated_at,
        profile=record.draft_profile,
        preferences=record.draft_preferences,
        issues=record.issues,
        user_fields=sorted(record.user_fields),
        matches_active=workspace.draft_matches_active,
    )


def _workspace_response(workspace: StoredResumeWorkspace | None) -> ResumeWorkspaceResponse:
    if workspace is None:
        return ResumeWorkspaceResponse(
            draft=None, active=None, draft_matches_active=False, version_count=0
        )
    active_id = workspace.active_version.version_id if workspace.active_version else None
    return ResumeWorkspaceResponse(
        draft=_draft_response(workspace),
        active=(_detail_response(workspace.active_version, active_version_id=active_id) if workspace.active_version else None),
        draft_matches_active=workspace.draft_matches_active,
        version_count=workspace.version_count,
    )


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("/workspace", response_model=ResumeWorkspaceResponse, summary="查询当前简历草稿、生效版本与版本数量")
def get_resume_workspace(
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeWorkspaceResponse:
    _no_store(response)
    return _workspace_response(service.get_workspace())


@router.get("/draft", response_model=ResumeDraftResponse, summary="查询当前简历草稿")
def get_resume_draft(
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeDraftResponse:
    _no_store(response)
    workspace = service.get_workspace()
    if workspace is None:
        raise ResumeNotFoundError("当前没有简历草稿，请先上传 PDF。")
    return _draft_response(workspace)


@router.post(
    "/upload",
    response_model=ResumeWorkspaceResponse,
    status_code=201,
    summary="上传 PDF 并解析原文（不调用模型，不覆盖当前生效版本）",
)
def upload_resume(
    response: Response,
    file: UploadFile = File(...),
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeWorkspaceResponse:
    _no_store(response)
    data = file.file.read(MAX_RESUME_BYTES + 1)
    if len(data) > MAX_RESUME_BYTES:
        raise ResumeFileError("文件不能超过 5 MB，请压缩后重新上传。")
    workspace = service.upload(file.filename or "", data)
    return _workspace_response(workspace)


@router.post(
    "/draft/extract",
    response_model=ResumeWorkspaceResponse,
    summary="明确授权后调用模型提取简历结构化草稿；失败可安全重试",
)
def extract_resume_draft(
    payload: ResumeExtractRequest,
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeWorkspaceResponse:
    _no_store(response)
    workspace = service.extract_draft(payload.expected_revision, consented=payload.consented)
    return _workspace_response(workspace)


@router.patch("/draft", response_model=ResumeWorkspaceResponse, summary="保存人工修正后的简历草稿")
def update_resume_draft(
    payload: ResumeDraftUpdateRequest,
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeWorkspaceResponse:
    _no_store(response)
    workspace = service.update_draft(
        payload.expected_revision, payload.profile, payload.preferences
    )
    return _workspace_response(workspace)


@router.post(
    "/draft/confirm",
    response_model=ResumeWorkspaceResponse,
    summary="人工确认当前草稿并生成不可变快照（成功后切换生效版本）",
)
def confirm_resume_draft(
    payload: ResumeConfirmRequest,
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeWorkspaceResponse:
    _no_store(response)
    workspace = service.confirm(payload.expected_revision, acknowledged=payload.acknowledged)
    return _workspace_response(workspace)


@router.get(
    "/active",
    response_model=ResumeVersionDetailResponse | None,
    summary="查询当前已确认生效版本（无确认版本时返回 null）",
)
def get_active_resume(
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeVersionDetailResponse | None:
    _no_store(response)
    active = service.get_active_version()
    if active is None:
        return None
    return _detail_response(active, active_version_id=active.version_id)


@router.get(
    "/versions",
    response_model=list[ResumeVersionSummaryResponse],
    summary="查询历史已确认版本列表（只读）",
)
def list_resume_versions(
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> list[ResumeVersionSummaryResponse]:
    _no_store(response)
    active = service.get_active_version()
    active_id = active.version_id if active else None
    return [_summary_response(version, active_version_id=active_id) for version in service.list_versions()]


@router.get(
    "/versions/{version_id}",
    response_model=ResumeVersionDetailResponse,
    summary="查询历史确认快照详情（只读）",
)
def get_resume_version(
    version_id: VersionId,
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumeVersionDetailResponse:
    _no_store(response)
    version = service.get_version(version_id)
    active = service.get_active_version()
    return _detail_response(version, active_version_id=active.version_id if active else None)


@router.get(
    "/draft/source",
    summary="获取当前草稿上传的 PDF 原件（不缓存）",
    response_class=Response,
)
def get_resume_source(
    revision: Annotated[int, Query(ge=0)],
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> Response:
    _filename, pdf_bytes = service.get_source_pdf(expected_revision=revision)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="resume.pdf"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/draft/pages/{page}",
    response_model=ResumePageResponse,
    summary="按真实页序获取当前草稿的解析原文",
)
def get_resume_page(
    page: Annotated[int, Path(ge=1)],
    revision: Annotated[int, Query(ge=0)],
    response: Response,
    service: ResumeWorkspaceService = Depends(require_resume_workspace),
) -> ResumePageResponse:
    _no_store(response)
    text, total = service.get_page(page, expected_revision=revision)
    return ResumePageResponse(page=page, total_pages=total, text=text)


__all__ = ["router"]
