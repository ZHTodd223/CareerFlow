"""P6-C4 MySQL 集成：独立 *_test 库验证收藏持久化、重启恢复与可信引用联动。

默认跳过；仅当 RUN_MYSQL_TESTS=1 且 CAREERFLOW_MYSQL_DATABASE 以 _test 结尾时运行。
不会连接默认 3306 开发库：运行前请把 CAREERFLOW_MYSQL_* 指向独立的测试实例。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from career.business_services import FavoriteService
from career.db.mysql_repository import MySQLFavoriteRepository
from career.db.session import MySQLConfig, MySQLDatabase
from career.jobs.exploration_models import JobReference, job_snapshot_hash
from career.jobs.exploration_service import JobExplorationService, TrustedJobRegistry
from career.jobs.models import Job, JobSearchResult, JobSearchStatus, RecruitType
from career.jobs.service import JobService
from career.matching.service import MatchingService
from career.schemas import ConfirmedResume, JobPreferences, ResumeProfile

MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"


def make_job(**overrides) -> Job:
    data = dict(
        source="job_radar",
        source_job_id="synthetic-mysql-1",
        title="Java 后端开发实习生",
        company="合成示例科技",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        recruit_labels=["实习"],
        description="合成 MySQL 测试岗位：参与后端开发，使用 Java。",
        requirements="熟悉 Java。",
        deadline=date(2099, 1, 1),
    )
    data.update(overrides)
    return Job(**data)


class FakeProvider:
    def search(self, query):
        return JobSearchResult(source="job_radar", status=JobSearchStatus.EMPTY)


@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 且配置独立 *_test 库")
class JobExplorationMySQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = MySQLConfig.from_env()
        if not cls.config.database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝接触开发数据库")
        cls.database = MySQLDatabase(cls.config)
        with cls.database.transaction() as cursor:
            cursor.execute("SELECT @@foreign_key_checks AS foreign_key_checks, @@port AS port")
            row = cursor.fetchone()
        if int(row["foreign_key_checks"]) != 1:
            raise RuntimeError("测试实例关闭了外键检查；拒绝在该实例上执行集成测试")
        cls.port = int(row["port"])

    def setUp(self) -> None:
        # 只清理专用 *_test 库的 job_favorites；不触碰任何开发数据。
        with self.database.transaction() as cursor:
            cursor.execute("DELETE FROM job_favorites")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry_path = Path(self.tmp.name) / "trusted.json"
        self.resume = ConfirmedResume(
            profile=ResumeProfile(),
            preferences=JobPreferences(target_cities=["杭州"]),
            confirmed_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
        )

    def make_service(self) -> JobExplorationService:
        """每次新建数据库、收藏服务与登记表，模拟进程重启后的冷启动读取。"""
        database = MySQLDatabase(self.config)
        registry = TrustedJobRegistry(self.registry_path)
        favorites = FavoriteService(MySQLFavoriteRepository(database))
        return JobExplorationService(
            job_service=JobService({"job_radar": FakeProvider()}),
            favorite_service=favorites,
            matching_service=MatchingService(),
            registry=registry,
            confirmed_resume_provider=lambda: self.resume,
        )

    def test_favorite_persists_across_restart_and_stays_trusted_by_reference(self):
        job = make_job()
        snapshot_hash = job_snapshot_hash(job)
        writer = self.make_service()
        writer.registry.record_jobs([job], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot")
        saved = writer.add_favorite_by_reference(JobReference(job_identity=job.identity, snapshot_hash=snapshot_hash))
        self.assertTrue(saved.trusted)
        self.assertEqual(saved.snapshot_hash, snapshot_hash)

        # 冷启动：新的数据库连接、收藏服务和登记表都读取持久化文件/MySQL 行。
        restarted = self.make_service()
        favorites = restarted.list_favorites()
        self.assertEqual(len(favorites), 1)
        self.assertTrue(favorites[0].trusted)
        self.assertEqual(favorites[0].snapshot_hash, snapshot_hash)
        self.assertEqual(favorites[0].job.identity, job.identity)
        self.assertEqual(favorites[0].recorded_at, saved.recorded_at)

        # 新搜索重新登记同一 identity 的新快照后：旧收藏不再可信，也不会被自动提升。
        changed = job.model_copy(update={"description": "更新后的合成岗位正文"})
        writer.registry.record_jobs([changed], origin="search", source_label="Job Radar", snapshot_kind="historical_snapshot")
        after_change = self.make_service().list_favorites()
        self.assertEqual(len(after_change), 1)
        self.assertFalse(after_change[0].trusted)
        self.assertEqual(after_change[0].snapshot_hash, "")
        self.assertIn("重新搜索", after_change[0].source_message)
        with self.assertRaises(Exception):
            self.make_service().handoff_job(type("Req", (), {
                "session_id": "synthetic-mysql-session",
                "job_identity": job.identity,
                "snapshot_hash": snapshot_hash,
            })())

    def test_reference_favorite_requires_registered_snapshot_in_mysql(self):
        job = make_job()
        writer = self.make_service()
        with self.assertRaises(Exception):
            writer.add_favorite_by_reference(JobReference(job_identity=job.identity, snapshot_hash=job_snapshot_hash(job)))
        with self.database.transaction() as cursor:
            cursor.execute("SELECT COUNT(*) AS count FROM job_favorites")
            self.assertEqual(int(cursor.fetchone()["count"]), 0)

    def test_duplicate_favorite_keeps_old_snapshot_until_explicit_remove(self):
        job = make_job(source_job_id="synthetic-mysql-duplicate", title="原岗位名称")
        writer = self.make_service()
        writer.registry.record_jobs(
            [job], origin="search", source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )
        old_ref = JobReference(job_identity=job.identity, snapshot_hash=job_snapshot_hash(job))
        self.assertTrue(writer.add_favorite_by_reference(old_ref).trusted)

        changed = job.model_copy(update={"title": "更新后的岗位名称"})
        new_ref = JobReference(job_identity=changed.identity, snapshot_hash=job_snapshot_hash(changed))
        writer.registry.record_jobs(
            [changed], origin="search", source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )
        duplicate = writer.add_favorite_by_reference(new_ref)
        refreshed = self.make_service().list_favorites()[0]
        self.assertFalse(duplicate.trusted)
        self.assertEqual(duplicate.source_message, refreshed.source_message)
        self.assertIn("保留历史收藏", duplicate.source_message)
        self.assertEqual(refreshed.job.title, "原岗位名称")
        self.assertEqual(writer.registry.favorite_snapshot_hash(job.identity), old_ref.snapshot_hash)

        writer.favorite_service.remove(job.identity)
        rebound = writer.add_favorite_by_reference(new_ref)
        self.assertTrue(rebound.trusted)
        self.assertEqual(rebound.snapshot_hash, new_ref.snapshot_hash)
        self.assertEqual(rebound.job.title, "更新后的岗位名称")
        self.assertTrue(self.make_service().list_favorites()[0].trusted)


if __name__ == "__main__":
    unittest.main()