"""P6-C4 精确岗位交接回归：服务端交接目标、快照固定、执行前校验与跨会话隔离。"""
from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace

from career.agent_tools.job_tools import (
    SESSION_CONFIG_KEY,
    make_explain_job_match_tool,
    make_match_jobs_tool,
    make_search_jobs_tool,
)
from career.agent_tools.material_tools import make_generate_material_tool
from career.agent_tools.models import ToolReason, ToolStatus
from career.agent_tools.session_state import ToolSessionStore
from career.jobs.exploration_models import job_snapshot_hash
from career.jobs.models import Job, JobSearchResult, JobSearchStatus, RecruitType
from career.jobs.service import JobService
from career.matching.service import MatchingService
from career.materials import MaterialGenerationError
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile, Skill

CONFIRMED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
SESSION_A = "synthetic-handoff-a"
SESSION_B = "synthetic-handoff-b"


def make_resume() -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            skills=[Skill(name="Java", evidence="熟悉 Java"), Skill(name="Spring Boot", evidence="Spring Boot")],
        ),
        preferences=JobPreferences(target_cities=["杭州"], target_roles=["Java 后端开发实习生"]),
        confirmed_at=CONFIRMED_AT,
    )


def make_job(*, source_job_id: str = "target-1", **overrides: object) -> Job:
    data: dict[str, object] = dict(
        source="job_radar",
        source_job_id=source_job_id,
        title="Java 后端开发实习生",
        company="合成示例科技",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        recruit_labels=["实习"],
        description="交接时的原始岗位描述：参与后端服务开发，使用 Java、Spring Boot。",
        requirements="熟悉 Java、Spring Boot。",
        deadline=date(2099, 1, 1),
    )
    data.update(overrides)
    return Job(**data)


class FakeProvider:
    def __init__(self, source: str, jobs: list[Job]):
        self.source = source
        self.jobs = jobs

    def search(self, query):
        return JobSearchResult(source=self.source, status=JobSearchStatus.OK, jobs=list(self.jobs))


class RecordingExplanation:
    def __init__(self):
        self.calls: list[Job] = []

    def explain(self, resume, job, *, as_of, consented):
        self.calls.append(job)
        raise RuntimeError("test stops before a real model call")


class RecordingMaterial:
    def __init__(self):
        self.calls: list[tuple[Job, object, bool]] = []

    def generate(self, resume, job, material_type, *, consented=False):
        self.calls.append((job, material_type, consented))
        raise MaterialGenerationError("test stops before a real model call")


