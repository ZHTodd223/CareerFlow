"""P6-C4 岗位探索：真实搜索边界、可信岗位登记、规则匹配与受控助手交接回归。"""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.business_services import build_business_services
from career.jobs.exploration_models import (
    JobExplorationMatchRequest,
    JobExplorationSearchRequest,
    JobReference,
    ManualImportConfirmRequest,
    ManualImportDraftRequest,
    ManualImportExtractRequest,
    ManualImportLocalDraftRequest,
    TrustedJobHandoffRequest,
    job_snapshot_hash,
)
from career.jobs.exploration_service import JobExplorationService, TrustedJobRegistry
from career.jobs.manual_job_models import JobDraft
from career.jobs.manual_job_service import ManualJobService
from career.jobs.models import (
    Job,
    JobFreshness,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobStatus,
    RecruitType,
)
from career.jobs.service import JobService
from career.matching.service import MatchingService
from career.resume.store import ResumeStore
from career.resume.workspace import ResumeWorkspaceService
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

CONFIRMED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def make_resume(*, target_cities=None, target_roles=None, confirmed_at=CONFIRMED_AT) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(grade=EvidenceFact(value="", evidence="")),
        preferences=JobPreferences(
            target_cities=target_cities or [],
            target_roles=target_roles or [],
        ),
        confirmed_at=confirmed_at,
    )


def make_job(**overrides) -> Job:
    data = {
        "source": "job_radar",
        "source_job_id": "synthetic-1",
        "title": "Java 后端开发实习生",
        "company": "合成示例科技",
        "cities": ["杭州"],
        "description": "参与后端开发，要求 Java、Spring Boot、MySQL。",
        "requirements": "熟悉 Java、Spring Boot、MySQL。",
    }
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


class JobExplorationServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        self.resume = make_resume(target_cities=["杭州"])
        self.current_resume = {"value": self.resume}

    def tearDown(self):
        self.tmp.cleanup()

    def _service(self, providers, *, favorite_service=None, assistant_service=None):
        return JobExplorationService(
            job_service=JobService(providers),
            favorite_service=favorite_service,
            matching_service=MatchingService(),
            assistant_service=assistant_service,
            confirmed_resume_provider=lambda: self.current_resume["value"],
            registry=self.registry,
        )

    def test_multi_city_search_reports_offerdao_coverage_and_partial_failure(self):
        cities = [f"城{i}" for i in range(11)]
        radar = FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.OK, jobs=[make_job(cities=["城9"])],
        ))
        offerdao = FakeProvider("offerdao", JobSearchResult(
            source="offerdao", status=JobSearchStatus.FAILED, message="OfferDao 连接超时",
        ))
        service = self._service({"job_radar": radar, "offerdao": offerdao})
        response = service.search(JobExplorationSearchRequest(cities=cities, limit=20))
        self.assertEqual(len(response.jobs), 1)
        self.assertEqual(radar.queries[0].cities, cities)
        self.assertEqual(offerdao.queries[0].cities, cities[:8])
        self.assertEqual(response.source_statuses[1].uncovered_cities, cities[8:])
        self.assertTrue(any("未查询" in warning for warning in response.warnings))
        self.assertTrue(any("OfferDao 连接超时" in warning for warning in response.warnings))
        self.assertEqual(response.jobs[0].snapshot_hash, job_snapshot_hash(response.jobs[0].job))

    def test_cross_source_dedupe_keeps_identity_order(self):
        radar_job = make_job(source="job_radar", source_job_id="1", cities=["杭州"])
        offer_job = make_job(
            source="offerdao", source_job_id="a", cities=["杭州"],
            description="参与后端开发，要求 Java、Spring Boot、MySQL。",
            requirements="熟悉 Java、Spring Boot、MySQL。",
        )
        radar = FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.OK, jobs=[radar_job, radar_job],
        ))
        offerdao = FakeProvider("offerdao", JobSearchResult(
            source="offerdao", status=JobSearchStatus.OK, jobs=[offer_job],
        ))
        service = self._service({"job_radar": radar, "offerdao": offerdao})
        response = service.search(JobExplorationSearchRequest(cities=["杭州"], limit=20))
        self.assertEqual(len(response.jobs), 2)
        self.assertEqual([item.job.identity for item in response.jobs], [radar_job.identity, offer_job.identity])
        self.assertEqual(response.deduplicated_count, 1)

    def test_batch_match_categories_and_no_model_call(self):
        matched = make_job(source_job_id="ok", deadline=date(2099, 1, 1))
        review = make_job(source_job_id="review", degree_min="本科")
        hard = make_job(source_job_id="hard", status=JobStatus.CLOSED)
        unmatched = make_job(source_job_id="later", cities=["上海"], degree_min=None, deadline=date(2099, 1, 1))
        jobs = [matched, review, hard, unmatched]
        self.registry.record_jobs(
            jobs, origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot",
        )
        refs = [JobReference(job_identity=j.identity, snapshot_hash=job_snapshot_hash(j)) for j in jobs]
        service = self._service({"job_radar": FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.EMPTY,
        ))})
        with patch("career.matching.service.MatchingService.match", wraps=service.matching_service.match) as spy:
            batch = service.match_batch(JobExplorationMatchRequest(
                scope="search", job_refs=refs[:3], confirmed=True, as_of=date(2026, 12, 22),
            ))
        spy.assert_called_once()
        self.assertEqual([m.category for m in batch.matches], ["condition_match", "needs_review", "hard_mismatch"])
        self.assertEqual(batch.counts["condition_match"], 1)
        self.assertEqual(batch.counts["needs_review"], 1)
        self.assertEqual(batch.counts["hard_mismatch"], 1)
        self.assertEqual(batch.counts["unmatched"], 0)
        # 未匹配岗位仍留在列表中，由前端按 category=unmatched 展示。
        self.assertTrue(batch.is_current)

    def test_match_invalidation_on_resume_and_snapshot_change(self):
        job = make_job(source_job_id="change", deadline=date(2099, 1, 1))
        self.registry.record_jobs(
            [job], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot",
        )
        ref = JobReference(job_identity=job.identity, snapshot_hash=job_snapshot_hash(job))
        service = self._service({"job_radar": FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.EMPTY,
        ))})
        batch = service.match_batch(JobExplorationMatchRequest(
            scope="search", job_refs=[ref], confirmed=True, as_of=date.today(),
        ))
        self.assertTrue(service.get_match_batch(batch.batch_id).is_current)
        self.current_resume["value"] = make_resume(confirmed_at=datetime(2026, 12, 22, tzinfo=timezone.utc))
        stale_by_resume = service.get_match_batch(batch.batch_id)
        self.assertFalse(stale_by_resume.is_current)
        self.assertIn("简历版本已变化", stale_by_resume.stale_reason)
        self.current_resume["value"] = self.resume
        changed = job.model_copy(update={"title": "岗位标题更新"})
        self.registry.record_jobs(
            [changed], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot",
        )
        stale_by_job = service.get_match_batch(batch.batch_id)
        self.assertFalse(stale_by_job.is_current)
        self.assertIn("快照已变化", stale_by_job.stale_reason)
        with self.assertRaises(Exception):
            service.registry.require(ref.job_identity, ref.snapshot_hash)

    def test_match_requires_confirmation_and_rejects_forged_reference(self):
        service = self._service({"job_radar": FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.EMPTY,
        ))})
        with self.assertRaises(Exception):
            service.match_batch(JobExplorationMatchRequest(
                scope="search", job_refs=[JobReference(
                    job_identity="job_radar:1", snapshot_hash="0" * 64,
                )], confirmed=False,
            ))
        with self.assertRaises(Exception):
            service.match_batch(JobExplorationMatchRequest(
                scope="search", job_refs=[JobReference(
                    job_identity="job_radar:missing", snapshot_hash="0" * 64,
                )], confirmed=True,
            ))

    def test_manual_import_local_draft_no_model_and_confirm_registers_trusted_job(self):
        service = self._service({"job_radar": FakeProvider("job_radar", JobSearchResult(
            source="job_radar", status=JobSearchStatus.EMPTY,
        ))})
        prepared = service.prepare_import(ManualImportDraftRequest(
            raw_text="岗位：Java 实习生\n公司：合成科技\n要求 Java、MySQL",
            title="Java 实习生", company="合成科技",
        ))
        self.assertFalse(prepared.extracted)
        with patch("career.jobs.manual_job_service.get_chat_model") as model:
            draft = service.local_draft_import(ManualImportLocalDraftRequest(
                record_id=prepared.record_id,
                draft=JobDraft(
                    title="Java 实习生", company="合成科技", cities=["杭州"],
                    recruit_types=[RecruitType.INTERN], description="岗位：Java 实习生",
                    requirements="要求 Java、MySQL",
                ),
                expected_revision=prepared.revision,
            ))
            model.assert_not_called()
        self.assertTrue(draft.extracted)
        with self.assertRaises(Exception):
            service.extract_import(ManualImportExtractRequest(
                record_id=prepared.record_id, consented=False, expected_revision=draft.revision,
            ))
        confirmed = service.confirm_import(ManualImportConfirmRequest(
            record_id=prepared.record_id, draft=draft.draft, acknowledged=True,
            expected_revision=draft.revision,
        ))
        self.assertIsNotNone(confirmed.confirmed_item)
        self.assertEqual(confirmed.confirmed_item.job.source, "manual")
        self.assertEqual(confirmed.confirmed_item.origin, "manual_import")
        self.assertIsNotNone(self.registry.get(confirmed.confirmed_item.job.identity))


class JobExplorationApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.resume = make_resume(target_cities=["杭州", "上海"])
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
        self.app.state.job_exploration_service = JobExplorationService(
            job_service=JobService({"job_radar": FakeProvider("job_radar", JobSearchResult(
                source="job_radar", status=JobSearchStatus.EMPTY,
            ))}),
            favorite_service=self.services.favorites,
            matching_service=MatchingService(),
            manual_import_service=ManualJobService(),
            assistant_service=self.app.state.assistant_service,
            confirmed_resume_provider=lambda: self.resume,
            registry=self.registry,
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_search_match_favorites_and_trusted_handoff_endpoints(self):
        job = make_job(cities=["杭州"], deadline=date(2099, 1, 1))
        items = self.registry.record_jobs(
            [job], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot",
        )
        favorite = self.client.post("/api/favorites", json={"job": job.model_dump(mode="json")})
        self.assertEqual(favorite.status_code, 201)
        favorites = self.client.get("/api/jobs/favorites")
        self.assertEqual(favorites.status_code, 200)
        self.assertEqual(len(favorites.json()), 1)
        self.assertEqual(favorites.json()[0]["job"]["title"], job.title)
        batch = self.client.post("/api/jobs/match/batch", json={
            "scope": "favorites",
            "job_refs": [{"job_identity": job.identity, "snapshot_hash": items[0].snapshot_hash}],
            "confirmed": True,
            "as_of": date.today().isoformat(),
        })
        self.assertEqual(batch.status_code, 200)
        self.assertEqual(batch.json()["counts"]["condition_match"], 1)
        session = self.client.post("/api/assistant/sessions", json={"title": "岗位分析"})
        self.assertEqual(session.status_code, 201)
        session_id = session.json()["id"]
        handoff = self.client.post("/api/jobs/trusted-handoff", json={
            "session_id": session_id,
            "job_identity": job.identity,
            "snapshot_hash": items[0].snapshot_hash,
        })
        self.assertEqual(handoff.status_code, 200)
        self.assertTrue(handoff.json()["stored_count"] >= 1)
        state = self.app.state.assistant_service.session_store.for_session(session_id)
        self.assertEqual(state.job(job.identity).title, job.title)
        # 伪造的 Job 引用无法进入可信上下文。
        forged = self.client.post("/api/jobs/trusted-handoff", json={
            "session_id": session_id,
            "job_identity": "job_radar:forged",
            "snapshot_hash": "0" * 64,
        })
        self.assertEqual(forged.status_code, 404)


if __name__ == "__main__":
    unittest.main()