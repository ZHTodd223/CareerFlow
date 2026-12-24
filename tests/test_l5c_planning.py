"""L5-C 规划持久化、重启恢复、回复消费与最终登记幂等关键测试。

默认运行内存测试；真实 MySQL 测试仅在 RUN_MYSQL_TESTS=1 且专用 _test 库运行时执行。
"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from career.db.errors import RepositoryUnavailableError
from career.business_services import build_planning_store, build_schedule_repository
from career.db.planning_repository import (
    MemoryPlanningStore,
    MySQLPlanningStore,
)
from career.db.session import MySQLConfig, MySQLDatabase
from career.planning import TargetSchedule
from career.planning_page import PLANNING_STORE_KEY
from career.schedule.mail_models import MailScheduleConflictError, ScheduleMailSource
from career.schedule.mail_service import create_mail_schedule
from career.schedule.models import (
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)
from career.schedule.mysql_repository import MySQLScheduleRepository
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.schedule_page import SCHEDULE_REPO_KEY
from career.workflows.planning_errors import (
    PlanningCheckpointAnomalyError,
    PlanningRecruiterReplyRejectedError,
    PlanningReplyAlreadyConsumedError,
)
from career.workflows.planning_service import (
    PlanningWorkflowService,
    recover_confirmed_reply_with,
)
from career.workflows.planning_state import (
    ConfirmationDecision,
    PlanningOutcome,
    PlanningReplyConsumption,
    PlanningStage,
    PlanningTask,
    PlanningTaskLink,
    RecruiterReplyType,
    ReplyConsumptionStatus,
    WaitingType,
)

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIR = TEST_TMP_ROOT
SCHEMA_PATH = ROOT / "career" / "db" / "planning_schema.sql"
WORKER_PATH = ROOT / "tests" / "fixtures" / "l5c_mysql_worker.py"
MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"
BEIJING = ZoneInfo("Asia/Shanghai")


def dt(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def span(day: int, start_hour: int, end_hour: int) -> TimeRange:
    return TimeRange(start=dt(day, start_hour), end=dt(day, end_hour))


def make_task(
    task_id: str = "task-l5c-a",
    *,
    target_start: datetime | None = None,
    target_end: datetime | None = None,
    windows: list[TimeRange] | None = None,
    buffer_minutes: int = 0,
    title: str = "L5-C 合成面试",
) -> PlanningTask:
    return PlanningTask(
        task_id=task_id,
        target=TargetSchedule(
            title=title,
            kind=ScheduleKind.INTERVIEW,
            time_range=TimeRange(
                start=target_start or dt(18, 14), end=target_end or dt(18, 15)
            ),
        ),
        candidate_windows=windows or [span(19, 9, 12), span(19, 14, 17)],
        buffer_minutes=buffer_minutes,
    )


def make_item(
    item_id: str,
    title: str,
    start: datetime,
    end: datetime,
    *,
    kind: ScheduleKind = ScheduleKind.INTERVIEW,
) -> ScheduleItem:
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=ScheduleFlexibility.FIXED,
        time_range=TimeRange(start=start, end=end),
        created_at=start,
        updated_at=start,
    )


def _runtime_temp(test: unittest.TestCase) -> str:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    folder = tempfile.TemporaryDirectory(dir=RUNTIME_DIR)
    test.addCleanup(folder.cleanup)
    return folder.name


def _planning_schema_statements() -> list[str]:
    lines = [
        line
        for line in SCHEMA_PATH.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


class MemoryL5CPersistenceTests(unittest.TestCase):
    def test_planning_page_lists_existing_tasks_without_selected_event(self):
        from streamlit.testing.v1 import AppTest

        store = MemoryPlanningStore()
        task = make_task("task-l5c-list")
        store.add_task(
            task,
            link=PlanningTaskLink(
                account_id="acct", mailbox="INBOX", event_id="evt-list"
            ),
        )
        at = AppTest.from_string(
            "from career.planning_page import render_planning_page\nrender_planning_page()\n",
            default_timeout=30,
        )
        at.session_state[PLANNING_STORE_KEY] = store
        at.session_state[SCHEDULE_REPO_KEY] = MemoryScheduleRepository()
        at.run()
        self.assertEqual(list(at.exception), [])
        selectors = [
            item
            for item in at.selectbox
            if item.label == "选择已有规划任务（重启后也可从这里继续）"
        ]
        self.assertEqual(len(selectors), 1)
        self.assertTrue(any(task.task_id in label for label in selectors[0].options))
        # 选中已有任务不会自动启动/推进工作流；仅显示显式启动入口。
        selectors[0].set_value(task.task_id).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertTrue(any(button.label == "启动规划任务" for button in at.button))
        self.assertTrue(any("页面不会自动启动" in item.value for item in at.warning))

    def test_shared_repository_builder_mail_entry_exclusion_and_no_fallback(self):
        repo = build_schedule_repository(storage_backend="memory")
        self.assertIsInstance(repo, MemoryScheduleRepository)
        store = build_planning_store(storage_backend="memory")
        self.assertIsInstance(store, MemoryPlanningStore)
        now = datetime.now(timezone.utc)
        source1 = ScheduleMailSource(
            item_id="mail-direct-1",
            account_id="acct",
            mailbox="INBOX",
            event_id="evt-direct",
            source_message_id="<m1>",
            created_at=now,
        )
        item1 = make_item("mail-direct-1", "直接登记日程", dt(18, 9), dt(18, 10))
        saved = create_mail_schedule(repo, store, item1, source1)
        self.assertEqual(saved.item_id, item1.item_id)
        self.assertIsNotNone(repo.get("mail-direct-1"))
        self.assertEqual(
            store.get_direct_schedule_source("acct", "INBOX", "evt-direct").item_id,
            "mail-direct-1",
        )
        task1 = make_task("mailplan:acct:INBOX:evt-direct")
        link1 = PlanningTaskLink(account_id="acct", mailbox="INBOX", event_id="evt-direct")
        with self.assertRaises(MailScheduleConflictError):
            store.add_task(task1, link=link1)

        task2 = make_task("mailplan:acct:INBOX:evt-plan")
        store.add_task(
            task2,
            link=PlanningTaskLink(account_id="acct", mailbox="INBOX", event_id="evt-plan"),
        )
        source2 = ScheduleMailSource(
            item_id="mail-direct-2",
            account_id="acct",
            mailbox="INBOX",
            event_id="evt-plan",
            created_at=now,
        )
        with self.assertRaises(MailScheduleConflictError):
            create_mail_schedule(
                repo, store, make_item("mail-direct-2", "不应写入", dt(18, 11), dt(18, 12)), source2
            )
        self.assertIsNone(repo.get("mail-direct-2"))

        # 手动删除直接登记的日程并清理来源关联后，同一事件可重新进入规划。
        self.assertTrue(repo.delete("mail-direct-1"))
        self.assertTrue(store.remove_direct_schedule_source("mail-direct-1"))
        store.add_task(task1, link=link1)
        self.assertIsNotNone(store.get_task(task1.task_id))

        bad_config = MySQLConfig(
            host="127.0.0.1",
            port=1,
            user="nobody",
            password="invalid",
            database="careerflow_l5c_test",
            connect_timeout=1,
        )
        mysql_repo = build_schedule_repository(
            storage_backend="mysql", mysql_config=bad_config
        )
        self.assertIsInstance(mysql_repo, MySQLScheduleRepository)
        with self.assertRaises(RepositoryUnavailableError):
            mysql_repo.list_all()
        mysql_store = build_planning_store(
            storage_backend="mysql", mysql_config=bad_config
        )
        self.assertIsInstance(mysql_store, MySQLPlanningStore)
        with self.assertRaises(RepositoryUnavailableError):
            mysql_store.get_task("x")

    def test_checkpoint_restart_registration_priority_and_manual_delete(self):
        folder = _runtime_temp(self)
        checkpoint = Path(folder) / "planning-checkpoint.db"
        store = MemoryPlanningStore()
        repo = MemoryScheduleRepository()
        task = make_task("task-l5c-memory")
        store.add_task(
            task,
            link=PlanningTaskLink(
                account_id="acct", mailbox="INBOX", event_id="evt-memory"
            ),
        )
        service = PlanningWorkflowService(store, repo, checkpoint_path=checkpoint)
        waiting = service.start(task.task_id)
        self.assertIs(waiting.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        registered = service.decide_registration(
            task.task_id,
            plan_version=waiting.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(registered.schedule_written)
        self.assertTrue(registered.registration_recorded)
        item_id = f"planning-schedule:{task.task_id}"
        self.assertIsNotNone(store.get_registration(task.task_id))
        self.assertEqual(len(repo.list_all()), 1)

        restarted = PlanningWorkflowService(store, repo, checkpoint_path=checkpoint)
        again = restarted.decide_registration(
            task.task_id,
            plan_version=registered.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(len(repo.list_all()), 1)

        missing = PlanningWorkflowService(
            store, repo, checkpoint_path=Path(folder) / "missing-checkpoint.db"
        )
        missing_run = missing.inspect(task.task_id)
        self.assertIs(missing_run.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(missing_run.registration_recorded)
        self.assertTrue(missing_run.checkpoint_error)
        with self.assertRaises(PlanningCheckpointAnomalyError):
            missing.resume_execution(task.task_id)
        again_missing = missing.decide_registration(
            task.task_id,
            plan_version=missing_run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again_missing.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(len(repo.list_all()), 1)

        # 已登记日程被用户手动删除后，旧检查点重跑也不得重新创建。
        self.assertTrue(repo.delete(item_id))
        after_delete = restarted.inspect(task.task_id)
        self.assertIs(after_delete.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(after_delete.registration_recorded)
        self.assertFalse(after_delete.schedule_written)
        again_deleted = restarted.decide_registration(
            task.task_id,
            plan_version=after_delete.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again_deleted.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(repo.list_all(), [])

    def test_reply_consumption_recovery_and_mismatch_requires_manual_review(self):
        folder = _runtime_temp(self)
        checkpoint = Path(folder) / "planning-checkpoint.db"
        store = MemoryPlanningStore()
        repo = MemoryScheduleRepository()
        ScheduleService(repo).create(
            make_item(
                "existing-class",
                "既有必修课程",
                dt(18, 14, 30),
                dt(18, 16, 0),
                kind=ScheduleKind.COURSE,
            )
        )
        task = make_task("task-l5c-reply")
        store.add_task(
            task,
            link=PlanningTaskLink(
                account_id="acct", mailbox="INBOX", event_id="evt-reply-origin"
            ),
        )
        service = PlanningWorkflowService(store, repo, checkpoint_path=checkpoint)
        run = service.start(task.task_id)
        self.assertIs(run.waiting_type, WaitingType.CANDIDATE_SELECTION)
        chosen = run.candidates[0].candidate_id
        run = service.choose_candidate(
            task.task_id, plan_version=run.plan_version, candidate_id=chosen
        )
        run = service.decide_communication(
            task.task_id,
            plan_version=run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(run.waiting_type, WaitingType.RECRUITER_REPLY)
        now = datetime.now(timezone.utc)
        communication_id = run.simulated_communication.communication_id
        record = PlanningReplyConsumption(
            operation_id="a" * 64,
            content_fingerprint="a" * 64,
            task_id=task.task_id,
            plan_version=run.plan_version,
            communication_id=communication_id,
            source_account_id="acct",
            source_mailbox="INBOX",
            source_event_id="evt-reply-1",
            reply_type=RecruiterReplyType.ACCEPT,
            status=ReplyConsumptionStatus.PENDING,
            created_at=now,
            updated_at=now,
        )
        store.reserve_reply(record)
        updated = recover_confirmed_reply_with(store, service, record.operation_id)
        self.assertIs(updated.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(updated.plan_version, run.plan_version)
        self.assertIs(
            store.get_reply(record.operation_id).status, ReplyConsumptionStatus.APPLIED
        )
        again = recover_confirmed_reply_with(store, service, record.operation_id)
        self.assertIs(again.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(len(store.list_replies(task_id=task.task_id)), 1)

        # 工作流已推进，但旧回复记录仍为 pending：不得再次投递，必须人工核对。
        advanced = PlanningReplyConsumption(
            operation_id="b" * 64,
            content_fingerprint="b" * 64,
            task_id=task.task_id,
            plan_version=run.plan_version,
            communication_id=communication_id,
            source_account_id="acct",
            source_mailbox="INBOX",
            source_event_id="evt-reply-2",
            reply_type=RecruiterReplyType.ACCEPT,
            status=ReplyConsumptionStatus.PENDING,
            created_at=now,
            updated_at=now,
        )
        store.reserve_reply(advanced)
        with self.assertRaises(PlanningRecruiterReplyRejectedError):
            recover_confirmed_reply_with(store, service, advanced.operation_id)
        self.assertIs(
            store.get_reply(advanced.operation_id).status,
            ReplyConsumptionStatus.MANUAL_REVIEW,
        )
        current = service.inspect(task.task_id)
        self.assertIs(current.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(current.plan_version, run.plan_version)
        self.assertEqual(len(repo.list_all()), 1)


@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class MySQLPlanningPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = MySQLConfig.from_env()
        if not config.database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝清空其他数据库")
        cls.mysql_config = config
        cls.database = MySQLDatabase(config)
        cls.schema = _planning_schema_statements()

    def setUp(self) -> None:
        folder = _runtime_temp(self)
        self.checkpoint_path = Path(folder) / "planning-checkpoint.db"
        with self.database.transaction() as cursor:
            for table in (
                "planning_registrations",
                "planning_reply_consumptions",
                "planning_tasks",
                "schedule_mail_sources",
                "schedules",
                "schedule_write_locks",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in self.schema:
                cursor.execute(statement)
        self.store = MySQLPlanningStore(self.database)
        self.repo = MySQLScheduleRepository(self.database)

    def tearDown(self) -> None:
        with self.database.transaction() as cursor:
            for table in (
                "planning_registrations",
                "planning_reply_consumptions",
                "planning_tasks",
                "schedule_mail_sources",
                "schedules",
                "schedule_write_locks",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")

    def _service(self, checkpoint_path: Path | None = None) -> PlanningWorkflowService:
        return PlanningWorkflowService(
            MySQLPlanningStore(MySQLDatabase(self.mysql_config)),
            MySQLScheduleRepository(MySQLDatabase(self.mysql_config)),
            checkpoint_path=checkpoint_path or self.checkpoint_path,
        )

    def test_mysql_schedule_crud_and_shared_repository_persistence(self):
        service = ScheduleService(self.repo)
        service.create(make_item("mysql-item-a", "持久化日程 A", dt(18, 9), dt(18, 10)))
        service.create(make_item("mysql-item-b", "持久化日程 B", dt(18, 11), dt(18, 12)))
        fresh_repo = build_schedule_repository(
            storage_backend="mysql", mysql_config=self.mysql_config
        )
        self.assertIsInstance(fresh_repo, MySQLScheduleRepository)
        fresh_service = ScheduleService(fresh_repo)
        got = fresh_service.get("mysql-item-a")
        self.assertEqual(got.title, "持久化日程 A")
        self.assertEqual(got.time_range.start, dt(18, 9))
        updated = got.model_copy(
            update={
                "title": "持久化日程 A（已更新）",
                "time_range": TimeRange(start=dt(18, 9), end=dt(18, 10, 30)),
                "updated_at": datetime.now(timezone.utc),
            }
        )
        fresh_service.update(updated)
        self.assertTrue(fresh_service.delete("mysql-item-b"))
        restarted_repo = MySQLScheduleRepository(MySQLDatabase(self.mysql_config))
        restarted = ScheduleService(restarted_repo)
        self.assertEqual(restarted.get("mysql-item-a").title, "持久化日程 A（已更新）")
        self.assertIsNone(restarted.get("mysql-item-b"))
        self.assertEqual([item.item_id for item in restarted_repo.list_all()], ["mysql-item-a"])
        window = TimeRange(start=dt(18, 9), end=dt(18, 10))
        self.assertEqual([item.item_id for item in restarted.list_between(window)], ["mysql-item-a"])

        planning_store = build_planning_store(
            storage_backend="mysql", mysql_config=self.mysql_config
        )
        self.assertIsInstance(planning_store, MySQLPlanningStore)
        task = make_task("mysql-persist-task")
        planning_store.add_task(
            task,
            link=PlanningTaskLink(
                account_id="primary", mailbox="INBOX", event_id="evt-mysql-persist"
            ),
        )
        reloaded = MySQLPlanningStore(MySQLDatabase(self.mysql_config)).get_task(task.task_id)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded.target.title, task.target.title)
        self.assertEqual(
            MySQLPlanningStore(MySQLDatabase(self.mysql_config))
            .get_task_link(task.task_id)
            .event_id,
            "evt-mysql-persist",
        )

        # MySQL 业务写入入口：已有规划任务的事件不能直接登记；直接登记来源可被手动删除后释放。
        conflict_source = ScheduleMailSource(
            item_id="mysql-direct-conflict",
            account_id="primary",
            mailbox="INBOX",
            event_id="evt-mysql-persist",
            created_at=datetime.now(timezone.utc),
        )
        with self.assertRaises(MailScheduleConflictError):
            create_mail_schedule(
                fresh_repo,
                planning_store,
                make_item("mysql-direct-conflict", "不应写入", dt(18, 12), dt(18, 13)),
                conflict_source,
            )
        self.assertIsNone(fresh_repo.get("mysql-direct-conflict"))
        direct_source = ScheduleMailSource(
            item_id="mysql-direct-1",
            account_id="primary",
            mailbox="INBOX",
            event_id="evt-mysql-direct",
            source_message_id="<mysql-direct@example.invalid>",
            created_at=datetime.now(timezone.utc),
        )
        saved_direct = create_mail_schedule(
            fresh_repo,
            planning_store,
            make_item("mysql-direct-1", "MySQL 直接登记", dt(18, 13), dt(18, 14)),
            direct_source,
        )
        self.assertEqual(saved_direct.item_id, "mysql-direct-1")
        self.assertIsNotNone(
            planning_store.get_direct_schedule_source("primary", "INBOX", "evt-mysql-direct")
        )
        with self.assertRaises(MailScheduleConflictError):
            planning_store.add_task(
                make_task("mailplan:primary:INBOX:evt-mysql-direct"),
                link=PlanningTaskLink(
                    account_id="primary", mailbox="INBOX", event_id="evt-mysql-direct"
                ),
            )
        self.assertTrue(fresh_repo.delete("mysql-direct-1"))
        self.assertIsNone(
            planning_store.get_direct_schedule_source("primary", "INBOX", "evt-mysql-direct")
        )
        planning_store.add_task(
            make_task("mailplan:primary:INBOX:evt-mysql-direct"),
            link=PlanningTaskLink(
                account_id="primary", mailbox="INBOX", event_id="evt-mysql-direct"
            ),
        )

    def test_mysql_concurrent_mail_entry_uses_shared_schedule_write_lock(self):
        """同一邮件事件同时直接登记/规划绑定：两独立连接只允许一方成功。"""
        config = self.mysql_config

        def race(*, suffix: str, precreate_task: bool) -> dict[str, str]:
            event_id = f"l5c-lock-race-event-{suffix}"
            item_id = f"l5c-lock-race-item-{suffix}"
            task_id = f"mailplan:primary:INBOX:{event_id}"
            barrier = threading.Barrier(2)
            results: dict[str, str] = {}
            errors: list[BaseException] = []

            def direct() -> None:
                repo = MySQLScheduleRepository(MySQLDatabase(config))
                store = MySQLPlanningStore(MySQLDatabase(config))
                source = ScheduleMailSource(
                    item_id=item_id,
                    account_id="primary",
                    mailbox="INBOX",
                    event_id=event_id,
                    created_at=datetime.now(timezone.utc),
                )
                item = make_item(item_id, "并发直接登记", dt(20, 9), dt(20, 10))
                try:
                    barrier.wait(timeout=10)
                    create_mail_schedule(repo, store, item, source)
                except (MailScheduleConflictError, ValueError) as exc:
                    results["direct"] = type(exc).__name__
                except BaseException as exc:  # noqa: BLE001 - 线程内失败要回传给断言
                    errors.append(exc)
                else:
                    results["direct"] = "ok"

            def plan() -> None:
                store = MySQLPlanningStore(MySQLDatabase(config))
                task = make_task(
                    task_id,
                    target_start=dt(20, 9),
                    target_end=dt(20, 10),
                    windows=[span(20, 9, 12)],
                )
                link = PlanningTaskLink(
                    account_id="primary", mailbox="INBOX", event_id=event_id
                )
                try:
                    if precreate_task:
                        store.add_task(task)
                    barrier.wait(timeout=10)
                    if precreate_task:
                        store.set_task_link(task_id, link)
                    else:
                        store.add_task(task, link=link)
                except (MailScheduleConflictError, ValueError) as exc:
                    results["plan"] = type(exc).__name__
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)
                else:
                    results["plan"] = "ok"

            threads = [threading.Thread(target=direct), threading.Thread(target=plan)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            self.assertFalse(any(thread.is_alive() for thread in threads), results)
            self.assertEqual(errors, [], results)
            self.assertEqual(
                sorted(value == "ok" for value in results.values()), [False, True], results
            )
            self.assertEqual(set(results), {"direct", "plan"}, results)
            verify_store = MySQLPlanningStore(MySQLDatabase(config))
            verify_repo = MySQLScheduleRepository(MySQLDatabase(config))
            direct_source = verify_store.get_direct_schedule_source(
                "primary", "INBOX", event_id
            )
            link = verify_store.get_task_link(task_id)
            if results["direct"] == "ok":
                self.assertIsNotNone(direct_source)
                self.assertIsNotNone(verify_repo.get(item_id))
                self.assertIsNone(link)
            else:
                self.assertEqual(results["plan"], "ok")
                self.assertIsNone(direct_source)
                self.assertIsNone(verify_repo.get(item_id))
                self.assertIsNotNone(link)
                self.assertEqual(link.event_id, event_id)
            return results

        for index in range(3):
            self.assertEqual(set(race(suffix=f"add-{index}", precreate_task=False)), {"direct", "plan"})
        for index in range(2):
            self.assertEqual(set(race(suffix=f"link-{index}", precreate_task=True)), {"direct", "plan"})

    def test_mysql_planning_cross_process_restart_and_checkpoint_priority(self):
        task_id = "mailplan:primary:INBOX:l5c-origin-event"
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

        def run_worker(action: str) -> dict:
            completed = subprocess.run(
                [
                    sys.executable,
                    str(WORKER_PATH),
                    action,
                    str(self.checkpoint_path),
                    task_id,
                ],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(
                completed.returncode, 0, completed.stderr or completed.stdout
            )
            lines = [
                line for line in completed.stdout.splitlines() if line.startswith("RESULT_JSON=")
            ]
            self.assertTrue(lines, completed.stdout)
            return json.loads(lines[-1].split("=", 1)[1])

        first = run_worker("start_waiting_reply")
        self.assertEqual(first["waiting_type"], "recruiter_reply")
        self.assertTrue(first["task_persisted"])
        second = run_worker("resume_and_register")
        self.assertEqual(second["outcome"], "registered")
        self.assertEqual(second["schedule_count"], 2)
        self.assertEqual(
            second["registered_item_id"], f"planning-schedule:{task_id}"
        )

        store = MySQLPlanningStore(MySQLDatabase(self.mysql_config))
        repo = MySQLScheduleRepository(MySQLDatabase(self.mysql_config))
        service = PlanningWorkflowService(
            store, repo, checkpoint_path=self.checkpoint_path
        )
        run = service.inspect(task_id)
        self.assertIs(run.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(run.schedule_written)
        self.assertTrue(run.registration_recorded)
        self.assertFalse(run.checkpoint_error)
        self.assertEqual(len(repo.list_all()), 2)

        missing = PlanningWorkflowService(
            store, repo, checkpoint_path=self.checkpoint_path.with_name("missing.db")
        )
        missing_run = missing.inspect(task_id)
        self.assertIs(missing_run.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(missing_run.checkpoint_error)
        with self.assertRaises(PlanningCheckpointAnomalyError):
            missing.resume_execution(task_id)
        again = missing.decide_registration(
            task_id,
            plan_version=missing_run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(len(repo.list_all()), 2)

        # 手动删除已登记日程后，业务登记记录保留，旧检查点不能重新创建。
        self.assertTrue(repo.delete(second["registered_item_id"]))
        after_delete = service.inspect(task_id)
        self.assertIs(after_delete.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(after_delete.registration_recorded)
        self.assertFalse(after_delete.schedule_written)
        again_deleted = service.decide_registration(
            task_id,
            plan_version=after_delete.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again_deleted.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual([item.item_id for item in repo.list_all()], ["l5c-existing-class"])

    def test_mysql_reply_consumption_unique_and_replan_blocks_old_plan(self):
        ScheduleService(self.repo).create(
            make_item(
                "mysql-existing-class",
                "既有必修课程",
                dt(18, 14, 30),
                dt(18, 16, 0),
                kind=ScheduleKind.COURSE,
            )
        )
        task_id = "mailplan:primary:INBOX:l5c-reply-origin"
        store = self.store
        store.add_task(
            make_task(task_id),
            link=PlanningTaskLink(
                account_id="primary", mailbox="INBOX", event_id="l5c-reply-origin"
            ),
        )
        service = self._service()
        run = service.start(task_id)
        self.assertIs(run.waiting_type, WaitingType.CANDIDATE_SELECTION)
        run = service.choose_candidate(
            task_id,
            plan_version=run.plan_version,
            candidate_id=run.candidates[0].candidate_id,
        )
        run = service.decide_communication(
            task_id,
            plan_version=run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(run.waiting_type, WaitingType.RECRUITER_REPLY)
        communication_id = run.simulated_communication.communication_id
        now = datetime.now(timezone.utc)
        consumption = PlanningReplyConsumption(
            operation_id="c" * 64,
            content_fingerprint="c" * 64,
            task_id=task_id,
            plan_version=run.plan_version,
            communication_id=communication_id,
            source_account_id="primary",
            source_mailbox="INBOX",
            source_event_id="mysql-reply-event-1",
            reply_type=RecruiterReplyType.ACCEPT,
            status=ReplyConsumptionStatus.PENDING,
            created_at=now,
            updated_at=now,
        )
        store.reserve_reply(consumption)
        # 同一操作标识同内容可幂等返回，但事件只能有一条记录。
        self.assertEqual(
            store.reserve_reply(consumption).operation_id, consumption.operation_id
        )
        accepted = recover_confirmed_reply_with(store, service, consumption.operation_id)
        self.assertIs(accepted.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIs(
            store.get_reply(consumption.operation_id).status,
            ReplyConsumptionStatus.APPLIED,
        )
        candidate = accepted.simulated_communication.candidate
        ScheduleService(self.repo).create(
            make_item(
                "mysql-conflict-during-wait",
                "等待期间新增固定课程",
                candidate.start,
                candidate.end,
                kind=ScheduleKind.COURSE,
            )
        )
        replanned = service.decide_registration(
            task_id,
            plan_version=accepted.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertGreater(replanned.plan_version, accepted.plan_version)
        self.assertGreaterEqual(replanned.replan_count, 1)
        self.assertIs(replanned.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertIsNone(store.get_registration(task_id))
        self.assertIsNone(self.repo.get(f"planning-schedule:{task_id}"))

        # 旧回复事件不能用于新方案版本或另一个任务。
        next_version = PlanningReplyConsumption(
            **{
                **consumption.model_dump(),
                "operation_id": "d" * 64,
                "content_fingerprint": "d" * 64,
                "plan_version": replanned.plan_version,
                "communication_id": "new-communication-id",
            }
        )
        with self.assertRaises(PlanningReplyAlreadyConsumedError):
            store.reserve_reply(next_version)
        other_task_id = "mailplan:primary:INBOX:l5c-reply-other-origin"
        store.add_task(
            make_task(other_task_id),
            link=PlanningTaskLink(
                account_id="primary",
                mailbox="INBOX",
                event_id="l5c-reply-other-origin",
            ),
        )
        other = PlanningReplyConsumption(
            **{
                **consumption.model_dump(),
                "operation_id": "e" * 64,
                "content_fingerprint": "e" * 64,
                "task_id": other_task_id,
                "plan_version": 1,
                "communication_id": "other-communication-id",
            }
        )
        with self.assertRaises(PlanningReplyAlreadyConsumedError):
            store.reserve_reply(other)
        self.assertEqual(len(store.list_replies()), 1)

    def test_mysql_registration_transaction_rollback_checkpoint_priority_and_manual_delete(self):
        store = self.store
        task_id = "mailplan:primary:INBOX:l5c-register-origin"
        store.add_task(
            make_task(task_id),
            link=PlanningTaskLink(
                account_id="primary", mailbox="INBOX", event_id="l5c-register-origin"
            ),
        )
        service = self._service()
        waiting = service.start(task_id)
        self.assertIs(waiting.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        with patch(
            "career.schedule.mysql_repository._insert_registration",
            side_effect=RuntimeError("inject registration failure"),
        ):
            with self.assertRaises(RuntimeError):
                service.decide_registration(
                    task_id,
                    plan_version=waiting.plan_version,
                    decision=ConfirmationDecision.APPROVED,
                )
        self.assertEqual(self.repo.list_all(), [])
        self.assertIsNone(store.get_registration(task_id))
        after_failure = service.inspect(task_id)
        self.assertIsNot(after_failure.outcome, PlanningOutcome.REGISTERED)
        if after_failure.stage is PlanningStage.INTERRUPTED:
            registered = service.resume_execution(task_id)
        else:
            registered = service.decide_registration(
                task_id,
                plan_version=after_failure.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(registered.schedule_written)
        self.assertTrue(registered.registration_recorded)
        self.assertEqual(len(self.repo.list_all()), 1)
        registration = store.get_registration(task_id)
        self.assertIsNotNone(registration)
        self.assertEqual(registration.schedule_item_id, f"planning-schedule:{task_id}")

        missing = PlanningWorkflowService(
            store,
            self.repo,
            checkpoint_path=self.checkpoint_path.with_name("missing.db"),
        )
        missing_run = missing.inspect(task_id)
        self.assertIs(missing_run.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(missing_run.checkpoint_error)
        with self.assertRaises(PlanningCheckpointAnomalyError):
            missing.resume_execution(task_id)
        again = missing.decide_registration(
            task_id,
            plan_version=missing_run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(len(self.repo.list_all()), 1)

        self.assertTrue(self.repo.delete(registered.registered_item_id))
        after_delete = service.inspect(task_id)
        self.assertIs(after_delete.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(after_delete.registration_recorded)
        self.assertFalse(after_delete.schedule_written)
        again_deleted = service.decide_registration(
            task_id,
            plan_version=after_delete.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again_deleted.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(self.repo.list_all(), [])


if __name__ == "__main__":
    unittest.main()
