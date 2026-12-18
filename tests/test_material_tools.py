"""L3-B2 材料生成 Agent 工具的关键离线测试。

全部使用合成简历/岗位、Fake Model 或 Service；不联网、不调用真实模型，
不重复 A1 的模型验收。只覆盖：正常生成、授权/版本/岗位阻断、未解决断言、生成异常与注册回归。
"""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.material_tools import make_generate_material_tool
from career.agent_tools.models import ToolReason, ToolStatus
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
from career.jobs.models import Job, RecruitType
from career.materials import (
    MaterialGenerationError,
    MaterialRecord,
    MaterialService,
    MaterialType,
)
from career.materials.models import (
    GeneratedMaterialBlock,
    MaterialDraft,
    MaterialFact,
    MaterialGenerationOutput,
)
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

SESSION_ID = "synthetic-material-session"
CONFIRMED_AT = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def make_resume(*, confirmed_at: datetime = CONFIRMED_AT) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
            skills=[],
            projects=[],
        ),
        preferences=JobPreferences(target_cities=["杭州"], target_roles=["后端开发"]),
        confirmed_at=confirmed_at,
    )


def make_job() -> Job:
    return Job(
        source="job_radar",
        source_job_id="synthetic-l3b2-1",
        title="后端开发实习生",
        company="青禾合成科技有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="参与合成业务系统的后端开发。",
        requirements="熟悉 Python。",
    )


class FakeStructuredModel:
    """模拟 A1 ``with_structured_output(...).invoke(...)`` 的替身模型。"""

    def __init__(self, result: MaterialGenerationOutput):
        self.result = result
        self.calls: list = []

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return self.result


