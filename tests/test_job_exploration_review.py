"""P6-C4 审查整改回归：可信边界、精确交接、分类排序与失效保护。"""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.business_services import build_business_services
from career.jobs.exploration_models import JobReference, job_snapshot_hash
from career.jobs.exploration_service import JobExplorationService, TrustedJobRegistry
from career.jobs.models import (
    Job, JobFreshness, JobQuery, JobSearchResult, JobSearchStatus, JobStatus, RecruitType,
)
from career.jobs.service import JobService
from career.matching.service import MatchingService
from career.resume_store import ResumeStore
from career.resume_workspace import ResumeWorkspaceService
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile, Skill

CONFIRMED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def make_resume(**overrides) -> ConfirmedResume:
    data = dict(
        profile=ResumeProfile(
            grade=EvidenceFact(value="", evidence=""),
            skills=[Skill(name="Java", evidence="Java"), Skill(name="Spring Boot", evidence="Spring Boot")],
        ),
        preferences=JobPreferences(target_cities=["杭州"], target_roles=["Java 后端开发实习生"]),
        confirmed_at=CONFIRMED_AT,
    )
    data.update(overrides)
    return ConfirmedResume(**data)


def make_job(**overrides) -> Job:
    data = dict(
        source="job_radar",
        source_job_id="synthetic-1",
        title="Java 后端开发实习生",
        company="合成示例科技",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        recruit_labels=["实习"],
        requirements="熟悉 Java、Spring Boot、MySQL。",
        description="参与后端开发，要求 Java、Spring Boot、MySQL。",
        deadline=date(2099, 1, 1),
    )
    data.update(overrides)
    return Job(**data)


class FakeProvider:
    def __init__(self, source: str, result: JobSearchResult):
        self.source = source
        self.result = result
        self.queries: list[JobQuery] = []

    def search(self, query: JobQuery) -> JobSearchResult:
        self.queries.append(query)
        return self.result


class ReviewServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        self.resume = make_resume()
        self.current = {"resume": self.resume}
        self.fake = FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.EMPTY,
        ))
        self.service = JobExplorationService(
            job_service=JobService({"job_radar": self.fake}),
            matching_service=MatchingService(),
            confirmed_resume_provider=lambda: self.current["resume"],
            registry=self.registry,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_classification_distinguishes_unverifiable_review_hard_and_risk(self):
        # 真实搜索常见的 social 岗位：recruit_type=UNKNOWN 属系统无对应判断能力，不推入 needs_review。
        social = make_job(source_job_id="social", recruit_types=[RecruitType.SOCIAL],
                          recruit_labels=["社招"], freshness=JobFreshness.STALE)
        review = make_job(source_job_id="review", degree_min="本科", deadline=date(2099, 1, 1))
        hard = make_job(source_job_id="hard", status=JobStatus.CLOSED)
        better = make_job(source_job_id="better", requirements="熟悉 Java、Spring Boot、MySQL、Redis。",
                          title="Java 后端开发实习生", cities=["杭州"], deadline=date(2099, 1, 1))
        jobs = [social, review, hard, better]
        self.registry.record_jobs(jobs, origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot")
        refs = [JobReference(job_identity=j.identity, snapshot_hash=job_snapshot_hash(j)) for j in jobs]
        batch = self.service.match_batch(type("Req", (), {
            "scope": "search", "job_refs": refs, "confirmed": True, "as_of": date(2026, 12, 22)
        })())
        by_id = {m.item.job.source_job_id: m for m in batch.matches}
        self.assertEqual(by_id["social"].category, "condition_match")
        self.assertEqual(by_id["social"].unverifiable_criteria_count, 1)
        self.assertTrue(any("招聘信息可能已过期" in flag for flag in by_id["social"].risk_flags))
        self.assertEqual(by_id["review"].category, "needs_review")
        self.assertEqual(by_id["review"].review_criteria_count, 1)
        self.assertEqual(by_id["hard"].category, "hard_mismatch")
        self.assertEqual(by_id["better"].category, "condition_match")
        self.assertEqual(batch.counts["condition_match"], 2)
        self.assertEqual(batch.counts["needs_review"], 1)
        self.assertEqual(batch.counts["hard_mismatch"], 1)
        # 同类内按真实偏好符合、技能依据、通过数排序：better 应与 social 同属条件匹配。
        categories = [m.category for m in batch.matches]
        self.assertEqual(categories[:2], ["condition_match", "condition_match"])
        self.assertEqual(categories[-1], "hard_mismatch")
        self.assertGreaterEqual(by_id["better"].skill_evidence_count, by_id["social"].skill_evidence_count)
        self.assertFalse(any(c.verdict == "pass" and c.kind == "recruit_type" for c in by_id["social"].criteria))

    def test_favorite_reconstruction_never_creates_trusted_record(self):
        from career.business_services import FavoriteService
        from career.db.memory_repository import MemoryFavoriteRepository
        favorite_service = FavoriteService(MemoryFavoriteRepository())
        self.service.favorite_service = favorite_service
        forged = make_job(source="manual", source_job_id="forged-favorite", title="伪造岗位", company="伪造公司")
        favorite_service.add(forged)
        items = self.service.list_favorites()
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0].trusted)
        self.assertEqual(items[0].snapshot_hash, "")
        self.assertIn("重新搜索", items[0].source_message)
        self.assertIsNone(self.registry.get(forged.identity))
        with self.assertRaises(Exception):
            self.registry.require(forged.identity, "0" * 64)

    def test_session_target_binding_and_stale_invalidation(self):
        from career.assistant.service import AssistantService
        from career.assistant.store import AssistantStore
        assistant = AssistantService(
            services=build_business_services(storage_backend="memory"),
            store=AssistantStore(str(Path(self.tmp.name) / "assistant.db")),
            confirmed_resume_provider=lambda: self.resume,
        )
        self.service.assistant_service = assistant
        session_a = assistant.create_session(title="岗位分析 A")["id"]
        session_b = assistant.create_session(title="岗位分析 B")["id"]
        target = make_job(source_job_id="target", company="甲公司", title="同名岗位")
        other = make_job(source_job_id="other", company="乙公司", title="同名岗位")
        self.registry.record_jobs([target], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot")
        assistant.set_trusted_jobs(session_b, [other])
        req = type("Req", (), {"session_id": session_a, "job_identity": target.identity,
                              "snapshot_hash": job_snapshot_hash(target)})()
        response = self.service.handoff_job(req)
        self.assertEqual(response.job_identity, target.identity)
        self.assertEqual(response.session_id, session_a)
        self.assertTrue(response.is_current)
        self.assertIn(target.identity, response.target_prompt_ref)
        target_info = self.service.get_handoff_target(session_a)
        self.assertEqual(target_info["job_identity"], target.identity)
        self.assertTrue(target_info["is_current"])
        state_a = assistant.session_store.for_session(session_a)
        state_b = assistant.session_store.for_session(session_b)
        # 同一份服务端可信上下文绑定了精确目标快照，另一个会话看不到该目标。
        self.assertEqual(state_a.handoff_target.identity, target.identity)
        self.assertEqual(state_a.handoff_target.snapshot_hash, job_snapshot_hash(target))
        self.assertTrue(state_a.handoff_target_is_current())
        self.assertIsNone(state_b.handoff_target)
        self.assertEqual(state_b.job(other.identity).company, "乙公司")
        # 给模型的上下文说明含岗位名/公司，不暴露快照摘要或身份引用。
        note = assistant._trusted_target_note(session_a)
        self.assertIn("同名岗位", note)
        self.assertIn("甲公司", note)
        self.assertNotIn(job_snapshot_hash(target), note)
        self.assertIn("省略 job_identity", note)
        # 快照变化后目标绑定失效；工具执行前的校验器来自可信登记表。
        changed = target.model_copy(update={"title": "同名岗位（已更新）"})
        self.registry.record_jobs([changed], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot")
        self.assertFalse(self.service.get_handoff_target(session_a)["is_current"])
        self.assertFalse(state_a.handoff_target_is_current())
        with self.assertRaises(Exception):
            self.service.handoff_job(req)
        # 会话内的交接快照没有被改写；但登记表失效后不再允许使用。
        self.assertEqual(state_a.job(target.identity).title, "同名岗位")

    def test_match_batch_validity_checks_resume_date_and_snapshot(self):
        job = make_job(source_job_id="stability")
        self.registry.record_jobs([job], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot")
        ref = JobReference(job_identity=job.identity, snapshot_hash=job_snapshot_hash(job))
        req = type("Req", (), {"scope": "search", "job_refs": [ref], "confirmed": True,
                              "as_of": date.today()})()
        batch = self.service.match_batch(req)
        self.assertTrue(self.service.get_match_batch(batch.batch_id).is_current)
        self.current["resume"] = make_resume(confirmed_at=datetime(2026, 12, 22, tzinfo=timezone.utc))
        self.assertFalse(self.service.get_match_batch(batch.batch_id).is_current)
        self.current["resume"] = self.resume
        changed = job.model_copy(update={"description": "岗位正文已更新"})
        self.registry.record_jobs([changed], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot")
        self.assertFalse(self.service.get_match_batch(batch.batch_id).is_current)


class ReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.resume = make_resume()
        resume_store = ResumeStore(str(Path(self.tmp.name) / "resume.db"))
        workspace = ResumeWorkspaceService(resume_store)
        self.services = build_business_services(storage_backend="memory")
        self.app = create_app(
            services=self.services,
            storage_backend="memory",
            resume_workspace=workspace,
            assistant_store_path=str(Path(self.tmp.name) / "assistant.db"),
        )
        self.registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        self.fake = FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.EMPTY,
        ))
        self.app.state.job_exploration_service = JobExplorationService(
            job_service=JobService({"job_radar": self.fake}),
            favorite_service=self.services.favorites,
            matching_service=MatchingService(),
            assistant_service=self.app.state.assistant_service,
            confirmed_resume_provider=lambda: self.resume,
            registry=self.registry,
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_forged_favorite_cannot_escalate_to_trusted_match_or_handoff(self):
        forged = make_job(source="manual", source_job_id="forged-browser-job", title="伪造岗位", company="伪造公司")
        # 旧接口保持 Streamlit 兼容，但绝不写入可信登记表。
        self.assertEqual(self.client.post("/api/favorites", json={"job": forged.model_dump(mode="json")}).status_code, 201)
        favorites = self.client.get("/api/jobs/favorites").json()
        self.assertEqual(len(favorites), 1)
        self.assertFalse(favorites[0]["trusted"])
        self.assertEqual(favorites[0]["snapshot_hash"], "")
        self.assertIsNone(self.registry.get(forged.identity))
        forged_ref = {"job_identity": forged.identity, "snapshot_hash": "0" * 64}
        self.assertEqual(self.client.post("/api/jobs/favorites", json=forged_ref).status_code, 404)
        session = self.client.post("/api/assistant/sessions", json={"title": "反向测试"}).json()["id"]
        self.assertEqual(self.client.post("/api/jobs/trusted-handoff", json={"session_id": session, **forged_ref}).status_code, 404)
        self.assertEqual(self.client.post("/api/jobs/match/batch", json={
            "scope": "favorites", "job_refs": [forged_ref], "confirmed": True,
        }).status_code, 404)
        # 旧宿主可信岗位接口未配置令牌时仍禁止浏览器直接注入。
        host_payload = {"jobs": [forged.model_dump(mode="json")]}
        self.assertEqual(self.client.post(
            f"/api/assistant/sessions/{session}/trusted-jobs", json=host_payload,
        ).status_code, 403)

    def test_reference_favorite_and_exact_handoff_endpoints(self):
        job_a = make_job(source_job_id="same", company="甲公司", title="同名岗位")
        job_b = make_job(source_job_id="same-b", company="乙公司", title="同名岗位")
        self.fake.result = JobSearchResult(source="job_radar", status=JobSearchStatus.OK, jobs=[job_a, job_b])
        search = self.client.post("/api/jobs/search", json={"cities": ["杭州"], "sources": ["job_radar"]}).json()
        ref_a = {"job_identity": job_a.identity, "snapshot_hash": job_snapshot_hash(job_a)}
        ref_b = {"job_identity": job_b.identity, "snapshot_hash": job_snapshot_hash(job_b)}
        self.assertEqual(len(search["jobs"]), 2)
        self.assertEqual(self.client.post("/api/jobs/favorites", json=ref_a).status_code, 200)
        favorites = self.client.get("/api/jobs/favorites").json()
        self.assertEqual(len(favorites), 1)
        self.assertTrue(favorites[0]["trusted"])
        session = self.client.post("/api/assistant/sessions", json={"title": "独立岗位分析"}).json()["id"]
        handoff = self.client.post("/api/jobs/trusted-handoff", json={"session_id": session, **ref_a})
        self.assertEqual(handoff.status_code, 200)
        self.assertEqual(handoff.json()["job_identity"], job_a.identity)
        self.assertIn(job_a.identity, handoff.json()["target_prompt_ref"])
        target = self.client.get(f"/api/jobs/trusted-handoff/{session}").json()
        self.assertEqual(target["job_identity"], job_a.identity)
        self.assertTrue(target["is_current"])
        self.assertEqual(target["snapshot_hash"], ref_a["snapshot_hash"])
        # 乙公司同名岗位不能通过会话目标校验。
        self.assertNotEqual(ref_a["snapshot_hash"], ref_b["snapshot_hash"])


if __name__ == "__main__":
    unittest.main()