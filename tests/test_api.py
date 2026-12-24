"""A3 FastAPI 核心接口测试：路由正常路径、参数校验、异常映射与一次业务闭环。

全部使用内存 Repository、合成简历/岗位与 Fake Model；不联网、不调用真实模型、
不触达真实投递平台。真实 MySQL 已在 A2 验收，A3 的契约测试默认走内存装配。
"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import tempfile
from pathlib import Path
from unittest import TestCase

from fastapi.testclient import TestClient

from career.agent_tools.session_state import ToolSessionStore
from career.api.app import create_app
from career.api.deps import ApiServices
from career.business_services import FavoriteService
from career.api.trusted_inputs import ToolSessionMaterialContextProvider
from career.db import (
    MemoryApplicationRepository,
    MemoryDatabase,
    MemoryFavoriteRepository,
    MemoryMaterialRepository,
    RepositoryUnavailableError,
)
from career.db.approval_repository import MemoryApprovalStore
from career.db.models import Application, ApplicationStatus
from career.db.service import ApplicationService, MaterialRecordService
from career.jobs.exploration_models import job_snapshot_hash
from career.jobs.models import Job, RecruitType
from career.materials import MaterialService
from career.materials.models import GeneratedMaterialBlock, MaterialGenerationOutput
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile
from career.workflows.application_approval import ApplicationApprovalService
from career.workflows.state import ApprovalDecision
from pydantic import ValidationError

NOW = datetime(2026, 12, 18, 5, 0, 0, tzinfo=timezone.utc)


def make_job(source_job_id: str = "api-job-1", *, source: str = "job_radar") -> Job:
    return Job(
        source=source,
        source_job_id=source_job_id,
        title="后端开发实习生",
        company="青禾合成制造有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="A3 合成测试岗位，不指向真实招聘信息。",
        source_url="https://example.invalid/jobs/api-1",
    )


def make_resume() -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
        ),
        preferences=JobPreferences(),
        confirmed_at=NOW,
    )


def job_payload(job: Job | None = None) -> dict:
    return (job or make_job()).model_dump(mode="json")


def resume_payload() -> dict:
    return make_resume().model_dump(mode="json")


class Clock:
    def __init__(self) -> None:
        self.current = NOW

    def __call__(self) -> datetime:
        value = self.current
        self.current = value + timedelta(seconds=1)
        return value


class FakeMaterialModel:
    def __init__(self, *, text: str = "您好！\n\n感谢您阅读这份材料。", error: Exception | None = None):
        self.calls = 0
        self.text = text
        self.error = error

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return MaterialGenerationOutput(blocks=[GeneratedMaterialBlock(text=self.text)])


def make_services(model=None) -> tuple[ApiServices, MemoryDatabase, object]:
    database = MemoryDatabase()
    app_repo = MemoryApplicationRepository(database)
    clock = Clock()
    fake_model = model if model is not None else FakeMaterialModel()
    services = ApiServices(
        applications=ApplicationService(app_repo, clock=clock),
        materials=MaterialRecordService(
            MemoryMaterialRepository(database),
            app_repo,
            material_service=MaterialService(model=fake_model),
        ),
        favorites=FavoriteService(MemoryFavoriteRepository(database), clock=clock),
    )
    return services, database, fake_model


class ApiTestBase(TestCase):
    def setUp(self) -> None:
        self.services, self.database, self.model = make_services()
        self.session_id = "a3-synthetic-session"
        self.session_store = ToolSessionStore()
        self.trusted_provider = ToolSessionMaterialContextProvider(self.session_store)
        self.client = TestClient(
            create_app(
                services=self.services,
                trusted_material_provider=self.trusted_provider,
            )
        )
        self.reinit_assistant_session()

    def reinit_assistant_session(self) -> None:
        self.assistant_service = self.client.app.state.assistant_service
        session = self.assistant_service.create_session(title="A3 合成测试会话")
        self.session_id = session["id"]

    def bind_session_to_application(self, application_id: str, job: Job) -> None:
        binding = self.assistant_service.get_application_binding(application_id, "analysis")
        if binding is not None:
            return
        existing = self.assistant_service.get_session_application_binding(self.session_id)
        if existing is not None and existing["application_id"] != application_id:
            # 会话已绑定其他投递时不再改绑，保持测试对真实隔离行为的覆盖。
            return
        self.assistant_service.bind_application_session(
            application_id=application_id,
            purpose="analysis",
            session_id=self.session_id,
            job_identity=job.identity,
            snapshot_hash=job_snapshot_hash(job),
        )

    def session_state(self, session_id: str | None = None):
        return self.session_store.for_session(session_id or self.session_id)

    def trust_resume(self, resume: ConfirmedResume | None = None) -> None:
        self.session_state().confirmed_resume = resume if resume is not None else make_resume()

    def trust_job(self, job: Job | None = None) -> None:
        self.session_state().remember_jobs([job if job is not None else make_job()])

    def trust_session(self, *, job: Job | None = None, resume: ConfirmedResume | None = None) -> None:
        """把 A4/宿主应写入的可信简历与岗位同步到当前测试会话。"""
        self.trust_resume(resume)
        self.trust_job(job)

    def create_application(self, source_job_id: str = "api-job-1") -> dict:
        response = self.client.post(
            "/api/applications",
            json={
                "job": job_payload(make_job(source_job_id)),
                "note": "A3 合成备注",
                "resume_confirmed_at": NOW.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        self.bind_session_to_application(created["application_id"], make_job(source_job_id))
        return created

    def material_payload(self, application_id: str, **overrides) -> dict:
        # 客户端只提供 session_id/业务标识/类型/授权及所见版本标识，不提供简历或岗位对象。
        state = self.session_state()
        trusted_jobs = state.jobs()
        trusted_job = trusted_jobs[0] if trusted_jobs else make_job()
        payload = {
            "session_id": self.session_id,
            "application_id": application_id,
            "material_type": "cover_letter",
            "consented": True,
            "expected_resume_confirmed_at": NOW.isoformat(),
            "expected_job_snapshot_hash": job_snapshot_hash(trusted_job),
        }
        payload.update(overrides)
        return payload

    def assert_error(self, response, status_code: int, code: str) -> dict:
        self.assertEqual(response.status_code, status_code, response.text)
        body = response.json()
        self.assertEqual(body["detail"]["code"], code, body)
        self.assertIsInstance(body["detail"]["message"], str)
        self.assertTrue(body["detail"]["message"])
        return body


class ApiDocsAndHealthTests(ApiTestBase):
    def test_health_docs_openapi_and_no_internal_material_field_leak(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok"})

        docs = self.client.get("/docs")
        self.assertEqual(docs.status_code, 200)
        self.assertIn("swagger-ui", docs.text.lower())
        schema_response = self.client.get("/openapi.json")
        self.assertEqual(schema_response.status_code, 200)
        schema = schema_response.json()
        self.assertEqual(schema["info"]["title"], "CareerFlow API")
        expected = {
            "/api/health": {"get"},
            "/api/resumes/workspace": {"get"},
            "/api/resumes/draft": {"get", "patch"},
            "/api/resumes/upload": {"post"},
            "/api/resumes/draft/extract": {"post"},
            "/api/resumes/draft/confirm": {"post"},
            "/api/resumes/active": {"get"},
            "/api/resumes/versions": {"get"},
            "/api/resumes/versions/{version_id}": {"get"},
            "/api/resumes/draft/source": {"get"},
            "/api/resumes/draft/pages/{page}": {"get"},
            "/api/materials/generate": {"post"},
            "/api/materials/{material_id}": {"get"},
            "/api/materials/{material_id}/draft": {"patch"},
            "/api/materials/{material_id}/confirm": {"post"},
            "/api/applications": {"get", "post"},
            "/api/applications/workspace": {"get"},
            "/api/applications/from-trusted-job": {"post"},
            "/api/applications/{application_id}": {"get"},
            "/api/applications/{application_id}/status": {"patch"},
            "/api/applications/{application_id}/detail": {"get"},
            "/api/applications/{application_id}/assistant-handoff": {"post"},
            "/api/applications/{application_id}/feedback": {"post"},
            "/api/favorites": {"get", "post"},
            "/api/favorites/{identity}": {"delete"},
            "/api/assistant/sessions": {"get", "post"},
            "/api/assistant/sessions/{session_id}": {"delete", "get", "patch"},
            "/api/assistant/sessions/{session_id}/authorizations/{scope}": {"put"},
            "/api/assistant/sessions/{session_id}/trusted-resume": {"put"},
            "/api/assistant/sessions/{session_id}/trusted-jobs": {"post"},
            "/api/assistant/sessions/{session_id}/messages": {"post"},
            "/api/assistant/sessions/{session_id}/messages/{message_id}/retry": {"post"},
            "/api/assistant/sessions/{session_id}/authorizations/{scope}/continue": {"post"},
            "/api/assistant/sessions/{session_id}/requests/{request_id}/cancel": {"post"},
            "/api/assistant/sessions/{session_id}/requests/{request_id}/events": {"get"},
            "/api/assistant/sessions/{session_id}/approvals": {"post"},
            "/api/approvals/candidates": {"get"},
            "/api/approvals": {"get"},
            "/api/approvals/{task_id}": {"get"},
            "/api/approvals/{task_id}/decision": {"post"},
            "/api/approvals/{task_id}/resume": {"post"},
            "/api/jobs/search": {"post"},
            "/api/jobs/favorites": {"get", "post"},
            "/api/jobs/trusted": {"get"},
            "/api/jobs/match/batch": {"post"},
            "/api/jobs/match/{batch_id}": {"get"},
            "/api/jobs/trusted-handoff": {"post"},
            "/api/jobs/trusted-handoff/{session_id}": {"get"},
            "/api/jobs/import/draft": {"post"},
            "/api/jobs/import/extract": {"post"},
            "/api/jobs/import/local-draft": {"post"},
            "/api/jobs/import/confirm": {"post"},
            "/api/schedule/workspace": {"get"},
            "/api/schedule/items": {"post"},
            "/api/schedule/items/{item_id}": {"delete", "patch"},
            "/api/schedule/conflicts/check": {"post"},
            "/api/schedule/free-slots": {"post"},
            "/api/schedule/preparation-plan": {"post"},
            "/api/schedule/course-template": {"get"},
            "/api/schedule/course-import/files": {"post"},
            "/api/schedule/course-import/manual": {"post"},
            "/api/schedule/course-import/screenshot": {"post"},
            "/api/schedule/course-import/{draft_id}": {"get", "patch"},
            "/api/schedule/course-import/{draft_id}/confirm": {"post"},
            "/api/schedule/course-import/{draft_id}/cancel": {"post"},
            "/api/schedule/course-tables/{table_id}": {"delete"},
            "/api/schedule/mail/sync": {"post"},
            "/api/schedule/mail/extract": {"post"},
            "/api/schedule/planning/tasks": {"get"},
            "/api/schedule/planning/tasks/from-event": {"post"},
            "/api/schedule/planning/tasks/{task_id}": {"get"},
            "/api/schedule/planning/tasks/{task_id}/start": {"post"},
            "/api/schedule/planning/tasks/{task_id}/choose-candidate": {"post"},
            "/api/schedule/planning/tasks/{task_id}/communication": {"post"},
            "/api/schedule/planning/tasks/{task_id}/registration": {"post"},
            "/api/schedule/planning/tasks/{task_id}/reply": {"post"},
            "/api/schedule/planning/tasks/{task_id}/resume": {"post"},
            "/api/schedule/assistant-handoff": {"post"},
            "/api/review/overview": {"get"},
            "/api/review/prepare": {"post"},
            "/api/review/run": {"post"},
            "/api/dashboard/overview": {"get"},
            "/api/settings": {"get"},
            "/api/settings/ai": {"put"},
            "/api/settings/ai/test": {"post"},
            "/api/settings/ai/models": {"post"},
            "/api/settings/mail": {"put"},
            "/api/settings/mail/test": {"post"},
            "/api/settings/offerdao": {"put"},
            "/api/settings/offerdao/test": {"post"},
            "/api/settings/jobradar": {"put"},
            "/api/settings/jobradar/test": {"post"},
            "/api/settings/jobradar/update": {"post"},
            "/api/settings/knowledge/index": {"post"},
            "/api/settings/embedding": {"put"},
            "/api/settings/embedding/test": {"post"},
            "/api/settings/memory": {"put"},
            "/api/settings/database": {"put"},
            "/api/settings/database/test": {"post"},
            "/api/settings/database/schema": {"post"},
        }
        actual = {
            path: {method for method in operations if method != "parameters"}
            for path, operations in schema["paths"].items()
        }
        self.assertEqual(actual, expected)
        schemas = schema["components"]["schemas"]
        for name in (
            "ApplicationCreateRequest",
            "ApplicationResponse",
            "MaterialGenerateRequest",
            "MaterialDraftUpdateRequest",
            "MaterialConfirmRequest",
            "MaterialResponse",
            "FavoriteCreateRequest",
            "JobFavoriteResponse",
            "ResumeWorkspaceResponse",
            "ResumeDraftUpdateRequest",
            "ResumeExtractRequest",
            "ResumeConfirmRequest",
        ):
            self.assertIn(name, schemas)
        serialized = str(schema)
        self.assertNotIn("unsupported_statements", serialized)
        self.assertNotIn("MaterialRecord", schemas)
        generate_props = schemas["MaterialGenerateRequest"]["properties"]
        self.assertIn("session_id", generate_props)
        self.assertIn("consented", generate_props)
        self.assertNotIn("resume", generate_props)
        self.assertNotIn("job", generate_props)
        confirm_props = schemas["MaterialConfirmRequest"]["properties"]
        self.assertIn("acknowledged", confirm_props)
        self.assertIn("expected_revision", confirm_props)
        self.assertIn("expected_confirmed_at", confirm_props)
        self.assertEqual(
            set(schemas["MaterialConfirmRequest"]["required"]),
            {"acknowledged", "expected_revision", "expected_confirmed_at"},
        )
        update_props = schemas["MaterialDraftUpdateRequest"]["properties"]
        for name in ("session_id", "expected_revision", "expected_confirmed_at", "content"):
            self.assertIn(name, update_props)
        self.assertNotIn("resume", update_props)
        self.assertNotIn("job", update_props)
        self.assertIn("consented", schemas["ResumeExtractRequest"]["properties"])
        self.assertIn("acknowledged", schemas["ResumeConfirmRequest"]["properties"])
        self.assertNotIn("raw_text", schemas["ResumeWorkspaceResponse"]["properties"])


class ApplicationApiTests(ApiTestBase):
    def test_create_get_list_and_status_happy_path(self):
        first = self.create_application("api-job-1")
        second = self.create_application("api-job-2")
        self.assertNotEqual(first["application_id"], second["application_id"])
        self.assertEqual(first["status"], "draft")
        self.assertEqual(first["source"], "manual")
        self.assertEqual(first["job"]["source_job_id"], "api-job-1")
        self.assertNotIn("user_id", first)

        detail = self.client.get(f"/api/applications/{first['application_id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["application_id"], first["application_id"])

        listed = self.client.get("/api/applications")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual({item["application_id"] for item in listed.json()}, {first["application_id"], second["application_id"]})
        paged = self.client.get("/api/applications", params={"limit": 1, "offset": 1})
        self.assertEqual(paged.status_code, 200)
        self.assertEqual(len(paged.json()), 1)

        blocked = self.client.patch(
            f"/api/applications/{first['application_id']}/status",
            json={"status": "submitted", "reason": "本地模拟提交"},
        )
        self.assert_error(blocked, 409, "application_approval_required")
        self.assertEqual(
            self.client.get(f"/api/applications/{first['application_id']}").json()["status"],
            "draft",
        )
        # 其他合法推进保持原行为；先用仓储写入模拟审批事务已提交的 submitted 前置记录。
        MemoryApplicationRepository(self.database).update_status(
            first["application_id"], ApplicationStatus.SUBMITTED,
            reason="测试前置：等价于正式审批完成", occurred_at=NOW,
        )
        submitted = self.client.get(f"/api/applications/{first['application_id']}")
        self.assertEqual(submitted.status_code, 200)
        self.assertEqual(submitted.json()["status"], "submitted")
        self.assertNotIn("user_id", submitted.json())
        # 同状态幂等成功，不改变记录状态。
        same = self.client.patch(
            f"/api/applications/{first['application_id']}/status",
            json={"status": "submitted", "reason": "重复请求"},
        )
        self.assertEqual(same.status_code, 200)
        self.assertEqual(same.json()["updated_at"], submitted.json()["updated_at"])

        filtered = self.client.get("/api/applications", params={"status": "submitted"})
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual([item["application_id"] for item in filtered.json()], [first["application_id"]])
        empty = self.client.get("/api/applications", params={"status": "offered"})
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json(), [])

    def test_application_business_errors_and_422_validation(self):
        job = make_job("api-errors-job")
        create_payload = {
            "job": job_payload(job),
            "note": "合成",
            "resume_confirmed_at": NOW.isoformat(),
        }
        created = self.client.post("/api/applications", json=create_payload)
        self.assertEqual(created.status_code, 201)
        application_id = created.json()["application_id"]

        duplicate = self.client.post("/api/applications", json=create_payload)
        self.assert_error(duplicate, 409, "application_duplicate")
        missing = self.client.get("/api/applications/missing")
        self.assert_error(missing, 404, "application_not_found")
        missing_patch = self.client.patch("/api/applications/missing/status", json={"status": "submitted"})
        self.assert_error(missing_patch, 404, "application_not_found")

        illegal = self.client.patch(
            f"/api/applications/{application_id}/status", json={"status": "offered"}
        )
        self.assert_error(illegal, 400, "invalid_application_transition")
        unchanged = self.client.get(f"/api/applications/{application_id}")
        self.assertEqual(unchanged.json()["status"], "draft")

        # POST /api/applications：不接受客户端完整投递记录或额外控制字段。
        for bad in (
            {"job": job_payload(job), "application_id": "forged-id"},
            {"job": job_payload(job), "status": "offered"},
            {"job": job_payload(job), "user_id": "other"},
            {"note": "missing job"},
            {"job": {**job_payload(job), "source": "InvalidSource"}},
            {"job": job_payload(job), "resume_confirmed_at": "2026-12-18T05:00:00"},
        ):
            self.assertEqual(self.client.post("/api/applications", json=bad).status_code, 422, bad)
        # 岗位字段在 HTTP 边界按 A2 JobSnapshot 约束校验：超长应 422，不能把 Pydantic ValidationError 漏成 500。
        for field, value in (
            ("source", "a" * 65),
            ("source_job_id", "x" * 256),
            ("title", "x" * 256),
            ("company", "x" * 256),
        ):
            bad_job = {**job_payload(job), field: value}
            response = self.client.post("/api/applications", json={"job": bad_job})
            self.assertEqual(response.status_code, 422, (field, response.text))
            self.assertNotEqual(response.status_code, 500)
        # 上界本身允许（64/255），确保不是把合法输入误拒。
        boundary_job = make_job("b" * 255, source="a" * 64)
        boundary = self.client.post("/api/applications", json={"job": job_payload(boundary_job)})
        self.assertEqual(boundary.status_code, 201, boundary.text)
        # GET /api/applications 查询参数。
        for params in ({"status": "unknown"}, {"limit": 0}, {"limit": 101}, {"offset": -1}):
            self.assertEqual(self.client.get("/api/applications", params=params).status_code, 422, params)
        # GET 详情与 PATCH 状态路径/请求体。
        self.assertEqual(self.client.get("/api/applications/" + "x" * 37).status_code, 422)
        for bad in (
            {"status": "unknown"},
            {"status": "submitted", "reason": "x" * 501},
            {"status": "submitted", "status2": "offered"},
            {"reason": "missing status"},
        ):
            self.assertEqual(
                self.client.patch(f"/api/applications/{application_id}/status", json=bad).status_code,
                422,
                bad,
            )
        self.assertEqual(
            self.client.patch("/api/applications/" + "x" * 37 + "/status", json={"status": "submitted"}).status_code,
            422,
        )
        self.assertEqual(
            self.client.patch(f"/api/applications/{application_id}/status").status_code,
            422,
        )


class MaterialApiTests(ApiTestBase):
    def generate(self, application_id: str, **overrides):
        return self.client.post(
            "/api/materials/generate",
            json=self.material_payload(application_id, **overrides),
        )

    def test_generate_rejects_changed_seen_resume_or_job_snapshot_before_model_call(self):
        application = self.create_application()
        application_id = application["application_id"]
        old_resume = make_resume()
        old_job = make_job("api-job-1")
        self.trust_session(resume=old_resume, job=old_job)
        new_resume = make_resume().model_copy(
            update={"confirmed_at": NOW + timedelta(hours=2)}
        )

        # 1) 用户看过 v1 后服务端已确认 v2：旧版本授权返回 409，模型零调用。
        self.trust_resume(new_resume)
        stale_resume = self.generate(
            application_id,
            expected_resume_confirmed_at=old_resume.confirmed_at.isoformat(),
            expected_job_snapshot_hash=job_snapshot_hash(old_job),
        )
        self.assert_error(stale_resume, 409, "material_context_conflict")
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(
            self.client.get(f"/api/applications/{application_id}/detail").json()["materials"],
            [],
        )

        # 2) 同一 identity 的岗位标题/公司快照已变化：旧快照标识返回 409，模型零调用。
        changed_job = old_job.model_copy(
            update={"title": "同名岗位已改标题", "company": "另一家合成公司"}
        )
        self.assertEqual(changed_job.identity, old_job.identity)
        self.trust_job(changed_job)
        stale_job = self.generate(
            application_id,
            expected_resume_confirmed_at=new_resume.confirmed_at.isoformat(),
            expected_job_snapshot_hash=job_snapshot_hash(old_job),
        )
        self.assert_error(stale_job, 409, "material_context_conflict")
        self.assertEqual(self.model.calls, 0)

        # 3) 即使请求带上新岗位哈希，会话可信岗位与投递记录快照不一致仍返回 409。
        mismatched_snapshot = self.generate(
            application_id,
            expected_resume_confirmed_at=new_resume.confirmed_at.isoformat(),
            expected_job_snapshot_hash=job_snapshot_hash(changed_job),
        )
        self.assert_error(mismatched_snapshot, 409, "material_context_conflict")
        self.assertEqual(self.model.calls, 0)

        # 4) 重新对接与投递快照一致的可信岗位后，携带所见版本可正常生成。
        self.trust_job(old_job)
        generated = self.generate(
            application_id,
            expected_resume_confirmed_at=new_resume.confirmed_at.isoformat(),
            expected_job_snapshot_hash=job_snapshot_hash(old_job),
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        self.assertEqual(self.model.calls, 1)

    def test_resume_confirmed_at_timezone_boundary_never_skips_version_check(self):
        application = self.create_application()
        application_id = application["application_id"]
        job = make_job("api-job-1")
        job_hash = job_snapshot_hash(job)

        naive_resume = make_resume().model_copy(
            update={"confirmed_at": NOW.replace(tzinfo=None)}
        )
        self.trust_session(resume=naive_resume, job=job)
        # 直接验证依赖层不会因缺少时区跳过版本一致性校验。
        from career.api.deps import get_trusted_material_context
        from career.api.schemas import MaterialGenerateRequest
        from career.materials.service import MaterialInputError

        dependency_payload = MaterialGenerateRequest(
            **self.material_payload(
                application_id,
                expected_resume_confirmed_at=NOW.isoformat(),
                expected_job_snapshot_hash=job_hash,
            )
        )
        with self.assertRaises(MaterialInputError):
            get_trusted_material_context(
                dependency_payload,
                applications=self.services.applications,
                provider=self.trusted_provider,
                assistant_service=self.assistant_service,
            )
        rejected = self.generate(
            application_id,
            expected_resume_confirmed_at=NOW.isoformat(),
            expected_job_snapshot_hash=job_hash,
        )
        self.assert_error(rejected, 400, "material_input_invalid")
        self.assertEqual(self.model.calls, 0)

        # 非法时间必须被拒绝，不能因为缺少时区就跳过版本一致性校验后继续生成。
        naive_mismatch = self.generate(
            application_id,
            expected_resume_confirmed_at=(NOW + timedelta(hours=1)).isoformat(),
            expected_job_snapshot_hash=job_hash,
        )
        self.assert_error(naive_mismatch, 400, "material_input_invalid")
        self.assertEqual(self.model.calls, 0)

        # 带时区的同一时刻按时刻比较（不同偏移表示同一版本）可正常生成。
        same_instant_beijing = (NOW + timedelta(hours=8)).replace(
            tzinfo=timezone(timedelta(hours=8))
        )
        aware_resume = make_resume().model_copy(
            update={"confirmed_at": same_instant_beijing}
        )
        self.trust_session(resume=aware_resume, job=job)
        accepted = self.generate(
            application_id,
            expected_resume_confirmed_at="2026-12-18T13:00:00+08:00",
            expected_job_snapshot_hash=job_hash,
        )
        self.assertEqual(accepted.status_code, 201, accepted.text)
        self.assertEqual(self.model.calls, 1)

        # 带时区但时刻不同仍必须判定版本冲突。
        stale = self.generate(
            application_id,
            expected_resume_confirmed_at=(NOW + timedelta(hours=1)).isoformat(),
            expected_job_snapshot_hash=job_hash,
        )
        self.assert_error(stale, 409, "material_context_conflict")
        self.assertEqual(self.model.calls, 1)

    def test_generate_get_and_confirm_happy_path(self):
        application = self.create_application()
        self.trust_session()
        generated = self.generate(application["application_id"])
        self.assertEqual(generated.status_code, 201, generated.text)
        body = generated.json()
        self.assertEqual(body["application_id"], application["application_id"])
        self.assertEqual(body["material_type"], "cover_letter")
        self.assertEqual(body["revision"], 0)
        self.assertIsNone(body["confirmed"])
        self.assertEqual(body["draft"]["revision"], 0)
        self.assertIn("unsupported_claims", body["draft"])
        self.assertEqual(body["draft"]["unsupported_claims"], [])
        self.assertNotIn("unsupported_statements", body)
        self.assertNotIn("unsupported_statements", body["draft"])
        self.assertEqual(self.model.calls, 1)
        material_id = body["material_id"]

        fetched = self.client.get(f"/api/materials/{material_id}")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json(), body)

        confirm_payload = {
            "acknowledged": True,
            "expected_revision": 0,
            "expected_confirmed_at": None,
        }
        confirmed = self.client.post(
            f"/api/materials/{material_id}/confirm", json=confirm_payload
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        confirmed_body = confirmed.json()
        self.assertIsNotNone(confirmed_body["confirmed"])
        self.assertEqual(confirmed_body["confirmed"]["content"], body["draft"]["content"])
        self.assertEqual(confirmed_body["confirmed"]["job_identity"], "job_radar:api-job-1")
        self.assertEqual(self.model.calls, 1)
        # 同一请求重复确认保持幂等，返回同一确认快照。
        repeated = self.client.post(
            f"/api/materials/{material_id}/confirm", json=confirm_payload
        )
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(
            repeated.json()["confirmed"]["confirmed_at"],
            confirmed_body["confirmed"]["confirmed_at"],
        )
        reread = self.client.get(f"/api/materials/{material_id}")
        self.assertEqual(reread.json()["confirmed"]["content"], body["draft"]["content"])

    def test_material_consent_trust_unresolved_and_errors(self):
        with self.subTest("no application"):
            missing_app = self.generate("missing")
            self.assert_error(missing_app, 404, "application_not_found")
            self.assertEqual(self.model.calls, 0)
        application = self.create_application()
        application_id = application["application_id"]

        # 可信会话上下文缺失（无、仅简历、仅岗位）都是受控 409，模型不被调用、不落库。
        for missing_step in ("none", "resume_only", "job_only"):
            if missing_step == "resume_only":
                self.trust_resume()
            elif missing_step == "job_only":
                self.session_state().confirmed_resume = None
                self.trust_job()
            response = self.generate(application_id)
            self.assert_error(response, 409, "trusted_material_context_missing")
            self.assertEqual(self.model.calls, 0, missing_step)
            self.assertEqual(self.database.materials, {}, missing_step)
        # 别的会话中有可信数据也不能被当前 session_id 使用。
        other_state = self.session_state("other-session")
        other_state.confirmed_resume = make_resume()
        other_state.remember_jobs([make_job()])
        self.assert_error(self.generate(application_id), 409, "trusted_material_context_missing")

        # 仅由服务端 provider 注入当前会话的可信对象；请求本身不能带 resume/job。
        self.trust_session()
        denied = self.generate(application_id, consented=False)
        self.assert_error(denied, 403, "material_consent_required")
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(self.database.materials, {})

        # 省略、数字或字符串均不能冒充授权；客户端伪造完整对象/内部字段直接 422。
        bad_payload = self.material_payload(application_id)
        del bad_payload["consented"]
        self.assertEqual(self.client.post("/api/materials/generate", json=bad_payload).status_code, 422)
        for bad_consent in (1, "true", None):
            self.assertEqual(
                self.generate(application_id, consented=bad_consent).status_code, 422, bad_consent
            )
        for extra_key, extra_value in (
            ("resume", resume_payload()),
            ("job", job_payload()),
            ("material_id", "forged-material"),
            ("confirmed", {"content": "伪造快照"}),
            ("unsupported_statements", []),
        ):
            self.assertEqual(
                self.generate(application_id, **{extra_key: extra_value}).status_code, 422, extra_key
            )
        for bad_material_type in ("unknown", ""):
            self.assertEqual(
                self.generate(application_id, material_type=bad_material_type).status_code,
                422,
                bad_material_type,
            )
        self.assertEqual(self.generate("x" * 37).status_code, 422)
        self.assertEqual(self.generate(application_id, session_id="").status_code, 422)
        self.assertEqual(self.generate(application_id, session_id="x" * 201).status_code, 422)
        self.assertEqual(self.generate(application_id, session_id="missing-session").status_code, 409)
        self.assertEqual(self.model.calls, 0)

        # 受信 provider 若给出无时区的伪确认简历，A1 的输入校验错误应映射 400，而非 500。
        naive_resume = make_resume().model_copy(update={"confirmed_at": datetime(2026, 12, 18, 5, 0, 0)})
        self.trust_resume(naive_resume)
        self.assert_error(self.generate(application_id), 400, "material_input_invalid")
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(self.database.materials, {})
        self.trust_session()

        # 缺记录与确认门的错误映射。
        missing_confirm = {
            "acknowledged": True,
            "expected_revision": 0,
            "expected_confirmed_at": None,
        }
        self.assert_error(self.client.get("/api/materials/missing"), 404, "material_not_found")
        self.assert_error(
            self.client.post("/api/materials/missing/confirm", json=missing_confirm),
            404,
            "material_not_found",
        )
        generated = self.generate(application_id)
        self.assertEqual(generated.status_code, 201, generated.text)
        material_id = generated.json()["material_id"]
        self.assertEqual(self.model.calls, 1)
        valid_confirm = {
            "acknowledged": True,
            "expected_revision": 0,
            "expected_confirmed_at": None,
        }
        for bad_body in (
            {"acknowledged": 1, "expected_revision": 0, "expected_confirmed_at": None},
            {"acknowledged": "true", "expected_revision": 0, "expected_confirmed_at": None},
            {"acknowledged": None, "expected_revision": 0, "expected_confirmed_at": None},
            {"acknowledged": True, "expected_revision": 0, "expected_confirmed_at": None, "confirmed": {}},
            {"acknowledged": True, "expected_confirmed_at": None},
            {"acknowledged": True, "expected_revision": 0},
            {"acknowledged": True, "expected_revision": -1, "expected_confirmed_at": None},
            {"acknowledged": True, "expected_revision": 0, "expected_confirmed_at": "not-a-date"},
        ):
            self.assertEqual(
                self.client.post(f"/api/materials/{material_id}/confirm", json=bad_body).status_code,
                422,
                bad_body,
            )
        self.assertEqual(self.client.post(f"/api/materials/{material_id}/confirm").status_code, 422)
        denied_confirm = self.client.post(
            f"/api/materials/{material_id}/confirm",
            json={**valid_confirm, "acknowledged": False},
        )
        self.assert_error(denied_confirm, 400, "material_confirmation_required")
        self.assertIsNone(self.client.get(f"/api/materials/{material_id}").json()["confirmed"])
        self.assertEqual(self.client.get("/api/materials/" + "x" * 37).status_code, 422)
        self.assertEqual(
            self.client.post(
                "/api/materials/" + "x" * 37 + "/confirm", json=valid_confirm
            ).status_code,
            422,
        )

    def test_unresolved_claims_still_output_but_cannot_confirm(self):
        self.services, self.database, self.model = make_services(
            FakeMaterialModel(text="我叫王小明，今年24岁，精通量子计算。")
        )
        self.client = TestClient(
            create_app(services=self.services, trusted_material_provider=self.trusted_provider)
        )
        self.reinit_assistant_session()
        application = self.create_application()
        self.trust_session()
        generated = self.generate(application["application_id"])
        self.assertEqual(generated.status_code, 201, generated.text)
        body = generated.json()
        self.assertGreater(len(body["draft"]["unsupported_claims"]), 0)
        self.assertEqual(body["draft"]["unsupported_claims"][0]["statement"], "我叫王小明，今年24岁，精通量子计算。")
        material_id = body["material_id"]
        blocked = self.client.post(
            f"/api/materials/{material_id}/confirm",
            json={
                "acknowledged": True,
                "expected_revision": 0,
                "expected_confirmed_at": None,
            },
        )
        self.assert_error(blocked, 409, "material_unresolved_claims")
        reread = self.client.get(f"/api/materials/{material_id}")
        self.assertEqual(reread.status_code, 200)
        self.assertIsNone(reread.json()["confirmed"])
        self.assertGreater(len(reread.json()["draft"]["unsupported_claims"]), 0)

    def edit_payload(
        self,
        *,
        content: str = "您好！\n\n感谢您阅读修改后的材料。",
        expected_revision: int = 0,
        expected_confirmed_at=None,
        **overrides,
    ) -> dict:
        payload = {
            "session_id": self.session_id,
            "expected_revision": expected_revision,
            "expected_confirmed_at": expected_confirmed_at,
            "content": content,
        }
        payload.update(overrides)
        return payload

    def test_edit_draft_revalidates_and_rejects_invalid_or_untrusted_writes(self):
        application = self.create_application()
        self.trust_session()
        generated = self.generate(application["application_id"])
        self.assertEqual(generated.status_code, 201, generated.text)
        material_id = generated.json()["material_id"]
        self.assertEqual(self.model.calls, 1)

        edited = self.client.patch(
            f"/api/materials/{material_id}/draft",
            json=self.edit_payload(content="您好！\n\n我掌握 Python。"),
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        body = edited.json()
        self.assertEqual(body["revision"], 1)
        self.assertEqual(body["draft"]["revision"], 1)
        self.assertIsNone(body["confirmed"])
        self.assertEqual(self.model.calls, 1)

        # 缺少可信会话上下文时拒绝写入，不落库。
        untrusted = self.client.patch(
            f"/api/materials/{material_id}/draft",
            json=self.edit_payload(
                expected_revision=1, session_id="untrusted-session", content="不可信修改"
            ),
        )
        self.assert_error(untrusted, 409, "trusted_material_context_missing")
        self.assertIn("我掌握 Python", self.client.get(f"/api/materials/{material_id}").json()["draft"]["content"])

        # 简历版本与草稿不一致时拒绝写入。
        old_resume = make_resume().model_copy(
            update={"confirmed_at": datetime(2026, 12, 2, tzinfo=timezone.utc)}
        )
        self.trust_resume(old_resume)
        stale_resume = self.client.patch(
            f"/api/materials/{material_id}/draft",
            json=self.edit_payload(expected_revision=1, content="按旧简历修改"),
        )
        self.assert_error(stale_resume, 400, "material_input_invalid")
        self.trust_session()

        # 空正文被材料业务规则拒绝。
        blank = self.client.patch(
            f"/api/materials/{material_id}/draft",
            json=self.edit_payload(expected_revision=1, content="   "),
        )
        self.assert_error(blank, 422, "material_validation_failed")

        # 缺字段、伪造字段与非严格类型均在请求边界 422。
        for bad in (
            {"expected_revision": 1, "expected_confirmed_at": None, "content": "x"},
            {"session_id": self.session_id, "expected_confirmed_at": None, "content": "x"},
            {"session_id": self.session_id, "expected_revision": 1, "content": "x"},
            {**self.edit_payload(expected_revision=1), "resume": resume_payload()},
            {**self.edit_payload(expected_revision=1), "job": job_payload()},
            {**self.edit_payload(expected_revision=1), "confirmed": {}},
            {**self.edit_payload(expected_revision=1), "unsupported_statements": []},
            self.edit_payload(expected_revision=-1),
            self.edit_payload(expected_revision=1, expected_confirmed_at="not-a-date"),
        ):
            self.assertEqual(
                self.client.patch(f"/api/materials/{material_id}/draft", json=bad).status_code,
                422,
                bad,
            )
        self.assert_error(
            self.client.patch("/api/materials/missing/draft", json=self.edit_payload()),
            404,
            "material_not_found",
        )
        self.assertEqual(
            self.client.patch(
                "/api/materials/" + "x" * 37 + "/draft", json=self.edit_payload()
            ).status_code,
            422,
        )

    def test_concurrent_windows_edit_and_confirm_conflict_without_overwrite(self):
        application = self.create_application()
        self.trust_session()

        # 1) 先后编辑：旧窗口冲突，不覆盖较新正文。
        first = self.generate(application["application_id"]).json()
        first_id = first["material_id"]
        newer = self.client.patch(
            f"/api/materials/{first_id}/draft",
            json=self.edit_payload(content="窗口 A 的新正文。"),
        )
        self.assertEqual(newer.status_code, 200, newer.text)
        stale_edit = self.client.patch(
            f"/api/materials/{first_id}/draft",
            json=self.edit_payload(content="窗口 B 的旧正文。"),
        )
        self.assert_error(stale_edit, 409, "material_conflict")
        current = self.client.get(f"/api/materials/{first_id}").json()
        self.assertEqual(current["revision"], 1)
        self.assertEqual(current["draft"]["content"], newer.json()["draft"]["content"])
        self.assertIn("窗口 A", current["draft"]["content"])

        # 2) 先编辑后确认：旧窗口的确认请求冲突，不替代已编辑内容。
        second_id = self.generate(application["application_id"]).json()["material_id"]
        edited = self.client.patch(
            f"/api/materials/{second_id}/draft",
            json=self.edit_payload(content="编辑后的最新正文。"),
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        stale_confirm = self.client.post(
            f"/api/materials/{second_id}/confirm",
            json={
                "acknowledged": True,
                "expected_revision": 0,
                "expected_confirmed_at": None,
            },
        )
        self.assert_error(stale_confirm, 409, "material_conflict")
        current = self.client.get(f"/api/materials/{second_id}").json()
        self.assertEqual(current["revision"], 1)
        self.assertIsNone(current["confirmed"])
        self.assertIn("编辑后的最新正文", current["draft"]["content"])

        # 3) 先确认后旧窗口编辑：旧编辑冲突并保留确认快照。
        third_id = self.generate(application["application_id"]).json()["material_id"]
        confirm_payload = {
            "acknowledged": True,
            "expected_revision": 0,
            "expected_confirmed_at": None,
        }
        confirmed = self.client.post(
            f"/api/materials/{third_id}/confirm", json=confirm_payload
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        confirmed_at = confirmed.json()["confirmed"]["confirmed_at"]
        stale_old_edit = self.client.patch(
            f"/api/materials/{third_id}/draft",
            json=self.edit_payload(content="旧窗口覆盖已确认材料。", expected_confirmed_at=None),
        )
        self.assert_error(stale_old_edit, 409, "material_conflict")
        current = self.client.get(f"/api/materials/{third_id}").json()
        self.assertIsNotNone(current["confirmed"])
        self.assertEqual(current["confirmed"]["confirmed_at"], confirmed_at)
        self.assertEqual(current["confirmed"]["content"], confirmed.json()["confirmed"]["content"])

        # 同一确认请求重复提交保持幂等。
        repeated = self.client.post(
            f"/api/materials/{third_id}/confirm", json=confirm_payload
        )
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["confirmed"]["confirmed_at"], confirmed_at)

        # 用户明确针对当前已确认快照发起编辑：允许重新核验并使旧确认失效。
        allowed = self.client.patch(
            f"/api/materials/{third_id}/draft",
            json=self.edit_payload(
                content="主动修改已确认材料。", expected_confirmed_at=confirmed_at
            ),
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        after_edit = allowed.json()
        self.assertEqual(after_edit["revision"], 1)
        self.assertIsNone(after_edit["confirmed"])
        self.assertIn("主动修改已确认材料", after_edit["draft"]["content"])

    def test_model_failure_maps_to_502_without_partial_record(self):
        self.services, self.database, self.model = make_services(
            FakeMaterialModel(error=RuntimeError("synthetic model failure"))
        )
        self.client = TestClient(
            create_app(services=self.services, trusted_material_provider=self.trusted_provider)
        )
        self.reinit_assistant_session()
        application = self.create_application()
        self.trust_session()
        response = self.generate(application["application_id"])
        self.assert_error(response, 502, "material_generation_failed")
        self.assertEqual(self.database.materials, {})


class FavoriteApiTests(ApiTestBase):
    def test_add_list_idempotent_delete_and_validation(self):
        first = self.client.post("/api/favorites", json={"job": job_payload(make_job("Case-Job"))})
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["job"]["source_job_id"], "Case-Job")
        self.assertNotIn("user_id", first.json())
        repeated = self.client.post("/api/favorites", json={"job": job_payload(make_job("Case-Job"))})
        self.assertEqual(repeated.status_code, 201)
        self.assertEqual(repeated.json()["created_at"], first.json()["created_at"])
        second = self.client.post("/api/favorites", json={"job": job_payload(make_job("case-job"))})
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(second.json()["job"]["source_job_id"], first.json()["job"]["source_job_id"])
        listed = self.client.get("/api/favorites")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([item["job"]["source_job_id"] for item in listed.json()], ["case-job", "Case-Job"])
        limited = self.client.get("/api/favorites", params={"limit": 1})
        self.assertEqual(len(limited.json()), 1)

        removed = self.client.delete("/api/favorites/job_radar:Case-Job")
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(removed.json(), {"job_identity": "job_radar:Case-Job", "removed": True})
        repeated_remove = self.client.delete("/api/favorites/job_radar:Case-Job")
        self.assertEqual(repeated_remove.status_code, 200)
        self.assertFalse(repeated_remove.json()["removed"])
        remaining = self.client.get("/api/favorites")
        self.assertEqual([item["job"]["source_job_id"] for item in remaining.json()], ["case-job"])

        overlong_jobs = (
            {**job_payload(make_job("long-source")), "source": "a" * 65},
            {**job_payload(make_job("long-id")), "source_job_id": "x" * 256},
            {**job_payload(make_job("long-title")), "title": "x" * 256},
            {**job_payload(make_job("long-company")), "company": "x" * 256},
        )
        for bad_job in overlong_jobs:
            self.assertEqual(self.client.post("/api/favorites", json={"job": bad_job}).status_code, 422, bad_job)
        self.assertEqual(self.client.post("/api/favorites", json={"job": {} }).status_code, 422)
        self.assertEqual(
            self.client.post("/api/favorites", json={"job": job_payload(make_job()), "user_id": "forged"}).status_code,
            422,
        )
        for params in ({"limit": 0}, {"limit": 101}):
            self.assertEqual(self.client.get("/api/favorites", params=params).status_code, 422)
        for bad_identity in (
            "not-an-identity",
            "Job_Radar:case",
            "job_radar:",
            "a" * 65 + ":x",
            "job_radar:" + "x" * 256,
        ):
            self.assertEqual(self.client.delete("/api/favorites/" + bad_identity).status_code, 422, bad_identity)


class ApiRepresentativeClosureTests(ApiTestBase):
    def test_synthetic_business_closed_loop(self):
        """代表性闭环：创建投递→生成材料→确认→普通 API 拒绝绕过→正式审批→面试→收藏。"""
        job = make_job("closure-job")
        created = self.client.post(
            "/api/applications",
            json={"job": job_payload(job), "note": "合成闭环", "resume_confirmed_at": NOW.isoformat()},
        )
        self.assertEqual(created.status_code, 201, created.text)
        application_id = created.json()["application_id"]
        self.bind_session_to_application(application_id, job)

        self.trust_session(job=job)
        generated = self.client.post(
            "/api/materials/generate",
            json=self.material_payload(application_id),
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        material_id = generated.json()["material_id"]
        confirmed = self.client.post(
            f"/api/materials/{material_id}/confirm",
            json={
                "acknowledged": True,
                "expected_revision": 0,
                "expected_confirmed_at": None,
            },
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertIsNotNone(confirmed.json()["confirmed"])

        blocked = self.client.patch(
            f"/api/applications/{application_id}/status", json={"status": "submitted"}
        )
        self.assert_error(blocked, 409, "application_approval_required")
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        approvals = ApplicationApprovalService(
            MemoryApprovalStore(self.database),
            checkpoint_path=Path(folder.name) / "approval-checkpoint.db",
        )
        view = approvals.create_and_start_task(
            application_id=application_id, material_id=material_id
        )
        approved = approvals.decide_task(view.task.task_id, ApprovalDecision.APPROVED)
        self.assertTrue(approved.executed)
        self.assertEqual(approved.receipt.channel, "simulated")
        interviewed = self.client.patch(
            f"/api/applications/{application_id}/status",
            json={"status": "interviewing", "reason": "合成面试安排"},
        )
        self.assertEqual(interviewed.status_code, 200, interviewed.text)
        self.assertEqual(interviewed.json()["status"], "interviewing")
        self.assertEqual(interviewed.json()["source"], "manual")

        favorite = self.client.post("/api/favorites", json={"job": job_payload(job)})
        self.assertEqual(favorite.status_code, 201, favorite.text)
        self.assertEqual(len(self.client.get("/api/favorites").json()), 1)
        self.assertEqual(
            self.client.get(f"/api/applications/{application_id}").json()["status"], "interviewing"
        )
        self.assertEqual(
            self.client.get(f"/api/applications", params={"status": "interviewing"}).json()[0]["application_id"],
            application_id,
        )
        self.assertIsNotNone(self.client.get(f"/api/materials/{material_id}").json()["confirmed"])
        self.assertEqual(self.model.calls, 1)


class ApiUnavailableMappingTests(TestCase):
    def test_repository_unavailable_maps_to_503(self):
        class UnavailableApplications:
            def get(self, application_id, *, user_id="local"):
                raise RepositoryUnavailableError("合成数据库不可用")

        class UnavailableMaterials:
            def get(self, material_id):
                raise RepositoryUnavailableError("合成数据库不可用")

        class UnavailableFavorites:
            def list_by_user(self, *, user_id="local", limit=50):
                raise RepositoryUnavailableError("合成数据库不可用")

        services = ApiServices(
            applications=UnavailableApplications(),
            materials=UnavailableMaterials(),
            favorites=UnavailableFavorites(),
        )
        client = TestClient(create_app(services=services))
        for response in (
            client.get("/api/applications/missing"),
            client.get("/api/materials/missing"),
            client.get("/api/favorites"),
        ):
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(response.json()["detail"]["code"], "repository_unavailable")

    def test_unhandled_model_validation_maps_to_422_not_500(self):
        class ValidationFailingApplications:
            def create(self, job, *, note="", resume_confirmed_at=None):
                try:
                    Application.model_validate({})
                except ValidationError as exc:
                    raise exc

        class Unused:
            pass

        services = ApiServices(
            applications=ValidationFailingApplications(),
            materials=Unused(),
            favorites=Unused(),
        )
        client = TestClient(create_app(services=services))
        response = client.post("/api/applications", json={"job": job_payload(make_job())})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["code"], "model_validation_failed")


if __name__ == "__main__":
    import unittest

    unittest.main()
