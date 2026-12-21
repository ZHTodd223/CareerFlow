"""材料生成用的服务端可信简历/岗位来源及与 A4 会话的轻量衔接。

API 请求只能提供 session_id 作为服务端上下文的查找键，不能提交简历或岗位对象。
A4 宿主创建 API 应用时，可把当前 Agent/会话所用的同一个 ToolSessionStore 传进来：
``create_app(..., trusted_material_provider=ToolSessionMaterialContextProvider(agent.session_store))``。
若 A4 使用独立进程，则需注入读取同一受信会话数据的自定义 provider；找不到时返回受控错误。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from career.agent_tools.session_state import DEFAULT_SESSION_STORE, ToolSessionStore
from career.jobs.models import Job
from career.schemas import ConfirmedResume


@dataclass(frozen=True)
class TrustedMaterialContext:
    resume: ConfirmedResume
    job: Job


class TrustedMaterialContextProvider(Protocol):
    def resolve(self, *, session_id: str, job_identity: str) -> TrustedMaterialContext | None:
        """按当前会话与投递岗位 identity 取服务端可信对象；取不到返回 None。"""


class ToolSessionMaterialContextProvider:
    """从现有 ToolSessionStore 读取 A4/聊天侧同步过的已确认简历与岗位。"""

    def __init__(self, session_store: ToolSessionStore | None = None) -> None:
        self._session_store = session_store if session_store is not None else DEFAULT_SESSION_STORE

    @property
    def session_store(self) -> ToolSessionStore:
        """供 FastAPI 助手与材料接口共享同一份可信会话状态。"""
        return self._session_store

    def resolve(self, *, session_id: str, job_identity: str) -> TrustedMaterialContext | None:
        state = self._session_store.for_session(session_id)
        resume = state.confirmed_resume
        job = state.job(job_identity)
        if not isinstance(resume, ConfirmedResume) or not isinstance(job, Job):
            return None
        return TrustedMaterialContext(resume=resume.model_copy(deep=True), job=job)


__all__ = [
    "ToolSessionMaterialContextProvider",
    "TrustedMaterialContext",
    "TrustedMaterialContextProvider",
]
