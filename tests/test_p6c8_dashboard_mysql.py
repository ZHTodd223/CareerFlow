"""P6-C8 求职工作台真实 MySQL 集成：跨重启的真实持久化聚合。

默认跳过；仅 RUN_MYSQL_TESTS=1 且 CAREERFLOW_MYSQL_DATABASE 以 _test 结尾时运行。
"""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.business_services import build_business_services
from career.db.models import ApplicationStatus
from career.db.planning_repository import build_planning_store
from career.db.session import MySQLConfig, MySQLDatabase
from career.mail.event_repository import MemoryMailEventRepository
from career.mail.schedule_service import MailScheduleService
from career.mail.settings import MailSettings
from career.schedule.course_service import build_course_schedule_service
from career.schedule.planning_workspace_service import SchedulePlanningWorkspaceService
from career.schedule.service import ScheduleService
from career.schedule.workspace_service import ScheduleWorkspaceService

MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"
ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = (
    ROOT / "career" / "db" / "schema.sql",
    ROOT / "career" / "db" / "approval_schema.sql",
    ROOT / "career" / "db" / "feedback_schema.sql",
    ROOT / "career" / "db" / "planning_schema.sql",
    ROOT / "career" / "db" / "course_schema.sql",
)
BEIJING = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 23, 9, 0, tzinfo=BEIJING)


