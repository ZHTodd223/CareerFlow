"""B2 回归：邮件读取入口统一、延迟读取、关闭幂等与演示路径隔离。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.jobs.models import Job, RecruitType
from career.mail.event_repository import SqliteMailEventRepository
from career.mail.events import JobMailEvent, MailEventStatus, MailEventType
from career.mail.models import MailboxKey, MailMessage
from career.mail.repository import SqliteMailRepository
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
        runtime = ROOT / ".runtime"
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


class RuntimePathIsolationTests(unittest.TestCase):
    def test_checkpoint_path_uses_env_override(self):
        runtime = ROOT / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=runtime) as folder:
            custom = Path(folder) / "custom-checkpoint.db"
            with patch.dict(os.environ, {"CAREERFLOW_WORKFLOW_CHECKPOINT_FILE": str(custom)}):
                self.assertEqual(default_checkpoint_path(), custom)

    def test_demo_bootstrap_isolates_all_persistent_paths(self):
        from demo import demo_app

        runtime = ROOT / ".runtime"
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
