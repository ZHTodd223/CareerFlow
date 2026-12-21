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
from typing import Any, AsyncIterator
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage

from agent.react_agent import ReactAgent
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
from career.assistant.errors import (
    AssistantAgentUnavailableError,
    AssistantApprovalUnavailableError,
    AssistantConfirmedResumeRequiredError,
    AssistantInvalidRequestError,
    AssistantMessageNotFoundError,
    AssistantRequestConflictError,
    AssistantRequestNotFoundError,
    AssistantSessionBusyError,
    AssistantSessionNotFoundError,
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
    task: asyncio.Task | None = None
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
        self._max_history_turns = max_history_turns or settings.max_history_turns
        self._agent: ReactAgent | None = None
        self._career_tools = None
        self._agent_lock = RLock()
        self._auth_lock = RLock()
        self._ready = False
        self._ready_lock = RLock()
        self._active_by_request: dict[str, ActiveRun] = {}
        self._active_by_session: dict[str, ActiveRun] = {}

    # ---- 初始化与重启恢复 ---------------------------------------------

    def _ensure_ready(self) -> None:
        if self._ready:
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

    def _require_session(self, session_id: str) -> dict:
        self._ensure_ready()
        session = self.store.get_session(session_id)
        if session is None:
            raise AssistantSessionNotFoundError(f"助手会话不存在：{session_id}")
        return session

    # ---- 授权状态 ------------------------------------------------------

    @staticmethod
    def _state_has_consent(state, scope: str) -> bool:
        if scope == RESUME_SCOPE:
            return state.consent_for_external_model is True
        if scope == APPLICATIONS_SCOPE:
            return state.application_consent_for_external_model is True
        if scope == MAIL_EVENTS_SCOPE:
            return state.mail_event_consent_for_external_model is True
        if scope == SCHEDULE_SCOPE:
            return state.schedule_consent_for_external_model is True
        if scope == MATERIAL_SCOPE:
            return state.material_consent_for_external_model is True
        return False

    @staticmethod
    def _grant_state(state, scope: str) -> bool:
        if scope == RESUME_SCOPE:
            return state.grant_consent()
        if scope == APPLICATIONS_SCOPE:
            state.grant_application_consent()
            return True
        if scope == MAIL_EVENTS_SCOPE:
            state.grant_mail_event_consent()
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
        state = self.session_store.for_session(session_id)
        rows = self.store.get_authorization_rows(session_id)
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

    def _serialize_session(self, session: dict) -> dict:
        session_id = session["id"]
        messages = self.store.list_messages(session_id)
        messages = self._refresh_approval_blocks(messages)
        authorizations = self.get_authorizations(session_id)
        return {
            "id": session_id,
            "title": session["title"],
            "createdAt": session["createdAt"],
            "updatedAt": session["updatedAt"],
            "messages": messages,
            "authorizations": authorizations,
            "events": [],
            "pendingTurn": self._pending_turn(session_id),
        }

    def get_session(self, session_id: str) -> dict:
        session = self._require_session(session_id)
        return self._serialize_session(session)

    def list_sessions(self) -> list[dict]:
        self._ensure_ready()
        return [self.get_session(session["id"]) for session in self.store.list_sessions()]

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
        if not deleted:
            raise AssistantSessionNotFoundError(f"助手会话不存在：{session_id}")
        return True

    def set_trusted_resume(self, session_id: str, resume: ConfirmedResume) -> dict:
        self._require_session(session_id)
        if not isinstance(resume, ConfirmedResume):
            raise AssistantInvalidRequestError("resume 必须是 ConfirmedResume。")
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
        state.remember_jobs(jobs)
        return {"sessionId": session_id, "storedCount": len(jobs), "sessionJobCount": state.job_count}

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

    async def _prepare_request(
        self,
        session_id: str,
        prompt: str,
        request_id: str,
        *,
        retry_message_id: str | None = None,
        add_user_message: bool = True,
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
            if existing["session_id"] != session_id:
                raise AssistantRequestConflictError("request_id 已用于其他会话，不能复用。")
            if existing["prompt_hash"] != prompt_hash:
                raise AssistantRequestConflictError("request_id 已用于不同内容，不能复用。")
            return existing, self._active_by_request.get(request_id)
        active_session = self._active_by_session.get(session_id)
        if active_session is not None and not active_session.completed:
            raise AssistantSessionBusyError("当前会话正在生成，请等待完成或先停止生成。")
        history = self.store.history_for_model(session_id, self._max_history_turns)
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
        )
        # 运行开始前同步一次，过期授权会在真正调用工具前被降级。
        self.get_authorizations(session_id)
        auth_rows = self.store.get_authorization_rows(session_id)
        snapshot = {
            scope: int(row["revision"])
            for scope, row in auth_rows.items()
            if row["status"] == "authorized"
        }
        active = ActiveRun(
            request_id=request_id,
            session_id=session_id,
            assistant_message_id=assistant_message["id"],
            prompt=cleaned,
            history=history,
            cancel_event=Event(),
            cancel_async=asyncio.Event(),
            auth_snapshot=snapshot,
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
            session_id, prompt, request_id, retry_message_id=message_id, add_user_message=False
        ))[0]

    async def prepare_continuation(self, session_id: str, scope: str, request_id: str) -> dict:
        self._require_session(session_id)
        existing = self.store.get_request(request_id)
        if existing is not None:
            if existing["session_id"] != session_id:
                raise AssistantRequestConflictError("request_id 已用于其他会话，不能复用。")
            return existing
        try:
            ensure_scope(scope)
        except ValueError as exc:
            raise AssistantInvalidRequestError(str(exc)) from None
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
            session_id, prompt, request_id, add_user_message=False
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

    def _authorization_changed(self, session_id: str, snapshot: dict[str, int]) -> bool:
        if self.store.get_session(session_id) is None:
            return True
        rows = self.store.get_authorization_rows(session_id)
        for scope, revision in snapshot.items():
            row = rows.get(scope)
            if row is None or row["status"] != "authorized" or int(row["revision"]) != int(revision):
                return True
        return False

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
                    authorization_changed=lambda: self._authorization_changed(active.session_id, active.auth_snapshot),
                )
                messages = [*active.history, {"role": "user", "content": active.prompt}]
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
                    continue
                if kind == "raw":
                    if self.store.get_session(active.session_id) is None:
                        stop_reason = "cancelled"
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
        if self._active_by_session.get(active.session_id) is active:
            self._active_by_session.pop(active.session_id, None)
        for queue in list(active.subscribers):
            queue.put_nowait(None)
        if worker_thread.is_alive():
            try:
                await asyncio.to_thread(worker_thread.join, 0.2)
            except Exception:
                pass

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
        }

    def _apply_approval_view(self, block: dict, view) -> dict:
        dto = self._approval_view_dict(view)
        decision = dto["decision"]
        outcome = dto["outcome"]
        if decision == "rejected" or outcome == "rejected":
            status = "rejected"
        elif decision == "approved" or outcome == "executed":
            status = "approved"
        else:
            status = "pending"
        stage = "awaiting_approval" if dto["awaitingApproval"] else ("resumable" if dto["canResume"] else (outcome or dto["stage"]))
        result_note = None
        if dto["receipt"]:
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
        receipt = dto.get("receipt")
        if receipt:
            updated["receiptChannel"] = receipt.get("channel")
            updated["receiptSubmittedAt"] = receipt.get("submitted_at")
            updated["receiptMessage"] = receipt.get("message")
        else:
            for key in ("receiptChannel", "receiptSubmittedAt", "receiptMessage"):
                updated.pop(key, None)
        return updated

    def _refresh_approval_block(self, block: dict) -> dict:
        if self.services.approvals is None:
            return block
        task_id = str(block.get("approvalKey") or "")
        if not task_id:
            return block
        try:
            view = self.services.approvals.get_task_view(task_id)
        except Exception:
            return block
        if view is None:
            updated = dict(block)
            updated["taskStage"] = "missing"
            updated["canResume"] = False
            updated["resultNote"] = "审批任务不存在或不可用。"
            return updated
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
        service = self._approval_service()
        # 同一会话/材料已有待审批、可恢复或已执行任务时复用，重复点击不新建任务。
        existing_view = None
        for view in service.list_task_views(application_id=application_id, limit=100):
            if view.task.material_id != material_id:
                continue
            if view.record.decision is ApprovalDecision.REJECTED:
                continue
            if view.run.awaiting_approval or view.run.interrupted or view.run.executed:
                existing_view = view
                break
        created = False
        if existing_view is None:
            existing_view = service.create_and_start_task(
                application_id=application_id, material_id=material_id
            )
            created = True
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
            existing_message = self.store.add_message(
                session_id,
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

    async def shutdown(self) -> None:
        for active in list(self._active_by_request.values()):
            self._signal_cancel(active)
        if self._active_by_request:
            await asyncio.sleep(0.05)


__all__ = ["AssistantService", "ActiveRun"]