class Clock:
    def __init__(self, value: datetime = NOW) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def schema_statements(path: Path) -> list[str]:
    lines = [
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def make_job(source_job_id: str = "p6c8-mysql-job-1") -> dict:
    return {
        "source": "job_radar",
        "source_job_id": source_job_id,
        "title": "MySQL 合成后端实习生",
        "company": "青禾合成 MySQL 科技",
        "cities": ["杭州"],
        "recruit_types": ["intern"],
        "description": "P6-C8 MySQL 合成测试岗位，不指向真实招聘信息。",
        "source_url": f"https://example.invalid/jobs/{source_job_id}",
    }


@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class DashboardMysqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = MySQLConfig.from_env()
        if not cls.config.database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝清空其他数据库")
        cls.database = MySQLDatabase(cls.config)
        cls.schema = [
            statement for path in SCHEMA_PATHS for statement in schema_statements(path)
        ]

    def setUp(self) -> None:
        ROOT.joinpath(".runtime").mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".runtime")
        self.clients: list[TestClient] = []
        with self.database.transaction() as cursor:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table in (
                "course_table_schedules",
                "course_tables",
                "course_drafts",
                "application_feedback",
                "application_approval_receipts",
                "application_approval_tasks",
                "application_status_events",
                "materials",
                "job_favorites",
                "applications",
                "planning_registrations",
                "planning_reply_consumptions",
                "planning_tasks",
                "schedule_mail_sources",
                "schedule_write_locks",
                "schedules",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in self.schema:
                cursor.execute(statement)
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")

    def tearDown(self) -> None:
        for client in self.clients:
            client.close()
        with self.database.transaction() as cursor:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table in (
                "course_table_schedules",
                "course_tables",
                "course_drafts",
                "application_feedback",
                "application_approval_receipts",
                "application_approval_tasks",
                "application_status_events",
                "materials",
                "job_favorites",
                "applications",
                "planning_registrations",
                "planning_reply_consumptions",
                "planning_tasks",
                "schedule_mail_sources",
                "schedule_write_locks",
                "schedules",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        self.tmp.cleanup()

    def build_client(self) -> tuple[TestClient, object, ScheduleWorkspaceService]:
        clock = Clock()
        services = build_business_services(
            storage_backend="mysql",
            mysql_config=self.config,
            approval_checkpoint_path=Path(self.tmp.name) / "approval-checkpoint.db",
        )
        course_service, schedule_repository = build_course_schedule_service(
            storage_backend="mysql", mysql_config=self.config, clock=clock
        )
        schedule_service = ScheduleService(schedule_repository, clock=clock)
        mail_service = MailScheduleService(
            settings=MailSettings(
                _env_file=None,
                mail_imap_host="",
                mail_username="",
                mail_password="",
                mail_db_path=":memory:",
            ),
            event_repository=MemoryMailEventRepository(),
        )
        planning_service = SchedulePlanningWorkspaceService(
            build_planning_store(storage_backend="mysql", mysql_config=self.config),
            schedule_repository,
            mail_service=mail_service,
            clock=clock,
        )
        workspace = ScheduleWorkspaceService(
            schedule_service,
            course_service,
            mail_service,
            planning_service,
            clock=clock,
        )
        app = create_app(
            services=services,
            schedule_workspace=workspace,
            assistant_store_path=str(Path(self.tmp.name) / "assistant.db"),
            resume_store_path=str(Path(self.tmp.name) / "resume.db"),
        )
        self.addCleanup(workspace.mail.close)
        client = TestClient(app)
        client.__enter__()
        self.clients.append(client)
        return client, services, workspace

    def test_mysql_dashboard_is_real_consistent_and_survives_restart(self) -> None:
        client, services, _workspace = self.build_client()
        empty = client.get(
            "/api/dashboard/overview",
            params={"month": "2026-12", "tz": "Asia/Shanghai"},
        )
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(
            {metric["id"]: metric["value"] for metric in empty.json()["metrics"]},
            {"applications": 0, "interviewing": 0, "favorites": 0, "pending": 0},
        )

        created = client.post("/api/applications", json={"job": make_job()})
        self.assertEqual(created.status_code, 201, created.text)
        application_id = created.json()["application_id"]
        favorite = client.post("/api/favorites", json={"job": make_job("p6c8-mysql-fav-1")})
        self.assertEqual(favorite.status_code, 201, favorite.text)
        schedule = client.post(
            "/api/schedule/items",
            json={
                "title": "MySQL 合成面试",
                "kind": "interview",
                "start": "2026-12-24T14:00:00+08:00",
                "end": "2026-12-24T15:00:00+08:00",
                "location": "线上",
            },
        )
        self.assertEqual(schedule.status_code, 201, schedule.text)
        schedule_item = schedule.json()["item"]

        services.applications.transition(application_id, ApplicationStatus.SUBMITTED)
        services.applications.transition(application_id, ApplicationStatus.INTERVIEWING)
        body = client.get(
            "/api/dashboard/overview",
            params={"month": "2026-12", "tz": "Asia/Shanghai"},
        ).json()
        metrics = {metric["id"]: metric for metric in body["metrics"]}
        self.assertEqual(metrics["applications"]["value"], 1)
        self.assertEqual(metrics["interviewing"]["value"], 1)
        self.assertEqual(metrics["favorites"]["value"], 1)
        self.assertEqual(body["progress"]["total"], 1)
        counts = {segment["status"]: segment["count"] for segment in body["progress"]["segments"]}
        self.assertEqual(counts["interviewing"], 1)
        self.assertEqual(counts["draft"], 0)
        workspace = client.get("/api/applications/workspace").json()
        self.assertEqual(workspace["summary"]["counts"], counts)
        self.assertEqual(
            [item["item_id"] for item in body["schedule"]["items"]],
            [schedule_item["item_id"]],
        )
        self.assertEqual(body["schedule"]["items"][0]["title"], "MySQL 合成面试")

        # 完全重建服务/应用实例（模拟重启）后仍读取同一 MySQL 持久化事实。
        client.close()
        self.clients.remove(client)
        restarted, _services2, _workspace2 = self.build_client()
        after = restarted.get(
            "/api/dashboard/overview",
            params={"month": "2026-12", "tz": "Asia/Shanghai"},
        )
        self.assertEqual(after.status_code, 200, after.text)
        restarted_body = after.json()
        restarted_metrics = {metric["id"]: metric["value"] for metric in restarted_body["metrics"]}
        self.assertEqual(restarted_metrics["applications"], 1)
        self.assertEqual(restarted_metrics["interviewing"], 1)
        self.assertEqual(restarted_metrics["favorites"], 1)
        self.assertEqual(restarted_body["progress"]["total"], 1)
        self.assertEqual(
            [item["item_id"] for item in restarted_body["schedule"]["items"]],
            [schedule_item["item_id"]],
        )


if __name__ == "__main__":
    unittest.main()
