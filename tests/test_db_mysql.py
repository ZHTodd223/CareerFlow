"""A2 真实 MySQL 测试：默认跳过，仅在 RUN_MYSQL_TESTS=1 且指向 *_test 库时运行。

用法（示例库必须预先创建，测试会清空其中的 A2 四张表）：
    CAREERFLOW_MYSQL_DATABASE=careerflow_a2_test RUN_MYSQL_TESTS=1 \
        uv run python -m unittest tests.test_db_mysql -v

仅使用合成数据；不触达任何真实招聘平台。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from unittest import TestCase, skipUnless

from pydantic import ValidationError

from career.db import (
    ApplicationDuplicateError,
    ApplicationNotFoundError,
    ApplicationTransitionError,
    MaterialConflictError,
    MaterialNotFoundError,
    RepositoryError,
)
from career.db.models import (
    Application,
    ApplicationStatus,
    JobFavorite,
    JobSnapshot,
    StoredMaterial,
)
from career.db.mysql_repository import (
    MySQLApplicationRepository,
    MySQLFavoriteRepository,
    MySQLMaterialRepository,
)
from career.db.service import ApplicationService, MaterialRecordService
from career.db.session import MySQLConfig, MySQLDatabase
from career.workflows.errors import ApplicationApprovalRequiredError
from career.feedback.models import ApplicationFeedback, FeedbackSource
from career.feedback.repository import MySQLFeedbackRepository
from career.jobs.models import Job, RecruitType
from career.materials import (
    MaterialConfirmationRequired,
    MaterialDraft,
    MaterialFact,
    MaterialRecord,
    MaterialService,
    MaterialType,
    MaterialUnresolvedClaims,
)
from career.materials.models import GeneratedMaterialBlock, MaterialGenerationOutput
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"
NOW = datetime(2026, 12, 18, 4, 0, 0, tzinfo=timezone.utc)
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "career" / "db" / "schema.sql"
FEEDBACK_SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "career" / "db" / "feedback_schema.sql"
)


def _schema_statements() -> list[str]:
    lines = [
        line for line in SCHEMA_PATH.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def _feedback_schema_statements() -> list[str]:
    lines = [
        line
        for line in FEEDBACK_SCHEMA_PATH.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def make_job(source_job_id: str) -> Job:
    return Job(
        source="job_radar",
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
    job: Job,
    *,
    user_id: str = "local",
    created_at: datetime = NOW,
    updated_at: datetime | None = None,
) -> Application:
    return Application(
        application_id=application_id,
        user_id=user_id,
        job=JobSnapshot.from_job(job),
        created_at=created_at,
        updated_at=updated_at or created_at,
    )


def make_favorite(job: Job, *, created_at: datetime = NOW) -> JobFavorite:
    return JobFavorite(job=JobSnapshot.from_job(job), created_at=created_at)


class FakeMaterialModel:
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


@skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class MySQLRepositoryTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = MySQLConfig.from_env()
        if not config.database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝清空其他数据库")
        cls.database = MySQLDatabase(config)
        cls.schema = _schema_statements()

    def setUp(self) -> None:
        # 只清理专用 *_test 库中的 A2 四张表，然后从空库重新执行 schema.sql。
        with self.database.transaction() as cursor:
            # application_feedback 有指向 applications 的外键，必须先删子表。
            for table in (
                "application_feedback",
                "application_status_events",
                "materials",
                "job_favorites",
                "applications",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in self.schema:
                cursor.execute(statement)
            for statement in _feedback_schema_statements():
                cursor.execute(statement)
        self.applications = MySQLApplicationRepository(self.database)
        self.materials = MySQLMaterialRepository(self.database)
        self.favorites = MySQLFavoriteRepository(self.database)

    def _count_events(self, application_id: str) -> int:
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS n FROM application_status_events WHERE application_id = %s",
                (application_id,),
            )
            return int(cursor.fetchone()["n"])

    def test_schema_and_application_crud_case_sensitive(self):
        with self.database.transaction() as cursor:
            cursor.execute("SELECT VERSION() AS version")
            self.assertTrue(cursor.fetchone()["version"].startswith("8.0"))
            cursor.execute("SHOW TABLES")
            tables = {next(iter(row.values())) for row in cursor.fetchall()}
        self.assertEqual(
            tables,
            {
                "applications",
                "application_status_events",
                "materials",
                "job_favorites",
                "application_feedback",
            },
        )

        job_upper = make_job("Case-Job")
        job_lower = make_job("case-job")
        self.applications.create(make_application("app-1", job_upper, updated_at=NOW + timedelta(seconds=3)))
        self.applications.create(make_application("app-2", job_lower, updated_at=NOW + timedelta(seconds=1)))
        self.applications.create(
            make_application("app-3", make_job("other-user-job"), user_id="other-user")
        )
        self.assertEqual(self.applications.get("app-1").job.source_job_id, "Case-Job")
        self.assertEqual(self.applications.find_by_job("job_radar:Case-Job").application_id, "app-1")
        self.assertEqual(self.applications.find_by_job("job_radar:case-job").application_id, "app-2")
        self.assertIsNone(self.applications.find_by_job("job_radar:CASE-JOB"))
        self.assertIsNone(self.applications.get("app-1", user_id="other-user"))
        with self.assertRaises(ApplicationDuplicateError):
            self.applications.create(make_application("app-4", make_job("Case-Job")))
        with self.assertRaises(RepositoryError):
            self.applications.create(make_application("app-1", make_job("different-job")))
        # 同一岗位的标识大小写不同是不同岗位；不同用户也可分别记录。
        self.assertEqual(len(self.applications.list_by_user()), 2)
        updated = self.applications.update_status(
            "app-2",
            ApplicationStatus.SUBMITTED,
            reason="submit",
            occurred_at=NOW + timedelta(seconds=5),
        )
        self.assertEqual(updated.status, ApplicationStatus.SUBMITTED)
        listed = self.applications.list_by_user()
        self.assertEqual([item.application_id for item in listed], ["app-2", "app-1"])
        filtered = self.applications.list_by_user(status=ApplicationStatus.SUBMITTED)
        self.assertEqual([item.application_id for item in filtered], ["app-2"])
        page = self.applications.list_by_user(limit=1, offset=1)
        self.assertEqual([item.application_id for item in page], ["app-1"])
        with self.assertRaises(ValueError):
            self.applications.list_by_user(limit=0)

    def test_status_transitions_events_idempotency_and_not_found(self):
        self.applications.create(make_application("app-1", make_job("status-job")))
        t1 = NOW + timedelta(seconds=1)
        t2 = NOW + timedelta(seconds=2)
        t3 = NOW + timedelta(seconds=3)
        t4 = NOW + timedelta(seconds=4)
        submitted = self.applications.update_status(
            "app-1", ApplicationStatus.SUBMITTED, reason="submit", occurred_at=t1
        )
        self.assertEqual(submitted.updated_at, t1)
        self.assertEqual(submitted.created_at, NOW)
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT from_status, to_status, reason, occurred_at FROM application_status_events "
                "WHERE application_id = %s",
                ("app-1",),
            )
            rows = cursor.fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["from_status"], rows[0]["to_status"]), ("draft", "submitted"))
        self.assertEqual(rows[0]["reason"], "submit")
        self.assertEqual(rows[0]["occurred_at"], t1.replace(tzinfo=None))

        same = self.applications.update_status(
            "app-1", ApplicationStatus.SUBMITTED, reason="ignored", occurred_at=t2
        )
        self.assertEqual(same.updated_at, t1)
        self.assertEqual(self._count_events("app-1"), 1)
        with self.assertRaises(ApplicationTransitionError):
            self.applications.update_status("app-1", ApplicationStatus.OFFERED, occurred_at=t2)
        self.assertEqual(self.applications.get("app-1"), submitted)
        self.assertEqual(self._count_events("app-1"), 1)
        # 事件校验失败（reason 超长）不得先改 applications。
        with self.assertRaises(ValidationError):
            self.applications.update_status(
                "app-1", ApplicationStatus.INTERVIEWING, reason="x" * 501, occurred_at=t2
            )
        self.assertEqual(self.applications.get("app-1"), submitted)
        self.assertEqual(self._count_events("app-1"), 1)

        self.applications.update_status(
            "app-1", ApplicationStatus.INTERVIEWING, reason="interview", occurred_at=t2
        )
        offered = self.applications.update_status(
            "app-1", ApplicationStatus.OFFERED, reason="offer", occurred_at=t3
        )
        self.assertEqual(offered.status, ApplicationStatus.OFFERED)
        self.assertEqual(self._count_events("app-1"), 3)
        self.assertEqual(
            self.applications.update_status("app-1", ApplicationStatus.OFFERED, occurred_at=t4).updated_at,
            t3,
        )
        self.assertEqual(self._count_events("app-1"), 3)
        with self.assertRaises(ApplicationTransitionError):
            self.applications.update_status("app-1", ApplicationStatus.REJECTED, occurred_at=t4)
        self.assertEqual(self.applications.get("app-1").status, ApplicationStatus.OFFERED)
        with self.assertRaises(ApplicationNotFoundError):
            self.applications.update_status("missing", ApplicationStatus.SUBMITTED, occurred_at=t1)
        with self.assertRaises(ValueError):
            self.applications.update_status("app-1", ApplicationStatus.OFFERED, occurred_at=NOW.replace(tzinfo=None))

    def test_transition_rolls_back_when_event_insert_fails(self):
        self.applications.create(make_application("app-1", make_job("rollback-job")))
        with self.database.transaction() as cursor:
            cursor.execute("DROP TABLE application_status_events")
        with self.assertRaises(RepositoryError):
            self.applications.update_status(
                "app-1", ApplicationStatus.SUBMITTED, occurred_at=NOW + timedelta(seconds=1)
            )
        remaining = self.applications.get("app-1")
        self.assertEqual(remaining.status, ApplicationStatus.DRAFT)
        self.assertEqual(remaining.updated_at, NOW)

    def test_material_lifecycle_persistence_and_rebind_are_safe(self):
        job = make_job("material-job")
        self.applications.create(make_application("app-1", job))
        # 另一用户持有同一岗位：job_identity 相同，专门验证已有 material 不能被 save 改绑。
        self.applications.create(
            make_application("app-2", job, user_id="other-user")
        )
        fake = FakeMaterialModel()
        service = MaterialRecordService(
            MySQLMaterialRepository(self.database),
            MySQLApplicationRepository(self.database),
            material_service=MaterialService(model=fake),
        )
        resume = make_resume()
        generated = service.generate("app-1", resume, job, MaterialType.COVER_LETTER, consented=True)
        self.assertIsInstance(generated, StoredMaterial)
        self.assertEqual(generated.application_id, "app-1")
        self.assertEqual(generated.revision, 0)
        self.assertIsNone(generated.confirmed)
        # 新 Repository 实例 + 新连接能读回草稿；metadata 不混入 A1 record_json。
        reader = MySQLMaterialRepository(self.database)
        loaded = reader.get(generated.material_id)
        self.assertEqual(loaded.draft.content, generated.draft.content)
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT application_id, status, version, record_json FROM materials WHERE material_id = %s",
                (generated.material_id,),
            )
            row = cursor.fetchone()
        self.assertEqual((row["application_id"], row["status"], row["version"]), ("app-1", "draft", 0))
        self.assertNotIn("material_id", row["record_json"])

        edited = service.update_draft(
            generated.material_id,
            "您好！\n\n期待与您进一步沟通。",
            resume=resume,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        self.assertEqual(edited.revision, 1)
        self.assertIsNone(reader.get(generated.material_id).confirmed)
        with self.assertRaises(MaterialConfirmationRequired):
            service.confirm(
                generated.material_id,
                expected_revision=1,
                expected_confirmed_at=None,
            )
        confirmed = service.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=1,
            expected_confirmed_at=None,
        )
        self.assertIsNotNone(confirmed.confirmed)
        self.assertEqual(reader.get(generated.material_id).confirmed.content, edited.draft.content)
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT status, version FROM materials WHERE material_id = %s",
                (generated.material_id,),
            )
            row = cursor.fetchone()
        self.assertEqual((row["status"], row["version"]), ("confirmed", 1))

        # 已存在记录不能通过 save（包括篡改 StoredMaterial.application_id）重新绑定。
        with self.assertRaises(RepositoryError):
            reader.save(confirmed, application_id="app-2")
        forged = confirmed.model_copy(deep=True)
        forged.application_id = "app-2"
        with self.assertRaises(RepositoryError):
            reader.save(forged, application_id="app-2")
        still_original = reader.get(generated.material_id)
        self.assertEqual(still_original.application_id, "app-1")
        self.assertEqual(reader.list_by_application("app-2"), [])
        ghost = confirmed.model_copy(deep=True)
        ghost.material_id = "00000000-0000-0000-0000-000000000000"
        with self.assertRaises(MaterialNotFoundError):
            reader.save(ghost, application_id="app-1")
        with self.assertRaises(RepositoryError):
            reader.save(MaterialRecord.model_validate(confirmed.model_dump(include=set(MaterialRecord.model_fields))), application_id="missing")
        with self.assertRaises(RepositoryError):
            reader.save(confirmed, application_id="missing")

    def test_mysql_roundtrips_unresolved_claim_guard(self):
        job = make_job("guard-job")
        self.applications.create(make_application("app-1", job))
        claim = MaterialFact(statement="我精通量子计算。", resume_field="profile.skills", evidence="")
        bad = MaterialRecord(
            material_type=MaterialType.GREETING,
            job_identity=job.identity,
            draft=MaterialDraft(
                material_type=MaterialType.GREETING,
                content="我精通量子计算。",
                unsupported_claims=[claim],
                resume_confirmed_at=NOW,
            ),
            unsupported_statements=[claim.statement],
        )
        stored = self.materials.save(bad, application_id="app-1")
        loaded = MySQLMaterialRepository(self.database).get(stored.material_id)
        self.assertEqual(loaded.unsupported_statements, [claim.statement])
        service = MaterialRecordService(
            MySQLMaterialRepository(self.database),
            MySQLApplicationRepository(self.database),
            material_service=MaterialService(model=FakeMaterialModel()),
        )
        with self.assertRaises(MaterialUnresolvedClaims):
            service.confirm(
                stored.material_id,
                acknowledged=True,
                expected_revision=stored.revision,
                expected_confirmed_at=None,
            )
        self.assertIsNone(MySQLMaterialRepository(self.database).get(stored.material_id).confirmed)

    def test_mysql_stale_edit_and_confirm_snapshots_conflict_atomically(self):
        service = MaterialRecordService(
            MySQLMaterialRepository(self.database),
            MySQLApplicationRepository(self.database),
            material_service=MaterialService(model=FakeMaterialModel()),
        )
        resume = make_resume()

        def generate(suffix: str) -> StoredMaterial:
            job = make_job(f"mysql-concurrent-{suffix}")
            constructed = ApplicationService(
                MySQLApplicationRepository(self.database)
            ).create(job, resume_confirmed_at=resume.confirmed_at)
            return service.generate(
                constructed.application_id,
                resume,
                job,
                MaterialType.COVER_LETTER,
                consented=True,
            )

        # 先后编辑：第二个旧窗口快照必须冲突，不能覆盖最新正文。
        first = generate("edit")
        window_a = service.get(first.material_id)
        window_b = service.get(first.material_id)
        self.assertEqual(window_a.revision, window_b.revision)
        edited = service.update_draft(
            first.material_id,
            "MySQL 窗口 A 的新正文。",
            resume=resume,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        with self.assertRaises(MaterialConflictError):
            service.update_draft(
                first.material_id,
                "MySQL 窗口 B 的旧正文。",
                resume=resume,
                expected_revision=0,
                expected_confirmed_at=None,
            )
        current = service.get(first.material_id)
        self.assertEqual(current.revision, 1)
        self.assertEqual(current.draft.content, edited.draft.content)

        # 先编辑后确认：旧窗口确认冲突且不落库确认快照。
        second = generate("edit-confirm")
        service.update_draft(
            second.material_id,
            "MySQL 编辑后的最新正文。",
            resume=resume,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        with self.assertRaises(MaterialConflictError):
            service.confirm(
                second.material_id,
                acknowledged=True,
                expected_revision=0,
                expected_confirmed_at=None,
            )
        current = service.get(second.material_id)
        self.assertEqual(current.revision, 1)
        self.assertIsNone(current.confirmed)

        # 先确认后旧窗口编辑：确认状态已变化，旧编辑冲突并保留确认快照。
        third = generate("confirm-edit")
        confirmed = service.confirm(
            third.material_id,
            acknowledged=True,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        with self.assertRaises(MaterialConflictError):
            service.update_draft(
                third.material_id,
                "MySQL 旧窗口覆盖已确认材料。",
                resume=resume,
                expected_revision=0,
                expected_confirmed_at=None,
            )
        current = service.get(third.material_id)
        self.assertIsNotNone(current.confirmed)
        self.assertEqual(current.confirmed.content, confirmed.confirmed.content)
        self.assertEqual(current.revision, 0)

        # 相同快照重复确认幂等，并允许携带确认状态主动编辑材料。
        repeated = service.confirm(
            third.material_id,
            acknowledged=True,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        self.assertEqual(repeated.confirmed.confirmed_at, confirmed.confirmed.confirmed_at)
        reedited = service.update_draft(
            third.material_id,
            "MySQL 主动修改已确认材料。",
            resume=resume,
            expected_revision=0,
            expected_confirmed_at=confirmed.confirmed.confirmed_at,
        )
        self.assertEqual(reedited.revision, 1)
        self.assertIsNone(reedited.confirmed)

    def test_favorites_are_persistent_idempotent_and_case_sensitive(self):
        first = self.favorites.add(make_favorite(make_job("Case-Job"), created_at=NOW))
        again = self.favorites.add(
            make_favorite(make_job("Case-Job"), created_at=NOW + timedelta(hours=1))
        )
        self.assertEqual(again.created_at, NOW)
        self.assertEqual(again, first)
        lower = self.favorites.add(
            make_favorite(make_job("case-job"), created_at=NOW + timedelta(seconds=1))
        )
        self.assertEqual(lower.job.source_job_id, "case-job")
        listed = MySQLFavoriteRepository(self.database).list_by_user()
        self.assertEqual([item.job.source_job_id for item in listed], ["case-job", "Case-Job"])
        with self.database.transaction() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM job_favorites")
            self.assertEqual(int(cursor.fetchone()["n"]), 2)
        self.assertTrue(self.favorites.remove("job_radar:Case-Job"))
        self.assertFalse(self.favorites.remove("job_radar:Case-Job"))
        self.assertFalse(self.favorites.remove("job_radar:case-job", user_id="other-user"))
        self.assertEqual([item.job.source_job_id for item in self.favorites.list_by_user()], ["case-job"])
        with self.assertRaises(ValueError):
            self.favorites.remove("not-an-identity")

    def test_feedback_persistence_is_independent_of_status_machine(self):
        """P6-B1 最小持久化验证：反馈落库、来源可区分、不写状态事件。"""
        self.applications.create(make_application("app-1", make_job("feedback-job")))
        # 走合法路径到终态：draft → submitted → rejected。
        self.applications.update_status(
            "app-1",
            ApplicationStatus.SUBMITTED,
            reason="本地模拟投递审批通过（task_id=p6b-mysql-1）",
            occurred_at=NOW + timedelta(seconds=1),
        )
        self.applications.update_status(
            "app-1",
            ApplicationStatus.REJECTED,
            reason="招聘方邮件：岗位已招满",
            occurred_at=NOW + timedelta(seconds=2),
        )
        events_before = self._count_events("app-1")
        feedbacks = MySQLFeedbackRepository(self.database)
        first = feedbacks.add(
            ApplicationFeedback(
                feedback_id="fb-1",
                application_id="app-1",
                source=FeedbackSource.RECRUITER,
                content="招聘方邮件说明岗位已招满",
                related_status=ApplicationStatus.REJECTED,
                occurred_at=NOW + timedelta(seconds=2),
                created_at=NOW + timedelta(seconds=2),
            )
        )
        feedbacks.add(
            ApplicationFeedback(
                feedback_id="fb-2",
                application_id="app-1",
                source=FeedbackSource.SELF_REVIEW,
                content="复盘：投递时间偏晚",
                occurred_at=NOW + timedelta(seconds=3),
                created_at=NOW + timedelta(seconds=3),
            )
        )
        stored = MySQLFeedbackRepository(self.database).list_by_application("app-1")
        self.assertEqual([row.feedback_id for row in stored], ["fb-1", "fb-2"])
        self.assertEqual(
            [row.source for row in stored],
            [FeedbackSource.RECRUITER, FeedbackSource.SELF_REVIEW],
        )
        self.assertEqual(stored[0], first)
        self.assertIsNone(stored[1].related_status)

        # 反馈不改变投递状态，也不写状态事件。
        self.assertEqual(
            self.applications.get("app-1").status, ApplicationStatus.REJECTED
        )
        self.assertEqual(self._count_events("app-1"), events_before)
        # 反馈必须属于已存在的投递记录。
        with self.assertRaises(ApplicationNotFoundError):
            feedbacks.add(
                ApplicationFeedback(
                    feedback_id="fb-3",
                    application_id="missing-app",
                    source=FeedbackSource.UNKNOWN,
                    content="不存在的投递",
                    occurred_at=NOW,
                    created_at=NOW,
                )
            )
        with self.database.transaction() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM application_feedback")
            self.assertEqual(int(cursor.fetchone()["n"]), 2)

    def test_business_acceptance_create_material_confirm_submit_interview(self):
        application_service = ApplicationService(
            MySQLApplicationRepository(self.database),
            clock=lambda: NOW,
        )
        job = make_job("acceptance-2026-12-18")
        created = application_service.create(
            job, note="真实 MySQL 代表性验收（合成数据）", resume_confirmed_at=NOW
        )
        material_service = MaterialRecordService(
            MySQLMaterialRepository(self.database),
            MySQLApplicationRepository(self.database),
            material_service=MaterialService(model=FakeMaterialModel()),
        )
        generated = material_service.generate(
            created.application_id, make_resume(), job, MaterialType.COVER_LETTER, consented=True
        )
        confirmed = material_service.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=0,
            expected_confirmed_at=None,
        )
        self.assertIsNotNone(confirmed.confirmed)
        with self.assertRaises(ApplicationApprovalRequiredError):
            application_service.submit(created.application_id)
        submitted = MySQLApplicationRepository(self.database).update_status(
            created.application_id,
            ApplicationStatus.SUBMITTED,
            reason="",
            occurred_at=NOW,
        )
        self.assertEqual(submitted.status, ApplicationStatus.SUBMITTED)
        interviewed = application_service.transition(
            created.application_id, ApplicationStatus.INTERVIEWING, reason="合成面试安排"
        )
        self.assertEqual(interviewed.status, ApplicationStatus.INTERVIEWING)

        # 用全新的 Database/Repository/Service 实例重读，确认不是内存残留。
        fresh_db = MySQLDatabase(MySQLConfig.from_env())
        fresh_apps = MySQLApplicationRepository(fresh_db)
        fresh_materials = MySQLMaterialRepository(fresh_db)
        persisted = fresh_apps.get(created.application_id)
        persisted_material = fresh_materials.get(generated.material_id)
        self.assertEqual(persisted.status, ApplicationStatus.INTERVIEWING)
        self.assertEqual(persisted.note, "真实 MySQL 代表性验收（合成数据）")
        self.assertEqual(persisted_material.application_id, created.application_id)
        self.assertEqual(persisted_material.confirmed.content, confirmed.confirmed.content)
        self.assertEqual(len(fresh_apps.list_by_user()), 1)
        self.assertEqual(len(fresh_materials.list_by_application(created.application_id)), 1)
        with fresh_db.transaction() as cursor:
            cursor.execute(
                "SELECT from_status, to_status, reason FROM application_status_events "
                "WHERE application_id = %s ORDER BY event_id",
                (created.application_id,),
            )
            events = [(row["from_status"], row["to_status"], row["reason"]) for row in cursor.fetchall()]
        self.assertEqual(
            events,
            [
                ("draft", "submitted", ""),
                ("submitted", "interviewing", "合成面试安排"),
            ],
        )


if __name__ == "__main__":
    import unittest

    unittest.main()