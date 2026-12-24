"""L4-C 正式模拟投递审批关键测试。

默认运行：内存业务库与真实 ApplicationService/材料服务（Fake Model）上的审批、
材料绑定失效、拒绝、幂等及事务回滚。真实 MySQL 测试仅在 RUN_MYSQL_TESTS=1 且
专用 _test 库运行时执行（并发、故障注入、检查点落后恢复）。
"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import tempfile
import unittest
from pathlib import Path

from career.business_services import build_business_services
from career.db.approval_repository import MemoryApprovalStore, MySQLApprovalStore
from career.db.errors import RepositoryError
from career.db.models import ApplicationStatus
from career.db.session import MySQLConfig, MySQLDatabase
from career.materials.models import MaterialType
from career.materials.service import MaterialService
from career.workflows.application_approval import ApplicationApprovalService
from career.workflows.approval import ApprovalWorkflow
from career.workflows.checkpoint import sqlite_checkpointer
from career.workflows.errors import (
    ApprovalTaskValidationError,
    WorkflowCheckpointAnomalyError,
    WorkflowNotResumableError,
)
from career.workflows.state import ApprovalDecision, RunStage, SimulatedReceipt, WorkflowOutcome
from tests.test_db_mysql import (
    FakeMaterialModel,
    _feedback_schema_statements,
    _schema_statements,
    make_job,
    make_resume,
)

RUNTIME_DIR = TEST_TMP_ROOT
APPROVAL_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "career" / "db" / "approval_schema.sql"
MYSQL = __import__("os").environ.get("RUN_MYSQL_TESTS") == "1"


def _approval_schema_statements() -> list[str]:
    lines = [
        line
        for line in APPROVAL_SCHEMA_PATH.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def _runtime_temp(test: unittest.TestCase) -> str:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    folder = tempfile.TemporaryDirectory(dir=RUNTIME_DIR)
    test.addCleanup(folder.cleanup)
    return folder.name


class FormalApprovalTestBase(unittest.TestCase):
    def setUp(self) -> None:
        folder = _runtime_temp(self)
        self.checkpoint_path = Path(folder) / "approval-checkpoint.db"
        self.services = build_business_services(
            storage_backend="memory",
            material_service=MaterialService(model=FakeMaterialModel()),
            approval_checkpoint_path=self.checkpoint_path,
        )
        self.approval = self.services.approvals
        self.assertIsNotNone(self.approval)
        self.counter = 0

    def _new_pair(self) -> tuple[object, object]:
        self.counter += 1
        job = make_job(f"l4c-job-{self.counter}")
        application = self.services.applications.create(job)
        generated = self.services.materials.generate(
            application.application_id,
            make_resume(),
            job,
            MaterialType.COVER_LETTER,
            consented=True,
        )
        confirmed = self.services.materials.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=generated.revision,
            expected_confirmed_at=None,
        )
        return application, confirmed

    def _events(self, application_id: str):
        return self.services.applications._repository._events_for(application_id)


class FormalApprovalMemoryTests(FormalApprovalTestBase):
    def test_task_selection_and_approved_rejected_semantics(self):
        application, material = self._new_pair()
        # 未确认材料不能发起审批。
        draft_job = make_job("l4c-draft-only-job")
        draft_application = self.services.applications.create(draft_job)
        draft_material = self.services.materials.generate(
            draft_application.application_id,
            make_resume(),
            draft_job,
            MaterialType.COVER_LETTER,
            consented=True,
        )
        with self.assertRaises(ApprovalTaskValidationError) as raised:
            self.approval.create_task(
                application_id=draft_application.application_id,
                material_id=draft_material.material_id,
            )
        self.assertIn("确认", str(raised.exception))
        # 材料必须属于当前投递。
        with self.assertRaises(ApprovalTaskValidationError):
            self.approval.create_task(
                application_id=draft_application.application_id,
                material_id=material.material_id,
            )
        # 不支持的正式动作不能创建任务。
        with self.assertRaises(ApprovalTaskValidationError):
            self.approval.create_task(
                application_id=application.application_id,
                material_id=material.material_id,
                action="send_followup_mail",
            )

        record = self.approval.create_task(
            application_id=application.application_id,
            material_id=material.material_id,
        )
        self.assertIsNone(record.decision)
        self.assertEqual(record.task.material_id, material.material_id)
        self.assertEqual(record.task.material_version, material.revision)
        self.assertEqual(len(record.task.material_fingerprint), 64)
        task_id = record.task.task_id
        started = self.approval.start_task(task_id)
        self.assertTrue(started.awaiting_approval)
        self.assertEqual(started.request.material_id, material.material_id)
        self.assertEqual(started.request.material_version, material.revision)
        self.assertEqual(started.request.material_fingerprint, record.task.material_fingerprint)
        # 等待期间没有任何业务写入。
        self.assertEqual(
            self.services.applications.get(application.application_id).status,
            ApplicationStatus.DRAFT,
        )
        self.assertEqual(self._events(application.application_id), [])
        self.assertIsNone(self.approval._store.get_receipt(task_id))
        with self.assertRaises(WorkflowNotResumableError):
            self.approval.resume_task(task_id)

        executed = self.approval.decide_task(task_id, ApprovalDecision.APPROVED)
        self.assertEqual(executed.outcome, WorkflowOutcome.EXECUTED)
        self.assertIsNotNone(executed.receipt)
        receipt = executed.receipt
        self.assertEqual(receipt.task_id, task_id)
        self.assertEqual(receipt.application_id, application.application_id)
        self.assertEqual(receipt.material_id, material.material_id)
        self.assertEqual(receipt.material_version, material.revision)
        self.assertEqual(receipt.material_fingerprint, record.task.material_fingerprint)
        self.assertEqual(receipt.channel, "simulated")
        self.assertIn("不触达真实平台", receipt.message)
        current = self.services.applications.get(application.application_id)
        self.assertEqual(current.status, ApplicationStatus.SUBMITTED)
        self.assertEqual(current.updated_at, receipt.submitted_at)
        events = self._events(application.application_id)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].from_status, ApplicationStatus.DRAFT)
        self.assertEqual(events[0].to_status, ApplicationStatus.SUBMITTED)
        self.assertEqual(events[0].occurred_at, receipt.submitted_at)
        self.assertIn(task_id, events[0].reason)

        # 重复批准返回同一份回执；不重复写事件/回执，也不能通过 resume 再次执行。
        again = self.approval.decide_task(task_id, ApprovalDecision.APPROVED)
        self.assertTrue(again.executed)
        self.assertEqual(again.receipt.submitted_at, receipt.submitted_at)
        self.assertEqual(len(self._events(application.application_id)), 1)
        with self.assertRaises(WorkflowNotResumableError):
            self.approval.resume_task(task_id)

        # 拒绝不执行：无状态变化、无事件、无回执；后续批准也不能覆盖首次拒绝。
        rejected_app, rejected_material = self._new_pair()
        rejected_record = self.approval.create_task(
            application_id=rejected_app.application_id,
            material_id=rejected_material.material_id,
        )
        rejected_id = rejected_record.task.task_id
        self.approval.start_task(rejected_id)
        rejected_run = self.approval.decide_task(rejected_id, ApprovalDecision.REJECTED)
        self.assertEqual(rejected_run.outcome, WorkflowOutcome.REJECTED)
        self.assertIsNone(rejected_run.receipt)
        self.assertEqual(
            self.services.applications.get(rejected_app.application_id).status,
            ApplicationStatus.DRAFT,
        )
        self.assertEqual(self._events(rejected_app.application_id), [])
        self.assertIsNone(self.approval._store.get_receipt(rejected_id))
        self.assertEqual(
            self.approval.get_task_record(rejected_id).decision,
            ApprovalDecision.REJECTED,
        )
        after_reject = self.approval.decide_task(rejected_id, ApprovalDecision.APPROVED)
        self.assertEqual(after_reject.outcome, WorkflowOutcome.REJECTED)
        self.assertIsNone(self.approval._store.get_receipt(rejected_id))
        with self.assertRaises(WorkflowNotResumableError):
            self.approval.resume_task(rejected_id)

    def test_material_or_application_change_invalidates_old_approval(self):
        # A) 材料修改：revision 递增且确认失效。
        application, material = self._new_pair()
        record = self.approval.create_task(
            application_id=application.application_id,
            material_id=material.material_id,
        )
        task_id = record.task.task_id
        self.approval.start_task(task_id)
        self.services.materials.update_draft(
            material.material_id,
            "修改后的正文",
            resume=make_resume(),
            expected_revision=material.revision,
            expected_confirmed_at=material.confirmed.confirmed_at,
        )
        changed = self.approval.decide_task(task_id, ApprovalDecision.APPROVED)
        self.assertEqual(changed.outcome, WorkflowOutcome.INVALID)
        self.assertIn("材料", changed.invalid_reason)
        self.assertEqual(
            self.services.applications.get(application.application_id).status,
            ApplicationStatus.DRAFT,
        )
        self.assertEqual(self._events(application.application_id), [])
        self.assertIsNone(self.approval._store.get_receipt(task_id))

        # B) 同版本快照被取消确认（直接改业务数据，版本/指纹之外还须核对确认状态）。
        cancelled_app, cancelled_material = self._new_pair()
        cancelled_record = self.approval.create_task(
            application_id=cancelled_app.application_id,
            material_id=cancelled_material.material_id,
        )
        cancelled_id = cancelled_record.task.task_id
        self.approval.start_task(cancelled_id)
        database = self.approval._store._db
        original = database.materials[cancelled_material.material_id]
        database.materials[cancelled_material.material_id] = original.model_copy(
            update={"confirmed": None}
        )
        cancelled_run = self.approval.decide_task(cancelled_id, ApprovalDecision.APPROVED)
        self.assertEqual(cancelled_run.outcome, WorkflowOutcome.INVALID)
        self.assertIn("确认", cancelled_run.invalid_reason)
        self.assertIsNone(self.approval._store.get_receipt(cancelled_id))

        # C) 另一份同 revision 的已确认材料存在，也不能替代审批绑定的材料 ID。
        switched_app, first_material = self._new_pair()
        second_job = make_job(f"l4c-job-{self.counter}")
        second_draft = self.services.materials.generate(
            switched_app.application_id,
            make_resume(),
            second_job,
            MaterialType.COVER_LETTER,
            consented=True,
        )
        second_material = self.services.materials.confirm(
            second_draft.material_id,
            acknowledged=True,
            expected_revision=second_draft.revision,
            expected_confirmed_at=None,
        )
        self.assertEqual(first_material.revision, second_material.revision)
        switched_record = self.approval.create_task(
            application_id=switched_app.application_id,
            material_id=first_material.material_id,
        )
        switched_id = switched_record.task.task_id
        self.approval.start_task(switched_id)
        # 模拟所选材料被移除；同版本的另一份材料仍在且已确认。
        database.materials.pop(first_material.material_id)
        switched_run = self.approval.decide_task(switched_id, ApprovalDecision.APPROVED)
        self.assertEqual(switched_run.outcome, WorkflowOutcome.INVALID)
        self.assertIn("不存在", switched_run.invalid_reason)
        self.assertIsNone(self.approval._store.get_receipt(switched_id))
        other_record = self.approval.create_task(
            application_id=switched_app.application_id,
            material_id=second_material.material_id,
        )
        self.approval.start_task(other_record.task.task_id)
        other_run = self.approval.decide_task(
            other_record.task.task_id, ApprovalDecision.APPROVED
        )
        self.assertTrue(other_run.executed)

        # D) 投递状态不再满足 draft -> 已取消后旧审批不得执行。
        status_app, status_material = self._new_pair()
        status_record = self.approval.create_task(
            application_id=status_app.application_id,
            material_id=status_material.material_id,
        )
        status_id = status_record.task.task_id
        self.approval.start_task(status_id)
        self.services.applications.transition(
            status_app.application_id, ApplicationStatus.CANCELLED
        )
        status_run = self.approval.decide_task(status_id, ApprovalDecision.APPROVED)
        self.assertEqual(status_run.outcome, WorkflowOutcome.INVALID)
        self.assertIn("cancelled", status_run.invalid_reason)
        self.assertIsNone(self.approval._store.get_receipt(status_id))
        self.assertEqual(
            self.services.applications.get(status_app.application_id).status,
            ApplicationStatus.CANCELLED,
        )

    def test_existing_receipt_beats_old_awaiting_or_missing_checkpoint(self):
        application, material = self._new_pair()
        record = self.approval.create_task(
            application_id=application.application_id,
            material_id=material.material_id,
        )
        task_id = record.task.task_id
        started = self.approval.start_task(task_id)
        self.assertTrue(started.awaiting_approval)
        self.approval._store.claim_decision(
            task_id=task_id,
            decision=ApprovalDecision.APPROVED,
            at=datetime.now(timezone.utc),
        )
        receipt = self.approval._store.save_receipt(
            SimulatedReceipt(
                task_id=task_id,
                application_id=record.task.application_id,
                material_id=record.task.material_id,
                material_version=record.task.material_version,
                material_fingerprint=record.task.material_fingerprint,
                submitted_at=datetime.now(timezone.utc),
                message="已以模拟方式提交（业务事务已提交，检查点尚未推进）。",
            )
        )
        # 模拟“MySQL 事务已提交，但 SQLite 检查点仍停留在旧审批等待状态”。
        waited = self.approval.inspect_task(task_id)
        self.assertEqual(waited.outcome, WorkflowOutcome.EXECUTED)
        self.assertEqual(waited.stage, RunStage.FINISHED)
        self.assertFalse(waited.awaiting_approval)
        self.assertEqual(waited.receipt.submitted_at, receipt.submitted_at)
        self.assertTrue(waited.checkpoint_error)
        self.assertIn("等待", waited.checkpoint_error)
        self.assertEqual(
            self.services.applications.get(application.application_id).status,
            ApplicationStatus.SUBMITTED,
        )
        self.assertEqual(len(self._events(application.application_id)), 1)

        # 原有 ApprovalWorkflow 演示接口也必须看到已执行，且不得重新发起审批/再次执行。
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            direct = ApprovalWorkflow(self.approval.workflow_stores(), checkpointer=saver)
            restarted = direct.start(task_id)
            self.assertTrue(restarted.executed)
            decided_directly = direct.decide(task_id, ApprovalDecision.APPROVED)
            self.assertTrue(decided_directly.executed)
            self.assertEqual(decided_directly.receipt.submitted_at, receipt.submitted_at)
            with self.assertRaises(WorkflowCheckpointAnomalyError):
                direct.resume(task_id)

        # 已有回执后再次批准/恢复：只能返回原已执行结论，不能重新审批或重复提交。
        again = self.approval.decide_task(task_id, ApprovalDecision.APPROVED)
        self.assertTrue(again.executed)
        self.assertEqual(again.receipt.submitted_at, receipt.submitted_at)
        with self.assertRaises(WorkflowCheckpointAnomalyError):
            self.approval.resume_task(task_id)
        self.assertEqual(len(self._events(application.application_id)), 1)
        self.assertEqual(
            self._store_receipt_count(task_id), 1
        )

        # 模拟“SQLite 检查点文件缺失”：新 Service 指向不存在的检查点，仍以业务回执为准。
        missing_checkpoint = self.checkpoint_path.with_name("missing-checkpoint.db")
        fresh = ApplicationApprovalService(
            self.approval._store, checkpoint_path=missing_checkpoint
        )
        missing = fresh.inspect_task(task_id)
        self.assertEqual(missing.outcome, WorkflowOutcome.EXECUTED)
        self.assertEqual(missing.receipt.submitted_at, receipt.submitted_at)
        self.assertTrue(missing.checkpoint_error)
        self.assertIn("缺失", missing.checkpoint_error)
        self.assertFalse(missing.awaiting_approval)
        again_missing = fresh.decide_task(task_id, ApprovalDecision.REJECTED)
        self.assertTrue(again_missing.executed)
        self.assertEqual(again_missing.receipt.submitted_at, receipt.submitted_at)
        with self.assertRaises(WorkflowCheckpointAnomalyError):
            fresh.resume_task(task_id)
        self.assertEqual(len(self._events(application.application_id)), 1)
        self.assertEqual(self._store_receipt_count(task_id), 1)

    def _store_receipt_count(self, task_id: str) -> int:
        return 1 if self.approval._store.get_receipt(task_id) is not None else 0

    def test_injected_receipt_write_failure_rolls_back_app_and_events(self):
        application, material = self._new_pair()
        record = self.approval.create_task(
            application_id=application.application_id,
            material_id=material.material_id,
        )
        task_id = record.task.task_id
        self.approval.start_task(task_id)
        database = self.approval._store._db
        before = self.services.applications.get(application.application_id)

        class FailingReceipts(dict):
            def __setitem__(self, key, value):
                raise RuntimeError("注入故障：回执写入失败")

        original_receipts = database.application_approval_receipts
        database.application_approval_receipts = FailingReceipts()
        try:
            with self.assertRaises(RuntimeError):
                self.approval.decide_task(task_id, ApprovalDecision.APPROVED)
        finally:
            database.application_approval_receipts = original_receipts
        # 状态、状态事件、回执必须一起回滚；首次批准决定保留在任务行（本轮说明见文档）。
        current = self.services.applications.get(application.application_id)
        self.assertEqual(current.status, ApplicationStatus.DRAFT)
        self.assertEqual(current.updated_at, before.updated_at)
        self.assertEqual(self._events(application.application_id), [])
        self.assertEqual(database.application_approval_receipts, {})
        self.assertEqual(
            self.approval.get_task_record(task_id).decision,
            ApprovalDecision.APPROVED,
        )

        # 修复存储后可恢复同一任务，且只产生一份事件/回执。
        inspected = self.approval.inspect_task(task_id)
        if inspected.awaiting_approval:
            recovered = self.approval.decide_task(task_id, ApprovalDecision.APPROVED)
        elif inspected.interrupted:
            recovered = self.approval.resume_task(task_id)
        else:
            self.fail(f"意外中断状态：{inspected}")
        self.assertTrue(recovered.executed)
        self.assertEqual(
            self.services.applications.get(application.application_id).status,
            ApplicationStatus.SUBMITTED,
        )
        self.assertEqual(len(self._events(application.application_id)), 1)
        self.assertIsNotNone(self.approval._store.get_receipt(task_id))


@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class FormalApprovalMySQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = MySQLConfig.from_env()
        if not config.database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝清空其他数据库")
        cls.mysql_config = config
        cls.database = MySQLDatabase(config)
        cls.schema = _schema_statements()
        cls.approval_schema = _approval_schema_statements()

    def setUp(self) -> None:
        folder = _runtime_temp(self)
        self.checkpoint_path = Path(folder) / "approval-checkpoint.db"
        with self.database.transaction() as cursor:
            for table in (
                # 与 test_i2_integration 相同：先删指向 applications 的 feedback 子表。
                "application_feedback",
                "application_approval_receipts",
                "application_approval_tasks",
                "application_status_events",
                "materials",
                "job_favorites",
                "applications",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in self.schema:
                cursor.execute(statement)
            for statement in self.approval_schema:
                cursor.execute(statement)
            for statement in _feedback_schema_statements():
                cursor.execute(statement)
        self.services = build_business_services(
            storage_backend="mysql",
            mysql_config=self.mysql_config,
            material_service=MaterialService(model=FakeMaterialModel()),
            approval_checkpoint_path=self.checkpoint_path,
        )
        self.approval = self.services.approvals
        self.counter = 0

    def tearDown(self) -> None:
        with self.database.transaction() as cursor:
            for table in ("application_approval_receipts", "application_approval_tasks"):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")

    def _new_service(self) -> ApplicationApprovalService:
        return ApplicationApprovalService(
            MySQLApprovalStore(MySQLDatabase(self.mysql_config)),
            checkpoint_path=self.checkpoint_path,
        )

    def _new_pair(self) -> tuple[object, object]:
        self.counter += 1
        job = make_job(f"l4c-mysql-job-{self.counter}")
        application = self.services.applications.create(job)
        generated = self.services.materials.generate(
            application.application_id,
            make_resume(),
            job,
            MaterialType.COVER_LETTER,
            consented=True,
        )
        confirmed = self.services.materials.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=generated.revision,
            expected_confirmed_at=None,
        )
        return application, confirmed

    def _event_count(self, application_id: str) -> int:
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS n FROM application_status_events WHERE application_id = %s",
                (application_id,),
            )
            return int(cursor.fetchone()["n"])

    def _receipt_count(self, application_id: str) -> int:
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS n FROM application_approval_receipts WHERE application_id = %s",
                (application_id,),
            )
            return int(cursor.fetchone()["n"])

    def test_mysql_concurrent_same_task_and_two_tasks_only_one_submission(self):
        application, material = self._new_pair()
        record = self.approval.create_task(
            application_id=application.application_id,
            material_id=material.material_id,
        )
        task_id = record.task.task_id
        self.approval.start_task(task_id)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(self._new_service().decide_task, task_id, ApprovalDecision.APPROVED)
                for _ in range(2)
            ]
            runs = [future.result(timeout=30) for future in futures]
        self.assertTrue(all(run.outcome is WorkflowOutcome.EXECUTED for run in runs))
        self.assertEqual(self._receipt_count(application.application_id), 1)
        self.assertEqual(self._event_count(application.application_id), 1)
        self.assertEqual(
            self.services.applications.get(application.application_id).status,
            ApplicationStatus.SUBMITTED,
        )

        # 不同任务并发提交同一投递：只允许一份回执/一个事件提交。
        competing_app, competing_material = self._new_pair()
        first = self.approval.create_task(
            application_id=competing_app.application_id,
            material_id=competing_material.material_id,
        )
        second = self.approval.create_task(
            application_id=competing_app.application_id,
            material_id=competing_material.material_id,
        )
        self.approval.start_task(first.task.task_id)
        self.approval.start_task(second.task.task_id)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    self._new_service().decide_task,
                    task.task.task_id,
                    ApprovalDecision.APPROVED,
                )
                for task in (first, second)
            ]
            competing_runs = [future.result(timeout=30) for future in futures]
        outcomes = sorted(run.outcome.value for run in competing_runs)
        self.assertEqual(outcomes, ["executed", "invalid"])
        self.assertEqual(self._receipt_count(competing_app.application_id), 1)
        self.assertEqual(self._event_count(competing_app.application_id), 1)
        self.assertEqual(
            self.services.applications.get(competing_app.application_id).status,
            ApplicationStatus.SUBMITTED,
        )

        # 同一工作流并发批准/拒绝：首次决定生效，后续不同决定不得覆盖。
        decided_app, decided_material = self._new_pair()
        decided_record = self.approval.create_task(
            application_id=decided_app.application_id,
            material_id=decided_material.material_id,
        )
        decided_id = decided_record.task.task_id
        self.approval.start_task(decided_id)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    self._new_service().decide_task, decided_id, decision
                )
                for decision in (ApprovalDecision.APPROVED, ApprovalDecision.REJECTED)
            ]
            decided_runs = [future.result(timeout=30) for future in futures]
        first_decision = self.approval.get_task_record(decided_id).decision
        self.assertIn(first_decision, (ApprovalDecision.APPROVED, ApprovalDecision.REJECTED))
        self.assertTrue(all(run.outcome is decided_runs[0].outcome for run in decided_runs))
        opposite = (
            ApprovalDecision.REJECTED
            if first_decision is ApprovalDecision.APPROVED
            else ApprovalDecision.APPROVED
        )
        after = self.approval.decide_task(decided_id, opposite)
        self.assertEqual(self.approval.get_task_record(decided_id).decision, first_decision)
        self.assertEqual(after.outcome, decided_runs[0].outcome)
        if first_decision is ApprovalDecision.APPROVED:
            self.assertEqual(self._receipt_count(decided_app.application_id), 1)
            self.assertEqual(self._event_count(decided_app.application_id), 1)
        else:
            self.assertEqual(self._receipt_count(decided_app.application_id), 0)
            self.assertEqual(self._event_count(decided_app.application_id), 0)

    def test_mysql_transaction_failure_rolls_back_and_retry_recovers(self):
        application, material = self._new_pair()
        record = self.approval.create_task(
            application_id=application.application_id,
            material_id=material.material_id,
        )
        task_id = record.task.task_id
        self.approval.start_task(task_id)
        before = self.services.applications.get(application.application_id)

        class FailingReceiptStore(MySQLApprovalStore):
            @staticmethod
            def _insert_receipt(cursor, receipt):
                raise RuntimeError("注入故障：回执写入失败")

        failing_service = ApplicationApprovalService(
            FailingReceiptStore(MySQLDatabase(self.mysql_config)),
            checkpoint_path=self.checkpoint_path,
        )
        with self.assertRaises(RuntimeError):
            failing_service.decide_task(task_id, ApprovalDecision.APPROVED)
        current = self.services.applications.get(application.application_id)
        self.assertEqual(current.status, ApplicationStatus.DRAFT)
        self.assertEqual(current.updated_at, before.updated_at)
        self.assertEqual(self._event_count(application.application_id), 0)
        self.assertEqual(self._receipt_count(application.application_id), 0)

        inspected = self.approval.inspect_task(task_id)
        if inspected.awaiting_approval:
            recovered = self.approval.decide_task(task_id, ApprovalDecision.APPROVED)
        elif inspected.interrupted:
            recovered = self.approval.resume_task(task_id)
        else:
            self.fail(f"意外中断状态：{inspected}")
        self.assertTrue(recovered.executed)
        self.assertEqual(self._event_count(application.application_id), 1)
        self.assertEqual(self._receipt_count(application.application_id), 1)

    def test_mysql_checkpoint_lag_reuses_committed_receipt_after_restart(self):
        application, material = self._new_pair()
        record = self.approval.create_task(
            application_id=application.application_id,
            material_id=material.material_id,
        )
        task_id = record.task.task_id
        self.approval.start_task(task_id)
        self.approval._store.claim_decision(
            task_id=task_id,
            decision=ApprovalDecision.APPROVED,
            at=datetime.now(timezone.utc),
        )

        class CrashAfterSave:
            def __init__(self, inner):
                self._inner = inner
                self.crashed = False

            def get(self, task_id):
                return self._inner.get(task_id)

            def save(self, receipt):
                saved = self._inner.save(receipt)
                if not self.crashed:
                    self.crashed = True
                    raise RuntimeError("注入故障：业务提交后检查点未保存")
                return saved

        stores = self.approval.workflow_stores()
        faulty_stores = replace(stores, receipts=CrashAfterSave(stores.receipts))
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = ApprovalWorkflow(faulty_stores, checkpointer=saver)
            with self.assertRaises(RuntimeError):
                workflow.decide(task_id, ApprovalDecision.APPROVED)
        # MySQL 事务已提交，但检查点仍指向 execute。
        committed = self.approval._store.get_receipt(task_id)
        self.assertIsNotNone(committed)
        self.assertEqual(
            self.services.applications.get(application.application_id).status,
            ApplicationStatus.SUBMITTED,
        )
        self.assertEqual(self._event_count(application.application_id), 1)
        self.assertEqual(self._receipt_count(application.application_id), 1)

        # 新服务/新检查点连接读取已提交事实并安全恢复。
        fresh = self._new_service()
        inspected = fresh.inspect_task(task_id)
        self.assertEqual(inspected.outcome, WorkflowOutcome.EXECUTED)
        self.assertEqual(inspected.receipt.submitted_at, committed.submitted_at)
        self.assertIn("execute", inspected.pending_nodes)
        resumed = fresh.resume_task(task_id)
        self.assertEqual(resumed.outcome, WorkflowOutcome.EXECUTED)
        self.assertEqual(resumed.receipt.submitted_at, committed.submitted_at)
        self.assertEqual(self._event_count(application.application_id), 1)
        self.assertEqual(self._receipt_count(application.application_id), 1)


if __name__ == "__main__":
    unittest.main()
