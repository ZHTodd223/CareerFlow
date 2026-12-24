"""L3-B4 投递记录只读 Agent 工具：查询 A2 ``ApplicationService`` 的本机记录。

边界：

1. 只调用已注入的 ``ApplicationService.list_by_user``；不在工具内自建数据库、仓储或
   伪造空记录，也不直接查询 MySQL。没有注入服务时返回 ``unavailable``。
2. 用户范围固定为 ``local``；模型只能传 ``status`` / ``limit`` / ``offset``，不能指定
   user_id、存储配置、Repository、session_id 或授权参数。
3. 只读；不创建投递、不推进状态、不发送材料或邮件。所有状态都只是本地业务记录，
   ``submitted`` 等不代表已向招聘平台真实投递。
4. 数据授权独立：只有当前对话的 ``application_consent_for_external_model`` 为真才调用
   服务；未授权时不查询、不返回任何投递数据，也不复用简历/材料/日程/邮件授权。
5. 只返回最小摘要：application_id、岗位 identity、公司、岗位名称、城市、状态及中文
   含义、创建/更新时间；不返回备注、简历、材料、完整 JD、数据库信息或凭据。
"""
from __future__ import annotations

from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.models import ToolReason, ToolResult
from career.agent_tools.session_state import DEFAULT_SESSION_STORE, ToolSessionStore
from career.db.errors import RepositoryError
from career.db.models import Application, ApplicationStatus
from career.applications.service import ApplicationService

DEFAULT_APPLICATION_LIMIT = 20
MAX_APPLICATION_LIMIT = 50
LOCAL_USER_ID = "local"

APPLICATION_STATUS_LABELS = {
    ApplicationStatus.DRAFT: "草稿",
    ApplicationStatus.SUBMITTED: "已提交（本地模拟）",
    ApplicationStatus.INTERVIEWING: "面试中",
    ApplicationStatus.OFFERED: "已录用",
    ApplicationStatus.REJECTED: "已拒绝",
    ApplicationStatus.CANCELLED: "已取消",
}

LOCAL_RECORD_NOTICE = (
    "这些是本地业务记录；submitted 等状态仅表示本地记录，不代表系统已向招聘平台真实投递。"
    "本工具只读，不创建投递、不推进状态、不发送材料或邮件。"
)


def _runtime_session_id(runtime: ToolRuntime | None) -> str | None:
    config = getattr(runtime, "config", None) or {}
    configurable = config.get("configurable")
    if not isinstance(configurable, dict):
        return None
    session_id = configurable.get(SESSION_CONFIG_KEY)
    return session_id if isinstance(session_id, str) and session_id.strip() else None


def _require_session(runtime, store: ToolSessionStore, tool_name: str):
    session_id = _runtime_session_id(runtime)
    if session_id is None:
        return None, ToolResult.unavailable(
            f"{tool_name} 无法确定当前对话，未读取任何投递记录。请在应用内重新发起本次请求。",
            reason=ToolReason.NO_SESSION_CONTEXT,
        )
    return store.for_session(session_id), None


def _parse_status(value: object) -> ApplicationStatus | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("status 必须是字符串或省略")
    text = value.strip()
    if not text:
        return None
    try:
        return ApplicationStatus(text)
    except ValueError:
        allowed = "、".join(item.value for item in ApplicationStatus)
        raise ValueError(f"status 必须是以下之一：{allowed}（省略表示不筛选）") from None


