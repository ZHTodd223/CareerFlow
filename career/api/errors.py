"""业务异常到 HTTP 状态码的统一映射；Router 不写 try/except 业务分支。"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from career.api.schemas import ErrorResponse
from career.api.trusted_inputs import TrustedHostRequiredError
from career.jobs.exploration_errors import (
    JobExplorationInvalidRequestError,
    JobImportConflictError,
    JobImportError,
    JobReferenceNotFoundError,
    JobRegistryPersistenceError,
    JobSnapshotStaleError,
)
from career.db.errors import (
    ApplicationDuplicateError,
    ApplicationNotFoundError,
    ApplicationTransitionError,
    MaterialConflictError,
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
from career.parsers import ResumeParseError, UnsupportedResumeTypeError
from career.resume_service import (
    ResumeConflictError,
    ResumeConsentRequiredError,
    ResumeError,
    ResumeExtractionError,
    ResumeFileError,
    ResumeNotFoundError,
    ResumePersistenceError,
    ResumeWorkflowError,
)
from career.feedback.models import FeedbackError, FeedbackValidationError
from career.review.models import (
    ReviewConsentRequired,
    ReviewInputChangedError,
    ReviewInputError,
    ReviewRunInProgressError,
)
from career.workflows.errors import ApplicationApprovalRequiredError
from career.assistant.errors import (
    AssistantAgentUnavailableError,
    AssistantApplicationBindingConflictError,
    AssistantApprovalUnavailableError,
    AssistantConfirmedResumeRequiredError,
    AssistantInvalidRequestError,
    AssistantMessageNotFoundError,
    AssistantRequestConflictError,
    AssistantRequestNotFoundError,
    AssistantSessionBusyError,
    AssistantSessionNotFoundError,
    AssistantTrustedResumeManagedError,
)
from career.workflows.errors import (
    ApprovalTaskNotFoundError,
    ApprovalTaskValidationError,
    WorkflowActionNotSupported,
    WorkflowCheckpointAnomalyError,
    WorkflowError,
    WorkflowNotResumableError,
    WorkflowNotStartedError,
)
from career.workflows.planning_errors import PlanningWorkflowError
from career.mail.schedule_service import (
    MailMessageNotFoundError,
    MailNotConfiguredError,
    MailSourceScopeConflictError,
)
from career.mail_recognition_service import MailRecognitionConsentRequired
from career.mail.events import MailEventError, MailEventExtractionError, MailEventStorageError
from career.mail.repository import MailStorageError
from career.schedule.mail_models import MailScheduleConflictError
from career.schedule.models import ScheduleConflictError, ScheduleValidationError
from career.schedule.course_models import (
    CourseConfirmationRequiredError,
    CourseDraftExpiredError,
    CourseDraftInvalidError,
    CourseError,
    CourseFileError,
    CourseNotFoundError,
    CourseReplacementRequiredError,
    CourseRevisionConflictError,
    CourseScreenshotConsentRequiredError,
    CourseScreenshotUnavailableError,
)
from career.schedule.workspace_service import (
    CourseManagedScheduleError,
    ScheduleConcurrencyError,
    ScheduleKindNotAllowedError,
    ScheduleNotFoundError,
    ScheduleRequestError,
)
from career.settings.errors import (
    SettingsConnectionRejected,
    SettingsRevisionConflict,
    SettingsSecretTargetConfirmationRequired,
    SettingsStoreError,
    SettingsValidationError,
)
from career.schedule.planning_workspace_service import (
    PlanningConfirmationRequiredError,
    PlanningEventExpiredError,
    PlanningEventNotEligibleError,
    PlanningEventNotFoundError,
    PlanningEventTypeUnsupportedError,
    PlanningReplyVersionConflictError,
    PlanningTaskNotFoundError,
    SchedulePlanningError,
)


class TrustedMaterialContextMissingError(Exception):
    """当前会话没有服务端可信的已确认简历或可信岗位。"""


class TrustedMaterialContextConflictError(Exception):
    """用户所见简历版本/岗位快照与服务端当前可信上下文不一致。"""


# 基类 RepositoryError 只兜底业务冲突（如岗位与投递不匹配）；子类优先命中。
ERROR_MAPPINGS: dict[type[Exception], tuple[int, str]] = {
    ApplicationDuplicateError: (409, "application_duplicate"),
    ApplicationNotFoundError: (404, "application_not_found"),
    ApplicationTransitionError: (400, "invalid_application_transition"),
    MaterialNotFoundError: (404, "material_not_found"),
    MaterialConflictError: (409, "material_conflict"),
    MaterialConsentRequired: (403, "material_consent_required"),
    MaterialConfirmationRequired: (400, "material_confirmation_required"),
    MaterialUnresolvedClaims: (409, "material_unresolved_claims"),
    MaterialInputError: (400, "material_input_invalid"),
    MaterialValidationError: (422, "material_validation_failed"),
    MaterialGenerationError: (502, "material_generation_failed"),
    ApplicationApprovalRequiredError: (409, "application_approval_required"),
    FeedbackValidationError: (400, "feedback_invalid"),
    FeedbackError: (400, "feedback_invalid"),
    ReviewConsentRequired: (403, "review_consent_required"),
    ReviewInputChangedError: (409, "review_input_changed"),
    ReviewInputError: (400, "review_input_invalid"),
    ReviewRunInProgressError: (409, "review_run_in_progress"),
    RepositoryUnavailableError: (503, "repository_unavailable"),
    RepositoryError: (409, "repository_conflict"),
    TrustedMaterialContextMissingError: (409, "trusted_material_context_missing"),
    TrustedMaterialContextConflictError: (409, "material_context_conflict"),
    TrustedHostRequiredError: (403, "trusted_host_required"),
    JobExplorationInvalidRequestError: (400, "job_exploration_invalid_request"),
    JobImportError: (400, "job_import_invalid"),
    JobImportConflictError: (409, "job_import_conflict"),
    JobReferenceNotFoundError: (404, "job_reference_not_found"),
    JobRegistryPersistenceError: (503, "job_registry_unavailable"),
    JobSnapshotStaleError: (409, "job_snapshot_stale"),
    AssistantSessionNotFoundError: (404, "assistant_session_not_found"),
    AssistantMessageNotFoundError: (404, "assistant_message_not_found"),
    AssistantRequestNotFoundError: (404, "assistant_request_not_found"),
    AssistantRequestConflictError: (409, "assistant_request_conflict"),
    AssistantApplicationBindingConflictError: (409, "assistant_application_binding_conflict"),
    AssistantSessionBusyError: (409, "assistant_session_busy"),
    AssistantAgentUnavailableError: (503, "assistant_agent_unavailable"),
    AssistantConfirmedResumeRequiredError: (409, "confirmed_resume_required"),
    AssistantApprovalUnavailableError: (503, "assistant_approval_unavailable"),
    AssistantInvalidRequestError: (400, "assistant_invalid_request"),
    AssistantTrustedResumeManagedError: (409, "trusted_resume_managed"),
    ResumeConsentRequiredError: (403, "resume_consent_required"),
    ResumeConflictError: (409, "resume_conflict"),
    ResumeNotFoundError: (404, "resume_not_found"),
    ResumePersistenceError: (503, "resume_storage_unavailable"),
    ResumeExtractionError: (502, "resume_extraction_failed"),
    ResumeFileError: (400, "resume_file_invalid"),
    ResumeWorkflowError: (400, "resume_workflow_invalid"),
    ResumeError: (400, "resume_invalid"),
    UnsupportedResumeTypeError: (415, "resume_unsupported_type"),
    ResumeParseError: (422, "resume_parse_failed"),
    ApprovalTaskNotFoundError: (404, "approval_task_not_found"),
    ApprovalTaskValidationError: (409, "approval_task_invalid"),
    WorkflowNotStartedError: (409, "workflow_not_started"),
    WorkflowNotResumableError: (409, "workflow_not_resumable"),
    WorkflowCheckpointAnomalyError: (409, "workflow_checkpoint_anomaly"),
    WorkflowActionNotSupported: (400, "workflow_action_not_supported"),
    WorkflowError: (409, "workflow_error"),
    PlanningConfirmationRequiredError: (400, "planning_confirmation_required"),
    PlanningEventNotFoundError: (404, "planning_event_not_found"),
    PlanningEventExpiredError: (409, "planning_event_expired"),
    PlanningEventNotEligibleError: (409, "planning_event_not_eligible"),
    PlanningEventTypeUnsupportedError: (400, "planning_event_unsupported"),
    PlanningReplyVersionConflictError: (409, "planning_reply_version_conflict"),
    PlanningTaskNotFoundError: (404, "planning_task_not_found"),
    SchedulePlanningError: (400, "schedule_planning_invalid"),
    PlanningWorkflowError: (409, "planning_workflow_error"),
    MailScheduleConflictError: (409, "mail_schedule_conflict"),
    ScheduleNotFoundError: (404, "schedule_not_found"),
    CourseManagedScheduleError: (409, "course_managed_schedule"),
    ScheduleKindNotAllowedError: (400, "schedule_kind_not_allowed"),
    ScheduleConcurrencyError: (409, "schedule_concurrency_conflict"),
    ScheduleRequestError: (422, "schedule_request_invalid"),
    ScheduleValidationError: (422, "schedule_validation_failed"),
    ScheduleConflictError: (409, "schedule_conflict"),
    MailNotConfiguredError: (409, "mail_not_configured"),
    MailSourceScopeConflictError: (409, "mail_source_scope_conflict"),
    MailMessageNotFoundError: (404, "mail_message_not_found"),
    MailRecognitionConsentRequired: (403, "mail_consent_required"),
    MailStorageError: (503, "mail_storage_unavailable"),
    MailEventStorageError: (503, "mail_event_storage_unavailable"),
    MailEventExtractionError: (502, "mail_event_extraction_failed"),
    MailEventError: (400, "mail_event_invalid"),
    CourseNotFoundError: (404, "course_not_found"),
    CourseRevisionConflictError: (409, "course_revision_conflict"),
    CourseDraftExpiredError: (409, "course_draft_expired"),
    CourseDraftInvalidError: (422, "course_draft_invalid"),
    CourseConfirmationRequiredError: (400, "course_confirmation_required"),
    CourseReplacementRequiredError: (409, "course_replacement_required"),
    CourseFileError: (400, "course_file_invalid"),
    CourseScreenshotUnavailableError: (422, "course_vision_unavailable"),
    CourseScreenshotConsentRequiredError: (403, "course_vision_consent_required"),
    CourseError: (400, "course_import_invalid"),
    SettingsValidationError: (422, "settings_invalid"),
    SettingsRevisionConflict: (409, "settings_revision_conflict"),
    SettingsSecretTargetConfirmationRequired: (409, "settings_secret_target_confirmation_required"),
    SettingsConnectionRejected: (400, "settings_candidate_invalid"),
    SettingsStoreError: (500, "settings_store_unavailable"),
    # 服务层构造领域模型时的兜底：请求边界应已校验，未命中时不得泄漏为 500。
    ValidationError: (422, "model_validation_failed"),
}

ERROR_RESPONSES: dict[int | str, dict] = {
    400: {"model": ErrorResponse, "description": "请求不符合业务规则（如非法状态转换）"},
    403: {"model": ErrorResponse, "description": "未获得向外部模型发送材料的授权"},
    404: {"model": ErrorResponse, "description": "投递记录或材料不存在"},
    409: {
        "model": ErrorResponse,
        "description": "资源冲突（重复投递、材料版本或确认状态过期、未解决断言等）",
    },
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


async def _request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """设置接口的参数错误不回显输入值（可能是密码/API Key），只返回安全错误码。"""
    if request.url.path == "/api/settings" or request.url.path.startswith("/api/settings/"):
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "settings_invalid",
                    "message": "设置请求字段不合法，请检查输入后重试。",
                }
            },
        )
    return await request_validation_exception_handler(request, exc)


def register_exception_handlers(app: FastAPI) -> None:
    for error_type, (status_code, code) in ERROR_MAPPINGS.items():
        app.add_exception_handler(error_type, _make_handler(status_code, code))
    app.add_exception_handler(RequestValidationError, _request_validation_handler)