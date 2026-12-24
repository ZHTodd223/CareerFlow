"""招聘邮件事件只读 Agent 工具：查询 B2 已落库的识别摘要，不做识别或同步。

边界：

1. 仅复用 ``MailEventRepository.list_events`` 读取本地事件；不调用 IMAP、模型识别、
   不修改邮件/事件/日程、不发送邮件。
2. 数据源与范围只由可信应用配置决定：复用 B4 页面 ``MailSettings()`` 的
   ``database_path`` / ``mail_account_id`` / ``mail_mailbox``；模型不能指定数据库
   路径、邮箱账号、凭据或会话 ID。
3. 每次调用才打开一个 ``SqliteMailEventRepository`` 并在 finally 关闭；工具/Registry
   不长期持有 Repository 实例（更不会持有已关闭实例）。
4. 独立的 ``ToolSessionState.mail_event_consent_for_external_model`` 授权：未授权时
   在打开数据库之前返回 denied；不复用单封邮件识别授权、简历授权或日程授权。
5. 只返回最小事件摘要（事件 ID、类型、公司、岗位、时间、截止时间、状态与核对提示），
   不返回完整正文、证据、邮箱凭据、发件人/联系方式、mailbox 或来源邮件 ID。
   NEEDS_REVIEW 明确标记为待人工核对，不能当作已确认事实。
"""
from collections.abc import Callable

from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.models import ToolReason, ToolResult
from career.agent_tools.session_state import DEFAULT_SESSION_STORE, ToolSessionStore
from career.mail import JobMailEvent, MailEventStatus, MailEventType
from career.mail.event_repository import MailEventRepository, SqliteMailEventRepository
from career.mail.models import MailboxKey
from career.mail.settings import MailSettings, mail_source_scope

DEFAULT_MAIL_EVENT_LIMIT = 20
MAX_MAIL_EVENT_LIMIT = 50

MailSettingsLoader = Callable[[], MailSettings]
MailEventRepositoryFactory = Callable[[MailSettings], MailEventRepository]

MAIL_EVENT_STATUS_LABELS = {
    MailEventStatus.EXTRACTED: "已抽取（待用户核对）",
    MailEventStatus.NEEDS_REVIEW: "待人工核对",
    MailEventStatus.LINKED: "已关联（不等同于用户确认）",
}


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
            f"{tool_name} 无法确定当前对话，未读取任何招聘邮件事件。请在应用内重新发起本次请求。",
            reason=ToolReason.NO_SESSION_CONTEXT,
        )
    return store.for_session(session_id), None


def _parse_type(value: object) -> MailEventType | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("event_type 必须是字符串或省略")
    text = value.strip()
    if not text:
        return None
    try:
        return MailEventType(text)
    except ValueError:
        allowed = "、".join(item.value for item in MailEventType)
        raise ValueError(f"event_type 必须是以下之一：{allowed}（省略表示不筛选）") from None


def _parse_status(value: object) -> MailEventStatus | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("status 必须是字符串或省略")
    text = value.strip()
    if not text:
        return None
    try:
        return MailEventStatus(text)
    except ValueError:
        allowed = "、".join(item.value for item in MailEventStatus)
        raise ValueError(f"status 必须是以下之一：{allowed}（省略表示不筛选）") from None


def _parse_limit(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"limit 必须是 1–{MAX_MAIL_EVENT_LIMIT} 的整数")
    if value < 1 or value > MAX_MAIL_EVENT_LIMIT:
        raise ValueError(f"limit 必须是 1–{MAX_MAIL_EVENT_LIMIT} 的整数")
    return value


