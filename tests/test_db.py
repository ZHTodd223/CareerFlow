"""A2 内存实现核心测试：CRUD、状态机、幂等、材料可信记录边界。

全部使用合成简历与合成岗位，不调用真实模型、不联网、不读取真实数据。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest import TestCase
from uuid import UUID

from career.db import (
    ApplicationDuplicateError,
    ApplicationNotFoundError,
    ApplicationTransitionError,
    MaterialConflictError,
    MaterialNotFoundError,
    MemoryApplicationRepository,
    MemoryDatabase,
    MemoryFavoriteRepository,
    MemoryMaterialRepository,
    RepositoryError,
)
from career.workflows.errors import ApplicationApprovalRequiredError
from career.db.models import (
    Application,
    ApplicationSource,
    ApplicationStatus,
    JobFavorite,
    JobSnapshot,
    StoredMaterial,
    to_utc,
)
from career.db.service import ApplicationService, MaterialRecordService
from career.jobs.models import Job, RecruitType
from career.materials import (
    MaterialConfirmationRequired,
    MaterialConsentRequired,
    MaterialDraft,
    MaterialFact,
    MaterialRecord,
    MaterialService,
    MaterialType,
    MaterialUnresolvedClaims,
)
from career.materials.models import GeneratedMaterialBlock, MaterialGenerationOutput
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

NOW = datetime(2026, 12, 18, 4, 0, 0, tzinfo=timezone.utc)


def make_job(source_job_id: str = "synthetic-a2-1", *, source: str = "job_radar") -> Job:
    return Job(
        source=source,
        source_job_id=source_job_id,
        title="后端开发实习生",
        company="青禾合成制造有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="合成测试岗位，不指向真实招聘信息。",
        source_url="https://example.invalid/jobs/1",
    )


def make_resume() -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
        ),
        preferences=JobPreferences(),
        confirmed_at=NOW,
    )


def make_application(
    application_id: str,
    job: Job | None = None,
    *,
    user_id: str = "local",
    created_at: datetime = NOW,
    updated_at: datetime | None = None,
) -> Application:
    return Application(
        application_id=application_id,
        user_id=user_id,
        job=JobSnapshot.from_job(job or make_job()),
        created_at=created_at,
        updated_at=updated_at or created_at,
    )


def make_favorite(job: Job | None = None, *, created_at: datetime = NOW) -> JobFavorite:
    return JobFavorite(job=JobSnapshot.from_job(job or make_job()), created_at=created_at)


def draft_record(job: Job) -> MaterialRecord:
    return MaterialRecord(
        material_type=MaterialType.COVER_LETTER,
        job_identity=job.identity,
        draft=MaterialDraft(
            material_type=MaterialType.COVER_LETTER,
            content="您好！\n\n感谢您阅读这份材料。",
            resume_confirmed_at=NOW,
        ),
    )


class FakeMaterialModel:
    """只返回纯文案块，便于验证持久化链路而不依赖模型。"""

    def __init__(self) -> None:
        self.calls: list[object] = []
        self.output = MaterialGenerationOutput(
            blocks=[GeneratedMaterialBlock(text="您好！感谢您阅读这份材料。")]
        )

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return self.output


class MemoryApplicationRepositoryTests(TestCase):
    def test_application_crud_unique_key_and_listing(self):
        database = MemoryDatabase()
        repo = MemoryApplicationRepository(database)
        job_upper = make_job("Case-Job")
        job_lower = make_job("case-job")
        first = repo.create(make_application("app-1", job_upper, created_at=NOW))
        self.assertEqual(repo.get("app-1").note, first.note)
        self.assertIsNone(repo.get("app-1", user_id="other-user"))
        self.assertEqual(repo.find_by_job("job_radar:Case-Job").application_id, "app-1")
        self.assertIsNone(repo.find_by_job("job_radar:case-job"))

        # 旧式大小写不敏感排序规则会把这两个岗位合并；内存与二进制排序规则都必须区分。
        second = repo.create(
            make_application("app-2", job_lower, created_at=NOW + timedelta(seconds=1))
        )
        self.assertEqual(repo.find_by_job("job_radar:case-job").application_id, second.application_id)
        with self.assertRaises(ApplicationDuplicateError):
            repo.create(make_application("app-3", make_job("Case-Job")))
        with self.assertRaises(RepositoryError):
            repo.create(make_application("app-1", make_job("another-job")))

        # app-2 更新到 submitted 后，列表按 updated_at DESC 排在第一位。
        repo.update_status(
            "app-2",
            ApplicationStatus.SUBMITTED,
            reason="submit",
            occurred_at=NOW + timedelta(seconds=10),
        )
        listed = repo.list_by_user()
        self.assertEqual([item.application_id for item in listed], ["app-2", "app-1"])
        submitted = repo.list_by_user(status=ApplicationStatus.SUBMITTED)
        self.assertEqual([item.application_id for item in submitted], ["app-2"])
        page = repo.list_by_user(limit=1, offset=1)
        self.assertEqual([item.application_id for item in page], ["app-1"])
        self.assertEqual(repo.list_by_user(user_id="other-user"), [])
        with self.assertRaises(ValueError):
            repo.list_by_user(limit=0)
        with self.assertRaises(ValueError):
            repo.update_status("app-1", "submitted", occurred_at=NOW)

    def test_status_machine_events_idempotency_and_immutability(self):
        repo = MemoryApplicationRepository()
        repo.create(make_application("app-1"))
        t1 = NOW + timedelta(seconds=1)
        t2 = NOW + timedelta(seconds=2)
        t3 = NOW + timedelta(seconds=3)
        t4 = NOW + timedelta(seconds=4)
        submitted = repo.update_status(
            "app-1", ApplicationStatus.SUBMITTED, reason="submit", occurred_at=t1
        )
        self.assertEqual(submitted.status, ApplicationStatus.SUBMITTED)
        self.assertEqual(submitted.updated_at, t1)
        self.assertEqual(submitted.created_at, NOW)
        event = repo._events_for("app-1")[0]
        self.assertEqual((event.from_status, event.to_status), (ApplicationStatus.DRAFT, ApplicationStatus.SUBMITTED))
        self.assertEqual((event.reason, event.occurred_at), ("submit", t1))

        # 相同状态重复推进：成功、不写新事件、不刷新 updated_at 或 reason。
        same = repo.update_status(
            "app-1", ApplicationStatus.SUBMITTED, reason="other", occurred_at=t2
        )
        self.assertEqual(same.updated_at, t1)
        self.assertEqual(len(repo._events_for("app-1")), 1)

        # 非法转换：抛错，原记录与事件都不变。
        before = repo.get("app-1")
        with self.assertRaises(ApplicationTransitionError):
            repo.update_status("app-1", ApplicationStatus.OFFERED, occurred_at=t2)
        self.assertEqual(repo.get("app-1"), before)
        self.assertEqual(len(repo._events_for("app-1")), 1)

        repo.update_status("app-1", ApplicationStatus.INTERVIEWING, reason="interview", occurred_at=t2)
        offered = repo.update_status("app-1", ApplicationStatus.OFFERED, reason="offer", occurred_at=t3)
        self.assertEqual(offered.status, ApplicationStatus.OFFERED)
        self.assertEqual(len(repo._events_for("app-1")), 3)
        # 终态同状态仍幂等；终态转其他状态非法。
        self.assertEqual(
            repo.update_status("app-1", ApplicationStatus.OFFERED, occurred_at=t4).updated_at, t3
        )
        with self.assertRaises(ApplicationTransitionError):
            repo.update_status("app-1", ApplicationStatus.REJECTED, occurred_at=t4)
        self.assertEqual(repo.get("app-1").status, ApplicationStatus.OFFERED)
        self.assertEqual(len(repo._events_for("app-1")), 3)
        with self.assertRaises(ApplicationNotFoundError):
            repo.update_status("missing", ApplicationStatus.SUBMITTED, occurred_at=t1)
        with self.assertRaises(ValueError):
            repo.update_status("app-1", ApplicationStatus.OFFERED, occurred_at=NOW.replace(tzinfo=None))

    def test_application_service_snapshot_and_inputs(self):
        now = [NOW]

        def clock() -> datetime:
            value = now[0]
            now[0] = value + timedelta(seconds=5)
            return value

        repo = MemoryApplicationRepository()
        service = ApplicationService(repo, clock=clock)
        job = make_job("synthetic-service")
        created = service.create(job, note="合成备注", resume_confirmed_at=NOW)
        UUID(created.application_id)
        self.assertEqual(created.status, ApplicationStatus.DRAFT)
        self.assertEqual(created.source, ApplicationSource.MANUAL)
        self.assertEqual(created.job.identity, job.identity)
        self.assertEqual(created.note, "合成备注")
        self.assertEqual(created.created_at, NOW)
        job.title = "外部修改后的标题"
        self.assertEqual(repo.get(created.application_id).job.title, "后端开发实习生")
        with self.assertRaises(ApplicationDuplicateError):
            service.create(make_job("synthetic-service"))
        with self.assertRaises(TypeError):
            service.create({"title": "not-a-Job"})
        with self.assertRaises(ApplicationApprovalRequiredError):
            service.submit(created.application_id)
        with self.assertRaises(ApplicationApprovalRequiredError):
            service.transition(created.application_id, ApplicationStatus.SUBMITTED)
        self.assertEqual(repo.get(created.application_id).status, ApplicationStatus.DRAFT)
        submitted = repo.update_status(
            created.application_id,
            ApplicationStatus.SUBMITTED,
            reason="测试前置：模拟审批事务写入",
            occurred_at=NOW + timedelta(seconds=1),
        )
        self.assertEqual(submitted.status, ApplicationStatus.SUBMITTED)
        repo.update_status(created.application_id, ApplicationStatus.INTERVIEWING, occurred_at=NOW + timedelta(seconds=2))
        with self.assertRaises(ApplicationTransitionError):
            service.transition(created.application_id, ApplicationStatus.DRAFT)
        with self.assertRaises(ApplicationNotFoundError):
            service.transition("missing", ApplicationStatus.SUBMITTED)
        with self.assertRaises(ValueError):
            service.transition(created.application_id, "offered")


class MemoryFavoriteRepositoryTests(TestCase):
    def test_favorite_add_is_idempotent_and_identity_is_case_sensitive(self):
        repo = MemoryFavoriteRepository()
        first = repo.add(make_favorite(make_job("Case-Job"), created_at=NOW))
        # 重复收藏同一岗位返回既有记录，不刷新首次收藏时间。
        again = repo.add(make_favorite(make_job("Case-Job"), created_at=NOW + timedelta(hours=1)))
        self.assertEqual(again.created_at, NOW)
        other_case = repo.add(make_favorite(make_job("case-job"), created_at=NOW + timedelta(seconds=1)))
        self.assertEqual(other_case.job.source_job_id, "case-job")
        self.assertEqual(len(repo.list_by_user()), 2)
        self.assertEqual(repo.list_by_user(limit=1)[0].job.source_job_id, "case-job")
        self.assertTrue(repo.remove("job_radar:Case-Job"))
        self.assertFalse(repo.remove("job_radar:Case-Job"))
        self.assertEqual([item.job.source_job_id for item in repo.list_by_user()], ["case-job"])
        self.assertFalse(repo.remove("job_radar:case-job", user_id="other-user"))
        with self.assertRaises(ValueError):
            repo.remove("not-a-job-identity")
        with self.assertRaises(ValueError):
            repo.list_by_user(limit=0)


class MemoryMaterialRepositoryTests(TestCase):
    def setUp(self) -> None:
        self.database = MemoryDatabase()
        self.applications = MemoryApplicationRepository(self.database)
        self.materials = MemoryMaterialRepository(self.database)
        self.job = make_job("synthetic-material")
        self.record = draft_record(self.job)
        self.application = self.applications.create(make_application("app-1", self.job))

    def test_save_get_list_and_metadata(self):
        stored = self.materials.save(self.record, application_id="app-1")
        self.assertIsInstance(stored, StoredMaterial)
        self.assertEqual(stored.application_id, "app-1")
        self.assertEqual(stored.draft.content, self.record.draft.content)
        self.assertIsNone(stored.confirmed)
        fetched = self.materials.get(stored.material_id)
        self.assertEqual(fetched, stored)
        fetched.draft.content = "客户端返回值被修改，不应影响库内记录"
        self.assertEqual(self.materials.get(stored.material_id).draft.content, self.record.draft.content)
        self.assertEqual([item.material_id for item in self.materials.list_by_application("app-1")], [stored.material_id])
        self.assertEqual(self.materials.list_by_application("missing"), [])

        stored.draft.content = "您好！\n\n感谢您查看更新后的材料。"
        stored.draft.revision = 1
        stored.revision = 1
        updated = self.materials.save(stored, application_id="app-1")
        self.assertEqual(updated.material_id, stored.material_id)
        self.assertEqual(updated.revision, 1)
        self.assertEqual(self.materials.get(stored.material_id).draft.content, "您好！\n\n感谢您查看更新后的材料。")

    def test_foreign_key_job_mismatch_and_rebind_are_rejected(self):
        with self.assertRaises(ApplicationNotFoundError):
            self.materials.save(self.record, application_id="missing")
        wrong_job = draft_record(make_job("different-job"))
        with self.assertRaises(RepositoryError):
            self.materials.save(wrong_job, application_id="app-1")

        stored = self.materials.save(self.record, application_id="app-1")
        # 同一岗位属于不同用户，job_identity 相同，专门覆盖“仅按 application_id 重绑”路径。
        other = self.applications.create(
            make_application("app-2", self.job, user_id="other-user")
        )
        with self.assertRaises(RepositoryError):
            self.materials.save(stored, application_id=other.application_id)
        forged = stored.model_copy(deep=True)
        forged.application_id = other.application_id
        with self.assertRaises(RepositoryError):
            self.materials.save(forged, application_id=other.application_id)
        # 即使调用方把 application_id 与所属记录都改成另一个合法投递，原记录也不移动。
        original = self.materials.get(stored.material_id)
        self.assertEqual(original.application_id, "app-1")
        self.assertEqual(self.materials.list_by_application(other.application_id), [])

        ghost = stored.model_copy(deep=True)
        ghost.material_id = "00000000-0000-0000-0000-000000000000"
        with self.assertRaises(MaterialNotFoundError):
            self.materials.save(ghost, application_id="app-1")
        self.assertIsNone(self.materials.get("missing"))


class MaterialRecordServiceTests(TestCase):
    def setUp(self) -> None:
        self.database = MemoryDatabase()
        self.applications = MemoryApplicationRepository(self.database)
        self.materials = MemoryMaterialRepository(self.database)
        self.job = make_job("synthetic-trusted")
        self.resume = make_resume()
        self.application = self.applications.create(make_application("app-1", self.job))
        self.model = FakeMaterialModel()
        self.service = MaterialRecordService(
            self.materials,
            self.applications,
            material_service=MaterialService(model=self.model),
        )

    def test_generate_edit_confirm_uses_server_record(self):
        generated = self.service.generate(
            "app-1", self.resume, self.job, MaterialType.COVER_LETTER, consented=True
        )
        self.assertIsInstance(generated, StoredMaterial)
        self.assertEqual(len(self.model.calls), 1)
        self.assertEqual(generated.draft.resume_confirmed_at, self.resume.confirmed_at)
        self.assertEqual(generated.confirmed, None)
        self.assertIsNone(self.service.get("missing"))
        with self.assertRaises(MaterialConsentRequired):
            self.service.generate("app-1", self.resume, self.job, MaterialType.COVER_LETTER)
        self.assertEqual(len(self.model.calls), 1)
        self.assertEqual(len(self.service.list_by_application("app-1")), 1)

        edited = self.service.update_draft(
            generated.material_id,
            "您好！\n\n期待与您进一步沟通。",
            resume=self.resume,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        self.assertEqual(edited.revision, 1)
        self.assertEqual(edited.created_at, generated.created_at)
        self.assertIsNone(edited.confirmed)
        self.assertEqual(self.service.get(generated.material_id).draft.content, edited.draft.content)
        with self.assertRaises(MaterialConfirmationRequired):
            self.service.confirm(
                generated.material_id,
                expected_revision=1,
                expected_confirmed_at=None,
            )
        self.assertIsNone(self.service.get(generated.material_id).confirmed)

        confirmed = self.service.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=1,
            expected_confirmed_at=None,
        )
        self.assertIsNotNone(confirmed.confirmed)
        self.assertEqual(confirmed.confirmed.content, edited.draft.content)
        self.assertEqual(confirmed.revision, 1)
        self.assertEqual(self.service.get(generated.material_id).confirmed.content, edited.draft.content)
        # 同一草稿重复确认幂等，不改变确认时间（沿用首次请求携带的旧确认状态）。
        again = self.service.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=1,
            expected_confirmed_at=None,
        )
        self.assertEqual(again.confirmed.confirmed_at, confirmed.confirmed.confirmed_at)

        reedited = self.service.update_draft(
            generated.material_id,
            "您好！\n\n感谢您阅读，期待进一步交流。",
            resume=self.resume,
            expected_revision=1,
            expected_confirmed_at=confirmed.confirmed.confirmed_at,
        )
        self.assertEqual(reedited.revision, 2)
        self.assertIsNone(reedited.confirmed)
        self.assertIsNone(self.service.get(generated.material_id).confirmed)

    def test_invalid_generate_does_not_write_and_trusted_record_blocks_tampering(self):
        with self.assertRaises(ApplicationNotFoundError):
            self.service.generate("missing", self.resume, self.job, MaterialType.COVER_LETTER, consented=True)
        wrong_job = make_job("not-bound-job")
        with self.assertRaises(RepositoryError):
            self.service.generate("app-1", self.resume, wrong_job, MaterialType.COVER_LETTER, consented=True)
        self.assertEqual(len(self.model.calls), 0)
        self.assertEqual(self.service.list_by_application("app-1"), [])
        with self.assertRaises(MaterialNotFoundError):
            self.service.confirm(
                "missing",
                acknowledged=True,
                expected_revision=0,
                expected_confirmed_at=None,
            )

        claim = MaterialFact(statement="我精通量子计算。", resume_field="profile.skills", evidence="")
        bad = MaterialRecord(
            material_type=MaterialType.GREETING,
            job_identity=self.job.identity,
            draft=MaterialDraft(
                material_type=MaterialType.GREETING,
                content="我精通量子计算。",
                unsupported_claims=[claim],
                resume_confirmed_at=self.resume.confirmed_at,
            ),
            unsupported_statements=[claim.statement],
        )
        stored = self.materials.save(bad, application_id="app-1")
        # 模拟 A3 误信客户端提交的副本：客户端清空所有内部字段、伪造确认快照。
        client_copy = stored.model_copy(deep=True)
        client_copy.draft.unsupported_claims.clear()
        client_copy.unsupported_statements.clear()
        with self.assertRaises(MaterialUnresolvedClaims):
            self.service.confirm(
                stored.material_id,
                acknowledged=True,
                expected_revision=stored.revision,
                expected_confirmed_at=None,
            )
        server_copy = self.service.get(stored.material_id)
        self.assertIsNone(server_copy.confirmed)
        self.assertEqual(server_copy.unsupported_statements, [claim.statement])
        self.assertEqual(len(server_copy.draft.unsupported_claims), 1)

    def test_stale_edit_and_confirm_snapshots_never_overwrite_newer_state(self):
        def generate(job_id: str) -> StoredMaterial:
            job = make_job(job_id)
            application = self.applications.create(make_application(f"app-{job_id}", job))
            return self.service.generate(
                application.application_id,
                self.resume,
                job,
                MaterialType.COVER_LETTER,
                consented=True,
            )

        # 1) 两个窗口读到同一草稿，先后编辑：旧窗口冲突，不覆盖新正文。
        first = generate("concurrent-edit")
        window_a = self.service.get(first.material_id)
        window_b = self.service.get(first.material_id)
        self.assertEqual(window_a.revision, 0)
        self.assertEqual(window_b.revision, 0)
        edited = self.service.update_draft(
            first.material_id,
            "窗口 A 的新正文。",
            resume=self.resume,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        with self.assertRaises(MaterialConflictError):
            self.service.update_draft(
                first.material_id,
                "窗口 B 的旧正文。",
                resume=self.resume,
                expected_revision=0,
                expected_confirmed_at=None,
            )
        current = self.service.get(first.material_id)
        self.assertEqual(current.revision, 1)
        self.assertEqual(current.draft.content, edited.draft.content)
        self.assertIn("窗口 A", current.draft.content)

        # 2) 先编辑后由旧窗口确认：版本已变化，旧确认冲突且不写快照。
        second = generate("concurrent-edit-confirm")
        self.service.update_draft(
            second.material_id,
            "编辑后的最新正文。",
            resume=self.resume,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        with self.assertRaises(MaterialConflictError):
            self.service.confirm(
                second.material_id,
                acknowledged=True,
                expected_revision=0,
                expected_confirmed_at=None,
            )
        current = self.service.get(second.material_id)
        self.assertEqual(current.revision, 1)
        self.assertIsNone(current.confirmed)
        self.assertIn("编辑后的最新正文", current.draft.content)

        # 3) 先确认后由旧窗口编辑：确认状态已变化，旧编辑冲突且保留确认快照。
        third = generate("concurrent-confirm-edit")
        confirmed = self.service.confirm(
            third.material_id,
            acknowledged=True,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        with self.assertRaises(MaterialConflictError):
            self.service.update_draft(
                third.material_id,
                "旧窗口试图覆盖已确认材料。",
                resume=self.resume,
                expected_revision=0,
                expected_confirmed_at=None,
            )
        current = self.service.get(third.material_id)
        self.assertIsNotNone(current.confirmed)
        self.assertEqual(current.confirmed.content, confirmed.confirmed.content)
        self.assertEqual(current.revision, 0)

        # 相同快照重复确认保持幂等。
        repeated = self.service.confirm(
            third.material_id,
            acknowledged=True,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        self.assertEqual(repeated.confirmed.confirmed_at, confirmed.confirmed.confirmed_at)

        # 携带用户实际看到的确认状态时，仍可主动修改已确认材料并重新核验。
        reedited = self.service.update_draft(
            third.material_id,
            "主动修改已确认材料并重新核验。",
            resume=self.resume,
            expected_revision=0,
            expected_confirmed_at=confirmed.confirmed.confirmed_at,
        )
        self.assertEqual(reedited.revision, 1)
        self.assertIsNone(reedited.confirmed)


if __name__ == "__main__":
    import unittest

    unittest.main()
