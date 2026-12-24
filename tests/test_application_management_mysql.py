"""P6-C5 投递管理真实 MySQL 集成：可信创建、聚合详情、审批回执与重启后一致。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.application_workspace import ApplicationManagementService
from career.business_services import build_business_services
from career.db.session import MySQLConfig, MySQLDatabase
from career.jobs.exploration_service import JobExplorationService, TrustedJobRegistry
from career.jobs.models import Job, RecruitType
from career.mail.event_repository import MemoryMailEventRepository
from career.materials.models import (
    GeneratedMaterialBlock,
    MaterialGenerationOutput,
    MaterialType,
)
from career.materials.service import MaterialService
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"
ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = (
    ROOT / "career" / "db" / "schema.sql",
    ROOT / "career" / "db" / "approval_schema.sql",
    ROOT / "career" / "db" / "feedback_schema.sql",
)


class FakeMaterialModel:
    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        return MaterialGenerationOutput(
            blocks=[GeneratedMaterialBlock(text="您好！感谢您阅读这份合成 MySQL 测试材料。")]
        )


def schema_statements(path: Path) -> list[str]:
    lines = [
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def make_job(source_job_id: str) -> Job:
    return Job(
        source="job_radar",
        source_job_id=source_job_id,
        title="Java 后端开发实习生",
        company="合成 MySQL 验收科技",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="合成 MySQL 验收岗位，不指向真实招聘信息。",
        requirements="合成要求，不调用外部模型。",
        source_url=f"https://example.invalid/jobs/{source_job_id}",
    )


def make_resume(confirmed_at: datetime) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
        ),
        preferences=JobPreferences(target_cities=["杭州"]),
        confirmed_at=confirmed_at,
    )


@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class ApplicationManagementMySQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = MySQLConfig.from_env()
        if not config.database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝清空其他数据库")
        cls.mysql_config = config
        cls.database = MySQLDatabase(config)
        cls.schema_statements = [
            statement
            for path in SCHEMA_PATHS
            for statement in schema_statements(path)
        ]

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.checkpoint_path = Path(self.tmp.name) / "approval-checkpoint.db"
        self.assistant_db = str(Path(self.tmp.name) / "assistant.db")
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.resume = make_resume(self.now - timedelta(days=2))
        self.mail_events = MemoryMailEventRepository()
        with self.database.transaction() as cursor:
            self._drop_tables(cursor)
            for statement in self.schema_statements:
                cursor.execute(statement)
        self.registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        self.clients: list[TestClient] = []

    def tearDown(self) -> None:
        for client in self.clients:
            client.close()
        with self.database.transaction() as cursor:
            self._drop_tables(cursor)
        self.tmp.cleanup()

    @staticmethod
    def _drop_tables(cursor) -> None:
        for table in (
            "application_feedback",
            "application_approval_receipts",
            "application_approval_tasks",
            "application_status_events",
            "materials",
            "job_favorites",
            "applications",
            "planning_registrations",
            "schedule_mail_sources",
            "schedules",
            "planning_reply_consumptions",
            "planning_tasks",
            "schedule_write_locks",
        ):
            cursor.execute(f"DROP TABLE IF EXISTS {table}")

    def _services(self):
        return build_business_services(
            storage_backend="mysql",
            mysql_config=self.mysql_config,
            material_service=MaterialService(model=FakeMaterialModel()),
            approval_checkpoint_path=self.checkpoint_path,
        )

    def _client(self, services) -> TestClient:
        app = create_app(
            services=services,
            storage_backend="mysql",
            assistant_store_path=self.assistant_db,
            resume_store_path=str(Path(self.tmp.name) / "resume.db"),
            mail_event_repository=self.mail_events,
        )
        job_exploration = JobExplorationService(
            favorite_service=services.favorites,
            assistant_service=app.state.assistant_service,
            confirmed_resume_provider=lambda: self.resume,
            registry=self.registry,
        )
        app.state.job_exploration_service = job_exploration
        app.state.application_management_service = ApplicationManagementService(
            applications=services.applications,
            materials=services.materials,
            feedbacks=services.feedbacks,
            assistant_service=app.state.assistant_service,
            job_exploration_service=job_exploration,
            resume_provider=lambda: self.resume,
            schedule_service=None,
            mail_events=self.mail_events,
            clock=lambda: self.now,
        )
        client = TestClient(app)
        self.clients.append(client)
        return client

    def test_trusted_creation_materials_approval_receipt_and_restart_consistency(self):
        services = self._services()
        client = self._client(services)
        job = make_job("c5-mysql-job-1")
        item = self.registry.record_jobs(
            [job],
            origin="search",
            source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )[0]
        payload = {
            "job_identity": item.job.identity,
            "snapshot_hash": item.snapshot_hash,
            "note": "合成 MySQL 验收备注",
        }
        created = client.post("/api/applications/from-trusted-job", json=payload)
        self.assertEqual(created.status_code, 201, created.text)
        application_id = created.json()["application_id"]
        duplicate = client.post("/api/applications/from-trusted-job", json=payload)
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        self.assertEqual(duplicate.json()["detail"]["code"], "application_duplicate")

        workspace = client.get("/api/applications/workspace")
        self.assertEqual(workspace.status_code, 200, workspace.text)
        self.assertEqual(workspace.json()["summary"]["counts"]["draft"], 1)
        self.assertEqual(workspace.json()["existing_job_identities"], [job.identity])
        self.assertEqual(len(workspace.json()["items"]), 1)

        generated = services.materials.generate(
            application_id,
            self.resume,
            item.job,
            MaterialType.COVER_LETTER,
            consented=True,
        )
        confirmed = services.materials.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=generated.revision,
            expected_confirmed_at=None,
        )
        self.assertIsNotNone(confirmed.confirmed)
        session = client.post("/api/assistant/sessions", json={"title": "C5 MySQL 审批"})
        self.assertEqual(session.status_code, 201, session.text)
        session_id = session.json()["id"]
        task = client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": generated.material_id},
        )
        self.assertEqual(task.status_code, 200, task.text)
        task_id = task.json()["approval"]["taskId"]
        pending = client.get(f"/api/applications/{application_id}/detail")
        self.assertEqual(pending.status_code, 200, pending.text)
        self.assertEqual(pending.json()["approvals"][0]["executionStatus"], "awaiting_decision")
        self.assertFalse(pending.json()["approvals"][0]["receiptValid"])
        self.assertEqual(pending.json()["status_events"], [])

        approved = client.post(
            f"/api/approvals/{task_id}/decision", json={"decision": "approved"}
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["executionStatus"], "executed")
        self.assertTrue(approved.json()["receiptValid"])
        self.assertEqual(approved.json()["receipt"]["channel"], "simulated")
        submitted_at = approved.json()["receipt"]["submitted_at"]
        before_restart = client.get(f"/api/applications/{application_id}/detail")
        self.assertEqual(before_restart.status_code, 200, before_restart.text)
        before = before_restart.json()
        self.assertEqual(before["application"]["status"], "submitted")
        self.assertEqual(len(before["status_events"]), 1)
        self.assertEqual(before["status_events"][0]["to_status"], "submitted")
        self.assertIn(task_id, before["status_events"][0]["reason"])
        self.assertEqual(len(before["materials"]), 1)
        self.assertEqual(before["approvals"][0]["receipt"]["submitted_at"], submitted_at)
        self.assertEqual(before["approvals"][0]["receipt"]["channel"], "simulated")

        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS n FROM application_status_events WHERE application_id = %s",
                (application_id,),
            )
            self.assertEqual(cursor.fetchone()["n"], 1)
            cursor.execute(
                "SELECT COUNT(*) AS n FROM application_approval_receipts WHERE task_id = %s",
                (task_id,),
            )
            self.assertEqual(cursor.fetchone()["n"], 1)

        # 新服务/新客户端指向同一 MySQL、同一检查点：重启后业务事实与回执保持一致。
        fresh_services = self._services()
        fresh_client = self._client(fresh_services)
        workspace_after = fresh_client.get("/api/applications/workspace")
        self.assertEqual(workspace_after.status_code, 200, workspace_after.text)
        self.assertEqual(workspace_after.json()["summary"]["counts"]["submitted"], 1)
        self.assertEqual(workspace_after.json()["summary"]["total"], 1)
        detail_after = fresh_client.get(f"/api/applications/{application_id}/detail")
        self.assertEqual(detail_after.status_code, 200, detail_after.text)
        after = detail_after.json()
        self.assertEqual(after["application"]["status"], "submitted")
        self.assertEqual(len(after["status_events"]), 1)
        self.assertEqual(after["status_events"][0]["occurred_at"], before["status_events"][0]["occurred_at"])
        self.assertEqual(after["materials"][0]["confirmed"]["content"], before["materials"][0]["confirmed"]["content"])
        self.assertTrue(after["approvals"][0]["receiptValid"])
        self.assertEqual(after["approvals"][0]["receipt"]["submitted_at"], submitted_at)
        self.assertEqual(after["approvals"][0]["executionStatus"], "executed")

        # 重启后继续合法推进，并验证工作区统计与详情同步。
        interviewing = fresh_client.patch(
            f"/api/applications/{application_id}/status",
            json={"status": "interviewing", "reason": "合成 MySQL 面试推进"},
        )
        self.assertEqual(interviewing.status_code, 200, interviewing.text)
        fresh_workspace = fresh_client.get("/api/applications/workspace").json()
        self.assertEqual(fresh_workspace["summary"]["counts"]["interviewing"], 1)
        self.assertEqual(fresh_workspace["summary"]["counts"]["submitted"], 0)
        final_events = fresh_client.get(f"/api/applications/{application_id}/detail").json()["status_events"]
        self.assertEqual([event["to_status"] for event in final_events], ["submitted", "interviewing"])


if __name__ == "__main__":
    unittest.main()