def _close_repository(repository) -> None:
    close = getattr(repository, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            # 关闭失败不把已取得的结果伪装成“没有结果”，也不向模型泄露底层细节。
            pass


def _event_summary(event: JobMailEvent) -> dict:
    """只输出最小事件摘要；不返回证据、正文、邮箱/来源标识或发件人。"""
    needs_review = event.status is MailEventStatus.NEEDS_REVIEW
    warnings = list(event.warnings)
    if needs_review and not warnings:
        warnings = ["待人工核对"]
    return {
        "event_id": event.event_id,
        "event_type": event.event_type.value,
        "company": event.company,
        "position": event.position,
        "event_time": event.event_time.isoformat() if event.event_time else None,
        "deadline": event.deadline.isoformat() if event.deadline else None,
        "status": event.status.value,
        "status_label": MAIL_EVENT_STATUS_LABELS[event.status],
        "needs_review": needs_review,
        "warnings": warnings,
    }


def make_list_mail_events_tool(
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
    settings_loader: MailSettingsLoader | None = None,
    repository_factory: MailEventRepositoryFactory | None = None,
):
    """绑定时不创建/持有 Repository；每次调用按可信配置临时打开并关闭一个。

    默认 ``settings_loader=MailSettings``（与 B4 邮件页同一配置来源），
    ``repository_factory(settings)=SqliteMailEventRepository(settings.database_path)``。
    测试可注入设置加载器与返回新建 Repository 的工厂（或测试替身）验证同一数据库/
    连接生命周期；模型没有数据库路径、账号或凭据参数。
    """
    load_settings = settings_loader if settings_loader is not None else MailSettings
    open_repository = repository_factory

    @tool
    def list_mail_events(
        event_type: str | None = None,
        status: str | None = None,
        limit: int = DEFAULT_MAIL_EVENT_LIMIT,
        runtime: ToolRuntime = None,
    ) -> dict:
        """只读查询当前已授权对话配置邮箱中 B2 已识别的招聘邮件事件摘要。

        event_type 可选：只支持 B2 现有枚举 interview / written_test /
        deadline / reschedule / cancellation / unknown；status 可选 extracted /
        needs_review / linked；省略表示不筛选。limit 为 1–50 条，返回按稳定顺序截取。
        需要用户已在聊天侧边栏明确授权“邮件事件工具授权”（独立于单封邮件识别授权）；
        未授权返回 denied 且不打开/读取事件数据库。只读本地已识别摘要，不调用 IMAP、
        不调用模型识别、不主动同步邮箱、不修改事件或日程。status=needs_review 或
        needs_review=true 的事件必须明确标为“待人工核对”，不能当作已确认的招聘事实。
        empty 表示当前筛选无记录，不代表邮箱没有邮件或没有事件；unavailable 表示配置
        或数据源不可用，不是空结果。不返回完整正文、证据、发件人/联系方式或凭据。
        """
        state, failure = _require_session(runtime, store, "招聘邮件事件查询")
        if failure is not None:
            return failure.as_dict()
        try:
            parsed_type = _parse_type(event_type)
            parsed_status = _parse_status(status)
            parsed_limit = _parse_limit(limit)
        except ValueError as exc:
            return ToolResult.failed(
                f"招聘邮件事件查询参数不合法：{exc}。未读取任何事件。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()

        if (
            state.mail_event_consent_for_external_model is not True
            or not state.mail_event_consent_scope
        ):
            return ToolResult.denied(
                "尚未获得查询招聘邮件事件的授权，未打开或读取事件数据库，也未返回任何事件信息。"
                "邮件页对单封邮件的识别授权不适用于本工具；请在聊天侧边栏开启邮件事件工具授权后再试。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()

        try:
            mail_settings = load_settings()
        except Exception:
            return ToolResult.unavailable(
                "招聘邮件事件数据源当前不可用（unavailable）：无法打开或读取当前配置的本地事件存储，"
                "未返回任何事件。这不代表没有招聘事件；请检查本地邮箱数据库配置/权限后重试。",
                reason=ToolReason.MAIL_EVENT_STORE_UNAVAILABLE,
            ).as_dict()
        current_scope = mail_source_scope(mail_settings)
        if not state.mail_event_consent_matches(current_scope):
            return ToolResult.denied(
                "当前授权绑定的邮箱账户、文件夹或配置来源已变化，旧授权已失效，未打开或读取事件数据库。"
                "请在聊天侧边栏确认当前邮箱后重新授权邮件事件工具。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()

        repository = None
        try:
            mailbox = MailboxKey(
                account_id=mail_settings.mail_account_id,
                mailbox=mail_settings.mail_mailbox,
            )
            if open_repository is None:
                repository = SqliteMailEventRepository(mail_settings.database_path)
            else:
                repository = open_repository(mail_settings)
            try:
                all_events = list(repository.list_events(mailbox=mailbox))
            finally:
                _close_repository(repository)
        except Exception:
            return ToolResult.unavailable(
                "招聘邮件事件数据源当前不可用（unavailable）：无法打开或读取当前配置的本地事件存储，"
                "未返回任何事件。这不代表没有招聘事件；请检查本地邮箱数据库配置/权限后重试。",
                reason=ToolReason.MAIL_EVENT_STORE_UNAVAILABLE,
            ).as_dict()

        matched = [
            event
            for event in all_events
            if (parsed_type is None or event.event_type == parsed_type)
            and (parsed_status is None or event.status == parsed_status)
        ]
        returned = matched[:parsed_limit]
        summaries = [_event_summary(event) for event in returned]
        total_matched = len(matched)
        total_needs_review = sum(
            1 for event in matched if event.status is MailEventStatus.NEEDS_REVIEW
        )
        returned_needs_review = sum(
            1 for event in returned if event.status is MailEventStatus.NEEDS_REVIEW
        )
        filters = {
            "event_type": parsed_type.value if parsed_type is not None else None,
            "status": parsed_status.value if parsed_status is not None else None,
        }
        data = {
            "events": summaries,
            "returned_count": len(summaries),
            "total_matched": total_matched,
            "limit": parsed_limit,
            "truncated": total_matched > len(summaries),
            "filters": filters,
            "needs_review_count": returned_needs_review,
            "total_needs_review_count": total_needs_review,
            "has_needs_review": returned_needs_review > 0,
        }

        if total_matched == 0:
            return ToolResult.empty(
                f"当前配置邮箱内未查询到符合条件的已识别招聘事件（empty；筛选：{filters}）。"
                "这不代表邮箱中没有邮件，也不代表没有面试、笔试或截止；本工具不会主动同步或识别邮件。",
                data=data,
            ).as_dict()

        summary = (
            f"查询到 {total_matched} 条符合条件的已识别招聘事件，返回 {len(summaries)} 条"
            f"（limit={parsed_limit}，truncated={str(total_matched > len(summaries)).lower()}）。"
        )
        if total_needs_review:
            summary += (
                f" 匹配事件中有 {total_needs_review} 条状态为待人工核对（needs_review），"
                f"本次返回 {returned_needs_review} 条；待人工核对事件不能当作已确认的招聘事实。"
            )
        else:
            summary += " 匹配事件中没有 needs_review 状态；事件均是邮件识别结果，不等同于用户确认。"
        summary += " 仅返回事件摘要；本工具未同步邮箱、未调用模型识别、未修改事件或日程。"
        return ToolResult.ok(summary, data).as_dict()

    return list_mail_events


__all__ = [
    "DEFAULT_MAIL_EVENT_LIMIT",
    "MAX_MAIL_EVENT_LIMIT",
    "MAIL_EVENT_STATUS_LABELS",
    "MailEventRepositoryFactory",
    "MailSettingsLoader",
    "make_list_mail_events_tool",
]
