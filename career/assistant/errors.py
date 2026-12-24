"""助手 API 领域错误；由 FastAPI 统一映射为受控错误码。"""
from __future__ import annotations


class AssistantError(Exception):
    """助手错误基类。"""


class AssistantSessionNotFoundError(AssistantError):
    """会话不存在。"""


class AssistantMessageNotFoundError(AssistantError):
    """消息不存在。"""


class AssistantRequestNotFoundError(AssistantError):
    """助手请求不存在。"""


class AssistantRequestConflictError(AssistantError):
    """同一 request_id 被用于不同内容或会话。"""


class AssistantSessionBusyError(AssistantError):
    """该会话已有一轮真实生成在运行。"""


class AssistantAgentUnavailableError(AssistantError):
    """真实模型或 Agent 依赖当前不可用。"""


class AssistantConfirmedResumeRequiredError(AssistantError):
    """当前会话没有已确认简历，不能授权或继续依赖简历的操作。"""


class AssistantApprovalUnavailableError(AssistantError):
    """审批工作流服务未装配。"""


class AssistantInvalidRequestError(AssistantError):
    """请求不符合助手协议。"""


class AssistantTrustedResumeManagedError(AssistantError):
    """已启用服务端确认简历记录，宿主不能再注入另一份简历事实。"""


class AssistantApplicationBindingConflictError(AssistantError):
    """会话与投递记录的绑定不存在、被占用或可信岗位快照不一致。"""


__all__ = [
    "AssistantAgentUnavailableError",
    "AssistantApplicationBindingConflictError",
    "AssistantApprovalUnavailableError",
    "AssistantConfirmedResumeRequiredError",
    "AssistantError",
    "AssistantInvalidRequestError",
    "AssistantMessageNotFoundError",
    "AssistantRequestNotFoundError",
    "AssistantRequestConflictError",
    "AssistantSessionBusyError",
    "AssistantSessionNotFoundError",
    "AssistantTrustedResumeManagedError",
]