def _require_int(name: str, value: object, *, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数")
    if value < minimum:
        raise ValueError(f"{name} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} 最多为 {maximum}")
    return value


def _application_summary(application: Application) -> dict:
    """只输出必要字段；不返回 note、简历/材料内容、完整 JD、user_id 或存储信息。"""
    return {
        "application_id": application.application_id,
        "job_identity": application.job.identity,
        "job_title": application.job.title,
        "company": application.job.company,
        "cities": list(application.job.cities),
        "status": application.status.value,
        "status_label": APPLICATION_STATUS_LABELS[application.status],
        "created_at": application.created_at.isoformat(),
        "updated_at": application.updated_at.isoformat(),
    }


def make_list_applications_tool(
    service: ApplicationService | None = None,
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
):
    """绑定注入的 ApplicationService；service=None 时仍注册但返回 unavailable。

    不在工具内创建 MemoryDatabase/Repository，也不直接执行 MySQL 查询；
    未注入时调用返回 unavailable + application_service_unavailable。
    """

    @tool
    def list_applications(
        status: str | None = None,
        limit: int = DEFAULT_APPLICATION_LIMIT,
        offset: int = 0,
        runtime: ToolRuntime = None,
    ) -> dict:
        """只读查询当前本机单用户（local）的本地业务投递记录摘要。

        status 可选：draft / submitted / interviewing / offered / rejected / cancelled；
        省略或空串表示不筛选。limit 为 1–50 的整数（默认 20），offset 为非负整数（默认 0）；
        复用 ApplicationService.list_by_user 的过滤与分页。需要用户已在聊天侧边栏开启
        独立的“投递记录工具授权”；未授权时返回 denied 且不调用投递服务、不返回任何投递数据。
        submitted 等状态仅表示本地业务记录，不代表已向招聘平台真实投递；本工具只读，
        不创建投递、不推进状态、不发送材料或邮件。empty 表示查询成功但没有匹配记录，
        unavailable 表示服务未注入或存储不可用，不是空结果。不返回备注、简历或材料内容、
        完整 JD、数据库信息或凭据。
        """
        state, failure = _require_session(runtime, store, "投递记录查询")
        if failure is not None:
            return failure.as_dict()

        try:
            parsed_status = _parse_status(status)
            parsed_limit = _require_int(
                "limit", limit, minimum=1, maximum=MAX_APPLICATION_LIMIT
            )
            parsed_offset = _require_int("offset", offset, minimum=0)
        except ValueError as exc:
            return ToolResult.failed(
                f"投递记录查询参数不合法：{exc}。未读取任何投递记录。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()

        if service is None:
            return ToolResult.unavailable(
                "投递记录查询不可用（unavailable）：当前对话尚未注入投递业务服务，未读取任何投递记录。"
                "这不代表没有投递记录；请检查应用装配后再试。",
                reason=ToolReason.APPLICATION_SERVICE_UNAVAILABLE,
            ).as_dict()

        if state.application_consent_for_external_model is not True:
            return ToolResult.denied(
                "尚未获得查询投递记录的授权（denied），未调用投递业务服务，也未返回任何投递信息。"
                "投递记录工具授权独立于简历、材料、日程与邮件事件授权；请在聊天侧边栏进行授权后再试。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()

        try:
            applications = service.list_by_user(
                user_id=LOCAL_USER_ID,
                status=parsed_status,
                limit=parsed_limit,
                offset=parsed_offset,
            )
        except RepositoryError:
            return ToolResult.unavailable(
                "投递记录存储当前不可用（unavailable）：无法读取投递记录，未返回任何投递列表。"
                "这不代表没有投递记录；请检查存储配置/连接/权限后重试。本工具不会回退到内存数据。",
                reason=ToolReason.APPLICATION_STORE_UNAVAILABLE,
            ).as_dict()
        except Exception as exc:
            return ToolResult.failed(
                f"投递记录查询未能完成（{type(exc).__name__}）。未取得任何投递记录。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        if not isinstance(applications, list):
            return ToolResult.failed(
                "投递业务服务没有返回记录列表，未取得任何投递记录。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        summaries = [_application_summary(item) for item in applications[:parsed_limit]]
        data = {
            "applications": summaries,
            "returned_count": len(summaries),
            "limit": parsed_limit,
            "offset": parsed_offset,
            "filters": {
                "status": parsed_status.value if parsed_status is not None else None,
            },
            "record_scope": "local_simulated",
        }
        if not summaries:
            return ToolResult.empty(
                f"查询成功但没有符合条件的投递记录（empty；status="
                f"{parsed_status.value if parsed_status is not None else None}, "
                f"offset={parsed_offset}）。这不代表没有投递记录，也不代表投递失败。"
                + LOCAL_RECORD_NOTICE,
                data=data,
            ).as_dict()

        summary = (
            f"查询到 {len(summaries)} 条符合条件的投递记录（limit={parsed_limit}，"
            f"offset={parsed_offset}）。" + LOCAL_RECORD_NOTICE
        )
        return ToolResult.ok(summary, data).as_dict()

    return list_applications


__all__ = [
    "APPLICATION_STATUS_LABELS",
    "DEFAULT_APPLICATION_LIMIT",
    "LOCAL_RECORD_NOTICE",
    "LOCAL_USER_ID",
    "MAX_APPLICATION_LIMIT",
    "make_list_applications_tool",
]
