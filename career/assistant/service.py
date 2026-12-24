"""OfferPilot 助手服务：复用 ReactAgent 图，提供会话、真实流式事件与安全授权。

该模块只负责应用层编排、持久化与事件协议；模型调用与八个业务工具全部复用
现有 ReactAgent / build_career_tools。同步 LangGraph 循环在独立线程中运行，
停止和授权变化通过 middleware 的运行守卫在模型/工具边界生效。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, RLock
from typing import Any, AsyncIterator, Callable
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage

from agent.react_agent import ReactAgent
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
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
from career.assistant.guard import AssistantRunStopped, RunGuard, use_run_guard
from career.assistant.mapping import build_tool_block, structured_blocks_for_tool, tool_meta
from career.assistant.scopes import (
    APPLICATIONS_SCOPE,
    DATA_SCOPE_ORDER,
    MAIL_EVENTS_SCOPE,
    MATERIAL_SCOPE,
    RESUME_SCOPE,
    SCHEDULE_SCOPE,
    SCOPE_META,
    TOOL_SCOPE,
    ensure_scope,
)
from career.assistant.store import AssistantStore, utc_now
from career.business_services import BusinessServices
from career.jobs.models import Job
from career.materials.service import MaterialService
from career.schemas import ConfirmedResume
from career.workflows.state import ApprovalDecision, RunStage
from config import settings

log = logging.getLogger("careerflow")
_PROVIDER_UNSET = object()
APPLICATION_SESSION_PURPOSES = ("analysis", "materials", "approval")

# create_approval 的“业务任务创建/复用 + 会话审批消息去重”需要原子地串行执行；
# 并发请求（FastAPI 线程池）共享导出式 AssistantService 实例。
_APPROVAL_CREATE_LOCK = RLock()


@dataclass
class ActiveRun:
    request_id: str
    session_id: str
    assistant_message_id: str
    prompt: str
    history: list[dict]
    cancel_event: Event
    cancel_async: asyncio.Event
    auth_snapshot: dict[str, int]
    context_version: int = 0
    task: asyncio.Task | None = None
    worker_thread: Any = None
    events: list[dict] = field(default_factory=list)
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    completed: bool = False


def _safe_error_message(exc: Exception) -> str:
    if isinstance(exc, AssistantAgentUnavailableError):
        return str(exc)
    if isinstance(exc, ValueError) and "CHAT" in str(exc):
        return "真实模型未配置或不可用，请检查 CHAT_* 配置后重试。"
    return f"真实 Agent 运行失败（{type(exc).__name__}）。未产生完整回复，请稍后重试。"


def _message_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "".join(parts)
    return ""


def _parse_tool_result(content: Any) -> dict:
    raw = _message_content_text(content).strip() if not isinstance(content, dict) else content
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return {
                "status": "failed",
                "summary": "工具返回了无法解析的结果。",
                "data": {},
                "message": raw[:300],
            }
        raw = parsed
    if not isinstance(raw, dict):
        return {
            "status": "failed",
            "summary": "工具返回结果格式不符合约定。",
            "data": {},
            "message": "",
        }
    return {
        "status": str(raw.get("status") or "failed"),
        "summary": str(raw.get("summary") or ""),
        "data": raw.get("data") if isinstance(raw.get("data"), dict) else {},
        "message": str(raw.get("message") or ""),
    }


class AssistantService:
    """单个 FastAPI 进程内的助手门面；所有会话授权以服务端状态为准。"""

    def __init__(
        self,
        *,
        services: BusinessServices,
        store: AssistantStore | None = None,
        session_store: ToolSessionStore | None = None,
        schedule_service=None,
        material_service: MaterialService | None = None,
        job_service=None,
        matching_service=None,
        explanation_service=None,
        mail_event_settings_loader=None,
        mail_event_repository_factory=None,
        agent_factory=None,
        model=None,
        max_history_turns: int | None = None,
        confirmed_resume_provider: Callable[[], ConfirmedResume | None] | None = None,
    ) -> None:
        self.services = services
        self.store = store if store is not None else AssistantStore()
        self.session_store = session_store if session_store is not None else ToolSessionStore()
        self.schedule_service = schedule_service
        self.material_service = material_service
        self.job_service = job_service
        self.matching_service = matching_service
        self.explanation_service = explanation_service
        self.mail_event_settings_loader = mail_event_settings_loader
        self.mail_event_repository_factory = mail_event_repository_factory
        self._agent_factory = agent_factory
        self._model = model
        # 配置后，已确认简历记录是唯一事实来源；None 保留旧宿主注入的兼容入口。
        self._confirmed_resume_provider = confirmed_resume_provider
        self._resume_context_hydrated = False
        self._max_history_turns = max_history_turns or settings.max_history_turns
        self._agent: ReactAgent | None = None
        self._career_tools = None
        self._agent_lock = RLock()
        self._auth_lock = RLock()
        self._ready = False
        self._ready_lock = RLock()
        self._active_by_request: dict[str, ActiveRun] = {}
        self._active_by_session: dict[str, ActiveRun] = {}
        # 会话可信上下文（简历/岗位快照）的进程内版本号：任意替换都会递增，
        # 使仍在运行的任务在下一个模型/工具边界停止，而不是继续使用新快照。
        self._context_versions: dict[str, int] = {}

    @property
    def confirmed_resume_provider(self):
        """公开只读依赖状态，供装配层判断是否启用可信简历上下文。"""
        return self._confirmed_resume_provider

    # ---- 初始化与重启恢复 ---------------------------------------------

    def _ensure_ready(self) -> None:
        if self._ready:
            if not self._resume_context_hydrated:
                self._hydrate_resume_context()
            return
        with self._ready_lock:
            if self._ready:
                return
            self.store.initialize()
            recovered = self.store.recover_after_restart()
            for request in recovered:
                message = self.store.get_message(request["assistant_message_id"])
                error = {
                    "code": "server_restarted",
                    "message": "服务重启，未完成的本轮请求已中止；请重试。",
                }
                self.store.append_request_event(
                    request["request_id"],
                    "message.failed",
                    {
                        "session_id": request["session_id"],
                        "request_id": request["request_id"],
                        "message_id": request["assistant_message_id"],
                        "message": message,
                        "error": error,
                    },
                )
            self._ready = True
        # 首次就绪时从持久化确认记录恢复每个会话的可信简历（不恢复任何授权）。
        self._hydrate_resume_context()

    def _require_session(self, session_id: str) -> dict:
        self._ensure_ready()
        session = self.store.get_session(session_id)
        if session is None:
            raise AssistantSessionNotFoundError(f"助手会话不存在：{session_id}")
        return session

    # ---- 授权状态 ------------------------------------------------------

    def _current_mail_scope(self) -> str:
        """当前生效邮箱配置的来源作用域；配置不可用时返回空串。"""
        from career.mail.settings import MailSettings, mail_source_scope

        try:
            settings = (
                self.mail_event_settings_loader()
                if self.mail_event_settings_loader is not None
                else MailSettings()
            )
            return mail_source_scope(settings)
        except Exception:
            return ""

    def _state_has_consent(self, state, scope: str) -> bool:
        if scope == RESUME_SCOPE:
            return state.consent_for_external_model is True
        if scope == APPLICATIONS_SCOPE:
            return state.application_consent_for_external_model is True
        if scope == MAIL_EVENTS_SCOPE:
            return state.mail_event_consent_matches(self._current_mail_scope())
        if scope == SCHEDULE_SCOPE:
            return state.schedule_consent_for_external_model is True
        if scope == MATERIAL_SCOPE:
            return state.material_consent_for_external_model is True
        return False

    @staticmethod
    def _same_resume(left: ConfirmedResume | None, right: ConfirmedResume | None) -> bool:
        if left is None or right is None:
            return left is right
        return left.model_dump(mode="json") == right.model_dump(mode="json")

    def _fetch_canonical_resume(self) -> tuple[bool, ConfirmedResume | None]:
        if self._confirmed_resume_provider is None:
            return False, None
        resume = self._confirmed_resume_provider()
        if resume is not None and not isinstance(resume, ConfirmedResume):
            raise AssistantInvalidRequestError("服务端可信简历来源返回了无效数据。")
        return True, resume.model_copy(deep=True) if resume is not None else None

    def _sync_session_resume_locked(
        self,
        session_id: str,
        *,
        canonical: object = _PROVIDER_UNSET,
    ) -> bool:
        """持有授权锁时按唯一生效记录同步会话；简历变化即撤销旧简历/材料授权。"""
        if self._confirmed_resume_provider is None:
            return False
        if canonical is _PROVIDER_UNSET:
            configured, canonical = self._fetch_canonical_resume()
            if not configured:
                return False
        if canonical is not None and not isinstance(canonical, ConfirmedResume):
            canonical = None
        state = self.session_store.for_session(session_id)
        old = state.confirmed_resume
        if old is None and canonical is None:
            return False
        if old is not None and canonical is not None and self._same_resume(old, canonical):
            return False
        state.confirmed_resume = (
            canonical.model_copy(deep=True) if isinstance(canonical, ConfirmedResume) else None
        )
        # 更新/移除可信简历时，旧版本绑定的两个授权立即失效，其他独立授权不受影响。
        state.revoke_consent()
        state.revoke_material_consent()
        for scope in (RESUME_SCOPE, MATERIAL_SCOPE):
            self.store.set_authorization(
                session_id,
                scope,
                status="none",
                bump=True,
                requested_at=None,
                decided_at=None,
                resume_confirmed_at=None,
            )
            self.store.delete_pending_authorization(session_id, scope)
        self._context_versions[session_id] = self._context_versions.get(session_id, 0) + 1
        return True

    def _hydrate_resume_context(self) -> None:
        if self._confirmed_resume_provider is None or self._resume_context_hydrated:
            return
        with self._auth_lock:
            if self._resume_context_hydrated:
                return
            _configured, canonical = self._fetch_canonical_resume()
            for session in self.store.list_sessions():
                self._sync_session_resume_locked(session["id"], canonical=canonical)
            self._resume_context_hydrated = True

    def sync_confirmed_resume(self) -> int:
        """由简历确认事务提交后的内部调用触发；将所有会话切到唯一生效版本。"""
        if self._confirmed_resume_provider is None:
            return 0
        self._ensure_ready()
        with self._auth_lock:
            _configured, canonical = self._fetch_canonical_resume()
            changed = 0
            for session in self.store.list_sessions():
                if self._sync_session_resume_locked(session["id"], canonical=canonical):
                    changed += 1
            self._resume_context_hydrated = True
            return changed

    def _grant_state(self, state, scope: str) -> bool:
        if scope == RESUME_SCOPE:
            return state.grant_consent()
        if scope == APPLICATIONS_SCOPE:
            state.grant_application_consent()
            return True
        if scope == MAIL_EVENTS_SCOPE:
            current_scope = self._current_mail_scope()
            if not current_scope:
                raise AssistantInvalidRequestError("当前邮箱配置不可用，无法授权邮件事件工具。")
            state.grant_mail_event_consent(current_scope)
            return True
        if scope == SCHEDULE_SCOPE:
            state.grant_schedule_consent()
            return True
        if scope == MATERIAL_SCOPE:
            return state.grant_material_consent()
        return False

    @staticmethod
    def _revoke_state(state, scope: str) -> None:
        if scope == RESUME_SCOPE:
            state.revoke_consent()
        elif scope == APPLICATIONS_SCOPE:
            state.revoke_application_consent()
        elif scope == MAIL_EVENTS_SCOPE:
            state.revoke_mail_event_consent()
        elif scope == SCHEDULE_SCOPE:
            state.revoke_schedule_consent()
        elif scope == MATERIAL_SCOPE:
            state.revoke_material_consent()

    @staticmethod
    def _serialize_authorization(scope: str, row: dict) -> dict:
        meta = SCOPE_META[scope]
        result = {
            "scope": scope,
            "status": row["status"],
            "purpose": meta["purpose"],
            "scopeNote": meta["scopeNote"],
            "revision": int(row["revision"]),
        }
        if row.get("requested_at"):
            result["requestedAt"] = row["requested_at"]
        if row.get("decided_at"):
            result["decidedAt"] = row["decided_at"]
        return result

    def _sync_effective_authorizations(self, session_id: str) -> dict[str, dict]:
        self._sync_session_resume_locked(session_id)
        return self._validate_authorizations(session_id, self.store.get_authorization_rows(session_id))

    def _validate_authorizations(self, session_id: str, rows: dict[str, dict]) -> dict[str, dict]:
        state = self.session_store.for_session(session_id)
        resume = state.confirmed_resume
        current_resume_at = resume.confirmed_at.isoformat() if isinstance(resume, ConfirmedResume) else None
        for scope, row in rows.items():
            if row["status"] != "authorized":
                continue
            valid = self._state_has_consent(state, scope)
            if scope in (RESUME_SCOPE, MATERIAL_SCOPE):
                valid = valid and current_resume_at is not None and row.get("resume_confirmed_at") == current_resume_at
            if not valid:
                row = self.store.set_authorization(
                    session_id,
                    scope,
                    status="none",
                    bump=True,
                    requested_at=None,
                    decided_at=None,
                    resume_confirmed_at=None,
                )
                rows[scope] = row
        return rows

    def get_authorizations(self, session_id: str) -> dict[str, dict]:
        self._require_session(session_id)
        with self._auth_lock:
            rows = self._sync_effective_authorizations(session_id)
            return {scope: self._serialize_authorization(scope, rows[scope]) for scope in DATA_SCOPE_ORDER}

    def _pending_turn(self, session_id: str) -> dict | None:
        pending_rows = self.store.get_pending_authorizations(session_id)
        if not pending_rows:
            return None
        row = pending_rows[0]
        message = self.store.get_message(row["assistant_message_id"])
        return self._serialize_pending_turn(row, message)

    @staticmethod
    def _serialize_pending_turn(row: dict, message: dict | None) -> dict:
        retry = (message or {}).get("retryContext") or {}
        prompt = str(retry.get("prompt") or "") if isinstance(retry, dict) else ""
        return {
            "id": f"pending-{row['scope']}",
            "assistantMessageId": row["assistant_message_id"],
            "scenario": "general",
            "scope": row["scope"],
            "sourcePrompt": prompt,
            "requestId": row["source_request_id"],
        }

    # ---- 会话 CRUD 与可信上下文 ---------------------------------------

    def _read_sessions(self, session_id: str | None = None) -> list[dict]:
        self._ensure_ready()
        sessions = []
        with self._auth_lock:
            history = self.store.read_history(session_id)
            if not history:
                return []
            # 仅在本次请求内复用可信简历，授权仍逐会话校验。
            _, canonical = self._fetch_canonical_resume()
            for item in history:
                current_id = item.session["id"]
                changed = self._sync_session_resume_locked(current_id, canonical=canonical)
                rows = item.authorizations
                if changed or not all(scope in rows for scope in DATA_SCOPE_ORDER):
                    rows = self.store.get_authorization_rows(current_id)
                rows = self._validate_authorizations(current_id, rows)
                pending = None
                if changed:
                    # 简历变更会撤销旧授权并清理待确认操作。
                    pending = self._pending_turn(current_id)
                elif item.pending:
                    message_id = item.pending["assistant_message_id"]
                    message = next((m for m in item.messages if m["id"] == message_id), None)
                    pending = self._serialize_pending_turn(item.pending, message)
                sessions.append({
                    **item.session,
                    "messages": item.messages,
                    "authorizations": {scope: self._serialize_authorization(scope, rows[scope]) for scope in DATA_SCOPE_ORDER},
                    "events": [],
                    "pendingTurn": pending,
                })
        for session in sessions:
            session["messages"] = self._refresh_approval_blocks(session["messages"])
        return sessions

    def get_session(self, session_id: str) -> dict:
        sessions = self._read_sessions(session_id)
        if not sessions:
            raise AssistantSessionNotFoundError(f"助手会话不存在：{session_id}")
        return sessions[0]

    def list_sessions(self) -> list[dict]:
        return self._read_sessions()

    def create_session(self, *, title: str = "新对话") -> dict:
        self._ensure_ready()
        session = self.store.create_session(title=title)
        return self.get_session(session["id"])

    def rename_session(self, session_id: str, title: str) -> dict:
        self._require_session(session_id)
        cleaned = title.strip()[:40]
        if not cleaned:
            raise AssistantInvalidRequestError("会话标题不能为空。")
        updated = self.store.rename_session(session_id, cleaned)
        if updated is None:
            raise AssistantSessionNotFoundError(f"助手会话不存在：{session_id}")
        return self.get_session(session_id)

    async def delete_session(self, session_id: str) -> bool:
        self._require_session(session_id)
        active = self._active_by_session.get(session_id)
        if active is not None:
            self._signal_cancel(active)
        deleted = self.store.delete_session(session_id)
        self.session_store.discard(session_id)
        with self._auth_lock:
            self._context_versions.pop(session_id, None)
        if not deleted:
            raise AssistantSessionNotFoundError(f"助手会话不存在：{session_id}")
        return True

    # ---- 投递与会话的稳定绑定（服务端权威校验） -------------------------

    def get_application_binding(self, application_id: str, purpose: str) -> dict | None:
        self._ensure_ready()
        return self.store.get_application_binding(application_id, purpose)

    def get_session_application_binding(self, session_id: str) -> dict | None:
        self._ensure_ready()
        return self.store.get_binding_for_session(session_id)

    def bind_application_session(
        self,
        *,
        application_id: str,
        purpose: str,
        session_id: str,
        job_identity: str,
        snapshot_hash: str,
    ) -> dict:
        self._ensure_ready()
        if purpose not in APPLICATION_SESSION_PURPOSES:
            raise AssistantInvalidRequestError(f"不支持的投递会话用途：{purpose}")
        self._require_session(session_id)
        binding = self.store.bind_application_session(
            application_id=application_id,
            purpose=purpose,
            session_id=session_id,
            job_identity=job_identity,
            snapshot_hash=snapshot_hash,
        )
        if binding is None:
            raise AssistantApplicationBindingConflictError(
                "该会话已绑定其他投递记录或用途，不能复用为当前投递的会话。"
            )
        return binding

    def verify_application_session_binding(
        self,
        session_id: str,
        application_id: str,
        *,
        allowed_purposes: tuple[str, ...] | None = None,
    ) -> dict:
        self._ensure_ready()
        self._require_session(session_id)
        binding = self.store.get_binding_for_session(session_id)
        if binding is None or binding["application_id"] != application_id:
            raise AssistantApplicationBindingConflictError(
                "当前会话未绑定该投递记录，已拒绝使用其他投递的会话上下文。"
            )
        if allowed_purposes is not None and binding["purpose"] not in allowed_purposes:
            raise AssistantApplicationBindingConflictError(
                "当前会话用途与该投递操作不匹配，请重新从投递管理发起对应操作。"
            )
        return binding

    def verify_approval_binding(
        self,
        session_id: str,
        application_id: str,
        material_id: str,
    ) -> dict:
        binding = self.verify_application_session_binding(session_id, application_id)
        application = self.services.applications.get(application_id)
        if application is None:
            raise AssistantApplicationBindingConflictError("审批对应的投递记录不存在，已拒绝创建审批。")
        material = self.services.materials.get(material_id)
        if material is None or material.application_id != application_id:
            raise AssistantApplicationBindingConflictError("所选材料不属于该投递记录，已拒绝创建审批。")
        if binding["job_identity"] != application.job.identity:
            raise AssistantApplicationBindingConflictError(
                "当前会话绑定的岗位与投递记录不一致，请重新从投递管理交接后再审批。"
            )
        state = self.session_store.for_session(session_id)
        target = state.handoff_target
        if (
            target is None
            or target.identity != binding["job_identity"]
            or target.snapshot_hash != binding["snapshot_hash"]
        ):
            raise AssistantApplicationBindingConflictError(
                "当前会话的可信岗位目标与投递绑定不一致，请重新从投递管理发起交接后再审批。"
            )
        if not state.handoff_target_is_current():
            raise AssistantApplicationBindingConflictError(
                "当前可信岗位快照已变化或绑定已失效，请重新从投递管理核对并交接后再审批。"
            )
        return binding

    def set_trusted_resume(self, session_id: str, resume: ConfirmedResume) -> dict:
        self._require_session(session_id)
        if not isinstance(resume, ConfirmedResume):
            raise AssistantInvalidRequestError("resume 必须是 ConfirmedResume。")
        if self._confirmed_resume_provider is not None:
            with self._auth_lock:
                _configured, canonical = self._fetch_canonical_resume()
            if canonical is None or not self._same_resume(canonical, resume):
                raise AssistantTrustedResumeManagedError(
                    "可信简历已由服务端已确认记录管理，宿主接口不能写入或覆盖；"
                    "请先在「我的简历」完成人工确认。"
                )
            resume = canonical
        return self._apply_trusted_resume(session_id, resume)

    def _apply_trusted_resume(self, session_id: str, resume: ConfirmedResume) -> dict:
        state = self.session_store.for_session(session_id)
        with self._auth_lock:
            old = state.confirmed_resume
            changed = old is None or old.model_dump(mode="json") != resume.model_dump(mode="json")
            state.confirmed_resume = resume.model_copy(deep=True)
            if changed:
                state.revoke_consent()
                state.revoke_material_consent()
                for scope in (RESUME_SCOPE, MATERIAL_SCOPE):
                    self.store.set_authorization(
                        session_id,
                        scope,
                        status="none",
                        bump=True,
                        requested_at=None,
                        decided_at=None,
                        resume_confirmed_at=None,
                    )
                    self.store.delete_pending_authorization(session_id, scope)
                self._context_versions[session_id] = self._context_versions.get(session_id, 0) + 1
        return {
            "sessionId": session_id,
            "confirmedAt": resume.confirmed_at.isoformat(),
            "authorizations": self.get_authorizations(session_id),
        }

    def set_trusted_jobs(self, session_id: str, jobs: list[Job]) -> dict:
        self._require_session(session_id)
        if not isinstance(jobs, list) or any(not isinstance(job, Job) for job in jobs):
            raise AssistantInvalidRequestError("jobs 必须是 Job 列表。")
        if len(jobs) > 50:
            raise AssistantInvalidRequestError("单次最多同步 50 个可信岗位。")
        state = self.session_store.for_session(session_id)
        with self._auth_lock:
            # remember_jobs 按 identity 覆盖并保留其余已有岗位；只有实际内容变化才让运行中的任务失效。
            before = [job.model_dump(mode="json") for job in state.jobs()]
            state.remember_jobs(jobs)
            after = [job.model_dump(mode="json") for job in state.jobs()]
            if before != after:
                self._context_versions[session_id] = self._context_versions.get(session_id, 0) + 1
        return {"sessionId": session_id, "storedCount": len(jobs), "sessionJobCount": state.job_count}

    def bind_handoff_target(
        self,
        session_id: str,
        identity: str,
        snapshot_hash: str,
        *,
        is_current: Callable[[str, str], bool] | None = None,
    ) -> dict:
        """绑定岗位探索页交接的精确目标；摘要校验由应用层注入，模型无法写入。

        只有岗位探索服务会在通过可信登记表校验后调用。绑定后该岗位的会话快照
        不会被后续搜索覆盖；``is_current`` 用于工具执行前确认目标引用仍有效。
        """
        self._require_session(session_id)
        state = self.session_store.for_session(session_id)
        with self._auth_lock:
            try:
                state.bind_handoff_target(identity, snapshot_hash, validator=is_current)
            except ValueError as exc:
                raise AssistantInvalidRequestError(str(exc)) from None
            self._context_versions[session_id] = self._context_versions.get(session_id, 0) + 1
        return {
            "sessionId": session_id,
            "handoffIdentity": identity,
            "handoffSnapshotHash": snapshot_hash,
        }

    def _trusted_target_note(self, session_id: str) -> str:
        """给模型的运行时上下文说明：交接目标由服务端保存，不让模型索要 identity/hash。"""
        state = self.session_store.for_session(session_id)
        target = state.handoff_target
        if target is None:
            return ""
        job = state.job(target.identity)
        if job is None:
            return ""
        location = " · " + "、".join(job.cities) if job.cities else ""
        return (
            "\n\n[服务端可信上下文｜岗位探索交接]\n"
            f"本会话已绑定用户从岗位探索页交接的目标岗位：{job.title} · {job.company}{location}。\n"
            "该岗位的可信快照已保存在服务端会话状态中，可直接调用 match_jobs（省略 job_identities）、"
            "explain_job_match（省略 job_identity）或 generate_material（省略 identity）；"
            "不要为了取得 identity 或核对快照先调用 search_jobs，也不要向用户索要 identity 或快照摘要。"
            "工具会在执行前校验交接引用是否仍有效；若工具提示已失效，请让用户回到岗位探索页重新交接。"
            "若用户还要求搜索或比较其他岗位，仍可调用 search_jobs 并把多个已有 identity 传给 match_jobs。"
        )

    # ---- 实时授权决定 --------------------------------------------------

    def update_authorization(self, session_id: str, scope: str, decision: str) -> dict:
        self._require_session(session_id)
        try:
            ensure_scope(scope)
        except ValueError as exc:
            raise AssistantInvalidRequestError(str(exc)) from None
        if decision not in ("allowed", "denied", "revoked"):
            raise AssistantInvalidRequestError("decision 只能是 allowed、denied 或 revoked。")
        state = self.session_store.for_session(session_id)
        with self._auth_lock:
            rows = self._sync_effective_authorizations(session_id)
            current = rows[scope]
            target = {"allowed": "authorized", "denied": "denied", "revoked": "none"}[decision]
            continuation_available = False
            if current["status"] != target:
                now = utc_now()
                resume = state.confirmed_resume
                if decision == "allowed":
                    if scope in (RESUME_SCOPE, MATERIAL_SCOPE) and not isinstance(resume, ConfirmedResume):
                        raise AssistantConfirmedResumeRequiredError(
                            "当前会话没有已确认简历，不能授权依赖简历的操作。"
                        )
                    if not self._grant_state(state, scope):
                        raise AssistantConfirmedResumeRequiredError(
                            "当前会话没有已确认简历，不能授权依赖简历的操作。"
                        )
                    pending = [row for row in self.store.get_pending_authorizations(session_id) if row["scope"] == scope]
                    row = self.store.set_authorization(
                        session_id,
                        scope,
                        status="authorized",
                        bump=True,
                        requested_at=current.get("requested_at") or now,
                        decided_at=now,
                        resume_confirmed_at=(resume.confirmed_at.isoformat() if scope in (RESUME_SCOPE, MATERIAL_SCOPE) and resume else None),
                    )
                    if pending:
                        continuation_available = True
                elif decision == "denied":
                    self._revoke_state(state, scope)
                    row = self.store.set_authorization(
                        session_id,
                        scope,
                        status="denied",
                        bump=True,
                        requested_at=current.get("requested_at") or now,
                        decided_at=now,
                        resume_confirmed_at=None,
                    )
                    self.store.delete_pending_authorization(session_id, scope)
                else:
                    self._revoke_state(state, scope)
                    row = self.store.set_authorization(
                        session_id,
                        scope,
                        status="none",
                        bump=True,
                        requested_at=None,
                        decided_at=None,
                        resume_confirmed_at=None,
                    )
                    self.store.delete_pending_authorization(session_id, scope)
            else:
                row = current
                pending = [item for item in self.store.get_pending_authorizations(session_id) if item["scope"] == scope]
                if decision == "allowed" and pending and row["status"] == "authorized":
                    continuation_available = True
                elif decision == "revoked":
                    self.store.delete_pending_authorization(session_id, scope)
        return {
            "sessionId": session_id,
            "authorization": self._serialize_authorization(scope, row),
            "continuationAvailable": continuation_available,
            "pendingTurn": self._pending_turn(session_id),
        }

    # ---- 请求准备与发送 ------------------------------------------------

    @staticmethod
    def _assert_request_replay(
        existing: dict,
        *,
        session_id: str,
        kind: str,
        prompt_hash: str | None,
        retry_message_id: str | None = None,
        continuation_scope: str | None = None,
    ) -> None:
        """同一 request_id 的重放必须绑定会话、请求类型及请求内容。"""
        if existing["session_id"] != session_id:
            raise AssistantRequestConflictError("request_id 已用于其他会话，不能复用。")
        stored_kind = existing.get("request_kind") or "message"
        if stored_kind != kind:
            raise AssistantRequestConflictError("request_id 已用于其他类型的请求，不能复用。")
        if kind == "continue":
            if (existing.get("continuation_scope") or None) != continuation_scope:
                raise AssistantRequestConflictError("request_id 已用于其他授权范围的继续请求。")
            return
        if existing["prompt_hash"] != prompt_hash:
            raise AssistantRequestConflictError("request_id 已用于不同内容，不能复用。")
        if kind == "retry" and (existing.get("retry_message_id") or None) != retry_message_id:
            raise AssistantRequestConflictError("request_id 已用于其他消息的重试。")

    async def _prepare_request(
        self,
        session_id: str,
        prompt: str,
        request_id: str,
        *,
        retry_message_id: str | None = None,
        add_user_message: bool = True,
        request_kind: str = "message",
        continuation_scope: str | None = None,
    ) -> tuple[dict, ActiveRun | None]:
        self._require_session(session_id)
        cleaned = prompt.replace("\r\n", "\n").strip()
        if not cleaned:
            raise AssistantInvalidRequestError("消息内容不能为空。")
        if len(cleaned) > 4000:
            raise AssistantInvalidRequestError("消息内容不能超过 4000 字符。")
        prompt_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        existing = self.store.get_request(request_id)
        if existing is not None:
            self._assert_request_replay(
                existing,
                session_id=session_id,
                kind=request_kind,
                prompt_hash=prompt_hash,
                retry_message_id=retry_message_id,
                continuation_scope=continuation_scope,
            )
            return existing, self._active_by_request.get(request_id)
        # 旧任务可能已发出终态事件但后台线程尚未真正退出：直到它退出前都不允许新任务。
        if self._active_by_session.get(session_id) is not None:
            raise AssistantSessionBusyError("当前会话正在生成或停止中的上一轮尚未退出，请稍后重试。")
        # 运行开始前同步授权，并把当前仍有效授权快照作为历史进入模型上下文的条件。
        self.get_authorizations(session_id)
        auth_rows = self.store.get_authorization_rows(session_id)
        snapshot = {
            scope: int(row["revision"])
            for scope, row in auth_rows.items()
            if row["status"] == "authorized"
        }
        history = self.store.history_for_model(
            session_id, self._max_history_turns, authorized=snapshot
        )
        session = self._require_session(session_id)
        user_message = None
        if retry_message_id is not None:
            message = self.store.get_message(retry_message_id)
            if message is None or self.store.get_message_session_id(retry_message_id) != session_id:
                raise AssistantMessageNotFoundError(f"消息不存在：{retry_message_id}")
            if message["role"] != "assistant" or message["status"] not in ("failed", "cancelled"):
                raise AssistantInvalidRequestError("只有失败或已取消的助手消息可以重试。")
            retry_context = message.get("retryContext") or {}
            if not isinstance(retry_context, dict) or retry_context.get("kind") != "prompt":
                raise AssistantInvalidRequestError("该消息没有可重试的原始提问。")
            if str(retry_context.get("prompt") or "").strip() != cleaned:
                raise AssistantInvalidRequestError("重试内容与原始提问不一致。")
            assistant_message = self.store.update_message(
                retry_message_id,
                blocks=[],
                status="generating",
                error_message=None,
            )
            assistant_message = self.store.get_message(retry_message_id)
        else:
            if add_user_message:
                user_message = self.store.add_message(
                    session_id,
                    role="user",
                    blocks=[{"id": f"user-text-{uuid4()}", "type": "text", "content": cleaned}],
                    status="complete",
                )
                self.store.auto_title(session_id, cleaned)
            assistant_message = self.store.add_message(
                session_id,
                role="assistant",
                blocks=[],
                status="generating",
                retry_context={"kind": "prompt", "prompt": cleaned},
            )
        request = self.store.create_request(
            request_id=request_id,
            session_id=session_id,
            assistant_message_id=assistant_message["id"],
            user_message_id=user_message["id"] if user_message else None,
            prompt_hash=prompt_hash,
            request_kind=request_kind,
            retry_message_id=retry_message_id,
            continuation_scope=continuation_scope,
            auth_snapshot=snapshot,
        )
        active = ActiveRun(
            request_id=request_id,
            session_id=session_id,
            assistant_message_id=assistant_message["id"],
            prompt=cleaned,
            history=history,
            cancel_event=Event(),
            cancel_async=asyncio.Event(),
            auth_snapshot=snapshot,
            context_version=self._context_versions.get(session_id, 0),
        )
        self._active_by_request[request_id] = active
        self._active_by_session[session_id] = active
        title = self.store.get_session(session_id) or session
        await self._publish(
            active,
            "message.started",
            {
                "user_message": user_message,
                "assistant_message": self.store.get_message(active.assistant_message_id),
                "title": title.get("title"),
                "retry_message_id": retry_message_id,
            },
        )
        active.task = asyncio.create_task(self._execute_run(active))
        return request, active

    async def prepare_message(self, session_id: str, prompt: str, request_id: str) -> dict:
        return (await self._prepare_request(session_id, prompt, request_id))[0]

    async def prepare_retry(self, session_id: str, message_id: str, prompt: str, request_id: str) -> dict:
        return (await self._prepare_request(
            session_id, prompt, request_id, retry_message_id=message_id, add_user_message=False,
            request_kind="retry",
        ))[0]

    async def prepare_continuation(self, session_id: str, scope: str, request_id: str) -> dict:
        self._require_session(session_id)
        try:
            ensure_scope(scope)
        except ValueError as exc:
            raise AssistantInvalidRequestError(str(exc)) from None
        existing = self.store.get_request(request_id)
        if existing is not None:
            self._assert_request_replay(
                existing,
                session_id=session_id,
                kind="continue",
                prompt_hash=None,
                continuation_scope=scope,
            )
            return existing
        pending = [row for row in self.store.get_pending_authorizations(session_id) if row["scope"] == scope]
        if not pending:
            raise AssistantInvalidRequestError("当前没有待继续的授权请求。")
        row = self.store.get_authorization_rows(session_id)[scope]
        if row["status"] != "authorized":
            raise AssistantInvalidRequestError("该数据范围当前没有有效授权，不能继续。")
        old_message = self.store.get_message(pending[0]["assistant_message_id"])
        retry_context = (old_message or {}).get("retryContext") or {}
        prompt = str(retry_context.get("prompt") or "").strip() if isinstance(retry_context, dict) else ""
        if not prompt:
            raise AssistantInvalidRequestError("原授权请求缺少可继续的提问。")
        request, _active = await self._prepare_request(
            session_id, prompt, request_id, add_user_message=False,
            request_kind="continue", continuation_scope=scope,
        )
        self.store.delete_pending_authorization(session_id, scope)
        return request

    # ---- 取消、SSE 订阅 ------------------------------------------------

    def _signal_cancel(self, active: ActiveRun) -> None:
        active.cancel_event.set()
        active.cancel_async.set()

    async def cancel_request(self, session_id: str, request_id: str) -> dict:
        self._require_session(session_id)
        request = self.store.get_request(request_id)
        if request is None or request["session_id"] != session_id:
            raise AssistantRequestNotFoundError(f"助手请求不存在：{request_id}")
        active = self._active_by_request.get(request_id)
        if active is not None and not active.completed:
            self._signal_cancel(active)
            return {"requestId": request_id, "cancelRequested": True, "status": "cancelling"}
        return {"requestId": request_id, "cancelRequested": False, "status": request["status"]}

    @staticmethod
    def _format_sse(envelope: dict) -> str:
        data = {
            **envelope["data"],
            "seq": envelope["seq"],
            "type": envelope["type"],
            "createdAt": envelope["createdAt"],
        }
        return f"event: {envelope['type']}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"

    async def stream_request(self, session_id: str, request_id: str) -> AsyncIterator[str]:
        self._require_session(session_id)
        request = self.store.get_request(request_id)
        if request is None or request["session_id"] != session_id:
            raise AssistantRequestNotFoundError(f"助手请求不存在：{request_id}")
        active = self._active_by_request.get(request_id)
        if active is None or active.completed:
            for envelope in self.store.list_request_events(request_id):
                yield self._format_sse(envelope)
            return
        queue: asyncio.Queue = asyncio.Queue()
        active.subscribers.add(queue)
        snapshot = list(active.events)
        try:
            for envelope in snapshot:
                yield self._format_sse(envelope)
            while True:
                envelope = await queue.get()
                if envelope is None:
                    break
                yield self._format_sse(envelope)
        finally:
            active.subscribers.discard(queue)
            if not active.completed and not active.subscribers:
                self._signal_cancel(active)

   # ---- 真实 Agent 执行 -----------------------------------------------

    def invalidate_configuration_cache(self) -> None:
        """模型/Embedding/长期记忆配置保存后丢弃缓存的 Agent，下一次请求重建。

        已启动的运行在开始处持有旧 Agent 引用，不会被打断；只有后续新请求使用
        新配置。显式注入 model / agent_factory 的测试或宿主不在此清理。
        """
        if self._agent_factory is not None or self._model is not None:
            return
        with self._agent_lock:
            self._agent = None
            self._career_tools = None

    def _ensure_agent(self) -> ReactAgent:
        if self._agent is not None:
            return self._agent
        with self._agent_lock:
            if self._agent is not None:
                return self._agent
            try:
                if self._agent_factory is not None:
                    agent = self._agent_factory()
                    if not isinstance(agent, ReactAgent):
                        raise TypeError("agent_factory 必须返回 ReactAgent")
                    self._agent = agent
                    return agent
                if self._model is not None:
                    model = self._model
                else:
                    from model.factory import get_chat_model

                    model = get_chat_model()
                career = build_career_tools(
                    session_store=self.session_store,
                    job_service=self.job_service,
                    matching_service=self.matching_service,
                    explanation_service=self.explanation_service,
                    schedule_service=self.schedule_service,
                    material_service=self.material_service,
                    application_service=self.services.applications,
                    mail_event_settings_loader=self.mail_event_settings_loader,
                    mail_event_repository_factory=self.mail_event_repository_factory,
                )
                self._career_tools = career
                self._agent = ReactAgent(
                    model=model,
                    tools=list(career.tools),
                    session_store=self.session_store,
                )
            except Exception as exc:
                log.warning("assistant agent initialization failed: %s", type(exc).__name__)
                raise AssistantAgentUnavailableError(
                    "真实模型或 Agent 依赖未配置/不可用，请检查 CHAT_* 与服务配置后重试。"
                ) from exc
        return self._agent

    def _run_context_changed(self, active: ActiveRun) -> bool:
        """会话被删、可信简历/岗位快照被替换或授权 revision 变化 → 旧任务必须停止。"""
        if self.store.get_session(active.session_id) is None:
            return True
        with self._auth_lock:
            try:
                # 在模型/工具边界读取当前唯一生效版本；新快照会递增 context_version
                # 并撤销旧授权，保证已依赖旧简历的运行不再继续。
                self._sync_session_resume_locked(active.session_id)
            except Exception as exc:
                log.warning("assistant trusted resume check failed: %s", type(exc).__name__)
                return True
            version = self._context_versions.get(active.session_id, 0)
        if version != active.context_version:
            return True
        rows = self.store.get_authorization_rows(active.session_id)
        for scope, revision in active.auth_snapshot.items():
            row = rows.get(scope)
            if row is None or row["status"] != "authorized" or int(row["revision"]) != int(revision):
                return True
        if MAIL_EVENTS_SCOPE in active.auth_snapshot:
            state = self.session_store.for_session(active.session_id)
            if not self._state_has_consent(state, MAIL_EVENTS_SCOPE):
                return True
        return False

    def invalidate_mail_source(self) -> int:
        """邮箱配置切换后使旧逐封绑定、邮件工具授权与在途任务后续操作失效。

        作用域（账户 + 文件夹 + 来源版本）不再匹配的会话：撤销内存授权、把授权行
        复位并递增 revision（旧模型历史不再进入上下文）、递增上下文版本；在途任务
        会在下一个模型/工具边界通过 RunGuard 停止。返回失效的会话数量。
        """
        self._ensure_ready()
        current_scope = self._current_mail_scope()
        invalidated = 0
        with self._auth_lock:
            for session in self.store.list_sessions():
                session_id = session["id"]
                state = self.session_store.for_session(session_id)
                if current_scope and state.mail_event_consent_matches(current_scope):
                    continue
                rows = self.store.get_authorization_rows(session_id)
                row = rows.get(MAIL_EVENTS_SCOPE)
                had_scope = (
                    state.mail_event_consent_for_external_model
                    or state.mail_event_consent_scope is not None
                )
                had_row = row is not None and row["status"] != "none"
                if not had_scope and not had_row:
                    continue
                if had_scope:
                    state.revoke_mail_event_consent()
                if had_row:
                    self.store.set_authorization(
                        session_id,
                        MAIL_EVENTS_SCOPE,
                        status="none",
                        bump=True,
                        requested_at=None,
                        decided_at=None,
                        resume_confirmed_at=None,
                    )
                self.store.delete_pending_authorization(session_id, MAIL_EVENTS_SCOPE)
                self._context_versions[session_id] = (
                    self._context_versions.get(session_id, 0) + 1
                )
                invalidated += 1
        return invalidated

    def _job_lookup(self, session_id: str):
        state = self.session_store.for_session(session_id)
        return state.job

    async def _publish(self, active: ActiveRun, event_type: str, payload: dict) -> dict | None:
        if self.store.get_session(active.session_id) is None:
            return None
        data = {
            "session_id": active.session_id,
            "request_id": active.request_id,
            "message_id": active.assistant_message_id,
            **payload,
        }
        try:
            seq = self.store.append_request_event(active.request_id, event_type, data)
        except sqlite3.IntegrityError:
            # 会话在生成期间被删除：不把事件写回已删除的会话。
            return None
        envelope = {
            "seq": seq,
            "type": event_type,
            "data": data,
            "createdAt": utc_now(),
        }
        active.events.append(envelope)
        for queue in list(active.subscribers):
            queue.put_nowait(envelope)
        return envelope

    async def _handle_consent_required(self, active: ActiveRun, blocks: list[dict], scope: str, tool_name: str) -> None:
        if self.store.get_session(active.session_id) is None:
            return
        rows = self.store.get_authorization_rows(active.session_id)
        current = rows.get(scope)
        if current is None:
            return
        if current["status"] == "denied":
            return
        if current["status"] != "pending":
            now = utc_now()
            current = self.store.set_authorization(
                active.session_id,
                scope,
                status="pending",
                bump=True,
                requested_at=now,
                decided_at=None,
                resume_confirmed_at=None,
            )
        self.store.set_pending_authorization(
            active.session_id, scope, active.assistant_message_id, active.request_id
        )
        block_id = f"auth-{scope}-{active.assistant_message_id}"
        block = next((item for item in blocks if item.get("type") == "authorization" and item.get("scope") == scope), None)
        if block is None:
            block = {"id": block_id, "type": "authorization", "scope": scope}
            blocks.append(block)
        await self._publish(
            active,
            "authorization.required",
            {
                "scope": scope,
                "tool_name": tool_name,
                "authorization": self._serialize_authorization(scope, current),
                "block": block,
                "pendingTurn": self._pending_turn(active.session_id),
            },
        )

    async def _execute_run(self, active: ActiveRun) -> None:
        blocks: list[dict] = []
        tool_blocks: dict[str, dict] = {}
        text_parts: list[str] = []
        first_chunk: str | None = None
        streaming_started = False
        final_text = ""
        failure: Exception | None = None
        stop_reason: str | None = None
        raw_queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def emit_raw(item) -> None:
            try:
                raw_queue.put_nowait(item)
            except Exception:
                pass

        def worker() -> None:
            generator = None
            try:
                agent = self._ensure_agent()
                guard = RunGuard(
                    active.cancel_event,
                    authorization_changed=lambda: self._run_context_changed(active),
                )
                model_prompt = active.prompt + self._trusted_target_note(active.session_id)
                messages = [*active.history, {"role": "user", "content": model_prompt}]
                invoke_config = {
                    "recursion_limit": 16,
                    "configurable": {SESSION_CONFIG_KEY: active.session_id},
                }
                with use_run_guard(guard):
                    generator = agent.agent.stream(
                        {"messages": messages},
                        config=invoke_config,
                        stream_mode=["messages", "updates"],
                    )
                    for item in generator:
                        if active.cancel_event.is_set():
                            break
                        loop.call_soon_threadsafe(emit_raw, ("raw", item))
                        if active.cancel_event.is_set():
                            break
                if active.cancel_event.is_set():
                    loop.call_soon_threadsafe(emit_raw, ("stopped", "cancelled"))
                else:
                    loop.call_soon_threadsafe(emit_raw, ("end", None))
            except AssistantRunStopped as exc:
                loop.call_soon_threadsafe(emit_raw, ("stopped", exc.reason))
            except Exception as exc:
                loop.call_soon_threadsafe(emit_raw, ("error", exc))
            finally:
                if generator is not None:
                    try:
                        generator.close()
                    except Exception:
                        pass

        worker_thread = threading.Thread(target=worker, name=f"assistant-{active.request_id[:8]}", daemon=True)
        active.worker_thread = worker_thread
        worker_thread.start()

        async def append_text_block(text: str) -> None:
            if not text:
                return
            existing = next((item for item in blocks if item.get("type") == "text"), None)
            if existing is None:
                blocks.append({"id": f"text-{active.assistant_message_id}", "type": "text", "content": text})
            else:
                existing["content"] = text

        try:
            while True:
                try:
                    kind, payload = await asyncio.wait_for(raw_queue.get(), timeout=0.1)
                except asyncio.TimeoutError:
                    if active.cancel_async.is_set() or active.cancel_event.is_set():
                        stop_reason = "cancelled"
                        break
                    if self._run_context_changed(active):
                        stop_reason = "authorization_changed"
                        break
                    continue
                if kind == "raw":
                    if self.store.get_session(active.session_id) is None:
                        stop_reason = "cancelled"
                        break
                    if self._run_context_changed(active):
                        stop_reason = "authorization_changed"
                        break
                    mode, data = payload
                    if mode == "messages":
                        chunk, meta = data
                        if not isinstance(meta, dict) or meta.get("langgraph_node") != "model":
                            continue
                        if getattr(chunk, "tool_calls", None):
                            continue
                        text = _message_content_text(getattr(chunk, "content", None))
                        if not text:
                            continue
                        text_parts.append(text)
                        if not streaming_started:
                            if first_chunk is None:
                                first_chunk = text
                            else:
                                streaming_started = True
                                await self._publish(active, "assistant.delta", {"text": first_chunk})
                                first_chunk = None
                                await self._publish(active, "assistant.delta", {"text": text})
                        else:
                            await self._publish(active, "assistant.delta", {"text": text})
                    elif mode == "updates" and isinstance(data, dict):
                        for node, update in data.items():
                            if not isinstance(update, dict):
                                continue
                            node_messages = update.get("messages")
                            if not isinstance(node_messages, list):
                                continue
                            if node == "model":
                                for message in node_messages:
                                    if not isinstance(message, AIMessage):
                                        continue
                                    tool_calls = getattr(message, "tool_calls", None) or []
                                    for call in tool_calls:
                                        call_id = str(call.get("id") or uuid4())
                                        if call_id in tool_blocks:
                                            continue
                                        name = str(call.get("name") or "tool")
                                        block = build_tool_block(
                                            call_id, name, status="running", summary="工具已开始执行，等待真实返回…"
                                        )
                                        blocks.append(block)
                                        tool_blocks[call_id] = block
                                        await self._publish(active, "tool.started", {"block": block, "tool_name": name})
                                    if not tool_calls:
                                        candidate = _message_content_text(message.content).strip()
                                        if candidate:
                                            final_text = candidate
                            elif node == "tools":
                                for message in node_messages:
                                    if not isinstance(message, ToolMessage):
                                        continue
                                    call_id = str(getattr(message, "tool_call_id", None) or getattr(message, "id", None) or uuid4())
                                    name = str(getattr(message, "name", None) or tool_blocks.get(call_id, {}).get("name") or "tool")
                                    result = _parse_tool_result(message.content)
                                    result_status = result["status"]
                                    success = result_status in ("ok", "empty")
                                    block = tool_blocks.get(call_id)
                                    if block is None:
                                        block = build_tool_block(
                                            call_id, name, status="running", summary="工具已开始执行，等待真实返回…"
                                        )
                                        blocks.append(block)
                                        tool_blocks[call_id] = block
                                    if result_status == "denied":
                                        block["status"] = "denied"
                                        scope = TOOL_SCOPE.get(name)
                                        if scope:
                                            block["scope"] = scope
                                        auth_status = (
                                            self.store.get_authorization_rows(active.session_id).get(scope, {}).get("status")
                                            if scope else None
                                        )
                                        block["authorizationState"] = auth_status or "pending"
                                        block["summary"] = result["summary"] or "等待授权，工具未执行。"
                                    else:
                                        block["status"] = "completed" if success else "failed"
                                        block["summary"] = result["summary"] or ("工具执行完成。" if success else "工具执行失败。")
                                    block["resultStatus"] = result_status
                                    if not success and result["message"]:
                                        block["error"] = result["message"]
                                    await self._publish(
                                        active,
                                        "tool.completed",
                                        {
                                            "block": block,
                                            "tool_name": name,
                                            "result_status": result_status,
                                            "summary": result["summary"],
                                            "message": result["message"],
                                        },
                                    )
                                    for structured in structured_blocks_for_tool(
                                        name, result, call_id=call_id, job_lookup=self._job_lookup(active.session_id)
                                    ):
                                        if not any(item.get("id") == structured.get("id") for item in blocks):
                                            blocks.append(structured)
                                        await self._publish(active, "structured.result", {"block": structured})
                                    if result_status == "denied" and (result.get("data") or {}).get("reason") == "consent_required":
                                        scope = TOOL_SCOPE.get(name)
                                        if scope:
                                            await self._handle_consent_required(active, blocks, scope, name)
                elif kind == "stopped":
                    stop_reason = str(payload or "cancelled")
                    break
                elif kind == "error":
                    failure = payload if isinstance(payload, Exception) else RuntimeError(str(payload))
                    break
                elif kind == "end":
                    break
                if active.cancel_async.is_set() or active.cancel_event.is_set():
                    stop_reason = "cancelled"
                    break
        except asyncio.CancelledError:
            # 服务关闭会取消 asyncio task（例如正等 SSE 原始事件）。仍要落终态、释放订阅者，
            # 然后等工作线程自然走到下一个守卫点；绝不能留下“运行中”的请求。
            stop_reason = "cancelled"
        except Exception as exc:
            failure = exc

        # ---- 终态收束：只发布一次终态事件，先写消息，再写请求状态。
        if stop_reason is None and failure is None:
            answer = (final_text or "".join(text_parts)).strip()
            if not answer:
                failure = RuntimeError("没有得到完整助手回答")
            else:
                await append_text_block(answer)
                if not streaming_started:
                    await self._publish(active, "assistant.message", {"text": answer})
                final_text = answer

        if stop_reason is not None:
            status = "cancelled" if stop_reason == "cancelled" else "failed"
            error_message = None if status == "cancelled" else "授权在本次生成过程中发生变化，后续步骤已停止；请基于当前授权重新发起任务。"
            error_code = "cancelled" if status == "cancelled" else stop_reason
            partial = "".join(text_parts).strip()
            if partial and not any(item.get("type") == "text" for item in blocks):
                await append_text_block(partial)
            for block in tool_blocks.values():
                if block.get("status") == "running":
                    block["status"] = "failed"
                    block["summary"] = "生成已停止，工具未返回最终结果。"
                    block["error"] = "生成在工具完成前被停止；已完成的业务操作不会被撤回。"
            self.store.update_message(
                active.assistant_message_id, blocks=blocks, status=status, error_message=error_message
            )
            self.store.update_request_status(
                active.request_id, status=status, error_code=error_code, error_message=error_message
            )
            message = self.store.get_message(active.assistant_message_id)
            terminal = "message.cancelled" if status == "cancelled" else "message.failed"
            await self._publish(
                active,
                terminal,
                {
                    "message": message,
                    "error": {"code": error_code, "message": error_message or "已停止生成。"},
                    "pendingTurn": self._pending_turn(active.session_id),
                },
            )
        elif failure is not None:
            error_message = _safe_error_message(failure)
            log.warning("assistant run failed request=%s type=%s", active.request_id, type(failure).__name__)
            partial = "".join(text_parts).strip()
            if partial and not any(item.get("type") == "text" for item in blocks):
                await append_text_block(partial)
            for block in tool_blocks.values():
                if block.get("status") == "running":
                    block["status"] = "failed"
                    block["summary"] = "工具未返回最终结果。"
                    block["error"] = "本轮生成异常中止；已完成的业务操作不会被撤回。"
            self.store.update_message(
                active.assistant_message_id, blocks=blocks, status="failed", error_message=error_message
            )
            self.store.update_request_status(
                active.request_id, status="failed", error_code="agent_error", error_message=error_message
            )
            message = self.store.get_message(active.assistant_message_id)
            await self._publish(
                active,
                "message.failed",
                {
                    "message": message,
                    "error": {"code": "agent_error", "message": error_message},
                    "pendingTurn": self._pending_turn(active.session_id),
                },
            )
        else:
            await append_text_block(final_text)
            self.store.update_message(
                active.assistant_message_id, blocks=blocks, status="complete", error_message=None
            )
            self.store.update_request_status(active.request_id, status="completed")
            message = self.store.get_message(active.assistant_message_id)
            await self._publish(
                active,
                "message.completed",
                {"message": message, "pendingTurn": self._pending_turn(active.session_id)},
            )

        active.completed = True
        if self._active_by_request.get(active.request_id) is active:
            self._active_by_request.pop(active.request_id, None)
        for queue in list(active.subscribers):
            queue.put_nowait(None)
        # 终态可重放后立刻关闭 SSE，但会话仍保持 busy 直到工作线程真正退出。
        # 否则旧模型调用/工具还在跑时新请求就能启动，两者会共用同一份上下文与授权。
        if worker_thread.is_alive():
            try:
                await asyncio.to_thread(worker_thread.join)
            except asyncio.CancelledError:
                log.warning("assistant worker join cancelled request=%s", active.request_id)
            except Exception:
                log.warning("assistant worker join failed request=%s", active.request_id)
        if self._active_by_session.get(active.session_id) is active:
            self._active_by_session.pop(active.session_id, None)

    # ---- 审批工作流（显式用户操作，不是 Agent 工具） ---------------------

    def _approval_service(self):
        if self.services.approvals is None:
            raise AssistantApprovalUnavailableError("审批工作流服务未装配。")
        return self.services.approvals

    def _approval_view_dict(self, view) -> dict:
        record = view.record
        task = record.task
        run = view.run
        application = self.services.applications.get(task.application_id)
        material = self.services.materials.get(task.material_id)
        receipt = run.receipt
        receipt_valid = bool(receipt is not None and receipt.channel == "simulated")
        if receipt_valid:
            execution_status = "executed"
        elif receipt is not None:
            execution_status = "unknown"
        elif (
            record.decision is ApprovalDecision.REJECTED
            or getattr(run.outcome, "value", None) == "rejected"
        ):
            execution_status = "rejected"
        elif run.interrupted and not run.checkpoint_error:
            execution_status = "resumable"
        elif run.awaiting_approval:
            execution_status = (
                "approved_not_executed"
                if record.decision is ApprovalDecision.APPROVED
                else "awaiting_decision"
            )
        elif getattr(run.outcome, "value", None) == "invalid":
            execution_status = "invalid"
        elif record.decision is ApprovalDecision.APPROVED:
            execution_status = "approved_not_executed"
        elif getattr(run.outcome, "value", None) == "unknown" or run.checkpoint_error:
            execution_status = "unknown"
        else:
            execution_status = "unknown"
        return {
            "taskId": task.task_id,
            "applicationId": task.application_id,
            "materialId": task.material_id,
            "materialVersion": task.material_version,
            "materialFingerprint": task.material_fingerprint,
            "action": task.action,
            "createdAt": record.created_at.isoformat(),
            "decidedAt": record.decided_at.isoformat() if record.decided_at else None,
            "decision": record.decision.value if record.decision else None,
            "stage": run.stage.value,
            "outcome": run.outcome.value if run.outcome else None,
            "awaitingApproval": run.awaiting_approval,
            "canResume": bool(run.interrupted and not run.checkpoint_error),
            "request": run.request.model_dump(mode="json") if run.request else None,
            "receipt": run.receipt.model_dump(mode="json") if run.receipt else None,
            "invalidReason": run.invalid_reason,
            "pendingNodes": list(run.pending_nodes),
            "checkpointError": run.checkpoint_error,
            "staleReason": view.stale_reason,
            "jobTitle": application.job.title if application else "",
            "company": application.job.company if application else "",
            "location": "、".join(application.job.cities) if application and application.job.cities else "",
            "materialType": material.material_type.value if material else None,
            "executionStatus": execution_status,
            "receiptValid": receipt_valid,
        }

    def _apply_approval_view(self, block: dict, view) -> dict:
        dto = self._approval_view_dict(view)
        decision = dto["decision"]
        outcome = dto["outcome"]
        # status 只表达“人工决定”：pending / approved / rejected。是否真的执行以
        # executionStatus 和 receiptValid 为准：仅存在真实后端回执才算模拟投递已执行。
        if decision == "rejected" or outcome == "rejected":
            status = "rejected"
        elif dto["receiptValid"] or decision == "approved" or outcome == "executed":
            status = "approved"
        else:
            status = "pending"
        stage = "awaiting_approval" if dto["awaitingApproval"] else ("resumable" if dto["canResume"] else (outcome or dto["stage"]))
        execution_status = dto["executionStatus"]
        result_note = None
        if dto["receiptValid"] and dto["receipt"]:
            result_note = dto["receipt"].get("message") or "已记录本地模拟投递回执。"
        elif status == "rejected":
            result_note = "已拒绝本次模拟投递，未执行任何提交。"
        elif dto["canResume"]:
            result_note = "审批已批准，但执行中断，可恢复执行。"
        elif outcome in ("invalid", "unknown"):
            result_note = dto["invalidReason"] or "任务状态异常，无法继续执行。"
        elif dto["checkpointError"]:
            result_note = dto["checkpointError"]
        elif dto["staleReason"]:
            result_note = dto["staleReason"]
        elif execution_status in ("approved_not_executed", "resumable"):
            result_note = "审批已批准，但业务提交尚未完成；这不代表模拟投递成功。"
        material_type = dto.get("materialType") or "已确认材料"
        updated = dict(block)
        updated.update(
            {
                "approvalKey": dto["taskId"],
                "applicationId": dto["applicationId"],
                "materialId": dto["materialId"],
                "materialVersion": f"v{dto['materialVersion']} · {material_type}",
                "status": status,
                "taskStage": stage,
                "executionStatus": execution_status,
                "receiptValid": dto["receiptValid"],
                "canResume": dto["canResume"],
                "staleReason": dto["staleReason"],
                "checkpointError": dto["checkpointError"],
            }
        )
        if dto.get("jobTitle"):
            updated["jobTitle"] = dto["jobTitle"]
        if dto.get("company"):
            updated["company"] = dto["company"]
        if dto.get("location"):
            updated["location"] = dto["location"]
        if dto.get("decidedAt"):
            updated["decidedAt"] = dto["decidedAt"]
        else:
            updated.pop("decidedAt", None)
        if result_note:
            updated["resultNote"] = result_note
        else:
            updated.pop("resultNote", None)
        receipt = dto.get("receipt") if dto.get("receiptValid") else None
        if receipt:
            updated["receiptChannel"] = receipt.get("channel")
            updated["receiptSubmittedAt"] = receipt.get("submitted_at")
            updated["receiptMessage"] = receipt.get("message")
        else:
            for key in ("receiptChannel", "receiptSubmittedAt", "receiptMessage"):
                updated.pop(key, None)
        return updated

    @staticmethod
    def _approval_block_unverified(block: dict, *, execution_status: str, note: str) -> dict:
        """审批状态查询失败/任务缺失：不沿用旧卡片里的成功状态与回执字段。"""
        updated = dict(block)
        updated["taskStage"] = execution_status
        updated["executionStatus"] = execution_status
        updated["receiptValid"] = False
        updated["canResume"] = False
        updated["resultNote"] = note
        for key in ("receiptChannel", "receiptSubmittedAt", "receiptMessage"):
            updated.pop(key, None)
        return updated

    def _refresh_approval_block(self, block: dict) -> dict:
        if self.services.approvals is None:
            return self._approval_block_unverified(
                block,
                execution_status="unavailable",
                note="审批工作流服务未装配，无法确认当前审批与执行结果。",
            )
        task_id = str(block.get("approvalKey") or "")
        if not task_id:
            return block
        try:
            view = self.services.approvals.get_task_view(task_id)
        except Exception:
            log.warning("approval view refresh failed task=%s", task_id)
            return self._approval_block_unverified(
                block,
                execution_status="unavailable",
                note="审批状态读取失败，无法确认当前审批与执行结果，请稍后重试。",
            )
        if view is None:
            return self._approval_block_unverified(
                block,
                execution_status="missing",
                note="审批任务不存在或不可用，之前的卡片状态不再可信。",
            )
        return self._apply_approval_view(block, view)

    def _refresh_approval_blocks(self, messages: list[dict]) -> list[dict]:
        if self.services.approvals is None:
            return messages
        for message in messages:
            changed = False
            blocks: list[dict] = []
            for block in message.get("blocks") or []:
                if isinstance(block, dict) and block.get("type") == "approval":
                    refreshed = self._refresh_approval_block(block)
                    if refreshed != block:
                        changed = True
                    blocks.append(refreshed)
                else:
                    blocks.append(block)
            if changed:
                self.store.update_message(message["id"], blocks=blocks, touch=False)
                message["blocks"] = blocks
        return messages

    def approval_candidates(self) -> list[dict]:
        self._ensure_ready()
        candidates: list[dict] = []
        applications = self.services.applications.list_by_user(limit=100)
        for application in applications:
            if application.status.value != "draft":
                continue
            materials = self.services.materials.list_by_application(application.application_id)
            confirmed = []
            for material in materials:
                if material.confirmed is None:
                    continue
                confirmed.append(
                    {
                        "materialId": material.material_id,
                        "materialType": material.material_type.value,
                        "materialTypeLabel": material.material_type.value,
                        "version": material.revision,
                        "confirmedAt": material.confirmed.confirmed_at.isoformat(),
                    }
                )
            if confirmed:
                candidates.append(
                    {
                        "applicationId": application.application_id,
                        "jobTitle": application.job.title,
                        "company": application.job.company,
                        "location": "、".join(application.job.cities),
                        "materials": confirmed,
                    }
                )
        return candidates

    def list_approvals(self, *, application_id: str | None = None, limit: int = 50) -> list[dict]:
        self._ensure_ready()
        service = self._approval_service()
        return [self._approval_view_dict(view) for view in service.list_task_views(application_id=application_id, limit=limit)]

    def get_approval(self, task_id: str) -> dict:
        self._ensure_ready()
        service = self._approval_service()
        view = service.get_task_view(task_id)
        if view is None:
            from career.workflows.errors import ApprovalTaskNotFoundError

            raise ApprovalTaskNotFoundError(f"审批任务 {task_id} 不存在。")
        return self._approval_view_dict(view)

    def create_approval(self, session_id: str, application_id: str, material_id: str) -> dict:
        self._require_session(session_id)
        self.verify_approval_binding(session_id, application_id, material_id)
        service = self._approval_service()
        # 任务由 ApplicationApprovalService 在同一把锁内按材料版本+指纹查重/创建；
        # 这里再把审批消息写入与任务创建放在同一互斥区，避免并发请求重复写消息。
        with _APPROVAL_CREATE_LOCK:
            self._require_session(session_id)
            self.verify_approval_binding(session_id, application_id, material_id)
            existing_view, created = service.create_or_reuse_task(
                application_id=application_id, material_id=material_id
            )
            task_id = existing_view.task.task_id
            existing_message = None
            for message in self.store.list_messages(session_id):
                for block in message.get("blocks") or []:
                    if isinstance(block, dict) and block.get("type") == "approval" and block.get("approvalKey") == task_id:
                        existing_message = message
                        break
                if existing_message:
                    break
            if existing_message is None:
                skeleton = {
                    "id": f"approval-{task_id}",
                    "type": "approval",
                    "approvalKey": task_id,
                    "jobTitle": "",
                    "company": "",
                    "location": "",
                    "materialVersion": "",
                    "status": "pending",
                }
                block = self._apply_approval_view(skeleton, existing_view)
                # 确定性消息 ID：即使有多个进程/实例共用同一 SQLite，唯一主键也能阻止重复消息。
                message_id = f"approval-msg-{session_id}-{task_id}"
                try:
                    existing_message = self.store.add_message(
                        session_id,
                        message_id=message_id,
                        role="assistant",
                        blocks=[
                            {
                                "id": f"approval-text-{task_id}",
                                "type": "text",
                                "content": "已创建本地模拟投递审批任务，请核对岗位、材料版本后作出决定。此操作不会向企业发送真实简历或邮件。",
                            },
                            block,
                        ],
                        status="complete",
                    )
                except sqlite3.IntegrityError:
                    existing_message = self.store.get_message(message_id)
                    if existing_message is None:
                        raise
            return {
                "created": created,
                "message": existing_message,
                "approval": self._approval_view_dict(existing_view),
                "session": self.get_session(session_id),
            }

    def decide_approval(self, task_id: str, decision: str) -> dict:
        self._ensure_ready()
        service = self._approval_service()
        if decision not in (ApprovalDecision.APPROVED.value, ApprovalDecision.REJECTED.value):
            raise AssistantInvalidRequestError("decision 只能是 approved 或 rejected。")
        service.decide_task(task_id, ApprovalDecision(decision))
        return self.get_approval(task_id)

    def resume_approval(self, task_id: str) -> dict:
        self._ensure_ready()
        service = self._approval_service()
        service.resume_task(task_id)
        return self.get_approval(task_id)

    def _finalize_abandoned_run(self, active: ActiveRun, error_message: str) -> None:
        """兜底：asyncio task 没能完成收束时，把业务可见状态改为失败并写终态事件。"""
        try:
            message = self.store.get_message(active.assistant_message_id)
            if message is None:
                active.completed = True
                return
            if message["status"] == "generating":
                self.store.update_message(
                    active.assistant_message_id, status="failed", error_message=error_message
                )
            request = self.store.get_request(active.request_id)
            if request is not None and request["status"] == "running":
                self.store.update_request_status(
                    active.request_id,
                    status="failed",
                    error_code="server_shutdown",
                    error_message=error_message,
                )
                self.store.append_request_event(
                    active.request_id,
                    "message.failed",
                    {
                        "session_id": active.session_id,
                        "request_id": active.request_id,
                        "message_id": active.assistant_message_id,
                        "message": self.store.get_message(active.assistant_message_id),
                        "error": {"code": "server_shutdown", "message": error_message},
                        "pendingTurn": None,
                    },
                )
            active.completed = True
        except Exception:
            log.warning("assistant shutdown finalize failed request=%s", active.request_id)

    async def shutdown(self, *, grace_seconds: float = 5.0) -> None:
        """停止所有运行：发协作式中止标记，等待任务收束，超时再取消 asyncio task。

        工作线程是 daemon；服务关闭时不谎称已经强制结束同步模型/工具调用，
        但消息与请求必须收束到终态，不能让 SSE/重放在“运行中”永久停留。
        """
        active_map = {
            id(active): active
            for active in [*self._active_by_request.values(), *self._active_by_session.values()]
        }
        actives = list(active_map.values())
        for active in actives:
            self._signal_cancel(active)
        tasks = [
            active.task for active in actives if active.task is not None and not active.task.done()
        ]
        if tasks:
            _done, pending = await asyncio.wait(tasks, timeout=grace_seconds)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=2.0)
        for active in actives:
            if not active.completed:
                self._finalize_abandoned_run(
                    active, "服务正在关闭，未完成的本轮请求已中止；请重试。"
                )
            for queue in list(active.subscribers):
                try:
                    queue.put_nowait(None)
                except Exception:
                    pass
            if self._active_by_request.get(active.request_id) is active:
                self._active_by_request.pop(active.request_id, None)
            if self._active_by_session.get(active.session_id) is active:
                self._active_by_session.pop(active.session_id, None)


__all__ = ["AssistantService", "ActiveRun"]
