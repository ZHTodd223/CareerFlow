"""P6-C3「我的简历」真实接口、持久化版本与助手可信简历联动回归。"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from pypdf import PdfWriter

from agent.react_agent import ReactAgent
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
from career.api.app import create_app
from career.api.trusted_inputs import HOST_TOKEN_HEADER, ToolSessionMaterialContextProvider
from career.assistant.service import AssistantService
from career.assistant.store import AssistantStore
from career.business_services import build_business_services
from career.jobs.models import Job, RecruitType
from career.matching.service import MatchingService
from career.resume.service import (
    MAX_RESUME_BYTES,
    ResumeConflictError,
    ResumePersistenceError,
    ResumeService,
)
from career.resume.store import ResumeStore
from career.resume.workspace import ResumeWorkspaceService
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ProjectExperience,
    ResumeExtraction,
    ResumeProfile,
    Skill,
)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
TMP_ROOT = TEST_TMP_ROOT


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
    return [name for name, _event in events]


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


class GatedModel(ScriptedModel):
    gate: Any = None
    started: Any = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.started is not None:
            self.started.set()
        if self.gate is not None:
            self.gate.wait(timeout=10)
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class CountingModel(ScriptedModel):
    calls: int = 0

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class FakeResumeModel:
    """受控结构化模型替身：不访问外部服务，记录调用次数并返回逐字证据。"""

    def __init__(self) -> None:
        self.calls = 0
        self.fail_next = False
        self.delay = 0.0
        self.messages: list[Any] = []

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        self.messages = list(messages)
        if self.delay:
            sleep(self.delay)
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("synthetic model unavailable")
        text = str(messages[-1].content)
        return build_extraction(text)


def build_extraction(cleaned_text: str) -> ResumeExtraction:
    lines = cleaned_text.splitlines()
    line = next(item for item in lines if item.startswith("意向岗位："))
    return ResumeExtraction(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence=next(item for item in lines if item == "林知夏")),
            school=EvidenceFact(
                value="青禾理工大学", evidence=next(item for item in lines if item.startswith("青禾理工大学"))
            ),
            major=EvidenceFact(
                value="计算机科学与技术", evidence=next(item for item in lines if item.startswith("计算机科学与技术")),
            ),
            grade=EvidenceFact(
                value="大三", evidence=next(item for item in lines if item.startswith("计算机科学与技术")),
            ),
            work_experience_years=EvidenceFact(),
            skills=[
                Skill(name="Python", evidence=next(item for item in lines if item.startswith("Python "))),
                Skill(name="SQL", evidence=next(item for item in lines if item.startswith("Python "))),
                Skill(name="Git", evidence=next(item for item in lines if item.startswith("Python "))),
                Skill(name="Linux", evidence=next(item for item in lines if item.startswith("Python "))),
            ],
            projects=[
                ProjectExperience(
                    name="课程问答助手",
                    description="为课程资料实现检索问答原型，负责文本清洗与检索测试，使用 Git 管理代码。",
                    tech_stack=["Python", "LangChain", "Chroma", "Streamlit"],
                    evidence="\n".join(lines[11:14]),
                ),
                ProjectExperience(
                    name="实验数据整理脚本",
                    description="编写课程实验数据整理脚本，将 CSV 文件中的重复记录合并后写入 SQLite。",
                    tech_stack=["Python", "SQL", "Linux"],
                    evidence="\n".join(lines[14:17]),
                ),
            ],
        ),
        preferences=JobPreferences(
            target_roles=["AI 应用开发实习生"],
            target_cities=["杭州", "上海"],
            availability="2027年7月",
            evidence={
                "target_roles": line,
                "target_cities": line,
                "availability": line,
            },
        ),
    )


def make_job(source_job_id: str = "resume-job-1") -> Job:
    return Job(
        source="manual",
        source_job_id=source_job_id,
        title="AI 应用开发实习生",
        company="青禾合成科技有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="合成岗位，仅用于 P6-C3 简历可信上下文测试。",
    )


def make_other_resume() -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="周予安", evidence="周予安"),
            skills=[Skill(name="React", evidence="React")],
        ),
        preferences=JobPreferences(target_roles=["前端开发实习生"], target_cities=["成都"]),
        confirmed_at=datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc),
    )


def merged_two_page_pdf() -> bytes:
    writer = PdfWriter()
    fixture = FIXTURES / "synthetic_resume_a.pdf"
    writer.append(str(fixture))
    writer.append(str(fixture))
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def same_content_different_source_pdf() -> bytes:
    """文本完全相同但 PDF 字节/元数据不同，用于验证确认快照以源文件区分版本。"""
    writer = PdfWriter()
    writer.append(str(FIXTURES / "synthetic_resume_a.pdf"))
    writer.add_metadata({"/Title": "Synthetic resume copy for source identity"})
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


class ResumeApiTestBase(unittest.TestCase):
    HOST_TOKEN = "test-host-token-p6c3"

    def setUp(self) -> None:
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=TMP_ROOT)
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.services = build_business_services(
            storage_backend="memory",
            approval_checkpoint_path=self.tmp / "checkpoint.db",
        )
        self.fake_model = FakeResumeModel()
        self.resume_service = ResumeService(model=self.fake_model)
        self.resume_store_path = self.tmp / "resume.db"
        self.resume_store = ResumeStore(self.resume_store_path)
        self.workspace = self.make_workspace(self.resume_store)
        self.assistant_store_path = self.tmp / "assistant.db"
        self.assistant_store = AssistantStore(self.assistant_store_path)
        self.session_store = ToolSessionStore()
        self.addCleanup(self.session_store.clear)
        self.client: TestClient | None = None
        self.last_assistant: AssistantService | None = None
        self.last_model: Any = None
        self.last_app = None

    def make_workspace(self, store: ResumeStore) -> ResumeWorkspaceService:
        return ResumeWorkspaceService(store, resume_service=self.resume_service)

    def make_client(
        self,
        responses: list[AIMessage] | None = None,
        *,
        model_cls=ScriptedModel,
        model_sleep: float | None = None,
        assistant_store: AssistantStore | None = None,
        session_store: ToolSessionStore | None = None,
        resume_store: ResumeStore | None = None,
        workspace: ResumeWorkspaceService | None = None,
    ) -> TestClient:
        responses = responses if responses is not None else [AIMessage(content="unused")]
        session_store = session_store if session_store is not None else self.session_store
        resume_store = resume_store if resume_store is not None else self.resume_store
        workspace = workspace if workspace is not None else self.workspace
        assistant_store = assistant_store if assistant_store is not None else self.assistant_store
        model_options: dict[str, Any] = {"responses": responses}
        if model_sleep is not None:
            model_options["sleep"] = model_sleep
        model = model_cls(**model_options)
        self.last_model = model
        career = build_career_tools(
            session_store=session_store,
            job_service=object(),
            matching_service=MatchingService(),
            application_service=self.services.applications,
        )
        agent = ReactAgent(model=model, tools=list(career.tools), session_store=session_store)
        assistant = AssistantService(
            services=self.services,
            store=assistant_store,
            session_store=session_store,
            agent_factory=lambda: agent,
            confirmed_resume_provider=resume_store.get_active_confirmed,
        )
        self.last_assistant = assistant
        provider = ToolSessionMaterialContextProvider(
            session_store, confirmed_resume_provider=resume_store.get_active_confirmed
        )
        app = create_app(
            services=self.services,
            assistant_service=assistant,
            host_token=self.HOST_TOKEN,
            resume_workspace=workspace,
            trusted_material_provider=provider,
        )
        self.last_app = app
        client = TestClient(app)
        client.__enter__()
        client.headers[HOST_TOKEN_HEADER] = self.HOST_TOKEN
        self.addCleanup(client.__exit__, None, None, None)
        self.client = client
        return client

    @staticmethod
    def upload(client: TestClient, data: bytes | None = None, filename: str = "synthetic_resume.pdf"):
        if data is None:
            data = (FIXTURES / "synthetic_resume_a.pdf").read_bytes()
        return client.post(
            "/api/resumes/upload",
            files={"file": (filename, data, "application/pdf")},
        )

    def upload_ok(self, client: TestClient, data: bytes | None = None) -> dict:
        response = self.upload(client, data)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self.fake_model.calls, 0, "上传解析不能调用外部模型")
        return response.json()

    @staticmethod
    def extract(client: TestClient, workspace: dict, *, consented: bool = True):
        return client.post(
            "/api/resumes/draft/extract",
            json={"expected_revision": workspace["draft"]["revision"], "consented": consented},
        )

    def upload_and_extract(self, client: TestClient) -> dict:
        workspace = self.upload_ok(client)
        extracted = self.extract(client, workspace)
        self.assertEqual(extracted.status_code, 200, extracted.text)
        return extracted.json()

    @staticmethod
    def confirm(client: TestClient, workspace: dict, *, acknowledged: bool = True):
        return client.post(
            "/api/resumes/draft/confirm",
            json={"expected_revision": workspace["draft"]["revision"], "acknowledged": acknowledged},
        )

    def confirmed_workspace(self, client: TestClient) -> dict:
        workspace = self.upload_and_extract(client)
        response = self.confirm(client, workspace)
        self.assertEqual(response.status_code, 200, response.text)
        confirmed = response.json()
        self.assertTrue(confirmed["draft_matches_active"])
        return confirmed

    @staticmethod
    def create_session(client: TestClient) -> str:
        response = client.post("/api/assistant/sessions", json={})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    @staticmethod
    def plan_messages(client: TestClient, session_id: str, prompt: str, request_id: str) -> list[tuple[str, dict]]:
        response = client.post(
            f"/api/assistant/sessions/{session_id}/messages",
            json={"prompt": prompt, "request_id": request_id},
        )
        return parse_sse(response.text) if response.status_code == 200 else []

    @staticmethod
    def wait_active(assistant: AssistantService, request_id: str) -> None:
        deadline = monotonic() + 3.0
        while request_id not in assistant._active_by_request and monotonic() < deadline:
            sleep(0.02)
        if request_id not in assistant._active_by_request:
            raise AssertionError("request did not start in time")


class ResumeUploadAndExtractionApiTests(ResumeApiTestBase):
    def test_empty_workspace_and_upload_validation_errors(self):
        client = self.make_client()
        empty = client.get("/api/resumes/workspace")
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(
            empty.json(),
            {"draft": None, "active": None, "draft_matches_active": False, "version_count": 0},
        )
        self.assertEqual(client.get("/api/resumes/draft").status_code, 404)
        self.assertEqual(client.get("/api/resumes/draft/source", params={"revision": 0}).status_code, 404)
        self.assertEqual(client.get("/api/resumes/draft/pages/1", params={"revision": 0}).status_code, 404)
        self.assertIsNone(client.get("/api/resumes/active").json())
        self.assertEqual(client.get("/api/resumes/versions").json(), [])
        self.assertEqual(self.fake_model.calls, 0)

        empty_file = self.upload(client, b"", "empty.pdf")
        self.assertEqual(empty_file.status_code, 400, empty_file.text)
        self.assertEqual(empty_file.json()["detail"]["code"], "resume_file_invalid")
        wrong_type = self.upload(client, b"plain text", "resume.txt")
        self.assertEqual(wrong_type.status_code, 415, wrong_type.text)
        self.assertEqual(wrong_type.json()["detail"]["code"], "resume_unsupported_type")
        corrupt = self.upload(client, b"%PDF-1.7\nnot a complete document", "broken.pdf")
        self.assertEqual(corrupt.status_code, 422, corrupt.text)
        self.assertEqual(corrupt.json()["detail"]["code"], "resume_parse_failed")

        blank_writer = PdfWriter()
        blank_writer.add_blank_page(width=200, height=200)
        blank_buffer = BytesIO()
        blank_writer.write(blank_buffer)
        scanned = self.upload(client, blank_buffer.getvalue(), "scan.pdf")
        self.assertEqual(scanned.status_code, 422, scanned.text)
        self.assertIn("OCR", scanned.json()["detail"]["message"])

        encrypted_writer = PdfWriter()
        encrypted_writer.add_blank_page(width=200, height=200)
        encrypted_writer.encrypt("synthetic-password")
        encrypted_buffer = BytesIO()
        encrypted_writer.write(encrypted_buffer)
        encrypted = self.upload(client, encrypted_buffer.getvalue(), "encrypted.pdf")
        self.assertEqual(encrypted.status_code, 422, encrypted.text)
        self.assertIn("加密", encrypted.json()["detail"]["message"])

        huge = self.upload(client, b"x" * (MAX_RESUME_BYTES + 1), "huge.pdf")
        self.assertEqual(huge.status_code, 400, huge.text)
        self.assertEqual(huge.json()["detail"]["code"], "resume_file_invalid")
        self.assertEqual(self.fake_model.calls, 0)
        self.assertIsNone(client.get("/api/resumes/workspace").json()["draft"])

    def test_real_pdf_upload_parses_pages_without_model_or_activation(self):
        client = self.make_client()
        data = (FIXTURES / "synthetic_resume_a.pdf").read_bytes()
        response = self.upload(client, data, "synthetic_resume_a.pdf")
        self.assertEqual(response.status_code, 201, response.text)
        workspace = response.json()
        draft = workspace["draft"]
        self.assertEqual(draft["filename"], "synthetic_resume_a.pdf")
        self.assertEqual(draft["page_count"], 1)
        self.assertEqual(draft["revision"], 0)
        self.assertFalse(draft["extracted"])
        self.assertEqual(draft["profile"]["name"]["value"], "")
        self.assertEqual(draft["user_fields"], [])
        self.assertIsNone(workspace["active"])
        self.assertFalse(workspace["draft_matches_active"])
        self.assertEqual(workspace["version_count"], 0)
        self.assertEqual(self.fake_model.calls, 0)

        source = client.get("/api/resumes/draft/source", params={"revision": draft["revision"]})
        self.assertEqual(source.status_code, 200)
        self.assertEqual(source.content, data)
        self.assertTrue(source.headers["content-type"].startswith("application/pdf"))
        self.assertIn("inline", source.headers["content-disposition"])
        self.assertEqual(source.headers["x-content-type-options"], "nosniff")
        self.assertEqual(source.headers["cache-control"], "no-store")
        page = client.get("/api/resumes/draft/pages/1", params={"revision": draft["revision"]})
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(page.json()["total_pages"], 1)
        self.assertIn("林知夏", page.json()["text"])
        out_of_range = client.get("/api/resumes/draft/pages/2", params={"revision": draft["revision"]})
        self.assertEqual(out_of_range.status_code, 404, out_of_range.text)
        self.assertEqual(out_of_range.json()["detail"]["code"], "resume_not_found")
        self.assertEqual(self.fake_model.calls, 0)

    def test_multi_page_pdf_reports_real_page_count_and_pages(self):
        client = self.make_client()
        data = merged_two_page_pdf()
        workspace = self.upload_ok(client, data)
        self.assertEqual(workspace["draft"]["page_count"], 2)
        revision = workspace["draft"]["revision"]
        first = client.get("/api/resumes/draft/pages/1", params={"revision": revision})
        second = client.get("/api/resumes/draft/pages/2", params={"revision": revision})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["total_pages"], 2)
        self.assertIn("林知夏", first.json()["text"])
        self.assertIn("林知夏", second.json()["text"])
        self.assertEqual(client.get("/api/resumes/draft/pages/3", params={"revision": revision}).status_code, 404)

    def test_concurrent_extract_same_revision_calls_model_only_once(self):
        client = self.make_client()
        workspace = self.upload_ok(client)
        revision = workspace["draft"]["revision"]
        self.fake_model.delay = 0.2
        barrier = threading.Barrier(2)

        def run_once(_index: int):
            barrier.wait(timeout=5)
            try:
                return "ok", self.workspace.extract_draft(revision, consented=True)
            except Exception as exc:  # noqa: BLE001 - 测试需要记录并发请求的受控异常
                return "error", exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(run_once, range(2)))

        self.assertEqual(self.fake_model.calls, 1)
        success = [payload for kind, payload in results if kind == "ok"]
        errors = [payload for kind, payload in results if kind == "error"]
        self.assertEqual(len(success), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ResumeConflictError)
        self.assertTrue(success[0].record.extracted)
        self.assertEqual(success[0].record.revision, revision + 1)
        stored = self.resume_store.get_workspace()
        self.assertIsNotNone(stored)
        self.assertEqual(stored.version_count, 0)

    def test_page_and_source_reads_reject_stale_revision_after_new_upload(self):
        client = self.make_client()
        fixture_a = (FIXTURES / "synthetic_resume_a.pdf").read_bytes()
        fixture_b = (FIXTURES / "synthetic_resume_b.pdf").read_bytes()
        first = self.upload_ok(client, fixture_a)
        old_revision = first["draft"]["revision"]
        old_source = client.get("/api/resumes/draft/source", params={"revision": old_revision})
        self.assertEqual(old_source.status_code, 200, old_source.text)
        self.assertEqual(old_source.content, fixture_a)

        second = self.upload_ok(client, fixture_b)
        new_revision = second["draft"]["revision"]
        self.assertGreater(new_revision, old_revision)
        stale_source = client.get("/api/resumes/draft/source", params={"revision": old_revision})
        stale_page = client.get("/api/resumes/draft/pages/1", params={"revision": old_revision})
        self.assertEqual(stale_source.status_code, 409, stale_source.text)
        self.assertEqual(stale_page.status_code, 409, stale_page.text)
        self.assertEqual(stale_source.json()["detail"]["code"], "resume_conflict")
        self.assertEqual(stale_page.json()["detail"]["code"], "resume_conflict")

        current_source = client.get("/api/resumes/draft/source", params={"revision": new_revision})
        current_page = client.get("/api/resumes/draft/pages/1", params={"revision": new_revision})
        self.assertEqual(current_source.status_code, 200, current_source.text)
        self.assertEqual(current_page.status_code, 200, current_page.text)
        self.assertEqual(current_source.content, fixture_b)
        self.assertNotEqual(current_source.content, fixture_a)
        self.assertIn("周予安", current_page.json()["text"])
        self.assertNotIn("林知夏", current_page.json()["text"])
        self.assertEqual(client.get("/api/resumes/draft/source").status_code, 422)
        self.assertEqual(client.get("/api/resumes/draft/pages/1").status_code, 422)

    def test_explicit_consent_extraction_failure_is_retryable_and_uses_real_evidence(self):
        client = self.make_client()
        workspace = self.upload_ok(client)
        denied = self.extract(client, workspace, consented=False)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["detail"]["code"], "resume_consent_required")
        self.assertEqual(self.fake_model.calls, 0)

        string_bool = client.post(
            "/api/resumes/draft/extract",
            json={"expected_revision": workspace["draft"]["revision"], "consented": "true"},
        )
        self.assertEqual(string_bool.status_code, 422, string_bool.text)
        self.assertEqual(self.fake_model.calls, 0)

        self.fake_model.fail_next = True
        failed = self.extract(client, workspace)
        self.assertEqual(failed.status_code, 502, failed.text)
        self.assertEqual(failed.json()["detail"]["code"], "resume_extraction_failed")
        self.assertEqual(self.fake_model.calls, 1)
        after_failure = client.get("/api/resumes/workspace").json()
        self.assertFalse(after_failure["draft"]["extracted"])
        self.assertEqual(after_failure["draft"]["revision"], workspace["draft"]["revision"])
        self.assertIsNone(after_failure["active"])

        retried = self.extract(client, workspace)
        self.assertEqual(retried.status_code, 200, retried.text)
        self.assertEqual(self.fake_model.calls, 2)
        extracted = retried.json()
        draft = extracted["draft"]
        self.assertTrue(draft["extracted"])
        self.assertEqual(draft["revision"], workspace["draft"]["revision"] + 1)
        self.assertEqual(draft["profile"]["name"]["value"], "林知夏")
        self.assertEqual(draft["profile"]["name"]["evidence"], "林知夏")
        self.assertEqual(draft["profile"]["skills"][0]["name"], "Python")
        self.assertEqual(draft["profile"]["projects"][0]["name"], "课程问答助手")
        self.assertEqual(draft["preferences"]["target_roles"], ["AI 应用开发实习生"])
        self.assertEqual(draft["user_fields"], [])
        self.assertIsNone(extracted["active"])
        self.assertEqual(draft["page_count"], 1)
        page = client.get("/api/resumes/draft/pages/1", params={"revision": draft["revision"]}).json()["text"]
        self.assertIn(draft["profile"]["name"]["evidence"], page)
        self.assertIn(draft["profile"]["projects"][0]["evidence"], page)
        sent_text = str(self.fake_model.messages[-1].content)
        self.assertIn("林知夏", sent_text)
        self.assertIn("青禾理工大学", sent_text)
        self.assertEqual(self.extract(client, extracted).status_code, 409)


class ResumeDraftAndVersionApiTests(ResumeApiTestBase):
    def test_edit_cancel_save_provenance_and_validation_are_truthful(self):
        client = self.make_client()
        workspace = self.upload_and_extract(client)
        original = workspace["draft"]
        payload = {"expected_revision": original["revision"], "profile": original["profile"], "preferences": original["preferences"]}
        payload["profile"]["name"]["value"] = "林知夏（手动修改）"
        payload["profile"]["name"]["evidence"] = "伪造原文"
        payload["profile"]["skills"][0]["name"] = "Python 3"
        payload["profile"]["skills"].append({"name": "Rust", "evidence": "伪造技能证据"})
        payload["profile"]["projects"][0]["description"] = "人工修改后的合成项目描述"
        payload["profile"]["projects"].append(
            {"name": "个人合成项目", "description": "手工补充经历", "tech_stack": ["Python"], "evidence": "伪造项目证据"}
        )
        payload["preferences"]["target_roles"] = ["后端开发实习生"]
        payload["preferences"]["evidence"]["target_roles"] = "伪造意向证据"

        stale = client.patch(
            "/api/resumes/draft",
            json={**payload, "expected_revision": original["revision"] + 99},
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "resume_conflict")
        self.assertEqual(client.get("/api/resumes/draft").json()["revision"], original["revision"])

        saved = client.patch("/api/resumes/draft", json=payload)
        self.assertEqual(saved.status_code, 200, saved.text)
        updated = saved.json()["draft"]
        self.assertEqual(updated["revision"], original["revision"] + 1)
        self.assertTrue(updated["extracted"])
        self.assertEqual(updated["profile"]["name"]["value"], "林知夏（手动修改）")
        self.assertEqual(updated["profile"]["name"]["evidence"], "")
        self.assertEqual(updated["profile"]["skills"][0]["evidence"], "")
        self.assertEqual(updated["profile"]["skills"][0]["name"], "Python 3")
        self.assertEqual(updated["profile"]["skills"][1]["evidence"], original["profile"]["skills"][1]["evidence"])
        self.assertEqual(updated["profile"]["skills"][-1]["evidence"], "")
        self.assertEqual(updated["profile"]["projects"][0]["evidence"], "")
        self.assertEqual(updated["profile"]["projects"][1]["evidence"], original["profile"]["projects"][1]["evidence"])
        self.assertEqual(updated["profile"]["projects"][-1]["evidence"], "")
        self.assertEqual(updated["preferences"]["target_roles"], ["后端开发实习生"])
        self.assertNotIn("target_roles", updated["preferences"]["evidence"])
        self.assertIn("target_cities", updated["preferences"]["evidence"])
        for field in ("profile.name", "profile.skills", "profile.projects", "preferences.target_roles"):
            self.assertIn(field, updated["user_fields"])
        self.assertNotIn("伪造", json.dumps(updated, ensure_ascii=False))
        self.assertNotIn("profile.school", updated["user_fields"])
        self.assertEqual(updated["profile"]["school"]["evidence"], original["profile"]["school"]["evidence"])

        # 取消未保存修改：再次读取只得到已保存草稿，内存里的进一步改动从未落库。
        reloaded = client.get("/api/resumes/draft").json()
        self.assertEqual(reloaded["profile"]["name"]["value"], "林知夏（手动修改）")
        self.assertEqual(reloaded["revision"], updated["revision"])

        again = client.patch(
            "/api/resumes/draft",
            json={
                "expected_revision": updated["revision"],
                "profile": reloaded["profile"],
                "preferences": reloaded["preferences"],
            },
        )
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["draft"]["revision"], updated["revision"])

        invalid_profile = json.loads(json.dumps(reloaded["profile"]))
        invalid_profile["projects"].append(
            {"name": "", "description": "无名称项目", "tech_stack": [], "evidence": ""}
        )
        invalid = client.patch(
            "/api/resumes/draft",
            json={
                "expected_revision": updated["revision"],
                "profile": invalid_profile,
                "preferences": reloaded["preferences"],
            },
        )
        self.assertEqual(invalid.status_code, 400, invalid.text)
        self.assertEqual(invalid.json()["detail"]["code"], "resume_workflow_invalid")
        self.assertEqual(client.get("/api/resumes/draft").json()["revision"], updated["revision"])

    def test_confirm_requires_ack_extract_revision_and_version_switch_is_atomic_and_idempotent(self):
        client = self.make_client()
        uploaded = self.upload_ok(client)
        not_extracted = self.confirm(client, uploaded)
        self.assertEqual(not_extracted.status_code, 400, not_extracted.text)
        self.assertEqual(not_extracted.json()["detail"]["code"], "resume_workflow_invalid")
        self.assertIsNone(client.get("/api/resumes/active").json())

        workspace = self.upload_and_extract(client)
        denied = self.confirm(client, workspace, acknowledged=False)
        self.assertEqual(denied.status_code, 400, denied.text)
        self.assertEqual(denied.json()["detail"]["code"], "resume_workflow_invalid")
        stale = client.post(
            "/api/resumes/draft/confirm",
            json={"expected_revision": 999, "acknowledged": True},
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "resume_conflict")
        self.assertIsNone(client.get("/api/resumes/active").json())

        first = self.confirm(client, workspace)
        self.assertEqual(first.status_code, 200, first.text)
        v1_workspace = first.json()
        v1 = v1_workspace["active"]
        self.assertIsNotNone(v1)
        self.assertEqual(v1["version_number"], 1)
        self.assertEqual(v1["filename"], "synthetic_resume.pdf")
        self.assertEqual(v1["page_count"], 1)
        self.assertEqual(v1["snapshot"]["profile"]["name"]["value"], "林知夏")
        self.assertTrue(v1["is_active"])
        self.assertTrue(v1_workspace["draft_matches_active"])
        self.assertTrue(v1_workspace["draft"]["matches_active"])
        self.assertEqual(v1_workspace["version_count"], 1)
        self.assertEqual(v1_workspace["draft"]["revision"], workspace["draft"]["revision"])
        first_snapshot = json.loads(json.dumps(v1["snapshot"]))

        repeat = self.confirm(client, v1_workspace)
        self.assertEqual(repeat.status_code, 200, repeat.text)
        self.assertEqual(repeat.json()["active"]["version_id"], v1["version_id"])
        self.assertEqual(repeat.json()["active"]["confirmed_at"], v1["confirmed_at"])
        self.assertEqual(repeat.json()["version_count"], 1)
        self.assertEqual(len(client.get("/api/resumes/versions").json()), 1)

        edited_profile = json.loads(json.dumps(workspace["draft"]["profile"]))
        edited_profile["name"] = {"value": "林知夏（第二版）", "evidence": ""}
        edited = client.patch(
            "/api/resumes/draft",
            json={
                "expected_revision": v1_workspace["draft"]["revision"],
                "profile": edited_profile,
                "preferences": workspace["draft"]["preferences"],
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        draft_only = edited.json()
        self.assertFalse(draft_only["draft_matches_active"])
        self.assertEqual(draft_only["active"]["version_id"], v1["version_id"])
        self.assertEqual(draft_only["active"]["snapshot"]["profile"]["name"]["value"], "林知夏")
        self.assertEqual(draft_only["version_count"], 1)
        self.assertEqual(client.get("/api/resumes/active").json()["version_id"], v1["version_id"])

        second = self.confirm(client, draft_only)
        self.assertEqual(second.status_code, 200, second.text)
        v2_workspace = second.json()
        v2 = v2_workspace["active"]
        self.assertEqual(v2["version_number"], 2)
        self.assertNotEqual(v2["version_id"], v1["version_id"])
        self.assertEqual(v2["snapshot"]["profile"]["name"]["value"], "林知夏（第二版）")
        self.assertEqual(v2["snapshot"]["profile"]["name"]["evidence"], "")
        self.assertIn("profile.name", v2["snapshot"]["user_fields"])
        self.assertTrue(v2["is_active"])
        self.assertTrue(v2_workspace["draft_matches_active"])
        self.assertEqual(v2_workspace["version_count"], 2)

        versions = client.get("/api/resumes/versions").json()
        self.assertEqual([item["version_number"] for item in versions], [2, 1])
        self.assertEqual([item["is_active"] for item in versions], [True, False])
        old_detail = client.get(f"/api/resumes/versions/{v1['version_id']}")
        self.assertEqual(old_detail.status_code, 200, old_detail.text)
        self.assertEqual(old_detail.json()["snapshot"], first_snapshot)
        self.assertFalse(old_detail.json()["is_active"])
        self.assertEqual(client.get("/api/resumes/active").json()["version_id"], v2["version_id"])
        readonly_patch = client.patch(f"/api/resumes/versions/{v1['version_id']}", json={"profile": {}})
        readonly_delete = client.delete(f"/api/resumes/versions/{v1['version_id']}")
        self.assertEqual(readonly_patch.status_code, 405)
        self.assertEqual(readonly_delete.status_code, 405)
        self.assertEqual(
            client.get(f"/api/resumes/versions/{v1['version_id']}").json()["snapshot"], first_snapshot
        )

    def test_new_upload_is_draft_only_and_confirmation_failure_keeps_previous_active_version(self):
        client = self.make_client()
        v1_workspace = self.confirmed_workspace(client)
        v1 = v1_workspace["active"]
        fixture_b = (FIXTURES / "synthetic_resume_b.pdf").read_bytes()
        upload_b = self.upload(client, fixture_b, "synthetic_resume_b.pdf")
        self.assertEqual(upload_b.status_code, 201, upload_b.text)
        draft_b = upload_b.json()
        self.assertEqual(self.fake_model.calls, 1)
        self.assertEqual(draft_b["active"]["version_id"], v1["version_id"])
        self.assertEqual(draft_b["version_count"], 1)
        self.assertEqual(draft_b["draft"]["filename"], "synthetic_resume_b.pdf")
        self.assertFalse(draft_b["draft"]["extracted"])
        self.assertFalse(draft_b["draft_matches_active"])
        self.assertEqual(draft_b["draft"]["revision"], v1_workspace["draft"]["revision"] + 1)
        self.assertEqual(client.get("/api/resumes/active").json()["snapshot"], v1["snapshot"])
        self.assertEqual(client.get("/api/resumes/versions").json()[0]["version_id"], v1["version_id"])
        self.assertEqual(self.confirm(client, draft_b).status_code, 400)
        self.assertEqual(client.get("/api/resumes/active").json()["version_id"], v1["version_id"])

        # 替身模型返回 synthetic_b 不匹配的姓名证据时会被现有证据校验清空/隔离；这里替换为合成 B 的真实抽取。
        def extract_b(cleaned_text: str) -> ResumeExtraction:
            lines = cleaned_text.splitlines()
            return ResumeExtraction(
                profile=ResumeProfile(
                    name=EvidenceFact(value="周予安", evidence="周予安"),
                    school=EvidenceFact(
                        value="云杉大学", evidence=next(item for item in lines if item.startswith("云杉大学"))
                    ),
                    major=EvidenceFact(
                        value="软件工程", evidence=next(item for item in lines if item.startswith("软件工程"))
                    ),
                    grade=EvidenceFact(
                        value="大四", evidence=next(item for item in lines if item.startswith("软件工程"))
                    ),
                    skills=[Skill(name="TypeScript", evidence=next(item for item in lines if item.startswith("TypeScript")))],
                    projects=[],
                ),
                preferences=JobPreferences(
                    target_roles=["前端开发实习生"],
                    target_cities=["成都"],
                    availability="每周可到岗4天，实习期6个月",
                    evidence={
                        "target_roles": "前端开发实习生",
                        "target_cities": "成都",
                        "availability": "每周可到岗4天，实习期6个月",
                    },
                ),
            )

        with patch.object(self.fake_model, "invoke", side_effect=lambda messages: extract_b(str(messages[-1].content))):
            extracted_b = self.extract(client, draft_b)
        self.assertEqual(extracted_b.status_code, 200, extracted_b.text)
        workspace_b = extracted_b.json()
        self.assertEqual(workspace_b["draft"]["profile"]["name"]["value"], "周予安")
        self.assertEqual(workspace_b["active"]["version_id"], v1["version_id"])
        self.assertEqual(workspace_b["version_count"], 1)

        with patch.object(
            ResumeStore,
            "_insert_version_row",
            side_effect=ResumePersistenceError("合成写入故障"),
        ):
            failed = self.confirm(client, workspace_b)
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertEqual(failed.json()["detail"]["code"], "resume_storage_unavailable")
        after_failure = client.get("/api/resumes/workspace").json()
        self.assertEqual(after_failure["active"]["version_id"], v1["version_id"])
        self.assertEqual(after_failure["active"]["snapshot"], v1["snapshot"])
        self.assertEqual(after_failure["version_count"], 1)
        self.assertFalse(after_failure["draft_matches_active"])
        self.assertEqual(after_failure["draft"]["profile"]["name"]["value"], "周予安")
        self.assertEqual(after_failure["draft"]["revision"], workspace_b["draft"]["revision"])

        succeeded = self.confirm(client, after_failure)
        self.assertEqual(succeeded.status_code, 200, succeeded.text)
        v2_workspace = succeeded.json()
        self.assertEqual(v2_workspace["active"]["version_number"], 2)
        self.assertEqual(v2_workspace["active"]["snapshot"]["profile"]["name"]["value"], "周予安")
        self.assertNotEqual(v2_workspace["active"]["version_id"], v1["version_id"])
        self.assertEqual(v2_workspace["version_count"], 2)
        self.assertEqual(
            client.get(f"/api/resumes/versions/{v1['version_id']}").json()["snapshot"], v1["snapshot"]
        )

    def test_concurrent_confirm_same_revision_creates_exactly_one_snapshot(self):
        client = self.make_client()
        workspace = self.upload_and_extract(client)
        expected_revision = workspace["draft"]["revision"]

        def confirm_once(_index: int):
            return self.workspace.confirm(expected_revision, acknowledged=True)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(confirm_once, range(2)))
        active_ids = {result.active_version.version_id for result in results if result.active_version}
        self.assertEqual(len(active_ids), 1)
        self.assertTrue(all(result.draft_matches_active for result in results))
        self.assertTrue(all(result.active_version.version_number == 1 for result in results))
        stored = self.resume_store.get_workspace()
        self.assertIsNotNone(stored)
        self.assertEqual(stored.version_count, 1)
        self.assertEqual(stored.active_version.version_id, next(iter(active_ids)))
        self.assertEqual(len(client.get("/api/resumes/versions").json()), 1)

    def test_new_source_document_with_same_extracted_content_creates_new_version(self):
        client = self.make_client()
        v1_workspace = self.confirmed_workspace(client)
        v1 = v1_workspace["active"]
        original_bytes = (FIXTURES / "synthetic_resume_a.pdf").read_bytes()
        copied_bytes = same_content_different_source_pdf()
        self.assertNotEqual(original_bytes, copied_bytes)
        uploaded = self.upload(client, copied_bytes, "synthetic_resume_a.pdf")
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        extracted = self.extract(client, uploaded.json())
        self.assertEqual(extracted.status_code, 200, extracted.text)
        workspace = extracted.json()
        self.assertEqual(workspace["active"]["version_id"], v1["version_id"])
        self.assertEqual(workspace["draft"]["profile"], v1["snapshot"]["profile"])
        self.assertEqual(workspace["draft"]["preferences"], v1["snapshot"]["preferences"])
        confirmed = self.confirm(client, workspace)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        v2_workspace = confirmed.json()
        self.assertEqual(v2_workspace["active"]["version_number"], 2)
        self.assertNotEqual(v2_workspace["active"]["version_id"], v1["version_id"])
        self.assertEqual(v2_workspace["version_count"], 2)


class ResumeAssistantIntegrationApiTests(ResumeApiTestBase):
    def test_new_session_gets_canonical_confirmed_resume_but_tool_needs_authorization(self):
        responses = [
            AIMessage(
                content="",
                tool_calls=[{"name": "match_jobs", "args": {"job_identities": ["manual:resume-job-1"]}, "id": "call-resume-deny"}],
            ),
            AIMessage(content="需要先授权简历。"),
            AIMessage(
                content="",
                tool_calls=[{"name": "match_jobs", "args": {"job_identities": ["manual:resume-job-1"]}, "id": "call-resume-allow"}],
            ),
            AIMessage(content="已按当前确认简历完成匹配。"),
        ]
        client = self.make_client(responses)
        confirmed = self.confirmed_workspace(client)
        active = confirmed["active"]
        canonical = self.resume_store.get_active_confirmed()
        self.assertIsNotNone(canonical)
        session_id = self.create_session(client)
        state = self.last_assistant.session_store.for_session(session_id)
        self.assertEqual(
            state.confirmed_resume.model_dump(mode="json") if state.confirmed_resume else None,
            canonical.model_dump(mode="json"),
        )
        session = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(session["authorizations"]["resume"]["status"], "none")
        self.assertEqual(session["authorizations"]["material_generation"]["status"], "none")
        self.assertFalse(state.consent_for_external_model)
        self.assertFalse(state.material_consent_for_external_model)

        job = make_job("resume-job-1")
        trusted_jobs = client.post(
            f"/api/assistant/sessions/{session_id}/trusted-jobs",
            json={"jobs": [job.model_dump(mode="json")]},
        )
        self.assertEqual(trusted_jobs.status_code, 200, trusted_jobs.text)
        first = client.post(
            f"/api/assistant/sessions/{session_id}/messages",
            json={"prompt": "请用我的简历匹配这个岗位", "request_id": "req-resume-deny"},
        )
        self.assertEqual(first.status_code, 200, first.text)
        first_events = parse_sse(first.text)
        self.assertIn("authorization.required", event_names(first_events))
        self.assertNotIn("structured.result", event_names(first_events))

        allowed = client.put(
            f"/api/assistant/sessions/{session_id}/authorizations/resume",
            json={"decision": "allowed"},
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertTrue(allowed.json()["continuationAvailable"])
        continued = client.post(
            f"/api/assistant/sessions/{session_id}/authorizations/resume/continue",
            json={"request_id": "req-resume-allow"},
        )
        self.assertEqual(continued.status_code, 200, continued.text)
        second_events = parse_sse(continued.text)
        self.assertIn("tool.completed", event_names(second_events))
        self.assertIn("structured.result", event_names(second_events))
        block = next(data["block"] for name, data in second_events if name == "structured.result")
        self.assertEqual(block["type"], "job_matches")
        self.assertEqual(block["items"][0]["title"], "AI 应用开发实习生")
        final = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(final["authorizations"]["resume"]["status"], "authorized")
        self.assertEqual(active["snapshot"]["profile"]["name"]["value"], "林知夏")

    def test_new_version_invalidates_resume_and_material_authorization_and_keeps_other_scopes_and_history(self):
        client = self.make_client([AIMessage(content="V1 历史结果保留")])
        v1_workspace = self.confirmed_workspace(client)
        session_id = self.create_session(client)
        for scope in ("resume", "material_generation", "schedule", "applications"):
            response = client.put(
                f"/api/assistant/sessions/{session_id}/authorizations/{scope}",
                json={"decision": "allowed"},
            )
            self.assertEqual(response.status_code, 200, response.text)
        response = client.post(
            f"/api/assistant/sessions/{session_id}/messages",
            json={"prompt": "生成一段 V1 结果", "request_id": "req-v1-history"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("message.completed", event_names(parse_sse(response.text)))
        before = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(before["authorizations"]["resume"]["status"], "authorized")
        self.assertEqual(before["authorizations"]["material_generation"]["status"], "authorized")
        history_before = json.loads(json.dumps(before["messages"]))

        profile = json.loads(json.dumps(v1_workspace["draft"]["profile"]))
        profile["name"] = {"value": "林知夏（新版本）", "evidence": ""}
        edited = client.patch(
            "/api/resumes/draft",
            json={
                "expected_revision": v1_workspace["draft"]["revision"],
                "profile": profile,
                "preferences": v1_workspace["draft"]["preferences"],
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        confirmed = self.confirm(client, edited.json())
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        v2 = confirmed.json()["active"]
        self.assertEqual(v2["version_number"], 2)

        state = self.last_assistant.session_store.for_session(session_id)
        self.assertEqual(state.confirmed_resume.confirmed_at.isoformat(), v2["snapshot"]["confirmed_at"].replace("Z", "+00:00"))
        self.assertEqual(state.confirmed_resume.profile.name.value, "林知夏（新版本）")
        self.assertFalse(state.consent_for_external_model)
        self.assertFalse(state.material_consent_for_external_model)
        self.assertTrue(state.schedule_consent_for_external_model)
        after = client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(after["authorizations"]["resume"]["status"], "none")
        self.assertEqual(after["authorizations"]["material_generation"]["status"], "none")
        self.assertEqual(after["authorizations"]["schedule"]["status"], "authorized")
        self.assertEqual(after["authorizations"]["applications"]["status"], "authorized")
        self.assertEqual(after["messages"], history_before)

        unauthorized_again = client.put(
            f"/api/assistant/sessions/{session_id}/authorizations/resume",
            json={"decision": "revoked"},
        )
        self.assertEqual(unauthorized_again.status_code, 200, unauthorized_again.text)
        self.assertEqual(unauthorized_again.json()["authorization"]["status"], "none")
        self.assertEqual(
            self.resume_store.get_active_confirmed().profile.name.value, "林知夏（新版本）"
        )

    def test_inflight_agent_stops_when_new_version_is_confirmed(self):
        client = self.make_client([AIMessage(content="不应完成的旧版本慢回复")], model_cls=GatedModel)
        self.confirmed_workspace(client)
        session_id = self.create_session(client)
        allowed = client.put(
            f"/api/assistant/sessions/{session_id}/authorizations/resume",
            json={"decision": "allowed"},
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        started = threading.Event()
        gate = threading.Event()
        self.last_model.started = started
        self.last_model.gate = gate

        def send_message():
            return client.post(
                f"/api/assistant/sessions/{session_id}/messages",
                json={"prompt": "请慢一点回答", "request_id": "req-resume-run"},
            )

        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(send_message)
                self.assertTrue(started.wait(timeout=5))
                self.wait_active(self.last_assistant, "req-resume-run")
                workspace = client.get("/api/resumes/workspace").json()
                profile = json.loads(json.dumps(workspace["draft"]["profile"]))
                profile["name"] = {"value": "林知夏（运行中更新）", "evidence": ""}
                edited = client.patch(
                    "/api/resumes/draft",
                    json={
                        "expected_revision": workspace["draft"]["revision"],
                        "profile": profile,
                        "preferences": workspace["draft"]["preferences"],
                    },
                )
                self.assertEqual(edited.status_code, 200, edited.text)
                confirmed = self.confirm(client, edited.json())
                self.assertEqual(confirmed.status_code, 200, confirmed.text)
                gate.set()
                response = future.result(timeout=10)
                self.assertEqual(response.status_code, 200, response.text)
                events = parse_sse(response.text)
            names = event_names(events)
            self.assertIn("message.failed", names)
            self.assertNotIn("message.completed", names)
            failed = next(data for name, data in events if name == "message.failed")
            self.assertEqual(failed["error"]["code"], "authorization_changed")
            session = client.get(f"/api/assistant/sessions/{session_id}").json()
            self.assertEqual(session["authorizations"]["resume"]["status"], "none")
            self.assertEqual(session["messages"][-1]["status"], "failed")
        finally:
            gate.set()

    def test_resume_storage_failure_blocks_new_run_instead_of_using_stale_context(self):
        client = self.make_client([AIMessage(content="不应被调用")], model_cls=CountingModel)
        self.confirmed_workspace(client)
        session_id = self.create_session(client)
        allowed = client.put(
            f"/api/assistant/sessions/{session_id}/authorizations/resume",
            json={"decision": "allowed"},
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        before_messages = len(self.last_assistant.store.list_messages(session_id))

        def broken_provider():
            raise ResumePersistenceError("合成简历存储故障")

        self.last_assistant._confirmed_resume_provider = broken_provider
        response = client.post(
            f"/api/assistant/sessions/{session_id}/messages",
            json={"prompt": "请按旧简历匹配", "request_id": "req-storage-fail"},
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["detail"]["code"], "resume_storage_unavailable")
        self.assertEqual(self.last_model.calls, 0)
        self.assertEqual(len(self.last_assistant.store.list_messages(session_id)), before_messages)
        self.assertNotIn("req-storage-fail", self.last_assistant._active_by_request)

    def test_resume_storage_failure_during_run_stops_inflight_agent(self):
        client = self.make_client([AIMessage(content="不应完成的旧回复")], model_cls=GatedModel)
        self.confirmed_workspace(client)
        session_id = self.create_session(client)
        allowed = client.put(
            f"/api/assistant/sessions/{session_id}/authorizations/resume",
            json={"decision": "allowed"},
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        started = threading.Event()
        gate = threading.Event()
        self.last_model.started = started
        self.last_model.gate = gate

        def send_message():
            return client.post(
                f"/api/assistant/sessions/{session_id}/messages",
                json={"prompt": "请慢一点回答", "request_id": "req-storage-run"},
            )

        def broken_provider():
            raise ResumePersistenceError("合成简历存储故障")

        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(send_message)
                self.assertTrue(started.wait(timeout=5))
                self.wait_active(self.last_assistant, "req-storage-run")
                self.last_assistant._confirmed_resume_provider = broken_provider
                gate.set()
                response = future.result(timeout=10)
            self.assertEqual(response.status_code, 200, response.text)
            events = parse_sse(response.text)
            names = event_names(events)
            self.assertIn("message.failed", names)
            self.assertNotIn("message.completed", names)
            failed = next(data for name, data in events if name == "message.failed")
            self.assertEqual(failed["error"]["code"], "authorization_changed")
            stored = self.last_assistant.store.get_message(failed["message"]["id"])
            self.assertIsNotNone(stored)
            self.assertEqual(stored["status"], "failed")
        finally:
            gate.set()

    def test_host_trusted_resume_cannot_override_canonical_and_material_provider_uses_active(self):
        client = self.make_client()
        v1_workspace = self.confirmed_workspace(client)
        active_v1 = v1_workspace["active"]
        session_id = self.create_session(client)
        denied = client.put(
            f"/api/assistant/sessions/{session_id}/trusted-resume",
            json={"resume": make_other_resume().model_dump(mode="json")},
        )
        self.assertEqual(denied.status_code, 409, denied.text)
        self.assertEqual(denied.json()["detail"]["code"], "trusted_resume_managed")
        state = self.last_assistant.session_store.for_session(session_id)
        self.assertEqual(state.confirmed_resume.profile.name.value, "林知夏")

        same = client.put(
            f"/api/assistant/sessions/{session_id}/trusted-resume",
            json={"resume": active_v1["snapshot"]},
        )
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(self.last_assistant.session_store.for_session(session_id).confirmed_resume.profile.name.value, "林知夏")

        job = make_job("material-job")
        client.post(
            f"/api/assistant/sessions/{session_id}/trusted-jobs",
            json={"jobs": [job.model_dump(mode="json")]},
        )
        provider = ToolSessionMaterialContextProvider(
            self.session_store, confirmed_resume_provider=self.resume_store.get_active_confirmed
        )
        resolved = provider.resolve(session_id=session_id, job_identity=job.identity)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.resume.profile.name.value, "林知夏")

        workspace = client.get("/api/resumes/workspace").json()
        profile = json.loads(json.dumps(workspace["draft"]["profile"]))
        profile["name"] = {"value": "林知夏（材料版本）", "evidence": ""}
        edited = client.patch(
            "/api/resumes/draft",
            json={
                "expected_revision": workspace["draft"]["revision"],
                "profile": profile,
                "preferences": workspace["draft"]["preferences"],
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        confirmed = self.confirm(client, edited.json())
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        # 即使会话内存仍被旧宿主状态污染，材料 provider 也只认当前生效确认记录。
        self.session_store.for_session(session_id).confirmed_resume = make_other_resume()
        resolved_v2 = provider.resolve(session_id=session_id, job_identity=job.identity)
        self.assertEqual(resolved_v2.resume.profile.name.value, "林知夏（材料版本）")
        self.assertNotEqual(
            resolved_v2.resume.confirmed_at, self.session_store.for_session(session_id).confirmed_resume.confirmed_at
        )

    def test_restart_restores_confirmed_context_and_pages_but_authorizations_reset(self):
        client = self.make_client()
        confirmed = self.confirmed_workspace(client)
        active = confirmed["active"]
        session_id = self.create_session(client)
        allowed = client.put(
            f"/api/assistant/sessions/{session_id}/authorizations/resume",
            json={"decision": "allowed"},
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(client.get(f"/api/assistant/sessions/{session_id}").json()["authorizations"]["resume"]["status"], "authorized")

        restarted_store = ResumeStore(self.resume_store_path)
        restarted_workspace = self.make_workspace(restarted_store)
        new_session_store = ToolSessionStore()
        self.addCleanup(new_session_store.clear)
        restarted_client = self.make_client(
            assistant_store=AssistantStore(self.assistant_store_path),
            session_store=new_session_store,
            resume_store=restarted_store,
            workspace=restarted_workspace,
        )
        restored = restarted_client.get("/api/resumes/workspace").json()
        self.assertEqual(restored["active"]["version_id"], active["version_id"])
        self.assertEqual(restored["active"]["snapshot"], active["snapshot"])
        self.assertTrue(restored["draft_matches_active"])
        self.assertEqual(restored["version_count"], 1)
        self.assertEqual(
            restarted_client.get("/api/resumes/versions").json()[0]["version_id"], active["version_id"]
        )
        restored_session = restarted_client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(restored_session["authorizations"]["resume"]["status"], "none")
        self.assertEqual(restored_session["authorizations"]["material_generation"]["status"], "none")
        restored_state = new_session_store.for_session(session_id)
        self.assertIsNotNone(restored_state.confirmed_resume)
        self.assertEqual(restored_state.confirmed_resume.confirmed_at.isoformat(), active["snapshot"]["confirmed_at"].replace("Z", "+00:00"))
        self.assertFalse(restored_state.consent_for_external_model)
        self.assertEqual(restarted_store.get_active_confirmed().profile.name.value, "林知夏")
        self.assertIn(
            "林知夏",
            restarted_client.get(
                "/api/resumes/draft/pages/1", params={"revision": restored["draft"]["revision"]}
            ).json()["text"],
        )

        # 重启后新建会话同样获得当前确认版本，但不会自动授权。
        fresh_id = self.create_session(restarted_client)
        fresh = restarted_client.get(f"/api/assistant/sessions/{fresh_id}").json()
        self.assertEqual(fresh["authorizations"]["resume"]["status"], "none")
        fresh_state = new_session_store.for_session(fresh_id)
        self.assertEqual(fresh_state.confirmed_resume.profile.name.value, "林知夏")
        self.assertFalse(fresh_state.consent_for_external_model)

    def test_trusted_host_endpoint_still_requires_token_when_canonical_store_enabled(self):
        client = self.make_client()
        session_id = self.create_session(client)
        saved = client.headers.pop(HOST_TOKEN_HEADER)
        try:
            response = client.put(
                f"/api/assistant/sessions/{session_id}/trusted-resume",
                json={"resume": make_other_resume().model_dump(mode="json")},
            )
        finally:
            client.headers[HOST_TOKEN_HEADER] = saved
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "trusted_host_required")


if __name__ == "__main__":
    unittest.main()
