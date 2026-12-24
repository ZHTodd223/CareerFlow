"""Agent 工具的统一结果契约。

工具**不向模型抛异常**：所有失败、缺失前置条件与未授权都用状态表达，便于模型
解释、追问或重试。四个既有状态来自 ``docs/ARCHITECTURE.md`` 契约六；本轮新增
``unavailable``，用于"工具可以运行，但当前会话缺少必需的前置条件（例如尚未确认
简历画像）"。它与 ``failed`` 的区别是：``failed`` 表示外部服务或参数出错，
``unavailable`` 表示条件不满足、重试同一请求也不会变好，需要用户先去别处完成一步。

``data`` 是给模型读的结构化摘要，不是业务对象的序列化结果：不放完整 JD、
不放完整简历、不放任何可以由模型改写后回灌的可信对象。
"""
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ToolStatus(StrEnum):
    """一次工具执行的结果状态。五态互斥，不允许用空结果冒充成功。"""

    OK = "ok"
    EMPTY = "empty"
    FAILED = "failed"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


class ToolReason(StrEnum):
    """机器可读的原因码，放在 ``ToolResult.data["reason"]``。

    模型读 ``summary`` / ``message`` 的正文；原因码用于测试断言与后续工作流的
    分支判断，避免靠中文文案做逻辑。
    """

    NO_CONFIRMED_RESUME = "no_confirmed_resume"
    CONSENT_REQUIRED = "consent_required"
    JOB_NOT_FOUND = "job_not_found"
    HANDOFF_TARGET_INVALID = "handoff_target_invalid"
    NO_SESSION_CONTEXT = "no_session_context"
    INVALID_ARGUMENT = "invalid_argument"
    SERVICE_ERROR = "service_error"
    SCHEDULE_SERVICE_UNAVAILABLE = "schedule_service_unavailable"
    MAIL_EVENT_STORE_UNAVAILABLE = "mail_event_store_unavailable"
    APPLICATION_SERVICE_UNAVAILABLE = "application_service_unavailable"
    APPLICATION_STORE_UNAVAILABLE = "application_store_unavailable"
    MATERIAL_INPUT_INVALID = "material_input_invalid"
    MATERIAL_GENERATION_FAILED = "material_generation_failed"
    ALL_SOURCES_FAILED = "all_sources_failed"
    ALL_SOURCES_UNAVAILABLE = "all_sources_unavailable"
    PARTIAL_SOURCE_FAILURE = "partial_source_failure"
    NO_MATCHING_JOBS = "no_matching_jobs"
    EXPLANATION_FAILED = "explanation_failed"
    EXPLANATION_NOT_REQUESTED = "explanation_not_requested"


class ToolResult(BaseModel):
    """所有 Agent 工具的统一返回结构。"""

    model_config = ConfigDict(extra="forbid")

    status: ToolStatus
    summary: str = Field(description="一句话结果摘要，给模型读")
    data: dict = Field(default_factory=dict, description="结构化结果；不同工具不同")
    message: str = Field(default="", description="failed/denied/unavailable 时的可读原因")

    @classmethod
    def ok(cls, summary: str, data: dict | None = None) -> "ToolResult":
        return cls(status=ToolStatus.OK, summary=summary, data=data or {})

    @classmethod
    def empty(cls, summary: str, *, data: dict | None = None, message: str = "") -> "ToolResult":
        return cls(
            status=ToolStatus.EMPTY, summary=summary, data=data or {}, message=message
        )

    @classmethod
    def failed(cls, message: str, *, reason: ToolReason, data: dict | None = None) -> "ToolResult":
        return cls(
            status=ToolStatus.FAILED,
            summary=message,
            data={"reason": reason.value, **(data or {})},
            message=message,
        )

    @classmethod
    def denied(cls, message: str, *, reason: ToolReason) -> "ToolResult":
        return cls(
            status=ToolStatus.DENIED,
            summary=message,
            data={"reason": reason.value},
            message=message,
        )

    @classmethod
    def unavailable(
        cls, message: str, *, reason: ToolReason, data: dict | None = None
    ) -> "ToolResult":
        return cls(
            status=ToolStatus.UNAVAILABLE,
            summary=message,
            data={"reason": reason.value, **(data or {})},
            message=message,
        )

    def as_dict(self) -> dict:
        """工具返回给框架的形式：普通 dict，不返回 Pydantic 对象。"""
        return self.model_dump()