class RecordingMaterialService:
    """测试替身 MaterialService：记录调用与参数，绝不执行 confirm。"""

    def __init__(self, result=None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.generate_calls: list[dict] = []
        self.confirm_calls = 0

    def generate(self, resume, job, material_type, *, consented=False):
        self.generate_calls.append(
            {
                "resume": resume,
                "job": job,
                "material_type": material_type,
                "consented": consented,
            }
        )
        if self.error is not None:
            raise self.error
        return self.result

    def confirm(self, record, *, acknowledged=False):
        self.confirm_calls += 1
        raise AssertionError("本阶段工具不得调用 MaterialService.confirm")


class MaterialToolTestBase(unittest.TestCase):
    def setUp(self):
        self.store = ToolSessionStore()
        self.state = self.store.for_session(SESSION_ID)
        self.addCleanup(self.store.clear)

    def runtime(self, session_id: str = SESSION_ID):
        return SimpleNamespace(
            config={"configurable": {SESSION_CONFIG_KEY: session_id}}
        )

    def invoke(self, tool, arguments: dict, *, session_id: str = SESSION_ID) -> dict:
        return tool.func(runtime=self.runtime(session_id), **arguments)

    def trusted_context(self, *, session_id: str = SESSION_ID):
        resume = make_resume()
        job = make_job()
        state = self.store.for_session(session_id)
        state.confirmed_resume = resume
        state.remember_jobs([job])
        return resume, job, state


class GenerateMaterialToolTests(MaterialToolTestBase):
    def test_authorized_trusted_resume_and_job_calls_a1_service_and_returns_draft(self):
        resume, job, state = self.trusted_context()
        self.assertTrue(state.grant_material_consent())
        # 材料授权独立于岗位匹配/解释授权：未开启前者也能生成。
        self.assertFalse(state.consent_for_external_model)

        model = FakeStructuredModel(
            MaterialGenerationOutput(
                blocks=[GeneratedMaterialBlock(text="您好")]
            )
        )
        service = MaterialService(model=model)
        career = build_career_tools(
            session_store=self.store, material_service=service
        )
        self.assertIs(career.material_service, service)
        tool = next(
            item for item in career.tools if item.name == "generate_material"
        )
        self.assertNotIn("consented", tool.args)
        self.assertNotIn("resume", tool.args)
        self.assertNotIn("job", tool.args)
        self.assertNotIn("runtime", tool.args)

        result = self.invoke(
            tool, {"identity": job.identity, "material_type": "cover_letter"}
        )
        self.assertEqual(result["status"], ToolStatus.OK.value)
        data = result["data"]
        self.assertEqual(data["job_identity"], job.identity)
        self.assertEqual(data["material_type"], MaterialType.COVER_LETTER.value)
        self.assertTrue(data["is_draft"])
        self.assertEqual(data["stage"], "draft")
        self.assertIsNone(data["confirmed_at"])
        self.assertIsNone(data["confirmed_material"])
        self.assertEqual(data["draft"]["material_type"], MaterialType.COVER_LETTER.value)
        self.assertEqual(data["draft"]["content"], "您好")
        self.assertEqual(data["draft"]["revision"], 0)
        self.assertEqual(data["record_revision"], 0)
        self.assertEqual(data["resume_confirmed_at"], resume.confirmed_at.isoformat())
        self.assertEqual(data["facts"], [])
        self.assertEqual(data["placeholder_hints"], [])
        self.assertEqual(data["unsupported_claims"], [])
        self.assertEqual(data["unsupported_claim_count"], 0)
        self.assertFalse(data["has_unsupported_claims"])
        self.assertIn("未自动确认", result["summary"])
        self.assertIn("不会发送邮件或投递岗位", result["summary"])

        # 真实 A1 服务确实只被调用一次；数据来自当前对话的可信对象。
        self.assertEqual(len(model.calls), 1)
        data_message = model.calls[0][1].content
        self.assertIn("林知夏", data_message)
        self.assertIn("青禾合成科技有限公司", data_message)

    def test_unauthorized_expired_resume_version_or_missing_job_blocks_generation(self):
        fake = RecordingMaterialService()
        tool = make_generate_material_tool(fake, store=self.store)

        # 1) 未授权：即使已有匹配/解释授权，材料生成仍然 denied。
        resume, job, state = self.trusted_context()
        self.assertTrue(state.grant_consent())
        self.assertTrue(state.consent_for_external_model)
        self.assertFalse(state.material_consent_for_external_model)
        denied = self.invoke(
            tool, {"identity": job.identity, "material_type": "cover_letter"}
        )
        self.assertEqual(denied["status"], ToolStatus.DENIED.value)
        self.assertEqual(denied["data"]["reason"], ToolReason.CONSENT_REQUIRED.value)
        self.assertEqual(denied["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})

        # 2) 简历重新确认后旧授权失效（confirmed_at 变化）。
        expired_session = "synthetic-material-expired"
        old_resume, old_job, expired_state = self.trusted_context(
            session_id=expired_session
        )
        self.assertTrue(expired_state.grant_material_consent())
        revalidated = old_resume.model_copy(
            update={
                "confirmed_at": datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
            }
        )
        expired_state.confirmed_resume = revalidated
        self.assertFalse(expired_state.material_consent_for_external_model)
        expired = self.invoke(
            tool,
            {"identity": old_job.identity, "material_type": "cover_letter"},
            session_id=expired_session,
        )
        self.assertEqual(expired["status"], ToolStatus.DENIED.value)
        self.assertEqual(expired["data"]["reason"], ToolReason.CONSENT_REQUIRED.value)
        self.assertIn("重新确认", expired["message"])

        # 3) 岗位不存在（无可信岗位，任何授权都不足以生成）。
        missing_session = "synthetic-material-missing-job"
        _, _, missing_state = self.trusted_context(session_id=missing_session)
        self.assertTrue(missing_state.grant_material_consent())
        missing_state.clear_jobs()
        missing = self.invoke(
            tool,
            {"identity": job.identity, "material_type": "cover_letter"},
            session_id=missing_session,
        )
        self.assertEqual(missing["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(missing["data"]["reason"], ToolReason.JOB_NOT_FOUND.value)
        self.assertNotIn("draft", missing["data"])
        self.assertEqual(fake.generate_calls, [])
        self.assertEqual(fake.confirm_calls, 0)

    def test_unsupported_claims_and_placeholders_are_returned_without_auto_confirmation(self):
        resume, job, state = self.trusted_context()
        self.assertTrue(state.grant_material_consent())
        validated_fact = MaterialFact(
            statement="在项目中负责 FastAPI 后端接口开发",
            resume_field="profile.projects",
            evidence="使用 FastAPI 开发后端接口",
        )
        placeholder = MaterialFact(
            statement="【请补充：具体项目成果】", is_placeholder=True
        )
        unsupported_claim = MaterialFact(
            statement="我曾在某公司任职三年", resume_field="profile.work_experience_years"
        )
        draft = MaterialDraft(
            material_type=MaterialType.COVER_LETTER,
            content="您好\n\n我曾在某公司任职三年\n\n【请补充：具体项目成果】",
            facts=[validated_fact, placeholder],
            unsupported_claims=[unsupported_claim],
            resume_confirmed_at=resume.confirmed_at,
            revision=0,
        )
        record = MaterialRecord(
            material_type=MaterialType.COVER_LETTER,
            job_identity=job.identity,
            draft=draft,
            confirmed=None,
            revision=0,
            unsupported_statements=[unsupported_claim.statement],
        )
        fake = RecordingMaterialService(result=record)
        tool = make_generate_material_tool(fake, store=self.store)
        result = self.invoke(
            tool, {"identity": job.identity, "material_type": "cover_letter"}
        )
        self.assertEqual(result["status"], ToolStatus.OK.value)
        data = result["data"]
        self.assertTrue(data["is_draft"])
        self.assertIsNone(data["confirmed_at"])
        self.assertIsNone(data["confirmed_material"])
        self.assertEqual(data["unsupported_claims"], [unsupported_claim.model_dump(mode="json")])
        self.assertEqual(data["unsupported_claim_count"], 1)
        self.assertTrue(data["has_unsupported_claims"])
        self.assertEqual(data["unsupported_statements"], [unsupported_claim.statement])
        self.assertEqual(data["placeholder_hints"], [placeholder.statement])
        self.assertEqual(data["facts"], [validated_fact.model_dump(mode="json")])
        self.assertIn("unsupported_claims", result["summary"])
        self.assertIn("不能确认", result["summary"])
        self.assertIn("占位提示", result["summary"])
        self.assertEqual(fake.confirm_calls, 0)
        self.assertEqual(len(fake.generate_calls), 1)
        self.assertTrue(fake.generate_calls[0]["consented"])
        self.assertIs(fake.generate_calls[0]["resume"], resume)
        self.assertIsInstance(fake.generate_calls[0]["job"], Job)
        self.assertEqual(fake.generate_calls[0]["job"].identity, job.identity)
        self.assertIs(fake.generate_calls[0]["material_type"], MaterialType.COVER_LETTER)

    def test_generation_error_is_failed_and_existing_tools_still_registered(self):
        resume, job, state = self.trusted_context()
        self.assertTrue(state.grant_material_consent())
        fake = RecordingMaterialService(error=MaterialGenerationError("合成模型失败"))
        tool = make_generate_material_tool(fake, store=self.store)
        result = self.invoke(
            tool, {"identity": job.identity, "material_type": "resume_suggestion"}
        )
        self.assertEqual(result["status"], ToolStatus.FAILED.value)
        self.assertEqual(
            result["data"]["reason"], ToolReason.MATERIAL_GENERATION_FAILED.value
        )
        self.assertNotIn("draft", result["data"])
        self.assertNotIn("unsupported_claims", result["data"])
        self.assertIn("材料生成失败", result["summary"])
        self.assertEqual(len(fake.generate_calls), 1)
        self.assertEqual(fake.confirm_calls, 0)

        career = build_career_tools(
            session_store=ToolSessionStore(), material_service=fake
        )
        self.assertIs(career.material_service, fake)
        self.assertEqual(
            [item.name for item in career.tools],
            [
                "search_jobs",
                "match_jobs",
                "explain_job_match",
                "check_schedule_conflicts",
                "find_free_slots",
                "generate_material",
                "list_mail_events",
                "list_applications",
            ],
        )


if __name__ == "__main__":
    unittest.main()
