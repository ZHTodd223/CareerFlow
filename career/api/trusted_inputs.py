"""材料生成用的服务端可信简历/岗位来源及与 A4 会话的轻量衔接。

API 请求只能提供 session_id 作为服务端上下文的查找键，不能提交简历或岗位对象。
A4 宿主创建 API 应用时，可把当前 Agent/会话所用的同一个 ToolSessionStore 传进来：
``create_app(..., trusted_material_provider=ToolSessionMaterialContextProvider(agent.session_store))``。
若 A4 使用独立进程，则需注入读取同一受信会话数据的自定义 provider；找不到时返回受控错误。
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Callable, Protocol

from fastapi import Request

from career.agent_tools.session_state import DEFAULT_SESSION_STORE, ToolSessionStore
from career.jobs.models import Job
from career.schemas import ConfirmedResume

# 宿主令牌头：只有持有 CAREERFLOW_HOST_TOKEN 的本机宿主进程才能写入会话上下文快照。
# 这不是多用户登录系统，仅用于区分“宿主注入”与普通浏览器请求；服务端不据 Pydantic
# 通过就宣称请求对象经过业务真实性验证，仍以宿主对它提供的快照负责为前提。
HOST_TOKEN_HEADER = "X-CareerFlow-Host-Token"


class TrustedHostRequiredError(Exception):
    """调用方没有可信宿主令牌，拒绝写入助手会话的上下文快照。"""


def require_trusted_host(request: Request) -> None:
    """校验当前请求是否来自配置了宿主令牌的本机宿主进程。

    ``CAREERFLOW_HOST_TOKEN`` 未配置时接口整体禁用，避免任何普通客户端
    （包括浏览器经 Vite 代理）任意提交 ConfirmedResume / Job 冒充已确认的业务事实。
    """

    expected = str(getattr(request.app.state, "trusted_host_token", "") or "")
    provided = request.headers.get(HOST_TOKEN_HEADER, "")
    if not expected:
        raise TrustedHostRequiredError(
            "可信宿主接口未启用：请仅在受信任宿主进程中配置 CAREERFLOW_HOST_TOKEN。"
        )
    if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise TrustedHostRequiredError("只有持有宿主令牌的本地宿主进程可以写入会话上下文快照。")


@dataclass(frozen=True)
class TrustedMaterialContext:
    resume: ConfirmedResume
    job: Job


class TrustedMaterialContextProvider(Protocol):
    def resolve(self, *, session_id: str, job_identity: str) -> TrustedMaterialContext | None:
        """按当前会话与投递岗位 identity 取服务端可信对象；取不到返回 None。"""


class ToolSessionMaterialContextProvider:
    """从现有 ToolSessionStore 读取 A4/聊天侧同步过的已确认简历与岗位。"""

    def __init__(
        self,
        session_store: ToolSessionStore | None = None,
        *,
        confirmed_resume_provider: Callable[[], ConfirmedResume | None] | None = None,
    ) -> None:
        self._session_store = session_store if session_store is not None else DEFAULT_SESSION_STORE
        # 传入后，材料只使用服务端已确认记录，不再读取会话内可被宿主注入的旧快照。
        self._confirmed_resume_provider = confirmed_resume_provider

    @property
    def session_store(self) -> ToolSessionStore:
        """供 FastAPI 助手与材料接口共享同一份可信会话状态。"""
        return self._session_store

    def resolve(self, *, session_id: str, job_identity: str) -> TrustedMaterialContext | None:
        state = self._session_store.for_session(session_id)
        if self._confirmed_resume_provider is not None:
            resume = self._confirmed_resume_provider()
        else:
            resume = state.confirmed_resume
        job = state.job(job_identity)
        if not isinstance(resume, ConfirmedResume) or not isinstance(job, Job):
            return None
        return TrustedMaterialContext(resume=resume.model_copy(deep=True), job=job)


__all__ = [
    "HOST_TOKEN_HEADER",
    "ToolSessionMaterialContextProvider",
    "TrustedHostRequiredError",
    "TrustedMaterialContext",
    "TrustedMaterialContextProvider",
    "require_trusted_host",
]