class HandoffTargetToolTests(unittest.TestCase):
    def setUp(self):
        self.store = ToolSessionStore()
        self.state = self.store.for_session(SESSION_A)
        self.state.confirmed_resume = make_resume()
        self.assertTrue(self.state.grant_consent())
        self.assertTrue(self.state.grant_material_consent())
        self.original = make_job()
        self.state.remember_jobs([self.original])
        self.valid = {"value": True}
        self.state.bind_handoff_target(
            self.original.identity,
            job_snapshot_hash(self.original),
            validator=lambda identity, snapshot_hash: self.valid["value"],
        )
        self.addCleanup(self.store.clear)

    def runtime(self, session_id: str = SESSION_A):
        return SimpleNamespace(config={"configurable": {SESSION_CONFIG_KEY: session_id}})

    def test_authorization_token_not_reused_for_resume_and_handoff_round_trip(self):
        state = ToolSessionStore().for_session("round-trip")
        resume_a = make_resume()
        resume_b = resume_a.model_copy(update={
            "confirmed_at": datetime(2027, 2, 1, 9, 0, tzinfo=timezone.utc),
        })
        state.confirmed_resume = resume_a
        token_a = state.authorization_context_token()
        state.confirmed_resume = resume_b
        token_b = state.authorization_context_token()
        state.confirmed_resume = resume_a
        token_a_again = state.authorization_context_token()
        self.assertNotEqual(token_a, token_b)
        self.assertNotEqual(token_a, token_a_again)

        target_a = make_job(source_job_id="round-trip-a")
        target_b = make_job(source_job_id="round-trip-b")
        state.remember_jobs([target_a, target_b])
        state.bind_handoff_target(
            target_a.identity, job_snapshot_hash(target_a), validator=lambda *_: True,
        )
        handoff_a = state.authorization_context_token()
        state.bind_handoff_target(
            target_b.identity, job_snapshot_hash(target_b), validator=lambda *_: True,
        )
        state.bind_handoff_target(
            target_a.identity, job_snapshot_hash(target_a), validator=lambda *_: True,
        )
        handoff_a_again = state.authorization_context_token()
        self.assertNotEqual(handoff_a, handoff_a_again)
        self.assertNotEqual(token_a_again, handoff_a)

    def invoke(self, tool, arguments: dict | None = None, *, session_id: str = SESSION_A) -> dict:
        return tool.func(runtime=self.runtime(session_id), **(arguments or {}))

    def test_match_jobs_can_use_bound_target_without_identity_or_research(self):
        tool = make_match_jobs_tool(MatchingService(), store=self.store, as_of=lambda: date(2026, 12, 22))
        result = self.invoke(tool)
        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(result["data"]["matched_count"], 1)
        self.assertEqual(result["data"]["matches"][0]["identity"], self.original.identity)

    def test_explain_job_match_and_material_use_the_handoff_snapshot_without_identity(self):
        explanation = RecordingExplanation()
        explain = make_explain_job_match_tool(explanation, store=self.store, as_of=lambda: date(2026, 12, 22))
        explain_result = self.invoke(explain)
        self.assertEqual(explain_result["status"], ToolStatus.FAILED.value)
        self.assertEqual(len(explanation.calls), 1)
        self.assertEqual(explanation.calls[0].description, self.original.description)
        self.assertEqual(job_snapshot_hash(explanation.calls[0]), job_snapshot_hash(self.original))

        material = RecordingMaterial()
        material_tool = make_generate_material_tool(material, store=self.store)
        material_result = self.invoke(material_tool, {"material_type": "cover_letter"})
        self.assertEqual(material_result["status"], ToolStatus.FAILED.value)
        self.assertEqual(len(material.calls), 1)
        job, material_type, consented = material.calls[0]
        self.assertEqual(job.description, self.original.description)
        self.assertEqual(job_snapshot_hash(job), job_snapshot_hash(self.original))
        self.assertEqual(material_type.value, "cover_letter")
        self.assertTrue(consented)

    def test_search_same_identity_does_not_overwrite_bound_snapshot(self):
        changed = make_job(description="重新搜索得到的更新正文（不应覆盖交接快照）", requirements="新的要求")
        provider = FakeProvider("job_radar", [changed])
        search = make_search_jobs_tool(JobService({"job_radar": provider}), store=self.store)
        result = self.invoke(search, {"keyword": "Java"})
        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(result["data"]["handoff_snapshot_preserved_count"], 1)
        self.assertIn("没有覆盖", result["summary"])
        self.assertEqual(self.state.job(self.original.identity).description, self.original.description)
        self.assertEqual(self.state.handoff_snapshot_preserved, 1)
        self.assertTrue(self.state.handoff_target_is_current())

    def test_invalid_target_is_rejected_before_any_tool_work(self):
        self.valid["value"] = False
        explanation = RecordingExplanation()
        material = RecordingMaterial()
        matching = make_match_jobs_tool(MatchingService(), store=self.store, as_of=lambda: date(2026, 12, 22))
        explain = make_explain_job_match_tool(explanation, store=self.store, as_of=lambda: date(2026, 12, 22))
        material_tool = make_generate_material_tool(material, store=self.store)
        results = [
            self.invoke(matching),
            self.invoke(matching, {"job_identities": [self.original.identity]}),
            self.invoke(explain),
            self.invoke(material_tool, {"material_type": "cover_letter"}),
        ]
        for result in results:
            self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
            self.assertEqual(result["data"]["reason"], ToolReason.HANDOFF_TARGET_INVALID.value)
            self.assertIn("重新交接", result["message"])
        self.assertEqual(explanation.calls, [])
        self.assertEqual(material.calls, [])

    def test_other_session_has_no_target_and_normal_multi_job_search_still_works(self):
        other_state = self.store.for_session(SESSION_B)
        self.assertIsNone(other_state.handoff_target)
        other_state.confirmed_resume = make_resume()
        self.assertTrue(other_state.grant_consent())
        self.assertIsNone(other_state.job(self.original.identity))
        matching = make_match_jobs_tool(MatchingService(), store=self.store, as_of=lambda: date(2026, 12, 22))
        missing_target = self.invoke(matching, session_id=SESSION_B)
        self.assertEqual(missing_target["status"], ToolStatus.FAILED.value)
        self.assertEqual(missing_target["data"]["reason"], ToolReason.INVALID_ARGUMENT.value)
        self.assertIn("没有岗位探索交接的目标岗位", missing_target["message"])

        job_a = make_job(source_job_id="cmp-a", title="Java 后端开发实习生")
        job_b = make_job(source_job_id="cmp-b", title="Java 平台开发实习生", cities=["上海"])
        other_state.remember_jobs([job_a, job_b])
        multi = self.invoke(matching, {"job_identities": [job_a.identity, job_b.identity]}, session_id=SESSION_B)
        self.assertEqual(multi["status"], ToolStatus.OK.value)
        self.assertEqual(multi["data"]["matched_count"], 2)

    def test_bind_requires_matching_snapshot_and_same_session_job(self):
        with self.assertRaises(ValueError):
            self.state.bind_handoff_target(self.original.identity, "0" * 64, validator=lambda *_: True)
        with self.assertRaises(ValueError):
            self.store.for_session("empty").bind_handoff_target(self.original.identity, job_snapshot_hash(self.original))


