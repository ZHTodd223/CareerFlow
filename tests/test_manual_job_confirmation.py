"""P2-02-F 草稿编辑、确认及会话岗位库回归（纯内存，无模型/网络）。"""
from __future__ import annotations

import unittest
from datetime import date, datetime
from uuid import UUID

from career.jobs.manual_job_models import (
    ConfirmedImportJob, ImportNotice, ImportRecord, JobDraft, ManualJobNotice, ManualJobStore,
)
from career.jobs.manual_job_service import JOB_FIELDS, ManualJobService, job_from_draft
from career.jobs.models import Job, JobFreshness, JobStatus, RecruitType
from tests.test_manual_job import JD, FakeJobModel, extraction_values


class DraftAndConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.service = ManualJobService(model=FakeJobModel())
        self.prepared = self.service.prepare(raw_text=JD, origin="原始来源",
                                              source_url="https://jobs.example.invalid/source/1")
        self.extracted = self.service.extract(self.prepared, consented=True)

    def test_extracted_state_is_only_draft_and_must_explicitly_confirm(self):
        self.assertTrue(self.extracted.extracted)
        self.assertIsNone(self.extracted.confirmed)
        self.assertEqual(self.extracted.draft.title, "数据开发实习生")
        with self.assertRaises(ImportNotice) as error:
            self.service.confirm(self.extracted, draft=self.extracted.draft, acknowledged=False)
        self.assertEqual(error.exception.reason, ManualJobNotice.CONFIRMATION_REQUIRED)
        with self.assertRaises(ImportNotice):
            self.service.confirm(self.prepared, draft=JobDraft(title="x", company="y"), acknowledged=True)
        no_service = ManualJobService()
        confirmed = no_service.confirm(self.extracted, draft=self.extracted.draft,
                                       source_url=self.extracted.draft.source_url or self.extracted.user_url,
                                       acknowledged=True)
        job = confirmed.confirmed.job
        self.assertEqual(job.source, "manual")
        self.assertEqual(str(UUID(job.source_job_id)), job.source_job_id)
        self.assertEqual(job.source_job_id, self.extracted.record_id)
        self.assertEqual(job.source_url, "https://jobs.example.invalid/source/1")
        self.assertIsNone(job.detail_url)
        self.assertIsNone(job.apply_url)
        self.assertIsNone(job.observed_at)
        self.assertEqual(job.freshness, JobFreshness.UNKNOWN)
        self.assertEqual(job.status, JobStatus.UNKNOWN)
        self.assertEqual(job.cities, ["成都"])
        self.assertEqual(job.recruit_types, [RecruitType.INTERN])
        self.assertEqual(job.description, self.extracted.draft.description)
        self.assertEqual(job.requirements, self.extracted.draft.requirements)
        self.assertEqual(job.grad_year, 2027)
        # snapshot contains its own confirmed Job text & draft; still only a draft in original record
        self.assertIsNotNone(confirmed.confirmed)
        self.assertIsNone(self.extracted.confirmed)
        self.assertEqual(confirmed.confirmed.jd_text, JD.strip())
        self.assertEqual(confirmed.confirmed.draft.title, job.title)
        self.assertIsInstance(confirmed.confirmed.confirmed_at, datetime)
        self.assertEqual(confirmed.confirmed.confirmed_at.tzinfo.utcoffset(None).total_seconds(), 0)

    def test_edits_are_user_provided_remove_old_evidence_and_invalidate_confirmation(self):
        confirmed = self.service.confirm(self.extracted, draft=self.extracted.draft,
                                         source_url=self.extracted.user_url, acknowledged=True)
        self.assertIsNotNone(confirmed.confirmed)
        original_job = confirmed.confirmed.job
        edited = confirmed.draft.model_copy(deep=True)
        edited.title = "数据开发实习生（修订）"
        edited.degree_min = "硕士"
        edited.description = "用户改写的岗位职责"
        edited.cities = ["成都", "重庆"]
        edited.evidence = dict(self.extracted.draft.evidence)  # cannot smuggle evidence
        edited.evidence_fields = {"title", "company", "requirements"}
        updated = self.service.update_draft(confirmed, edited)
        self.assertIsNone(updated.confirmed)
        self.assertEqual(updated.draft.title, "数据开发实习生（修订）")
        self.assertEqual(updated.draft.degree_min, "硕士")
        for field in ("title", "degree_min", "description", "cities"):
            self.assertNotIn(field, updated.draft.evidence_fields)
            self.assertNotIn(field, updated.draft.evidence)
        self.assertIn("company", updated.draft.evidence_fields)
        self.assertEqual(updated.draft.evidence["requirements"], "任职要求：本科，2027年毕业。")
        self.assertEqual(updated.confirmed, None)
        self.assertEqual(confirmed.confirmed.job == original_job, True)
        # Changes always bump revision once; resubmitting same contents doesn't bump or confirm.
        saved_same = self.service.update_draft(confirmed, edited)
        self.assertEqual(saved_same, updated)
        again = self.service.update_draft(updated, edited)
        self.assertEqual(again.revision, updated.revision)
        self.assertIsNone(again.confirmed)

    def test_noop_save_preserves_revision_and_evidence_cannot_be_injected(self):
        baseline = self.service.update_draft(self.extracted, self.extracted.draft.model_copy(deep=True))
        self.assertEqual(baseline, self.extracted)
        forged = self.extracted.draft.model_copy(deep=True)
        forged.title = "需要重新确认的标题"
        forged.evidence = {"title": "用户伪造的原文证据", "degree_min": "不存在的证据"}
        forged.evidence_fields = {"title", "degree_min", "not-a-field"}
        out = self.service.update_draft(self.extracted, forged)
        self.assertNotIn("伪造", str(out.draft.evidence))
        self.assertNotIn("title", out.draft.evidence)
        # The unchanged degree_min still legitimately keeps the original model evidence.
        self.assertEqual(out.draft.evidence["degree_min"], "任职要求：本科，2027年毕业。")
        self.assertNotIn("伪造", str(out.draft.evidence))
        self.assertNotIn("not-a-field", str(out.draft.evidence_fields))
        # Requirement removed by change has no old model evidence.
        requirements = self.extracted.draft.model_copy(deep=True)
        requirements.requirements = None
        edited = self.service.update_draft(self.extracted, requirements)
        self.assertIsNone(edited.draft.requirements)
        self.assertNotIn("requirements", edited.draft.evidence)
        self.assertNotIn("requirements", edited.draft.evidence_fields)

    def test_draft_validation_edits_and_protected_source_metadata_are_safe(self):
        draft = self.extracted.draft.model_copy(deep=True)
        draft.source_url = "javascript:alert(1)"
        with self.assertRaises(ImportNotice) as error:
            self.service.update_draft(self.extracted, draft, source_url="javascript:alert(1)")
        self.assertEqual(error.exception.reason, ManualJobNotice.BAD_URL)
        # The raw workspace retains the validated user-provided URL; invalid edits are rejected before replacing it.
        self.assertEqual(self.extracted.user_url, "https://jobs.example.invalid/source/1")
        # optional source url can be removed; no automatic apply_url ever
        cleared = self.service.confirm(self.extracted, draft=self.extracted.draft,
                                       source_url="", acknowledged=True)
        self.assertIsNone(cleared.confirmed.job.source_url)
        self.assertIsNone(cleared.confirmed.job.apply_url)
        self.assertIsNone(cleared.confirmed.job.detail_url)
        job = job_from_draft(self.extracted.draft, source_job_id=self.extracted.record_id)
        self.assertIsNone(job.observed_at)
        self.assertIsNone(job.apply_url)
        # invalid date order rejected before confirmation; missing title/company refused.
        bad = self.extracted.draft.model_copy(deep=True)
        bad.published_at = date(2027, 1, 1)  # later than the 2026-12-31 deadline
        with self.assertRaises(ImportNotice) as error:
            self.service.confirm(self.extracted, draft=bad, acknowledged=True)
        self.assertEqual(error.exception.reason, ManualJobNotice.INVALID_DRAFT)
        missing = JobDraft(title="", company="", recruit_types=[RecruitType.OTHER])
        with self.assertRaises(ImportNotice) as error:
            self.service.confirm(self.extracted, draft=missing, acknowledged=True)
        self.assertEqual(error.exception.reason, ManualJobNotice.NEEDS_TITLE_COMPANY)

    def test_confirm_with_filled_title_company_and_edits_produces_updated_single_uuid_job(self):
        draft = self.extracted.draft.model_copy(deep=True)
        draft.title, draft.company = "", ""
        out = self.service.confirm(self.extracted, draft=draft, title="用户确认标题",
                                   company="用户确认公司", origin="确认后的来源", acknowledged=True)
        job = out.confirmed.job
        self.assertEqual(job.title, "用户确认标题")
        self.assertEqual(job.company, "用户确认公司")
        self.assertEqual(out.confirmed.draft.title, job.title)
        self.assertEqual(out.confirmed.draft.title, out.draft.title)
        self.assertNotIn("title", out.draft.evidence_fields)
        self.assertTrue(all(job.title != "" for _ in [0]))
        second = self.service.confirm(out, draft=out.draft, title="再次确认标题", company="用户确认公司",
                                      origin="确认后的来源", acknowledged=True)
        self.assertEqual(second.confirmed.job.source_job_id, self.extracted.record_id)
        self.assertEqual(second.confirmed.job.title, "再次确认标题")
        # Independently edited draft is not shared by reference with prior snapshot.
        self.assertEqual(job.title, "用户确认标题")

    def test_store_session_library_keeps_view_delete_and_compatible_read_interface(self):
        s = ManualJobStore()
        self.assertEqual(s.jobs, [])
        self.assertEqual(s.snapshots, [])
        self.assertIsNone(s.get("missing"))
        self.assertFalse(s.remove("missing"))
        snapshot = self.service.confirm(self.extracted, draft=self.extracted.draft,
                                       source_url=self.extracted.user_url, acknowledged=True).confirmed
        stored = s.upsert(snapshot)
        self.assertEqual(len(s.jobs), 1)
        self.assertEqual(s.jobs[0], snapshot.job)
        self.assertEqual(s.snapshots[0], snapshot)
        # Mutating a fetched copy does not mutate library or confirmed snapshot.
        jobs = s.jobs
        jobs[0].title = "外部修改"
        jobs.append(jobs[0])
        self.assertEqual(s.jobs[0].title, "数据开发实习生")
        viewed = s.get(self.extracted.record_id)
        self.assertEqual(viewed.confirmed_at, snapshot.confirmed_at)
        self.assertTrue(s.remove(self.extracted.record_id))
        self.assertFalse(s.remove(self.extracted.record_id))
        self.assertEqual(s.jobs, [])
        self.assertEqual(s.snapshots, [])
        # re-import by same UUID replaces in place, does not duplicate.
        s.upsert(snapshot)
        draft = snapshot.draft.model_copy(deep=True)
        draft.title = "更新后标题"
        changed = self.service.confirm(self.extracted, draft=draft, source_url=self.extracted.user_url, acknowledged=True)
        s.upsert(changed.confirmed)
        self.assertEqual(len(s.jobs), 1)
        self.assertEqual(s.jobs[0].title, "更新后标题")
        self.assertEqual(s.jobs[0].source_job_id, snapshot.job.source_job_id)
        # store rejects non-manual or invalid UUID and cannot mutate original job.
        with self.assertRaises(ValueError):
            s.upsert(snapshot.model_copy(update={"job": snapshot.job.model_copy(update={"source": "job_radar"})}))
        with self.assertRaises(ValueError):
            s.upsert(snapshot.model_copy(update={"job": snapshot.job.model_copy(update={"source_job_id": "not-uuid"})}))
        # Repeated upsert of the same UUID is an idempotent replace, not a duplicate.
        before = len(s.jobs)
        s.upsert(snapshot)
        self.assertEqual(len(s.jobs), before)
        self.assertEqual(s.jobs[0].title, "数据开发实习生")

    def test_confirmed_record_rejects_reextraction_and_keeps_confirmed_snapshot(self):
        confirmed = self.service.confirm(
            self.extracted,
            draft=self.extracted.draft,
            acknowledged=True,
        )
        self.assertIsNotNone(confirmed.confirmed)
        snapshot_before = confirmed.confirmed
        revision_before = confirmed.revision
        calls_before = self.service.model.calls
        with self.assertRaises(ImportNotice) as error:
            self.service.extract(confirmed, consented=True)
        self.assertEqual(error.exception.reason, ManualJobNotice.CONFIRMED)
        self.assertEqual(confirmed.confirmed, snapshot_before)
        self.assertEqual(confirmed.revision, revision_before)
        self.assertEqual(self.service.model.calls, calls_before)

    def test_confirmed_copies_are_independent_from_later_draft_edits_and_caller_dict(self):
        raw_edit = self.extracted.draft.model_copy(deep=True)
        record = self.extracted.model_copy(deep=True)
        out = self.service.confirm(record, draft=raw_edit, source_url=self.extracted.user_url, acknowledged=True)
        # snapshot stores deep copies, not caller mutable draft object.
        raw_edit.title = "调用方继续修改"
        self.assertEqual(out.confirmed.job.title, "数据开发实习生")
        self.assertEqual(out.confirmed.draft.title, "数据开发实习生")
        # reopening is explicit, preserves editable draft but removes confirmed gate.
        reopened = record.model_copy(update={"confirmed": None})
        self.assertIsNone(reopened.confirmed)
        self.assertEqual(reopened.draft.title, self.extracted.draft.title)


if __name__ == "__main__":
    unittest.main()
