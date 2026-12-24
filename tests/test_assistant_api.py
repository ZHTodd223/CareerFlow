"""P6-C2B 助手真实接口回归：会话、SSE、授权、工具与审批（离线替身模型）。"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
import asyncio
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from agent.react_agent import ReactAgent
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
from career.api.app import create_app
from career.api.trusted_inputs import HOST_TOKEN_HEADER
from career.assistant.mapping import structured_blocks_for_tool
from career.assistant.service import AssistantService
from career.assistant.store import AssistantStore
from career.business_services import build_business_services
from career.jobs.exploration_models import job_snapshot_hash
from career.jobs.models import Job, RecruitType
from career.mail import JobMailEvent, MailEventStatus, MailEventType
from career.mail.models import MailboxKey
from career.materials.models import GeneratedMaterialBlock, MaterialGenerationOutput
from career.materials.service import MaterialService
from career.matching.service import MatchingService
from career.schedule import ScheduleItem, ScheduleService, TimeRange
from career.schedule.models import ScheduleFlexibility, ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile, Skill
from career.workflows.state import (
    ApprovalDecision,
    ApprovalTask,
    ApprovalTaskRecord,
    RunStage,
    SimulatedReceipt,
    WorkflowOutcome,
    WorkflowRun,
)

ROOT = Path(__file__).resolve().parent.parent
TMP_ROOT = TEST_TMP_ROOT
BEIJING = timezone(timedelta(hours=8))


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for frame in text.replace("\r\n", "\n").split("\n\n"):
        if not frame.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in frame.split("\n"):
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def event_names(events: list[tuple[str, dict]]) -> list[str]:
    return [name for name, _ in events]


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


class StreamingModel(ScriptedModel):
    """把最终回答拆成多段真实 chunk；工具调用消息整条发出。"""

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        result = self._generate(messages, stop, run_manager, **kwargs)
        message = result.generations[0].message
        if isinstance(message, AIMessage) and message.tool_calls:
            yield ChatGenerationChunk(message=AIMessageChunk(content=message.content, tool_calls=message.tool_calls, id=message.id))
            return
        text = message.content if isinstance(message.content, str) else ""
        for index in range(0, len(text), 3):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text[index:index + 3]))


class RecordingModel(ScriptedModel):
    """记录每次模型调用收到的消息正文，用于验证历史是否再次外发给模型。"""

    seen: list[list[str]] = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append([str(getattr(message, "content", "")) for message in messages])
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class GatedModel(ScriptedModel):
    """可控闸口模型：卡在一次模型调用中，直到测试放行，用于验证 worker 尚未退出时的会话状态。"""

    gate: Any = None
    started: Any = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.started is not None:
            self.started.set()
        if self.gate is not None:
            self.gate.wait(timeout=10)
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class FakeMaterialModel:
    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        return MaterialGenerationOutput(blocks=[GeneratedMaterialBlock(text="您好！这是一份合成测试材料。")])


def make_job(source_job_id: str = "assistant-job-1") -> Job:
    return Job(
        source="manual",
        source_job_id=source_job_id,
        title="后端开发实习生",
        company="青禾合成科技有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="合成岗位，仅用于本地测试。",
    )


def make_resume(confirmed_at: datetime | None = None) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
            skills=[Skill(name="Python", evidence="技能：Python")],
        ),
        preferences=JobPreferences(target_roles=["后端开发"], target_cities=["杭州"]),
        confirmed_at=confirmed_at or datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc),
    )


def make_schedule_service() -> ScheduleService:
    service = ScheduleService(MemoryScheduleRepository())
    created = datetime(2026, 12, 15, 9, 0, tzinfo=BEIJING)
    for item_id, title, start, end in (
        ("synthetic-course", "数据库课程", datetime(2026, 12, 16, 9, 0, tzinfo=BEIJING), datetime(2026, 12, 16, 10, 0, tzinfo=BEIJING)),
        ("synthetic-exam", "在线笔试", datetime(2026, 12, 16, 10, 10, tzinfo=BEIJING), datetime(2026, 12, 16, 11, 0, tzinfo=BEIJING)),
    ):
        service.create(ScheduleItem(
            item_id=item_id,
            title=title,
            kind=ScheduleKind.EXAM if "笔试" in title else ScheduleKind.COURSE,
            flexibility=ScheduleFlexibility.FIXED,
            time_range=TimeRange(start=start, end=end),
            created_at=created,
            updated_at=created,
        ))
    return service


class FakeMailRepo:
    def __init__(self, events):
        self.events = events
        self.closed = False
        self.list_calls = 0

    def list_events(self, mailbox=None, *, source_message_id=None):
        self.list_calls += 1
        return list(self.events)

    def close(self):
        self.closed = True


class AssistantApiTestBase(unittest.TestCase):
    HOST_TOKEN = "test-host-token-p6c2b"

    def setUp(self) -> None:
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=TMP_ROOT)
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.material_service = MaterialService(model=FakeMaterialModel())
        self.services = build_business_services(
            storage_backend="memory",
            material_service=self.material_service,
            approval_checkpoint_path=self.tmp / "checkpoint.db",
        )
        self.store_path = self.tmp / "assistant.db"
        self.assistant_store = AssistantStore(self.store_path)
        self.session_store = ToolSessionStore()
        self.addCleanup(self.session_store.clear)
        self.schedule_service = make_schedule_service()

    def make_client(
        self,
        responses: list[AIMessage],
        *,
        model_cls=ScriptedModel,
        store: AssistantStore | None = None,
        session_store: ToolSessionStore | None = None,
        schedule_service: ScheduleService | None = None,
        mail_factory=None,
        model_sleep: float | None = None,
    ) -> TestClient:
        session_store = session_store if session_store is not None else self.session_store
        schedule_service = schedule_service if schedule_service is not None else self.schedule_service
        model_options = {"responses": responses}
        if model_sleep is not None:
            model_options["sleep"] = model_sleep
        model = model_cls(**model_options)
        self.last_model = model
        career = build_career_tools(
            session_store=session_store,
            job_service=object(),
            matching_service=MatchingService(),
            schedule_service=schedule_service,
            material_service=self.material_service,
            application_service=self.services.applications,
            mail_event_settings_loader=(lambda: SimpleNamespace(database_path=str(self.tmp / "mail.db"), mail_account_id="primary", mail_mailbox="INBOX")),
            mail_event_repository_factory=mail_factory,
        )
        agent = ReactAgent(model=model, tools=list(career.tools), session_store=session_store)
        assistant = AssistantService(
            services=self.services,
            store=store or self.assistant_store,
            session_store=session_store,
            schedule_service=schedule_service,
            material_service=self.material_service,
            agent_factory=lambda: agent,
        )
        self.last_assistant = assistant
        app = create_app(
            services=self.services, assistant_service=assistant, host_token=self.HOST_TOKEN
        )
        self.last_app = app
        client = TestClient(app)
        client.__enter__()
        client.headers[HOST_TOKEN_HEADER] = self.HOST_TOKEN
        self.addCleanup(client.__exit__, None, None, None)
        return client

    @staticmethod
    def create_session(client: TestClient) -> str:
        response = client.post("/api/assistant/sessions", json={})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    @staticmethod
    def send(client: TestClient, session_id: str, prompt: str, request_id: str) -> list[tuple[str, dict]]:
        response = client.post(
            f"/api/assistant/sessions/{session_id}/messages",
            json={"prompt": prompt, "request_id": request_id},
        )
        assert response.status_code == 200, response.text
        return parse_sse(response.text)

    @staticmethod
    def trust(client: TestClient, session_id: str, *, job: Job | None = None, resume: ConfirmedResume | None = None) -> None:
        resume_response = client.put(
            f"/api/assistant/sessions/{session_id}/trusted-resume",
            json={"resume": (resume or make_resume()).model_dump(mode="json")},
        )
        assert resume_response.status_code == 200, resume_response.text
        job_response = client.post(
            f"/api/assistant/sessions/{session_id}/trusted-jobs",
            json={"jobs": [(job or make_job()).model_dump(mode="json")]},
        )
        assert job_response.status_code == 200, job_response.text

    @staticmethod
    def allow(client: TestClient, session_id: str, scope: str, decision: str = "allowed") -> dict:
        response = client.put(
            f"/api/assistant/sessions/{session_id}/authorizations/{scope}",
            json={"decision": decision},
        )
        assert response.status_code == 200, response.text
        return response.json()


class SessionAndStreamingTests(AssistantApiTestBase):
    def test_history_reads_local_sessions_in_one_snapshot(self):
        client = self.make_client([])
        first = self.create_session(client)
        second = self.create_session(client)
        store = self.assistant_store
        foreign = store.create_session(user_id="other")["id"]
        store.add_message(foreign, role="user", blocks=[{"type": "text", "content": "private"}])
        store.add_message(first, role="user")
        reply = store.add_message(first, role="assistant", retry_context={"prompt": "continue"})
        store.set_pending_authorization(first, "resume", reply["id"], "request-1")
        with (
            patch.object(store, "_connect", wraps=store._connect) as connect,
            patch.object(self.last_assistant, "_fetch_canonical_resume", return_value=(False, None)) as resume,
        ):
            result = client.get("/api/assistant/sessions")
            self.assertEqual(result.status_code, 200)
            connect.assert_called_once()
            resume.assert_called_once()
        sessions = result.json()
        self.assertEqual([item["id"] for item in sessions], [first, second])
        self.assertEqual([m["role"] for m in sessions[0]["messages"]], ["user", "assistant"])
        self.assertEqual(sessions[0]["pendingTurn"]["sourcePrompt"], "continue")
        self.assertIsNone(sessions[1]["pendingTurn"])
        self.assertEqual(client.get(f"/api/assistant/sessions/{first}").json(), sessions[0])
        self.assertEqual(client.get(f"/api/assistant/sessions/{foreign}").status_code, 404)

    def test_session_crud_history_refresh_restart_and_authorization_reset(self):
        client = self.make_client([
            AIMessage(content="第一轮真实回复"),
            AIMessage(content="第二轮真实回复"),
        ])
        session_id = self.create_session(client)
        renamed = client.patch(f"/api/assistant/sessions/{session_id}", json={"title": "求职主线"})
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["title"], "求职主线")
        self.trust(client, session_id)
        self.allow(client, session_id, "resume")

        first = self.send(client, session_id, "第一轮", "req-session-1")
        self.assertIn("message.completed", event_names(first))
        second = self.send(client, session_id, "第二轮", "req-session-2")
        self.assertIn("message.completed", event_names(second))
        self.assertEqual(len(first), len(self.send(client, session_id, "第一轮", "req-session-1")))

        history = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual([message["role"] for message in history["messages"]], ["user", "assistant", "user", "assistant"])
        self.assertEqual(history["authorizations"]["resume"]["status"], "authorized")
        second_session = self.create_session(client)
        self.assertEqual(client.get(f"/api/assistant/sessions/{second_session}").json()["authorizations"]["resume"]["status"], "none")

        # 新建 AssistantService 与新的 ToolSessionStore：模拟服务正常重启。
        new_store = ToolSessionStore()
        restarted_client = self.make_client([AIMessage(content="unused")], store=AssistantStore(self.store_path), session_store=new_store)
        restored = restarted_client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(len(restored["messages"]), 4)
        self.assertEqual(restored["authorizations"]["resume"]["status"], "none")
        self.assertEqual(restored["messages"][1]["blocks"][0]["content"], "第一轮真实回复")
        replay = self.send(restarted_client, session_id, "第一轮", "req-session-1")
        self.assertIn("message.completed", event_names(replay))

        deleted = restarted_client.delete(f"/api/assistant/sessions/{second_session}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(restarted_client.get(f"/api/assistant/sessions/{second_session}").status_code, 404)

    def test_real_token_deltas_tool_events_and_structured_match_result(self):
        client = self.make_client(
            [
                AIMessage(content="", tool_calls=[{"name": "match_jobs", "args": {"job_identities": ["manual:assistant-job-1"]}, "id": "call-match-1"}]),
                AIMessage(content="匹配完成，请核对岗位要求。"),
            ],
            model_cls=StreamingModel,
        )
        session_id = self.create_session(client)
        self.trust(client, session_id)
        self.allow(client, session_id, "resume")
        events = self.send(client, session_id, "请匹配这个岗位", "req-stream-1")
        names = event_names(events)
        self.assertIn("tool.started", names)
        self.assertIn("tool.completed", names)
        self.assertIn("structured.result", names)
        self.assertGreaterEqual(names.count("assistant.delta"), 2)
        self.assertNotIn("assistant.message", names)
        deltas = "".join(data["text"] for name, data in events if name == "assistant.delta")
        self.assertEqual(deltas, "匹配完成，请核对岗位要求。")
        completed = next(data for name, data in events if name == "message.completed")
        self.assertEqual(completed["message"]["status"], "complete")
        block_types = [block["type"] for block in completed["message"]["blocks"]]
        self.assertIn("tool", block_types)
        self.assertIn("job_matches", block_types)
        match_block = next(block for block in completed["message"]["blocks"] if block["type"] == "job_matches")
        self.assertEqual(match_block["items"][0]["title"], "后端开发实习生")
        self.assertTrue(match_block["items"][0]["basis"])
        self.assertTrue(match_block["items"][0]["checks"])

    def test_failure_and_retry_rechecks_current_authorization(self):
        client = self.make_client([AIMessage(content=""), AIMessage(content="重试成功")])
        session_id = self.create_session(client)
        events = self.send(client, session_id, "会失败的一轮", "req-fail-1")
        failed = next(data for name, data in events if name == "message.failed")
        message_id = failed["message"]["id"]
        self.assertEqual(failed["message"]["status"], "failed")
        retry = client.post(
            f"/api/assistant/sessions/{session_id}/messages/{message_id}/retry",
            json={"prompt": "会失败的一轮", "request_id": "req-retry-1"},
        )
        self.assertEqual(retry.status_code, 200, retry.text)
        retried = parse_sse(retry.text)
        self.assertIn("message.completed", event_names(retried))
        self.assertEqual(len(client.get(f"/api/assistant/sessions/{session_id}").json()["messages"]), 2)

    def test_cancel_busy_rejection_and_delete_during_generation(self):
        client = self.make_client([AIMessage(content="慢回复")], model_sleep=0.8)
        session_id = self.create_session(client)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.send, client, session_id, "请慢一点回答", "req-slow-1")
            deadline = monotonic() + 3.0
            while "req-slow-1" not in self.last_assistant._active_by_request and monotonic() < deadline:
                sleep(0.02)
            self.assertIn("req-slow-1", self.last_assistant._active_by_request)
            busy = client.post(
                f"/api/assistant/sessions/{session_id}/messages",
                json={"prompt": "并发消息", "request_id": "req-busy-1"},
            )
            self.assertEqual(busy.status_code, 409)
            self.assertEqual(busy.json()["detail"]["code"], "assistant_session_busy")
            cancelled = client.post(f"/api/assistant/sessions/{session_id}/requests/req-slow-1/cancel")
            self.assertEqual(cancelled.status_code, 200)
            events = future.result(timeout=10)
        self.assertIn("message.cancelled", event_names(events))
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(session["messages"][-1]["status"], "cancelled")
        repeat = client.post(f"/api/assistant/sessions/{session_id}/requests/req-slow-1/cancel")
        self.assertEqual(repeat.status_code, 200)
        self.assertFalse(repeat.json()["cancelRequested"])

        # 生成期间删除会话：取消后台任务，历史不复活。
        client2 = self.make_client([AIMessage(content="慢回复二")], model_sleep=0.8)
        session2 = self.create_session(client2)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.send, client2, session2, "慢一点", "req-slow-2")
            deadline = monotonic() + 3.0
            while "req-slow-2" not in self.last_assistant._active_by_request and monotonic() < deadline:
                sleep(0.02)
            deleted = client2.delete(f"/api/assistant/sessions/{session2}")
            self.assertEqual(deleted.status_code, 200)
            future.result(timeout=10)
        self.assertEqual(client2.get(f"/api/assistant/sessions/{session2}").status_code, 404)


class AuthorizationAndToolTests(AssistantApiTestBase):
    def test_consent_request_allow_continue_revoke_and_session_isolation(self):
        responses = [
            AIMessage(content="", tool_calls=[{"name": "match_jobs", "args": {"job_identities": ["manual:assistant-job-1"]}, "id": "call-deny-1"}]),
            AIMessage(content="需要先授权简历。"),
            AIMessage(content="", tool_calls=[{"name": "match_jobs", "args": {"job_identities": ["manual:assistant-job-1"]}, "id": "call-allow-1"}]),
            AIMessage(content="已按当前授权完成匹配。"),
            AIMessage(content="", tool_calls=[{"name": "match_jobs", "args": {"job_identities": ["manual:assistant-job-1"]}, "id": "call-revoke-1"}]),
            AIMessage(content="授权已撤销，需要重新授权。"),
        ]
        client = self.make_client(responses)
        session_id = self.create_session(client)
        self.trust(client, session_id)
        first = self.send(client, session_id, "请匹配这个岗位", "req-auth-1")
        self.assertIn("authorization.required", event_names(first))
        self.assertNotIn("structured.result", event_names(first))
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(session["authorizations"]["resume"]["status"], "pending")
        self.assertIsNotNone(session["pendingTurn"])

        allowed = self.allow(client, session_id, "resume")
        self.assertTrue(allowed["continuationAvailable"])
        continuation = client.post(
            f"/api/assistant/sessions/{session_id}/authorizations/resume/continue",
            json={"request_id": "req-auth-2"},
        )
        self.assertEqual(continuation.status_code, 200, continuation.text)
        continued = parse_sse(continuation.text)
        self.assertIn("structured.result", event_names(continued))
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertIsNone(session["pendingTurn"])
        self.assertEqual(session["authorizations"]["resume"]["status"], "authorized")

        revoked = self.allow(client, session_id, "resume", "revoked")
        self.assertEqual(revoked["authorization"]["status"], "none")
        after_revoke = self.send(client, session_id, "请再次匹配", "req-auth-3")
        self.assertIn("authorization.required", event_names(after_revoke))
        self.assertNotIn("structured.result", event_names(after_revoke))

        other_session = self.create_session(client)
        self.assertEqual(client.get(f"/api/assistant/sessions/{other_session}").json()["authorizations"]["resume"]["status"], "none")

    def test_scope_independence_material_consent_and_resume_version_invalidation(self):
        client = self.make_client([AIMessage(content="unused")])
        session_id = self.create_session(client)
        missing = client.put(f"/api/assistant/sessions/{session_id}/authorizations/resume", json={"decision": "allowed"})
        self.assertEqual(missing.status_code, 409)
        self.assertEqual(missing.json()["detail"]["code"], "confirmed_resume_required")
        for scope in ("schedule", "applications", "recruitment_emails"):
            self.assertEqual(self.allow(client, session_id, scope)["authorization"]["status"], "authorized")

        self.trust(client, session_id)
        self.allow(client, session_id, "resume")
        self.allow(client, session_id, "material_generation")
        before = client.get(f"/api/assistant/sessions/{session_id}").json()["authorizations"]
        self.assertEqual(before["resume"]["status"], "authorized")
        self.assertEqual(before["material_generation"]["status"], "authorized")
        self.assertEqual(before["schedule"]["status"], "authorized")

        changed = make_resume(datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc))
        response = client.put(
            f"/api/assistant/sessions/{session_id}/trusted-resume",
            json={"resume": changed.model_dump(mode="json")},
        )
        self.assertEqual(response.status_code, 200)
        after = client.get(f"/api/assistant/sessions/{session_id}").json()["authorizations"]
        self.assertEqual(after["resume"]["status"], "none")
        self.assertEqual(after["material_generation"]["status"], "none")
        self.assertEqual(after["schedule"]["status"], "authorized")
        self.assertEqual(after["applications"]["status"], "authorized")
        self.assertEqual(after["recruitment_emails"]["status"], "authorized")

    def test_material_generation_requires_separate_consent_and_maps_draft(self):
        responses = [
            AIMessage(content="", tool_calls=[{"name": "generate_material", "args": {"identity": "manual:assistant-job-1", "material_type": "cover_letter"}, "id": "call-mat-deny"}]),
            AIMessage(content="需要材料生成授权。"),
            AIMessage(content="", tool_calls=[{"name": "generate_material", "args": {"identity": "manual:assistant-job-1", "material_type": "cover_letter"}, "id": "call-mat-allow"}]),
            AIMessage(content="材料草稿已生成。"),
        ]
        client = self.make_client(responses)
        session_id = self.create_session(client)
        self.trust(client, session_id)
        self.allow(client, session_id, "resume")
        first = self.send(client, session_id, "帮我生成求职信草稿", "req-mat-1")
        required = next(data for name, data in first if name == "authorization.required")
        self.assertEqual(required["scope"], "material_generation")
        self.assertNotIn("structured.result", event_names(first))
        self.allow(client, session_id, "material_generation")
        continuation = client.post(
            f"/api/assistant/sessions/{session_id}/authorizations/material_generation/continue",
            json={"request_id": "req-mat-2"},
        )
        self.assertEqual(continuation.status_code, 200, continuation.text)
        events = parse_sse(continuation.text)
        structured = next(data["block"] for name, data in events if name == "structured.result")
        self.assertEqual(structured["type"], "material_draft")
        self.assertEqual(structured["materialType"], "求职信")
        self.assertIn("合成测试材料", structured["preview"])
        self.assertTrue(structured["factualBasis"])

    def test_schedule_consent_conflict_result(self):
        responses = [
            AIMessage(content="", tool_calls=[{"name": "check_schedule_conflicts", "args": {"window_start": "2026-12-16T09:00:00+08:00", "window_end": "2026-12-16T11:00:00+08:00", "buffer_minutes": 15}, "id": "call-sched-deny"}]),
            AIMessage(content="需要日程授权。"),
            AIMessage(content="", tool_calls=[{"name": "check_schedule_conflicts", "args": {"window_start": "2026-12-16T09:00:00+08:00", "window_end": "2026-12-16T11:00:00+08:00", "buffer_minutes": 15}, "id": "call-sched-allow"}]),
            AIMessage(content="已检查日程冲突。"),
        ]
        client = self.make_client(responses)
        session_id = self.create_session(client)
        first = self.send(client, session_id, "帮我检查日程冲突", "req-sched-1")
        required = next(data for name, data in first if name == "authorization.required")
        self.assertEqual(required["scope"], "schedule")
        self.allow(client, session_id, "schedule")
        continuation = client.post(
            f"/api/assistant/sessions/{session_id}/authorizations/schedule/continue",
            json={"request_id": "req-sched-2"},
        )
        self.assertEqual(continuation.status_code, 200, continuation.text)
        events = parse_sse(continuation.text)
        block = next(data["block"] for name, data in events if name == "structured.result")
        self.assertEqual(block["type"], "schedule_conflicts")
        self.assertGreaterEqual(len(block["conflicts"]), 1)
        self.assertTrue("重叠" in block["conflicts"][0]["title"] or "缓冲" in block["conflicts"][0]["title"])

    def test_applications_and_mail_events_use_independent_consent_and_map_blocks(self):
        state = self.session_store.for_session("scope-tools")
        mail_time = datetime(2026, 12, 18, 14, 0, tzinfo=BEIJING)
        mailbox = MailboxKey(account_id="primary", mailbox="INBOX")
        mail_event = JobMailEvent(
            event_id="ev-synthetic-1",
            mailbox=mailbox,
            source_message_id="<synthetic@example.invalid>",
            event_index=0,
            event_type=MailEventType.INTERVIEW,
            status=MailEventStatus.NEEDS_REVIEW,
            company="青禾合成科技有限公司",
            position="后端开发实习生",
            event_time=mail_time,
            deadline=None,
            evidence={"event_type": "面试邀请"},
            warnings=["时间待核对"],
            extracted_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
        )
        repo = FakeMailRepo([mail_event])
        mail_settings = SimpleNamespace(
            database_path="unused", mail_account_id="primary", mail_mailbox="INBOX"
        )
        career = build_career_tools(
            session_store=self.session_store,
            job_service=object(),
            matching_service=MatchingService(),
            application_service=self.services.applications,
            mail_event_settings_loader=lambda: mail_settings,
            mail_event_repository_factory=lambda settings: repo,
        )
        runtime = SimpleNamespace(config={"configurable": {SESSION_CONFIG_KEY: "scope-tools"}})
        application = self.services.applications.create(make_job("scope-job"))
        app_tool = next(tool for tool in career.tools if tool.name == "list_applications")
        mail_tool = next(tool for tool in career.tools if tool.name == "list_mail_events")

        denied_apps = app_tool.func(runtime=runtime)
        self.assertEqual(denied_apps["status"], "denied")
        denied_mail = mail_tool.func(runtime=runtime)
        self.assertEqual(denied_mail["status"], "denied")
        self.assertEqual(repo.list_calls, 0)

        state.grant_application_consent()
        apps_result = app_tool.func(runtime=runtime)
        self.assertEqual(apps_result["status"], "ok")
        self.assertEqual(apps_result["data"]["applications"][0]["application_id"], application.application_id)
        app_blocks = structured_blocks_for_tool("list_applications", apps_result, call_id="call-apps")
        self.assertEqual(app_blocks[0]["type"], "structured_result")
        self.assertEqual(app_blocks[0]["items"][0]["title"], "后端开发实习生")
        self.assertIn("本地模拟", app_blocks[0]["note"])

        from career.mail.settings import mail_source_scope

        state.grant_mail_event_consent(mail_source_scope(mail_settings))
        mail_result = mail_tool.func(runtime=runtime)
        self.assertEqual(mail_result["status"], "ok")
        self.assertEqual(repo.list_calls, 1)
        mail_blocks = structured_blocks_for_tool("list_mail_events", mail_result, call_id="call-mail")
        self.assertEqual(mail_blocks[0]["type"], "structured_result")
        self.assertIn("待核对", mail_blocks[0]["badge"])
        self.assertTrue(repo.closed)


class ApprovalApiTests(AssistantApiTestBase):
    def _prepare_approval(self, client: TestClient, session_id: str) -> tuple[str, str, str]:
        self.trust(client, session_id)
        application_response = client.post(
            "/api/applications",
            json={"job": make_job().model_dump(mode="json"), "note": "合成验收"},
        )
        self.assertEqual(application_response.status_code, 201, application_response.text)
        application_id = application_response.json()["application_id"]
        job = make_job()
        assistant = client.app.state.assistant_service
        assistant.bind_application_session(
            application_id=application_id,
            purpose="analysis",
            session_id=session_id,
            job_identity=job.identity,
            snapshot_hash=job_snapshot_hash(job),
        )
        assistant.bind_handoff_target(
            session_id,
            job.identity,
            job_snapshot_hash(job),
            is_current=lambda _identity, _hash: True,
        )
        material_response = client.post(
            "/api/materials/generate",
            json={
                "session_id": session_id,
                "application_id": application_id,
                "material_type": "cover_letter",
                "consented": True,
                "expected_resume_confirmed_at": make_resume().confirmed_at.isoformat(),
                "expected_job_snapshot_hash": job_snapshot_hash(job),
            },
        )
        self.assertEqual(material_response.status_code, 201, material_response.text)
        material_id = material_response.json()["material_id"]
        confirm_response = client.post(
            f"/api/materials/{material_id}/confirm",
            json={"acknowledged": True, "expected_revision": 0, "expected_confirmed_at": None},
        )
        self.assertEqual(confirm_response.status_code, 200, confirm_response.text)
        return application_id, material_id, material_response.json()["job_identity"]

    def test_create_dedupe_approve_receipt_repeat_and_restart(self):
        client = self.make_client([AIMessage(content="unused")])
        session_id = self.create_session(client)
        application_id, material_id, _ = self._prepare_approval(client, session_id)
        candidates = client.get("/api/approvals/candidates")
        self.assertEqual(candidates.status_code, 200)
        self.assertEqual(candidates.json()[0]["applicationId"], application_id)

        first = client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material_id},
        )
        self.assertEqual(first.status_code, 200, first.text)
        created = first.json()
        self.assertTrue(created["created"])
        task_id = created["approval"]["taskId"]
        second = client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material_id},
        )
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.json()["created"])
        self.assertEqual(second.json()["approval"]["taskId"], task_id)

        decided = client.post(f"/api/approvals/{task_id}/decision", json={"decision": "approved"})
        self.assertEqual(decided.status_code, 200, decided.text)
        payload = decided.json()
        self.assertEqual(payload["outcome"], "executed")
        self.assertEqual(payload["receipt"]["channel"], "simulated")
        submitted_at = payload["receipt"]["submitted_at"]
        repeated = client.post(f"/api/approvals/{task_id}/decision", json={"decision": "approved"})
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json()["receipt"]["submitted_at"], submitted_at)
        self.assertEqual(client.get(f"/api/applications/{application_id}").json()["status"], "submitted")

        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        approval_block = next(block for message in session["messages"] for block in message["blocks"] if block.get("type") == "approval")
        self.assertEqual(approval_block["approvalKey"], task_id)
        self.assertEqual(approval_block["status"], "approved")
        self.assertEqual(approval_block["taskStage"], "executed")
        self.assertEqual(approval_block["receiptChannel"], "simulated")

        restarted = self.make_client([AIMessage(content="unused")], store=AssistantStore(self.store_path), session_store=ToolSessionStore())
        restored_session = restarted.get(f"/api/assistant/sessions/{session_id}").json()
        restored_block = next(block for message in restored_session["messages"] for block in message["blocks"] if block.get("type") == "approval")
        self.assertEqual(restored_block["status"], "approved")
        again = restarted.post(f"/api/approvals/{task_id}/decision", json={"decision": "approved"})
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["receipt"]["submitted_at"], submitted_at)

    def test_reject_ends_task_without_submitting(self):
        client = self.make_client([AIMessage(content="unused")])
        session_id = self.create_session(client)
        application_id, material_id, _ = self._prepare_approval(client, session_id)
        created = client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material_id},
        ).json()
        task_id = created["approval"]["taskId"]
        rejected = client.post(f"/api/approvals/{task_id}/decision", json={"decision": "rejected"})
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["outcome"], "rejected")
        self.assertIsNone(rejected.json()["receipt"])
        self.assertEqual(client.get(f"/api/applications/{application_id}").json()["status"], "draft")
        reapprove = client.post(f"/api/approvals/{task_id}/decision", json={"decision": "approved"})
        self.assertEqual(reapprove.status_code, 200)
        self.assertEqual(reapprove.json()["outcome"], "rejected")

    def test_concurrent_same_approval_creates_one_task_and_one_message(self):
        client = self.make_client([AIMessage(content="unused")])
        session_id = self.create_session(client)
        application_id, material_id, _ = self._prepare_approval(client, session_id)
        workers = 5
        barrier = threading.Barrier(workers)

        def post_once(_index: int):
            barrier.wait(timeout=5)
            return client.post(
                f"/api/assistant/sessions/{session_id}/approvals",
                json={"application_id": application_id, "material_id": material_id},
            )

        with ThreadPoolExecutor(max_workers=workers) as executor:
            responses = list(executor.map(post_once, range(workers)))
        for response in responses:
            self.assertEqual(response.status_code, 200, response.text)
        task_ids = {response.json()["approval"]["taskId"] for response in responses}
        self.assertEqual(len(task_ids), 1)
        self.assertEqual(sum(1 for response in responses if response.json()["created"]), 1)

        views = self.services.approvals.list_task_views(application_id=application_id, limit=100)
        self.assertEqual(len(views), 1)
        self.assertEqual(len([view for view in views if view.run.awaiting_approval]), 1)
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        approval_blocks = [
            block
            for message in session["messages"]
            for block in message["blocks"]
            if block.get("type") == "approval"
        ]
        self.assertEqual(len(approval_blocks), 1)
        self.assertEqual(approval_blocks[0]["executionStatus"], "awaiting_decision")
        self.assertFalse(approval_blocks[0]["receiptValid"])
        self.assertEqual(approval_blocks[0]["status"], "pending")

    def test_reject_allows_new_task_and_material_revision_is_not_reused(self):
        client = self.make_client([AIMessage(content="unused")])
        session_id = self.create_session(client)
        application_id, material_id, _ = self._prepare_approval(client, session_id)
        first = client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material_id},
        ).json()
        first_id = first["approval"]["taskId"]
        self.assertTrue(first["created"])
        rejected = client.post(f"/api/approvals/{first_id}/decision", json={"decision": "rejected"})
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["outcome"], "rejected")

        # 明确拒绝后重新申请是合法的新审批，必须新建任务而不是复用已拒绝任务。
        second = client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material_id},
        ).json()
        self.assertTrue(second["created"])
        self.assertNotEqual(second["approval"]["taskId"], first_id)
        self.assertEqual(second["approval"]["executionStatus"], "awaiting_decision")

        # 同一 material_id 修改并重新确认会改变 revision/指纹：旧待审批任务不能复用。
        stored = self.services.materials.get(material_id)
        changed = self.services.materials.update_draft(
            material_id,
            stored.draft.content + "感谢您的审阅。",
            resume=make_resume(),
            expected_revision=stored.revision,
            expected_confirmed_at=(
                stored.confirmed.confirmed_at if stored.confirmed is not None else None
            ),
        )
        self.assertIsNone(changed.confirmed)
        self.assertGreater(changed.revision, stored.revision)
        confirmed = self.services.materials.confirm(
            material_id,
            acknowledged=True,
            expected_revision=changed.revision,
            expected_confirmed_at=None,
        )
        self.assertIsNotNone(confirmed.confirmed)
        third = client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material_id},
        ).json()
        self.assertTrue(third["created"])
        self.assertNotEqual(third["approval"]["taskId"], second["approval"]["taskId"])
        self.assertNotEqual(third["approval"]["materialVersion"], second["approval"]["materialVersion"])
        old_view = self.services.approvals.get_task_view(second["approval"]["taskId"])
        self.assertTrue(old_view.stale_reason)

    def _make_view(self, *, task_id, decision, stage, outcome=None, receipt=None, invalid_reason="", checkpoint_error="", pending_nodes=(), stale_reason=""):
        now = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
        task = ApprovalTask(
            task_id=task_id,
            application_id="missing-app-for-state-test",
            material_id="missing-material-for-state-test",
            material_version=2,
            material_fingerprint="a" * 64,
            action="submit_application",
        )
        record = ApprovalTaskRecord(
            task=task,
            decision=decision,
            created_at=now,
            decided_at=now if decision else None,
        )
        run = WorkflowRun(
            task_id=task_id,
            stage=stage,
            outcome=outcome,
            receipt=receipt,
            invalid_reason=invalid_reason,
            checkpoint_error=checkpoint_error,
            pending_nodes=pending_nodes,
        )
        return SimpleNamespace(record=record, run=run, stale_reason=stale_reason)

    def _assert_block_state(self, view, expected_status, expected_execution, receipt_valid=False):
        block = self.last_assistant._apply_approval_view(
            {"id": "state-block", "type": "approval", "approvalKey": view.record.task.task_id}, view
        )
        self.assertEqual(block["status"], expected_status)
        self.assertEqual(block["executionStatus"], expected_execution)
        self.assertEqual(block["receiptValid"], receipt_valid)
        return block

    def test_approval_decision_and_execution_states_are_distinct(self):
        client = self.make_client([AIMessage(content="unused")])
        self._assert_block_state(
            self._make_view(
                task_id="state-awaiting", decision=None, stage=RunStage.AWAITING_APPROVAL,
                outcome=WorkflowOutcome.AWAITING_APPROVAL, pending_nodes=("await_decision",),
            ),
            "pending", "awaiting_decision",
        )
        self._assert_block_state(
            self._make_view(
                task_id="state-resumable", decision=ApprovalDecision.APPROVED, stage=RunStage.RESUMABLE,
                outcome=WorkflowOutcome.INTERRUPTED, pending_nodes=("execute",),
            ),
            "approved", "resumable",
        )
        approved_not_executed = self._assert_block_state(
            self._make_view(
                task_id="state-approved", decision=ApprovalDecision.APPROVED, stage=RunStage.FINISHED,
            ),
            "approved", "approved_not_executed",
        )
        self.assertNotIn("receiptChannel", approved_not_executed)
        self.assertNotIn("模拟投递已执行", approved_not_executed.get("resultNote", ""))
        invalid = self._assert_block_state(
            self._make_view(
                task_id="state-invalid", decision=None, stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.INVALID, invalid_reason="材料版本已变化",
            ),
            "pending", "invalid",
        )
        self.assertIn("材料版本已变化", invalid["resultNote"])
        self._assert_block_state(
            self._make_view(
                task_id="state-unknown", decision=None, stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.UNKNOWN, invalid_reason="任务状态无法归因",
            ),
            "pending", "unknown",
        )
        self._assert_block_state(
            self._make_view(
                task_id="state-rejected", decision=ApprovalDecision.REJECTED, stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.REJECTED,
            ),
            "rejected", "rejected",
        )
        now = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
        receipt = SimulatedReceipt(
            task_id="state-executed",
            application_id="missing-app-for-state-test",
            material_id="missing-material-for-state-test",
            material_version=2,
            material_fingerprint="a" * 64,
            channel="simulated",
            submitted_at=now,
            message="已记录本地模拟投递回执。",
        )
        executed = self._assert_block_state(
            self._make_view(
                task_id="state-executed", decision=ApprovalDecision.APPROVED, stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.EXECUTED, receipt=receipt,
            ),
            "approved", "executed", receipt_valid=True,
        )
        self.assertEqual(executed["receiptChannel"], "simulated")

    def test_refresh_failure_or_missing_task_discredits_stale_success_card(self):
        client = self.make_client([AIMessage(content="unused")])
        stale = {
            "id": "approval-stale",
            "type": "approval",
            "approvalKey": "task-stale",
            "jobTitle": "合成岗位",
            "company": "青禾合成科技有限公司",
            "location": "杭州",
            "materialVersion": "v1 · 求职信",
            "status": "approved",
            "taskStage": "executed",
            "executionStatus": "executed",
            "receiptValid": True,
            "receiptChannel": "simulated",
            "receiptSubmittedAt": "2026-12-22T08:00:00Z",
            "receiptMessage": "旧的成功回执",
            "resultNote": "已记录本地模拟投递回执。",
            "canResume": True,
        }
        with patch.object(self.services.approvals, "get_task_view", side_effect=RuntimeError("db down")):
            failed = self.last_assistant._refresh_approval_block(dict(stale))
        self.assertEqual(failed["executionStatus"], "unavailable")
        self.assertFalse(failed["executionStatus"] == "executed")
        self.assertFalse(failed["receiptValid"])
        self.assertFalse(failed["canResume"])
        for key in ("receiptChannel", "receiptSubmittedAt", "receiptMessage"):
            self.assertNotIn(key, failed)
        self.assertIn("无法确认", failed["resultNote"])
        with patch.object(self.services.approvals, "get_task_view", return_value=None):
            missing = self.last_assistant._refresh_approval_block(dict(stale))
        self.assertEqual(missing["executionStatus"], "missing")
        self.assertFalse(missing["receiptValid"])
        self.assertNotIn("receiptChannel", missing)
        self.assertNotIn("旧的成功回执", missing.get("resultNote", ""))


class TrustedContextBoundaryTests(AssistantApiTestBase):
    def test_trusted_context_endpoints_require_host_token(self):
        client = self.make_client([AIMessage(content="unused")])
        session_id = self.create_session(client)
        saved = client.headers.pop(HOST_TOKEN_HEADER)
        try:
            missing = client.put(
                f"/api/assistant/sessions/{session_id}/trusted-resume",
                json={"resume": make_resume().model_dump(mode="json")},
            )
            self.assertEqual(missing.status_code, 403, missing.text)
            self.assertEqual(missing.json()["detail"]["code"], "trusted_host_required")
            wrong = client.post(
                f"/api/assistant/sessions/{session_id}/trusted-jobs",
                json={"jobs": [make_job().model_dump(mode="json")]},
                headers={HOST_TOKEN_HEADER: "wrong-token"},
            )
            self.assertEqual(wrong.status_code, 403, wrong.text)
            self.assertEqual(wrong.json()["detail"]["code"], "trusted_host_required")
        finally:
            client.headers[HOST_TOKEN_HEADER] = saved
        saved_token = self.last_app.state.trusted_host_token
        try:
            self.last_app.state.trusted_host_token = ""
            disabled = client.put(
                f"/api/assistant/sessions/{session_id}/trusted-resume",
                json={"resume": make_resume().model_dump(mode="json")},
            )
            self.assertEqual(disabled.status_code, 403, disabled.text)
            self.assertEqual(disabled.json()["detail"]["code"], "trusted_host_required")
        finally:
            self.last_app.state.trusted_host_token = saved_token
        self.trust(client, session_id)

    def test_trusted_resume_rejects_naive_confirmed_at(self):
        client = self.make_client([AIMessage(content="unused")])
        session_id = self.create_session(client)
        naive_resume = make_resume().model_copy(
            update={"confirmed_at": datetime(2026, 12, 21, 8, 0, 0)}
        )
        rejected = client.put(
            f"/api/assistant/sessions/{session_id}/trusted-resume",
            json={"resume": naive_resume.model_dump(mode="json")},
        )
        self.assertEqual(rejected.status_code, 422, rejected.text)

    @staticmethod
    def _wait_active(assistant, request_id: str) -> None:
        deadline = monotonic() + 3.0
        while request_id not in assistant._active_by_request and monotonic() < deadline:
            sleep(0.02)
        if request_id not in assistant._active_by_request:
            raise AssertionError("request did not start in time")

    def test_resume_and_job_replacement_abort_inflight_run(self):
        client = self.make_client([AIMessage(content="慢回复")], model_sleep=0.5)
        session_id = self.create_session(client)
        self.trust(client, session_id)
        self.allow(client, session_id, "resume")
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.send, client, session_id, "慢问题", "req-ctx-1")
            self._wait_active(self.last_assistant, "req-ctx-1")
            changed = make_resume(datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc))
            response = client.put(
                f"/api/assistant/sessions/{session_id}/trusted-resume",
                json={"resume": changed.model_dump(mode="json")},
            )
            self.assertEqual(response.status_code, 200, response.text)
            events = future.result(timeout=10)
        names = event_names(events)
        self.assertIn("message.failed", names)
        self.assertNotIn("message.completed", names)
        failed = next(data for name, data in events if name == "message.failed")
        self.assertEqual(failed["error"]["code"], "authorization_changed")
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(session["authorizations"]["resume"]["status"], "none")
        self.assertEqual(session["messages"][-1]["status"], "failed")

        client2 = self.make_client([AIMessage(content="慢回复二")], model_sleep=0.5)
        session2 = self.create_session(client2)
        self.trust(client2, session2)
        changed_job = make_job().model_copy(update={"title": "更新后的合成岗位"})
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.send, client2, session2, "慢问题二", "req-ctx-2")
            self._wait_active(self.last_assistant, "req-ctx-2")
            response = client2.post(
                f"/api/assistant/sessions/{session2}/trusted-jobs",
                json={"jobs": [changed_job.model_dump(mode="json")]},
            )
            self.assertEqual(response.status_code, 200, response.text)
            events2 = future.result(timeout=10)
        self.assertIn("message.failed", event_names(events2))
        self.assertNotIn("message.completed", event_names(events2))
        self.assertEqual(next(data for name, data in events2 if name == "message.failed")["error"]["code"], "authorization_changed")


class RequestIdentityTests(AssistantApiTestBase):
    def test_request_id_is_bound_to_session_kind_and_content(self):
        client = self.make_client([
            AIMessage(content="第一轮回答"),
            AIMessage(content="重试成功"),
            AIMessage(content="第三轮回答"),
        ])
        session_id = self.create_session(client)
        other = self.create_session(client)
        self.send(client, session_id, "原问题", "req-bind-1")
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        assistant_id = session["messages"][-1]["id"]

        different_prompt = client.post(
            f"/api/assistant/sessions/{session_id}/messages",
            json={"prompt": "不同内容", "request_id": "req-bind-1"},
        )
        self.assertEqual(different_prompt.status_code, 409, different_prompt.text)
        self.assertEqual(different_prompt.json()["detail"]["code"], "assistant_request_conflict")

        other_session = client.post(
            f"/api/assistant/sessions/{other}/messages",
            json={"prompt": "原问题", "request_id": "req-bind-1"},
        )
        self.assertEqual(other_session.status_code, 409, other_session.text)

        as_retry = client.post(
            f"/api/assistant/sessions/{session_id}/messages/{assistant_id}/retry",
            json={"prompt": "原问题", "request_id": "req-bind-1"},
        )
        self.assertEqual(as_retry.status_code, 409, as_retry.text)
        self.assertEqual(as_retry.json()["detail"]["code"], "assistant_request_conflict")

        as_continue = client.post(
            f"/api/assistant/sessions/{session_id}/authorizations/resume/continue",
            json={"request_id": "req-bind-1"},
        )
        self.assertEqual(as_continue.status_code, 409, as_continue.text)
        self.assertEqual(as_continue.json()["detail"]["code"], "assistant_request_conflict")

    def test_retry_request_id_is_bound_to_target_message(self):
        client = self.make_client([
            AIMessage(content=""),
            AIMessage(content=""),
            AIMessage(content="重试成功"),
        ])
        session_id = self.create_session(client)
        first = self.send(client, session_id, "同样的问题", "req-retry-fail-1")
        first_message_id = next(data for name, data in first if name == "message.failed")["message"]["id"]
        second = self.send(client, session_id, "同样的问题", "req-retry-fail-2")
        second_message_id = next(data for name, data in second if name == "message.failed")["message"]["id"]
        retried = client.post(
            f"/api/assistant/sessions/{session_id}/messages/{first_message_id}/retry",
            json={"prompt": "同样的问题", "request_id": "req-retry-ok"},
        )
        self.assertEqual(retried.status_code, 200, retried.text)
        self.assertIn("message.completed", event_names(parse_sse(retried.text)))
        reuse = client.post(
            f"/api/assistant/sessions/{session_id}/messages/{second_message_id}/retry",
            json={"prompt": "同样的问题", "request_id": "req-retry-ok"},
        )
        self.assertEqual(reuse.status_code, 409, reuse.text)
        self.assertEqual(reuse.json()["detail"]["code"], "assistant_request_conflict")


class AuthHistoryFilteringTests(AssistantApiTestBase):
    def test_revoked_or_restart_cleared_authorization_excludes_old_answer_from_model_history(self):
        client = self.make_client(
            [
                AIMessage(content="敏感结论-hidden-answer"),
                AIMessage(content="第二轮授权内回答"),
                AIMessage(content="第三轮撤销后回答"),
            ],
            model_cls=RecordingModel,
        )
        session_id = self.create_session(client)
        self.trust(client, session_id)
        self.allow(client, session_id, "resume")
        self.send(client, session_id, "第一问", "req-hist-1")
        self.send(client, session_id, "第二问", "req-hist-2")
        self.assertIn("敏感结论-hidden-answer", "\n".join(self.last_model.seen[1]))
        self.allow(client, session_id, "resume", "revoked")
        self.send(client, session_id, "第三问", "req-hist-3")
        third_context = "\n".join(self.last_model.seen[2])
        self.assertNotIn("敏感结论-hidden-answer", third_context)
        self.assertNotIn("第二轮授权内回答", third_context)

        restarted = self.make_client(
            [AIMessage(content="重启后回答")],
            model_cls=RecordingModel,
            store=AssistantStore(self.store_path),
            session_store=ToolSessionStore(),
        )
        self.send(restarted, session_id, "第四问", "req-hist-4")
        restarted_context = "\n".join(self.last_model.seen[0])
        self.assertNotIn("敏感结论-hidden-answer", restarted_context)
        self.assertNotIn("第二轮授权内回答", restarted_context)
        # 撤销后发起、当时已无任何授权的轮次是安全的普通问答，重启后仍可作为上下文。
        self.assertIn("第三轮撤销后回答", restarted_context)

    def test_revocation_during_generation_prevents_further_tool_use(self):
        client = self.make_client(
            [
                AIMessage(content="", tool_calls=[{"name": "match_jobs", "args": {"job_identities": ["manual:assistant-job-1"]}, "id": "call-mid-revoke"}]),
                AIMessage(content="不应完成的回答"),
            ],
            model_sleep=0.5,
        )
        # 不使用工具脚本时，仅验证撤销会使慢模型中的运行立即以授权变化失败。
        session_id = self.create_session(client)
        self.trust(client, session_id)
        self.allow(client, session_id, "resume")
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.send, client, session_id, "请调用工具", "req-mid-revoke")
            deadline = monotonic() + 3.0
            while "req-mid-revoke" not in self.last_assistant._active_by_request and monotonic() < deadline:
                sleep(0.02)
            self.allow(client, session_id, "resume", "revoked")
            events = future.result(timeout=10)
        names = event_names(events)
        self.assertIn("message.failed", names)
        self.assertNotIn("message.completed", names)
        self.assertNotIn("structured.result", names)
        self.assertEqual(
            next(data for name, data in events if name == "message.failed")["error"]["code"],
            "authorization_changed",
        )


class MailSourceIsolationTests(AssistantApiTestBase):
    @staticmethod
    def _mail_settings(root: Path, *, account: str, mailbox: str, host: str):
        return SimpleNamespace(
            database_path=str(root / f"{account}-{mailbox}.db"),
            mail_account_id=account,
            mail_mailbox=mailbox,
            mail_imap_host=host,
            mail_imap_port=993,
            mail_username=f"{account}@synthetic.invalid",
            mail_password="synthetic-password",
        )

    def test_switching_mail_source_invalidates_authorization_history_and_inflight_scope(self):
        settings_a = self._mail_settings(
            self.tmp, account="primary", mailbox="INBOX", host="imap.a.invalid"
        )
        settings_b = self._mail_settings(
            self.tmp, account="secondary", mailbox="INBOX", host="imap.b.invalid"
        )
        client = self.make_client(
            [
                AIMessage(content="旧邮箱授权下的敏感回答-mail-secret"),
                AIMessage(content="切换后回答"),
            ],
            model_cls=RecordingModel,
        )
        assistant = self.last_assistant
        assistant.mail_event_settings_loader = lambda: settings_a
        session_id = self.create_session(client)
        self.allow(client, session_id, "recruitment_emails")
        self.assertEqual(
            client.get(f"/api/assistant/sessions/{session_id}").json()["authorizations"]["recruitment_emails"]["status"],
            "authorized",
        )
        state = assistant.session_store.for_session(session_id)
        self.assertTrue(state.mail_event_consent_for_external_model)
        self.send(client, session_id, "第一问", "req-mail-1")

        # 切换邮箱来源后立即失效旧授权、历史与上下文版本。
        assistant.mail_event_settings_loader = lambda: settings_b
        invalidated = assistant.invalidate_mail_source()
        self.assertGreaterEqual(invalidated, 1)
        self.assertFalse(state.mail_event_consent_for_external_model)
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(session["authorizations"]["recruitment_emails"]["status"], "none")

        # 新来源下的提问不把旧邮箱授权期间的回答带入模型上下文。
        self.send(client, session_id, "第二问", "req-mail-2")
        second_context = "\n".join(self.last_model.seen[1])
        self.assertNotIn("mail-secret", second_context)

        # 新来源重新授权前，邮件事件工具仍被拒绝。
        self.allow(client, session_id, "recruitment_emails")
        self.assertEqual(
            client.get(f"/api/assistant/sessions/{session_id}").json()["authorizations"]["recruitment_emails"]["status"],
            "authorized",
        )

    def test_switching_mail_source_stops_inflight_run_at_next_boundary(self):
        settings_a = self._mail_settings(
            self.tmp, account="primary", mailbox="INBOX", host="imap.a.invalid"
        )
        settings_b = self._mail_settings(
            self.tmp, account="primary", mailbox="Archive", host="imap.a.invalid"
        )
        client = self.make_client([AIMessage(content="不应完成"), AIMessage(content="未使用")], model_sleep=0.5)
        assistant = self.last_assistant
        assistant.mail_event_settings_loader = lambda: settings_a
        session_id = self.create_session(client)
        self.allow(client, session_id, "recruitment_emails")
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.send, client, session_id, "请分析邮箱", "req-mail-inflight")
            deadline = monotonic() + 3.0
            while (
                "req-mail-inflight" not in assistant._active_by_request
                and monotonic() < deadline
            ):
                sleep(0.02)
            assistant.mail_event_settings_loader = lambda: settings_b
            assistant.invalidate_mail_source()
            events = future.result(timeout=10)
        names = event_names(events)
        self.assertIn("message.failed", names)
        self.assertNotIn("message.completed", names)
        self.assertEqual(
            next(data for name, data in events if name == "message.failed")["error"]["code"],
            "authorization_changed",
        )


class ShutdownLifecycleTests(AssistantApiTestBase):
    def test_session_stays_busy_until_cancelled_worker_thread_exits(self):
        started = threading.Event()
        gate = threading.Event()
        client = self.make_client(
            [AIMessage(content="被丢弃的慢回复"), AIMessage(content="第二轮完成")],
            model_cls=GatedModel,
        )
        self.last_model.started = started
        self.last_model.gate = gate
        session_id = self.create_session(client)
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(self.send, client, session_id, "第一问", "req-stop-busy")
                self.assertTrue(started.wait(timeout=5))
                cancelled = client.post(
                    f"/api/assistant/sessions/{session_id}/requests/req-stop-busy/cancel"
                )
                self.assertEqual(cancelled.status_code, 200)
                self.assertEqual(cancelled.json()["status"], "cancelling")
                self.assertTrue(cancelled.json()["cancelRequested"])
                events = future.result(timeout=5)
            self.assertIn("message.cancelled", event_names(events))
            # SSE 已收束（前端可见终态），但被卡住的 worker 线程尚未退出 -> 仍必须 busy。
            self.assertIn(session_id, self.last_assistant._active_by_session)
            self.assertEqual(self.last_assistant._active_by_session[session_id].request_id, "req-stop-busy")
            blocked = client.post(
                f"/api/assistant/sessions/{session_id}/messages",
                json={"prompt": "第二轮问题", "request_id": "req-after-stop"},
            )
            self.assertEqual(blocked.status_code, 409, blocked.text)
            self.assertEqual(blocked.json()["detail"]["code"], "assistant_session_busy")
            gate.set()
            deadline = monotonic() + 3.0
            while (
                session_id in self.last_assistant._active_by_session
                and monotonic() < deadline
            ):
                sleep(0.02)
            self.assertNotIn(session_id, self.last_assistant._active_by_session)
            second = self.send(client, session_id, "第二轮问题", "req-after-stop")
            self.assertIn("message.completed", event_names(second))
        finally:
            gate.set()

    def test_shutdown_terminates_visible_state_and_clears_active_maps(self):
        async def scenario():
            model = ScriptedModel(responses=[AIMessage(content="慢回复")], sleep=0.5)
            career = build_career_tools(
                session_store=self.session_store,
                job_service=object(),
                matching_service=MatchingService(),
                schedule_service=self.schedule_service,
                material_service=self.material_service,
                application_service=self.services.applications,
            )
            agent = ReactAgent(model=model, tools=list(career.tools), session_store=self.session_store)
            assistant = AssistantService(
                services=self.services,
                store=self.assistant_store,
                session_store=self.session_store,
                schedule_service=self.schedule_service,
                material_service=self.material_service,
                agent_factory=lambda: agent,
            )
            session = assistant.create_session()
            session_id = session["id"]
            await assistant.prepare_message(session_id, "慢一点", "req-shutdown-1")
            await asyncio.sleep(0.05)
            self.assertIn("req-shutdown-1", assistant._active_by_request)
            await assistant.shutdown(grace_seconds=0.2)
            self.assertEqual(assistant._active_by_request, {})
            self.assertEqual(assistant._active_by_session, {})
            request = assistant.store.get_request("req-shutdown-1")
            self.assertIn(request["status"], ("cancelled", "failed"))
            message = assistant.store.get_message(request["assistant_message_id"])
            self.assertIn(message["status"], ("cancelled", "failed"))
            self.assertNotEqual(message["status"], "generating")
            self.assertTrue(
                any(event["type"] in ("message.cancelled", "message.failed") for event in assistant.store.list_request_events("req-shutdown-1"))
            )

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
