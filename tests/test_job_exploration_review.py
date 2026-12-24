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

    def test_corrupt_registry_returns_503_and_keeps_file(self):
        broken_path = Path(self.tmp.name) / "broken-registry.json"
        broken = '{"records": ['
        broken_path.write_text(broken, encoding="utf-8")
        self.app.state.job_exploration_service.registry = TrustedJobRegistry(broken_path)
        self.fake.result = JobSearchResult(
            source="job_radar", status=JobSearchStatus.OK, jobs=[make_job(source_job_id="corrupt")],
        )
        response = self.client.post(
            "/api/jobs/search", json={"cities": ["杭州"], "sources": ["job_radar"]},
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "job_registry_unavailable")
        self.assertEqual(broken_path.read_text(encoding="utf-8"), broken)

    def test_favorite_delete_route_clears_trusted_binding(self):
        job = make_job(source_job_id="api-delete-favorite")
        self.registry.record_jobs(
            [job], origin="search", source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )
        ref = JobReference(job_identity=job.identity, snapshot_hash=job_snapshot_hash(job))
        added = self.client.post("/api/jobs/favorites", json={
            "job_identity": ref.job_identity, "snapshot_hash": ref.snapshot_hash,
        })
        self.assertEqual(added.status_code, 200, added.text)
        self.assertEqual(self.registry.favorite_snapshot_hash(job.identity), ref.snapshot_hash)
        deleted = self.client.delete(f"/api/favorites/{job.identity}")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertTrue(deleted.json()["removed"])
        self.assertIsNone(self.registry.favorite_snapshot_hash(job.identity))


