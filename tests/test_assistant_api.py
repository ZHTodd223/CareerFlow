"""P6-C2B 助手真实接口回归：会话、SSE、授权、工具与审批（离线替身模型）。"""
from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from agent.react_agent import ReactAgent
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
from career.api.app import create_app
from career.assistant.mapping import structured_blocks_for_tool
from career.assistant.service import AssistantService
from career.assistant.store import AssistantStore
from career.business_services import build_business_services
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

ROOT = Path(__file__).resolve().parent.parent
TMP_ROOT = ROOT / ".runtime" / "tmp"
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
        app = create_app(services=self.services, assistant_service=assistant)
        client = TestClient(app)
        client.__enter__()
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
        career = build_career_tools(
            session_store=self.session_store,
            job_service=object(),
            matching_service=MatchingService(),
            application_service=self.services.applications,
            mail_event_settings_loader=lambda: SimpleNamespace(database_path="unused", mail_account_id="primary", mail_mailbox="INBOX"),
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

        state.grant_mail_event_consent()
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
        material_response = client.post(
            "/api/materials/generate",
            json={"session_id": session_id, "application_id": application_id, "material_type": "cover_letter", "consented": True},
        )
        self.assertEqual(material_response.status_code, 201, material_response.text)
        material_id = material_response.json()["material_id"]
        confirm_response = client.post(f"/api/materials/{material_id}/confirm", json={"acknowledged": True})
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


if __name__ == "__main__":
    unittest.main()
