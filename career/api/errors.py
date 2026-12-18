"""业务异常到 HTTP 状态码的统一映射；Router 不写 try/except 业务分支。"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from career.api.schemas import ErrorResponse
from career.db.errors import (
    ApplicationDuplicateError,
    ApplicationNotFoundError,
    ApplicationTransitionError,
    MaterialNotFoundError,
    RepositoryError,
    RepositoryUnavailableError,
)
from career.materials.models import (
    MaterialConfirmationRequired,
    MaterialConsentRequired,
    MaterialGenerationError,
    MaterialInputError,
    MaterialUnresolvedClaims,
    MaterialValidationError,
)
from career.workflows.errors import ApplicationApprovalRequiredError


class TrustedMaterialContextMissingError(Exception):
    """当前会话没有服务端可信的已确认简历或可信岗位。"""

# 基类 RepositoryError 只兜底业务冲突（如岗位与投递不匹配）；子类优先命中。
ERROR_MAPPINGS: dict[type[Exception], tuple[int, str]] = {
    ApplicationDuplicateError: (409, "application_duplicate"),
    ApplicationNotFoundError: (404, "application_not_found"),
    ApplicationTransitionError: (400, "invalid_application_transition"),
    MaterialNotFoundError: (404, "material_not_found"),
    MaterialConsentRequired: (403, "material_consent_required"),
    MaterialConfirmationRequired: (400, "material_confirmation_required"),
    MaterialUnresolvedClaims: (409, "material_unresolved_claims"),
    MaterialInputError: (400, "material_input_invalid"),
    MaterialValidationError: (422, "material_validation_failed"),
    MaterialGenerationError: (502, "material_generation_failed"),
    ApplicationApprovalRequiredError: (409, "application_approval_required"),
    RepositoryUnavailableError: (503, "repository_unavailable"),
    RepositoryError: (409, "repository_conflict"),
    TrustedMaterialContextMissingError: (409, "trusted_material_context_missing"),
    # 服务层构造领域模型时的兜底：请求边界应已校验，未命中时不得泄漏为 500。
    ValidationError: (422, "model_validation_failed"),
}

ERROR_RESPONSES: dict[int | str, dict] = {
    400: {"model": ErrorResponse, "description": "请求不符合业务规则（如非法状态转换）"},
    403: {"model": ErrorResponse, "description": "未获得向外部模型发送材料的授权"},
    404: {"model": ErrorResponse, "description": "投递记录或材料不存在"},
    409: {"model": ErrorResponse, "description": "资源冲突（重复投递、未解决断言等）"},
    502: {"model": ErrorResponse, "description": "材料生成模型调用失败"},
    503: {"model": ErrorResponse, "description": "持久化存储暂不可用"},
}


def _make_handler(status_code: int, code: str):
    async def handler(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={"detail": {"code": code, "message": str(exc)}},
        )

    return handler


def register_exception_handlers(app: FastAPI) -> None:
    for error_type, (status_code, code) in ERROR_MAPPINGS.items():
        app.add_exception_handler(error_type, _make_handler(status_code, code))