class FavoriteSnapshotConsistencyTests(unittest.TestCase):
    """同岗位重复收藏、正文变化、标题变化、旧收藏缺摘要四种情况响应与刷新一致。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.services = build_business_services(storage_backend="memory")
        self.registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        self.resume = make_resume()
        self.service = JobExplorationService(
            job_service=JobService({"job_radar": FakeProvider("job_radar", JobSearchResult(
                source="job_radar", status=JobSearchStatus.EMPTY,
            ))}),
            favorite_service=self.services.favorites,
            matching_service=MatchingService(),
            confirmed_resume_provider=lambda: self.resume,
            registry=self.registry,
        )

    def register(self, job: Job):
        self.registry.record_jobs(
            [job], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot",
        )
        return JobReference(job_identity=job.identity, snapshot_hash=job_snapshot_hash(job))

    def assert_favorite_matches(self, response, refreshed):
        self.assertEqual(response.trusted, refreshed.trusted)
        self.assertEqual(response.snapshot_hash, refreshed.snapshot_hash)
        self.assertEqual(response.source_message, refreshed.source_message)
        self.assertEqual(response.job.model_dump(mode="json"), refreshed.job.model_dump(mode="json"))

    def test_same_job_repeat_favorite_keeps_snapshot_and_can_match(self):
        job = make_job(source_job_id="repeat")
        ref = self.register(job)
        first = self.service.add_favorite_by_reference(ref)
        second = self.service.add_favorite_by_reference(ref)
        refreshed = self.service.list_favorites()[0]
        self.assertTrue(first.trusted)
        self.assertTrue(second.trusted)
        self.assert_favorite_matches(second, refreshed)
        self.assertEqual(second.snapshot_hash, ref.snapshot_hash)
        batch = self.service.match_batch(type("Req", (), {
            "scope": "favorites", "job_refs": [ref], "confirmed": True, "as_of": date.today(),
        })())
        self.assertEqual(batch.counts["condition_match"], 1)

    def test_body_change_keeps_historical_favorite_until_explicit_remove_and_readd(self):
        job = make_job(source_job_id="body-change")
        old_ref = self.register(job)
        self.assertTrue(self.service.add_favorite_by_reference(old_ref).trusted)

        changed = job.model_copy(update={"description": "岗位正文已更新，摘要字段未变"})
        new_ref = self.register(changed)
        refreshed = self.service.list_favorites()[0]
        self.assertFalse(refreshed.trusted)
        self.assertEqual(refreshed.snapshot_hash, "")
        self.assertIn("保留历史收藏", refreshed.source_message)
        self.assertEqual(refreshed.job.title, job.title)

        duplicate = self.service.add_favorite_by_reference(new_ref)
        self.assert_favorite_matches(duplicate, refreshed)
        self.assertEqual(self.registry.favorite_snapshot_hash(job.identity), old_ref.snapshot_hash)
        # 旧引用匹配仍失败，不会静默升级到新正文。
        with self.assertRaises(Exception):
            self.service.match_batch(type("Req", (), {
                "scope": "favorites", "job_refs": [old_ref], "confirmed": True, "as_of": date.today(),
            })())
        self.services.favorites.remove(job.identity)
        rebound = self.service.add_favorite_by_reference(new_ref)
        self.assertTrue(rebound.trusted)
        self.assertEqual(rebound.snapshot_hash, new_ref.snapshot_hash)
        self.assertEqual(self.registry.favorite_snapshot_hash(job.identity), new_ref.snapshot_hash)
        self.assert_favorite_matches(rebound, self.service.list_favorites()[0])

    def test_title_change_preserves_old_favorite_summary_and_requires_remove(self):
        job = make_job(source_job_id="title-change", title="原岗位名称")
        old_ref = self.register(job)
        self.assertTrue(self.service.add_favorite_by_reference(old_ref).trusted)

        changed = job.model_copy(update={"title": "更新后的岗位名称"})
        new_ref = self.register(changed)
        refreshed = self.service.list_favorites()[0]
        self.assertFalse(refreshed.trusted)
        self.assertEqual(refreshed.job.title, "原岗位名称")
        self.assertIn("保留历史收藏", refreshed.source_message)
        duplicate = self.service.add_favorite_by_reference(new_ref)
        self.assert_favorite_matches(duplicate, refreshed)
        self.services.favorites.remove(job.identity)
        rebound = self.service.add_favorite_by_reference(new_ref)
        self.assertTrue(rebound.trusted)
        self.assertEqual(rebound.job.title, "更新后的岗位名称")
        self.assertEqual(rebound.snapshot_hash, new_ref.snapshot_hash)

    def test_old_favorite_without_summary_is_not_silently_upgraded(self):
        job = make_job(source_job_id="old-favorite")
        ref = self.register(job)
        self.services.favorites.add(job)
        refreshed = self.service.list_favorites()[0]
        self.assertFalse(refreshed.trusted)
        self.assertEqual(refreshed.snapshot_hash, "")
        self.assertIn("重新搜索", refreshed.source_message)
        duplicate = self.service.add_favorite_by_reference(ref)
        self.assert_favorite_matches(duplicate, refreshed)
        self.assertIsNone(self.registry.favorite_snapshot_hash(job.identity))
        self.services.favorites.remove(job.identity)
        rebound = self.service.add_favorite_by_reference(ref)
        self.assertTrue(rebound.trusted)
        self.assertEqual(rebound.snapshot_hash, ref.snapshot_hash)

    def test_concurrent_favorite_add_only_binds_digest_of_actually_inserted_body_version(self):
        import threading
        import time

        job_a = make_job(source_job_id="concurrent-body", description="版本 A 正文")
        ref_a = self.register(job_a)
        job_b = job_a.model_copy(update={"description": "版本 B 正文"})
        ref_b = JobReference(job_identity=job_b.identity, snapshot_hash=job_snapshot_hash(job_b))
        original_add = self.services.favorites.add
        entered_a = threading.Event()
        release_a = threading.Event()
        inserted_versions = []
        lock = threading.Lock()

        def guarded_add(job):
            if job.description == job_a.description:
                entered_a.set()
                if not release_a.wait(5):
                    raise RuntimeError("等待并发释放超时")
            snapshot = self.services.favorites.get(job.identity)
            was_missing = snapshot is None
            stored = original_add(job)
            if was_missing:
                with lock:
                    inserted_versions.append(job.description)
            return stored

        self.services.favorites.add = guarded_add
        results = {}
        errors = []

        def call(name, ref):
            try:
                results[name] = self.service.add_favorite_by_reference(ref)
            except Exception as exc:  # pragma: no cover - 失败时供断言输出
                errors.append((name, exc))

        first = threading.Thread(target=call, args=("a", ref_a))
        first.start()
        self.assertTrue(entered_a.wait(5))
        # 在首个收藏持锁写仓储期间切换岗位版本，并并发发起第二版本收藏。
        self.register(job_b)
        second = threading.Thread(target=call, args=("b", ref_b))
        second.start()
        time.sleep(0.15)
        release_a.set()
        first.join(5)
        second.join(5)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(inserted_versions), 1)
        inserted = job_a if inserted_versions[0] == job_a.description else job_b
        binding = self.registry.favorite_snapshot_hash(job_a.identity)
        self.assertEqual(binding, job_snapshot_hash(inserted))
        # 当前登记表已是版本 B：收藏若实际保存的也是 B 才可信，否则保持历史收藏。
        refreshed = self.service.list_favorites()[0]
        if inserted.description == job_b.description:
            self.assertTrue(refreshed.trusted)
        else:
            self.assertFalse(refreshed.trusted)

    def test_cancel_favorite_clears_binding_pending_and_capacity_protection(self):
        job = make_job(source_job_id="cancel-favorite")
        ref = self.register(job)
        self.assertTrue(self.service.add_favorite_by_reference(ref).trusted)
        self.assertTrue(self.service.remove_favorite(job.identity))
        self.assertIsNone(self.registry.favorite_snapshot_hash(job.identity))
        self.assertNotIn(job.identity, self.service._pending_favorite_bindings)
        self.assertEqual(self.service.list_favorites(), [])
        # 取消收藏后不再占用容量保护，老记录可被后续搜索缓存淘汰。
        with patch("career.jobs.exploration_service.MAX_TRUSTED_RECORDS", 2):
            self.register(make_job(source_job_id="capacity-1"))
            self.register(make_job(source_job_id="capacity-2"))
        self.assertIsNone(self.registry.get(job.identity))

    def test_cancel_favorite_clears_failed_retry_binding_and_forget_can_retry(self):
        from career.jobs.exploration_errors import JobRegistryPersistenceError

        job = make_job(source_job_id="cancel-pending")
        ref = self.register(job)
        with patch("career.jobs.exploration_service.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(JobRegistryPersistenceError):
                self.service.add_favorite_by_reference(ref)
        self.assertIn(job.identity, self.service._pending_favorite_bindings)
        self.assertTrue(self.service.remove_favorite(job.identity))
        self.assertNotIn(job.identity, self.service._pending_favorite_bindings)
        self.assertIsNone(self.services.favorites.get(job.identity))

        job2 = make_job(source_job_id="cancel-forget-retry")
        ref2 = self.register(job2)
        self.assertTrue(self.service.add_favorite_by_reference(ref2).trusted)
        with patch("career.jobs.exploration_service.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(JobRegistryPersistenceError) as caught:
                self.service.remove_favorite(job2.identity)
        self.assertIn("重试移除", str(caught.exception))
        self.assertIsNone(self.services.favorites.get(job2.identity))
        self.assertEqual(self.registry.favorite_snapshot_hash(job2.identity), ref2.snapshot_hash)
        self.assertFalse(self.service.remove_favorite(job2.identity))
        self.assertIsNone(self.registry.favorite_snapshot_hash(job2.identity))


class ConfirmImportRetryTests(unittest.TestCase):
    def setUp(self):
        from career.jobs.exploration_models import ManualImportDraftRequest
        from career.jobs.exploration_models import ManualImportLocalDraftRequest
        from career.jobs.manual_job_models import JobDraft

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        services = build_business_services(storage_backend="memory")
        self.service = JobExplorationService(
            job_service=JobService({"job_radar": FakeProvider("job_radar", JobSearchResult(
                source="job_radar", status=JobSearchStatus.EMPTY,
            ))}),
            favorite_service=services.favorites,
            matching_service=MatchingService(),
            confirmed_resume_provider=lambda: make_resume(),
            registry=self.registry,
        )
        prepared = self.service.prepare_import(ManualImportDraftRequest(
            raw_text="岗位：Java 实习生\n公司：合成科技\n要求 Java、MySQL",
            title="Java 实习生", company="合成科技",
        ))
        self.record_id = prepared.record_id
        draft = self.service.local_draft_import(ManualImportLocalDraftRequest(
            record_id=prepared.record_id,
            draft=JobDraft(
                title="Java 实习生", company="合成科技", cities=["杭州"],
                recruit_types=[RecruitType.INTERN], description="岗位：Java 实习生",
                requirements="要求 Java、MySQL",
            ),
            expected_revision=prepared.revision,
        ))
        self.draft = draft.draft
        self.record_revision = draft.revision

    def confirm_payload(self, **draft_overrides):
        from career.jobs.exploration_models import ManualImportConfirmRequest

        draft = self.draft.model_copy(update=draft_overrides) if draft_overrides else self.draft
        return ManualImportConfirmRequest(
            record_id=self.record_id,
            draft=draft,
            acknowledged=True,
            expected_revision=self.record_revision,
        )

    def test_failed_confirm_original_request_retry_succeeds(self):
        from career.jobs.exploration_errors import JobRegistryPersistenceError

        payload = self.confirm_payload()
        with patch("career.jobs.exploration_service.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(JobRegistryPersistenceError):
                self.service.confirm_import(payload)
        self.assertIn(self.record_id, self.service._pending_import_confirmations)
        retried = self.service.confirm_import(self.confirm_payload())
        self.assertIsNotNone(retried.confirmed_item)
        self.assertEqual(retried.confirmed_item.job.title, "Java 实习生")
        self.assertIsNotNone(self.registry.get(retried.confirmed_item.job.identity))
        self.assertNotIn(self.record_id, self.service._pending_import_confirmations)

    def test_confirmed_import_rejects_reextract_and_stale_revision_requests(self):
        from career.jobs.exploration_errors import JobImportConflictError, JobImportError
        from career.jobs.exploration_models import ManualImportExtractRequest

        # revision 不一致的提取请求在调用模型前被拒绝。
        with self.assertRaises(JobImportConflictError):
            self.service.extract_import(
                ManualImportExtractRequest(
                    record_id=self.record_id,
                    consented=True,
                    expected_revision=self.record_revision + 99,
                )
            )
        confirmed = self.service.confirm_import(self.confirm_payload())
        self.assertIsNotNone(confirmed.confirmed_item)
        record_after_confirm = self.service._get_import_record(self.record_id)
        snapshot_before = record_after_confirm.confirmed
        with self.assertRaises(JobImportError):
            self.service.extract_import(
                ManualImportExtractRequest(
                    record_id=self.record_id,
                    consented=True,
                    expected_revision=record_after_confirm.revision,
                )
            )
        reread = self.service._get_import_record(self.record_id)
        self.assertEqual(reread.confirmed, snapshot_before)
        self.assertEqual(reread.draft, record_after_confirm.draft)
        # 已确认记录用陈旧 revision 再确认同样 409，不得改标题覆盖。
        with self.assertRaises(JobImportConflictError):
            self.service.confirm_import(self.confirm_payload(title="陈旧请求不应覆盖"))

    def test_failed_confirm_modified_request_is_processed_not_ignored(self):
        from career.jobs.exploration_errors import JobRegistryPersistenceError

        with patch("career.jobs.exploration_service.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(JobRegistryPersistenceError):
                self.service.confirm_import(self.confirm_payload())
        modified = self.confirm_payload(title="Java 后端实习生（已修改）")
        response = self.service.confirm_import(modified)
        self.assertIsNotNone(response.confirmed_item)
        self.assertEqual(response.confirmed_item.job.title, "Java 后端实习生（已修改）")
        recorded = self.registry.get(response.confirmed_item.job.identity)
        self.assertIsNotNone(recorded)
        self.assertEqual(recorded.job.title, "Java 后端实习生（已修改）")
        self.assertNotIn(self.record_id, self.service._pending_import_confirmations)
        refreshed = self.service._get_import_record(self.record_id)
        self.assertEqual(refreshed.draft.title, "Java 后端实习生（已修改）")


class TrustedJobRegistryReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "trusted.json"

    def test_corrupt_registry_is_reported_and_never_overwritten_with_empty_table(self):
        from career.jobs.exploration_errors import JobRegistryPersistenceError

        broken = '{"records": ['
        self.path.write_text(broken, encoding="utf-8")
        registry = TrustedJobRegistry(self.path)
        with self.assertRaises(JobRegistryPersistenceError):
            registry.list_records()
        with self.assertRaises(JobRegistryPersistenceError):
            registry.get("job_radar:synthetic-1")
        with self.assertRaises(JobRegistryPersistenceError):
            registry.record_jobs(
                [make_job()], origin="search", source_label="Job Radar",
                snapshot_kind="historical_snapshot",
            )
        with self.assertRaises(JobRegistryPersistenceError):
            registry.remember_favorite_reference("job_radar:synthetic-1", "a" * 64)
        self.assertEqual(self.path.read_text(encoding="utf-8"), broken)
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_save_failure_rolls_back_memory_and_disk_then_retry_succeeds(self):
        from career.jobs.exploration_errors import JobRegistryPersistenceError

        registry = TrustedJobRegistry(self.path)
        original = make_job(source_job_id="original")
        registry.record_jobs(
            [original], origin="search", source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )
        before = self.path.read_text(encoding="utf-8")
        added = make_job(source_job_id="added")
        with patch("career.jobs.exploration_service.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(JobRegistryPersistenceError):
                registry.record_jobs(
                    [added], origin="search", source_label="Job Radar",
                    snapshot_kind="historical_snapshot",
                )
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertIsNone(registry.get(added.identity))
        self.assertIsNotNone(registry.get(original.identity))
        self.assertEqual(list(self.dir.glob("*.tmp")), [])
        # 恢复写入后同一操作可重试。
        registry.record_jobs(
            [added], origin="search", source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )
        reloaded = TrustedJobRegistry(self.path)
        self.assertIsNotNone(reloaded.get(added.identity))

    def test_favorite_saved_but_binding_save_failed_can_retry(self):
        from career.jobs.exploration_errors import JobRegistryPersistenceError

        services = build_business_services(storage_backend="memory")
        registry = TrustedJobRegistry(self.path)
        job = make_job(source_job_id="retry-binding")
        registry.record_jobs(
            [job], origin="search", source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )
        service = JobExplorationService(
            job_service=JobService({"job_radar": FakeProvider("job_radar", JobSearchResult(
                source="job_radar", status=JobSearchStatus.EMPTY,
            ))}),
            favorite_service=services.favorites,
            matching_service=MatchingService(),
            confirmed_resume_provider=lambda: make_resume(),
            registry=registry,
        )
        ref = JobReference(job_identity=job.identity, snapshot_hash=job_snapshot_hash(job))
        with patch("career.jobs.exploration_service.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(JobRegistryPersistenceError) as caught:
                service.add_favorite_by_reference(ref)
        self.assertIn("收藏已保存", str(caught.exception))
        self.assertIsNotNone(services.favorites.get(job.identity))
        self.assertIsNone(registry.favorite_snapshot_hash(job.identity))
        self.assertFalse(service.list_favorites()[0].trusted)
        # 重试补写可信绑定，不需要移除重新收藏。
        retried = service.add_favorite_by_reference(ref)
        self.assertTrue(retried.trusted)
        self.assertEqual(retried.snapshot_hash, ref.snapshot_hash)
        self.assertEqual(registry.favorite_snapshot_hash(job.identity), ref.snapshot_hash)
        self.assertTrue(service.list_favorites()[0].trusted)

    def test_concurrent_writers_keep_valid_registry_without_temp_leftovers(self):
        from concurrent.futures import ThreadPoolExecutor

        registry = TrustedJobRegistry(self.path)

        def write(index: int):
            job = make_job(source_job_id=f"concurrent-{index}", title=f"并发岗位 {index}")
            registry.record_jobs(
                [job], origin="search", source_label="Job Radar",
                snapshot_kind="historical_snapshot",
            )
            registry.remember_favorite_reference(job.identity, job_snapshot_hash(job))

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(write, range(40)))
        import json

        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["records"]), 40)
        self.assertEqual(len(payload["favorite_refs"]), 40)
        self.assertEqual(list(self.dir.glob("*.tmp")), [])
        reloaded = TrustedJobRegistry(self.path)
        self.assertEqual(len(reloaded.list_records(limit=100)), 40)

    def test_capacity_eviction_never_removes_manual_import_records(self):
        from unittest.mock import patch as mock_patch

        registry = TrustedJobRegistry(self.path)
        manual = make_job(source="manual", source_job_id="manual-1", title="人工核验岗位")
        with mock_patch("career.jobs.exploration_service.MAX_TRUSTED_RECORDS", 3):
            registry.record_jobs(
                [manual], origin="manual_import", source_label="手动导入",
                snapshot_kind="manual_import", source_status="saved",
            )
            for index in range(5):
                registry.record_jobs(
                    [make_job(source_job_id=f"search-{index}")],
                    origin="search", source_label="Job Radar",
                    snapshot_kind="historical_snapshot",
                )
        ids = {record.identity for record in registry.list_records(limit=100)}
        self.assertIn(manual.identity, ids)
        self.assertEqual(len(ids), 3)

    def test_registry_path_uses_configured_env_override(self):
        import os

        custom = self.dir / "custom" / "trusted.json"
        with patch.dict(os.environ, {"CAREERFLOW_TRUSTED_JOBS_FILE": str(custom)}):
            self.assertEqual(TrustedJobRegistry().path, custom)


if __name__ == "__main__":
    unittest.main()