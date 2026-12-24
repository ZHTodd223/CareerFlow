"""B2 回归：邮件读取入口统一、延迟读取、关闭幂等与演示路径隔离。"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.jobs.models import Job, RecruitType
from career.mail.event_repository import MailEventRepository, SqliteMailEventRepository
from career.mail.events import JobMailEvent, MailEventStatus, MailEventType
from career.mail.models import MailboxKey, MailMessage
from career.mail.repository import SqliteMailRepository
from career.mail.schedule_service import MailScheduleService
from career.mail.settings import MailSettings
from career.workflows.checkpoint import default_checkpoint_path
from config import ROOT


def make_job() -> Job:
    return Job(
        source="job_radar",
        source_job_id="b2-mail-job-1",
        title="B2 合成岗位",
        company="B2 合成公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="B2 合成岗位描述",
        requirements="B2 合成岗位要求",
        source_url="https://example.invalid/jobs/b2-mail-job-1",
    )


class MailLazyReadConsistencyTests(unittest.TestCase):
    def setUp(self) -> None:
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=runtime)
        self.root = Path(self.tmp.name)
        self.mail_path = self.root / "mail.db"
        self.env = patch.dict(
            os.environ,
            {
                "CAREERFLOW_STORAGE_BACKEND": "memory",
                "CAREERFLOW_SETTINGS_FILE": str(self.root / "settings.json"),
                "CAREERFLOW_ASSISTANT_DB": str(self.root / "assistant.db"),
                "CAREERFLOW_RESUME_DB": str(self.root / "resume.db"),
                "CAREERFLOW_TRUSTED_JOBS_FILE": str(self.root / "trusted.json"),
                "CAREERFLOW_WORKFLOW_CHECKPOINT_FILE": str(self.root / "checkpoint.db"),
                "MAIL_DB_PATH": str(self.mail_path),
                "MAIL_IMAP_HOST": "",
                "MAIL_USERNAME": "",
                "MAIL_PASSWORD": "",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.tmp.cleanup)

    def build_client(self):
        app = create_app(
            storage_backend="memory",
            assistant_store_path=str(self.root / "assistant.db"),
            resume_store_path=str(self.root / "resume.db"),
        )
        return app, TestClient(app)

    def write_synthetic_event(self, *, company: str, position: str) -> JobMailEvent:
        mailbox = MailboxKey(account_id="primary", mailbox="INBOX")
        message = MailMessage(
            mailbox=mailbox,
            message_id="b2-synthetic-mail-1",
            uid=1,
            uid_validity=1,
            subject="B2 合成招聘事件",
            received_at=datetime.now(timezone.utc),
            body_text="合成邮件正文",
        )
        event = JobMailEvent(
            event_id="b2-synthetic-event-1",
            mailbox=mailbox,
            source_message_id=message.message_id,
            event_index=0,
            event_type=MailEventType.INTERVIEW,
            status=MailEventStatus.EXTRACTED,
            company=company,
            position=position,
            event_time=datetime.now(timezone.utc) + timedelta(days=30),
            location="线上",
            warnings=["合成事件"],
            extracted_at=datetime.now(timezone.utc),
        )
        with SqliteMailRepository(self.mail_path) as repository:
            repository.commit_sync([message], None)
        with SqliteMailEventRepository(self.mail_path) as repository:
            repository.save_extraction(message, [event])
        return event

    def test_first_sync_after_startup_is_visible_without_restart(self):
        app, client = self.build_client()
        job = make_job()
        created = client.post("/api/applications", json={"job": job.model_dump(mode="json")})
        self.assertEqual(created.status_code, 201, created.text)
        application_id = created.json()["application_id"]

        before_apps = client.get("/api/applications/workspace")
        self.assertEqual(before_apps.status_code, 200, before_apps.text)
        self.assertFalse(
            any("读取招聘事件失败" in warning for warning in before_apps.json()["warnings"])
        )
        before_detail = client.get(f"/api/applications/{application_id}/detail")
        self.assertEqual(before_detail.status_code, 200, before_detail.text)
        self.assertEqual(before_detail.json()["recruitment_events"], [])
        before_schedule = client.get("/api/schedule/workspace")
        self.assertEqual(before_schedule.status_code, 200, before_schedule.text)
        self.assertEqual(before_schedule.json()["mail"]["events"], [])

        # 首次同步在应用启动之后才创建邮件库；不重启即可在日程与投递页读取。
        event = self.write_synthetic_event(company=job.company, position=job.title)

        after_detail = client.get(f"/api/applications/{application_id}/detail")
        self.assertEqual(after_detail.status_code, 200, after_detail.text)
        detail = after_detail.json()
        self.assertFalse(any("读取招聘事件失败" in warning for warning in detail["warnings"]))
        self.assertEqual([item["event_id"] for item in detail["recruitment_events"]], [event.event_id])
        after_schedule = client.get("/api/schedule/workspace")
        self.assertEqual(after_schedule.status_code, 200, after_schedule.text)
        self.assertEqual(
            [item["event_id"] for item in after_schedule.json()["mail"]["events"]],
            [event.event_id],
        )
        # 关闭应用后重复关闭不报错（连接由日程模块单一持有）。
        client.close()
        app.state.schedule_workspace.mail.close()
        app.state.schedule_workspace.mail.close()

    def test_unreadable_mail_db_is_reported_not_shown_as_empty(self):
        self.mail_path.write_bytes(b"not a sqlite database")
        app, client = self.build_client()
        self.addCleanup(client.close)
        workspace = client.get("/api/applications/workspace")
        self.assertEqual(workspace.status_code, 200, workspace.text)
        self.assertTrue(
            any("读取招聘事件失败" in warning for warning in workspace.json()["warnings"])
        )
        schedule = client.get("/api/schedule/workspace")
        self.assertEqual(schedule.status_code, 503, schedule.text)
        self.assertEqual(schedule.json()["detail"]["code"], "mail_event_storage_unavailable")
        app.state.schedule_workspace.mail.close()


class MailServiceCloseOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(self.tmp.cleanup)
        self.settings = MailSettings(
            mail_imap_host="imap.example.invalid",
            mail_username="synthetic-user",
            mail_password="synthetic-password",
            mail_db_path=str(Path(self.tmp.name) / "mail.db"),
        )
        self.mailbox = MailboxKey(account_id="primary", mailbox="INBOX")
        self.sync = object()

    class FakeRepository:
        def __init__(self, name: str):
            self.name = name
            self.close_count = 0

        def list_messages(self, mailbox):
            return []

        def get_cursor(self, mailbox):
            return None

        def close(self):
            self.close_count += 1

    class FakeEventRepository(MailEventRepository):
        def __init__(self, name: str):
            self.name = name
            self.close_count = 0

        def list_events(self, mailbox=None, *, source_message_id=None):
            return []

        def get_message_events(self, mailbox, source_message_id):
            return []

        def save_extraction(self, message, events):
            return []

        def close(self):
            self.close_count += 1

    def build_service(self, **overrides):
        kwargs = dict(
            settings=self.settings,
            sync_service=self.sync,
            mailbox=self.mailbox,
        )
        kwargs.update(overrides)
        return MailScheduleService(**kwargs)

    def test_self_created_repositories_are_closed_once(self):
        mail_repo = self.FakeRepository("mail")
        event_repo = self.FakeEventRepository("event")
        with patch(
            "career.mail.schedule_service.SqliteMailRepository",
            side_effect=lambda *a, **k: mail_repo,
        ), patch(
            "career.mail.schedule_service.SqliteMailEventRepository",
            side_effect=lambda *a, **k: event_repo,
        ):
            service = self.build_service()
            service.list_messages()
            service.close()
            service.close()
        self.assertEqual(mail_repo.close_count, 1)
        self.assertEqual(event_repo.close_count, 1)

    def test_injected_repositories_follow_caller_ownership_and_are_not_closed(self):
        mail_repo = self.FakeRepository("mail")
        event_repo = self.FakeEventRepository("event")
        service = self.build_service(
            mail_repository=mail_repo,
            event_repository=event_repo,
        )
        service.list_messages()
        service.list_events()
        service.close()
        self.assertEqual(mail_repo.close_count, 0)
        self.assertEqual(event_repo.close_count, 0)
        mail_repo.close()
        event_repo.close()
        self.assertEqual(mail_repo.close_count, 1)
        self.assertEqual(event_repo.close_count, 1)

    def test_mixed_ownership_only_closes_self_created_repository(self):
        mail_repo = self.FakeRepository("mail")
        injected_event = self.FakeEventRepository("injected-event")
        with patch(
            "career.mail.schedule_service.SqliteMailRepository",
            side_effect=lambda *a, **k: mail_repo,
        ):
            service = self.build_service(event_repository=injected_event)
            service.list_messages()
            service.close()
        self.assertEqual(mail_repo.close_count, 1)
        self.assertEqual(injected_event.close_count, 0)

    def test_same_repository_object_is_not_closed_twice(self):
        class SharedRepository(self.FakeRepository, MailEventRepository):
            def list_events(self, mailbox=None, *, source_message_id=None):
                return []

            def get_message_events(self, mailbox, source_message_id):
                return []

            def save_extraction(self, message, events):
                return []

        shared = SharedRepository("shared")
        with patch(
            "career.mail.schedule_service.SqliteMailRepository",
            side_effect=lambda *a, **k: shared,
        ), patch(
            "career.mail.schedule_service.SqliteMailEventRepository",
            side_effect=lambda *a, **k: shared,
        ):
            service = self.build_service()
            service.list_messages()
            service.close()
        self.assertEqual(shared.close_count, 1)

    def test_lazy_event_repository_created_by_local_read_is_closed(self):
        event_repo = self.FakeEventRepository("lazy-event")
        unconfigured = MailSettings(
            mail_imap_host="",
            mail_username="",
            mail_password="",
            mail_db_path=str(Path(self.tmp.name) / "lazy-mail.db"),
        )
        Path(unconfigured.database_path).write_bytes(b"")
        with patch(
            "career.mail.schedule_service.SqliteMailEventRepository",
            side_effect=lambda *a, **k: event_repo,
        ):
            service = MailScheduleService(settings=unconfigured)
            self.assertEqual(service.list_events(), [])
            service.close()
        self.assertEqual(event_repo.close_count, 1)


class RuntimePathIsolationTests(unittest.TestCase):
    def test_checkpoint_path_uses_env_override(self):
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=runtime) as folder:
            custom = Path(folder) / "custom-checkpoint.db"
            with patch.dict(os.environ, {"CAREERFLOW_WORKFLOW_CHECKPOINT_FILE": str(custom)}):
                self.assertEqual(default_checkpoint_path(), custom)

    def test_demo_bootstrap_isolates_all_persistent_paths(self):
        from demo import demo_app

        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=runtime) as folder:
            fake_root = Path(folder)
            demo_dir = fake_root / ".runtime" / "demo" / "demo_b2_test"
            demo_dir.mkdir(parents=True)
            (demo_dir / "seed.json").write_text(
                '{"database": "demo_b2_test", "synthetic": true, "seed_version": 1}',
                encoding="utf-8",
            )
            (demo_dir / "mail.db").write_bytes(b"")
            old_cwd = os.getcwd()
            env = {
                "CAREERFLOW_MYSQL_DATABASE": "demo_b2_test",
                "CAREERFLOW_ASSISTANT_DB": "",
                "CAREERFLOW_RESUME_DB": "",
                "CAREERFLOW_TRUSTED_JOBS_FILE": "",
                "CAREERFLOW_SETTINGS_FILE": "",
                "CAREERFLOW_WORKFLOW_CHECKPOINT_FILE": "",
            }
            try:
                with patch.object(demo_app, "ROOT", fake_root), \
                        patch.dict(os.environ, env), \
                        patch("career.demo_seed.DEMO_SEED_VERSION", 1), \
                        patch("career.demo_seed.verify_demo_database_meta", return_value=None):
                    runtime_dir = demo_app._bootstrap()
                    run_dir = runtime_dir / "run"
                    self.assertEqual(os.environ["CAREERFLOW_RESUME_DB"], str(run_dir / "resume.db"))
                    self.assertEqual(
                        os.environ["CAREERFLOW_ASSISTANT_DB"], str(run_dir / "assistant.db")
                    )
                    self.assertEqual(
                        os.environ["CAREERFLOW_TRUSTED_JOBS_FILE"],
                        str(run_dir / "trusted_jobs.json"),
                    )
                    self.assertEqual(
                        os.environ["CAREERFLOW_SETTINGS_FILE"], str(run_dir / "settings.json")
                    )
                    self.assertEqual(
                        os.environ["CAREERFLOW_WORKFLOW_CHECKPOINT_FILE"],
                        str(run_dir / "workflows" / "checkpoint.db"),
                    )
                    self.assertEqual(os.environ["MAIL_DB_PATH"], str(demo_dir / "mail.db"))
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