class AssistantDisplayCopyTests(unittest.TestCase):
    def test_search_block_uses_chinese_labels_without_changing_raw_values(self):
        from career.assistant.mapping import _search_block

        block = _search_block("block-1", {"summary": "ok", "data": {"jobs": [{
            "identity": "job_radar:x", "title": "合成岗位", "company": "合成公司",
            "recruit_types": ["social"], "status": "listed", "freshness": "stale",
            "source": "job_radar", "source_label": "Job Radar",
        }]}})
        lines = " ".join(block["items"][0]["lines"])
        self.assertIn("招聘类型：社招", lines)
        self.assertIn("招聘信息可能已过期", lines)
        self.assertNotIn("social", lines)
        self.assertNotIn("stale", lines)

    def test_match_item_shows_plain_verdict_and_drops_duplicate_technical_gaps(self):
        from career.assistant.mapping import _match_item

        item = _match_item({
            "identity": "job_radar:x", "title": "合成岗位", "company": "合成公司",
            "criteria": [{
                "kind": "recruit_type", "verdict": "unknown", "verdict_label": "信息不足，待核实",
                "requirement": "intern", "reason": "岗位招聘类型为 实习；当前简历模型不包含招聘类型偏好，不做资格判断。",
            }],
            "gaps": [
                "[待确认] recruit_type：岗位招聘类型为 实习；当前简历模型不包含招聘类型偏好，不做资格判断。",
                "[数据时效] 招聘信息可能已过期，请核实是否仍在招聘。",
            ],
            "preference_mismatches": [],
        })
        checks = " | ".join(item["checks"])
        self.assertTrue(any(text.startswith("信息不足，待核实：实习：") for text in item["checks"]))
        self.assertIn("招聘信息可能已过期", checks)
        self.assertNotIn("recruit_type", checks)
        self.assertNotIn("intern", checks)
        self.assertNotIn("[待确认]", checks)


if __name__ == "__main__":
    unittest.main()