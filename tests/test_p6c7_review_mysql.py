"""P6-C7 求职复盘 MySQL 集成：真实 MySQL 仓储下的概览、反馈与授权复盘。

默认跳过；仅 RUN_MYSQL_TESTS=1 且库名以 _test 结尾时运行。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from unittest import TestCase, skipUnless

from career.db.models import ApplicationStatus
from career.db.mysql_repository import MySQLApplicationRepository
from career.db.session import MySQLConfig, MySQLDatabase
from career.feedback.models import FeedbackSource
from career.feedback.repository import MySQLFeedbackRepository
from career.feedback.service import ApplicationFeedbackService
from career.resume_store import StoredResumeVersion, confirmed_resume_fingerprint
from career.review.models import (
    ReviewAnalysis,
    ReviewEvidenceRef,
    ReviewEvidenceSource,
    ReviewFinding,
)
from career.review.service import JobSearchReviewService
from career.review.workspace_service import ReviewWorkspaceService
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile, Skill
from tests.test_db_mysql import (
    NOW,
    _feedback_schema_statements,
    _schema_statements,
    make_application,
    make_job,
)

MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"


class FakeReviewModel:
    def __init__(self, output) -> None:
        self.output = output
        self.calls = 0

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        return self.output


class FakeResumeProvider:
    def __init__(self, version: StoredResumeVersion) -> None:
        self.version = version

    def get_active_version(self) -> StoredResumeVersion:
        return self.version


def make_version() -> StoredResumeVersion:
    snapshot = ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
            skills=[Skill(name="Python", evidence="技能：Python")],
        ),
        preferences=JobPreferences(target_roles=["后端开发"], target_cities=["杭州"]),
        confirmed_at=NOW - timedelta(days=3),
    )
    return StoredResumeVersion(
        version_id="mysql-resume-v1",
        version_number=1,
        filename="synthetic-mysql.pdf",
        snapshot=snapshot,
        source_revision=1,
        source_digest="mysql-source-digest",
        content_fingerprint=confirmed_resume_fingerprint(snapshot),
        page_count=1,
        confirmed_at=snapshot.confirmed_at,
        created_at=snapshot.confirmed_at,
    )


@skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class P6C7ReviewMysqlTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = MySQLConfig.from_env()
        if not config.database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝清空其他数据库")
        cls.database = MySQLDatabase(config)
        cls.schema = _schema_statements()

    def setUp(self) -> None:
        with self.database.transaction() as cursor:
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
        self.feedback_repository = MySQLFeedbackRepository(self.database)
        self.feedback_service = ApplicationFeedbackService(
            self.feedback_repository, self.applications, clock=lambda: NOW
        )
        self.version = make_version()
        self.resume_provider = FakeResumeProvider(self.version)

    def seed(self):
        for suffix, days_ago in (("a", 2), ("b", 20), ("c", 40)):
            self.applications.create(
                make_application(
                    f"mysql-app-{suffix}",
                    make_job(f"mysql-job-{suffix}").model_copy(
                        update={"title": f"MySQL 合成岗位-{suffix}"}
                    ),
                    created_at=NOW - timedelta(days=days_ago),
                )
            )
        self.applications.update_status(
            "mysql-app-a",
            ApplicationStatus.SUBMITTED,
            reason="页面手动推进（本地模拟）",
            occurred_at=NOW - timedelta(days=2) + timedelta(minutes=1),
        )
        self.applications.update_status(
            "mysql-app-a",
            ApplicationStatus.INTERVIEWING,
            reason="招聘方邮件：安排一面",
            occurred_at=NOW - timedelta(days=2) + timedelta(minutes=2),
        )
        self.applications.update_status(
            "mysql-app-b",
            ApplicationStatus.SUBMITTED,
            reason="页面手动推进（本地模拟）",
            occurred_at=NOW - timedelta(days=20) + timedelta(minutes=1),
        )
        self.applications.update_status(
            "mysql-app-b",
            ApplicationStatus.REJECTED,
            reason="招聘方邮件：岗位已招满",
            occurred_at=NOW - timedelta(days=20) + timedelta(minutes=2),
        )
        return (
            self.feedback_service.record(
                "mysql-app-a",
                content="招聘方邮件：安排一面，请准备项目介绍。",
                source=FeedbackSource.RECRUITER,
                occurred_at=NOW - timedelta(hours=1),
            ),
            self.feedback_service.record(
                "mysql-app-b",
                content="个人总结：项目描述缺少量化结果。",
                source=FeedbackSource.SELF_REVIEW,
                occurred_at=NOW - timedelta(hours=2),
            ),
        )

    def test_overview_feedback_and_authorized_review_on_mysql(self):
        fb_a, fb_b = self.seed()
        feedback_batch = self.feedback_service.list_by_applications(
            ["mysql-app-a", "mysql-app-b", "missing-mysql-app"]
        )
        self.assertEqual(
            [row.feedback_id for row in feedback_batch["mysql-app-a"]],
            [fb_a.feedback_id],
        )
        self.assertEqual(
            [row.feedback_id for row in feedback_batch["mysql-app-b"]],
            [fb_b.feedback_id],
        )
        self.assertEqual(feedback_batch["missing-mysql-app"], [])
        history_batch = self.feedback_service.status_events_for_applications(
            ["mysql-app-a", "mysql-app-b", "missing-mysql-app"]
        )
        self.assertEqual(
            [event.reason for event in history_batch["mysql-app-a"]],
            ["页面手动推进（本地模拟）", "招聘方邮件：安排一面"],
        )
        self.assertEqual(
            [event.reason for event in history_batch["mysql-app-b"]],
            ["页面手动推进（本地模拟）", "招聘方邮件：岗位已招满"],
        )
        self.assertEqual(history_batch["missing-mysql-app"], [])
        self.assertEqual(
            self.feedback_service.list_by_applications(
                ["mysql-app-a"], user_id="other-user"
            )["mysql-app-a"],
            [],
        )
        self.assertEqual(
            self.feedback_service.status_events_for_applications(
                ["mysql-app-a"], user_id="other-user"
            )["mysql-app-a"],
            [],
        )
        model = FakeReviewModel(
            ReviewAnalysis(
                summary="MySQL 集成复盘摘要。",
                findings=[
                    ReviewFinding(
                        statement="招聘方明确安排了面试。",
                        evidence=[
                            ReviewEvidenceRef(
                                source=ReviewEvidenceSource.FEEDBACK,
                                reference=fb_a.feedback_id,
                                quote="安排一面",
                            )
                        ],
                    ),
                    ReviewFinding(
                        statement="个人总结认为项目描述缺少量化结果。",
                        evidence=[
                            ReviewEvidenceRef(
                                source=ReviewEvidenceSource.FEEDBACK,
                                reference=fb_b.feedback_id,
                                quote="缺少量化结果",
                            )
                        ],
                    ),
                ],
            )
        )
        reviewer = JobSearchReviewService(
            self.applications,
            self.feedback_repository,
            model=model,
            clock=lambda: NOW,
        )
        workspace = ReviewWorkspaceService(
            applications=self.applications,
            feedbacks=self.feedback_service,
            resume_provider=self.resume_provider,
            reviewer=reviewer,
            clock=lambda: NOW,
        )

        seven = workspace.overview("7d")
        self.assertEqual(seven.statistics.application_count, 1)
        self.assertEqual(seven.statistics.status_counts["interviewing"], 1)
        self.assertEqual(seven.statistics.recruiter_feedback_count, 1)
        self.assertEqual(len(seven.feedbacks), 2, "反馈列表展示全部投递记录")
        thirty = workspace.overview("30d")
        self.assertEqual(thirty.statistics.application_count, 2)
        self.assertEqual(thirty.statistics.status_counts["rejected"], 1)
        self.assertEqual(thirty.statistics.feedback_count, 2)
        all_time = workspace.overview("all")
        self.assertEqual(all_time.statistics.application_count, 3)
        self.assertEqual(all_time.statistics.feedback_source_counts["self_review"], 1)

        ids = ["mysql-app-a", "mysql-app-b"]
        preparation = workspace.prepare(ids)
        self.assertEqual(preparation.application_count, 2)
        self.assertEqual(preparation.feedback_count, 2)
        self.assertEqual(preparation.active_resume.version_id, "mysql-resume-v1")
        self.assertFalse(preparation.insufficient_data)
        response = workspace.run_review(
            ids, consented=True, consent_digest=preparation.consent_digest
        )
        self.assertEqual(model.calls, 1)
        self.assertTrue(response.is_current)
        self.assertEqual(response.review.status.value, "ok")
        self.assertEqual(response.review.application_ids, ids)
        self.assertEqual(len(response.evidence), 2)
        self.assertEqual(
            response.evidence[0].original_text,
            "招聘方邮件：安排一面，请准备项目介绍。",
        )
        self.assertIn("MySQL 合成岗位-a", response.evidence[0].context_label)
        # MySQL 反馈持久化与投递状态未被复盘改动。
        with self.database.transaction() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM application_feedback")
            self.assertEqual(int(cursor.fetchone()["n"]), 2)
        self.assertEqual(
            self.applications.get("mysql-app-a").status,
            ApplicationStatus.INTERVIEWING,
        )
        self.assertEqual(
            len(self.applications.list_status_events("mysql-app-a")), 2
        )
