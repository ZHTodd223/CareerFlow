"""L4-B 持久化检查点与跨进程恢复测试。

只覆盖三个关键场景（其余交给实现自查）：

1. 两个任务暂停，进程退出后重新打开，只恢复指定任务；
2. 暂停期间材料版本变化，恢复后拒绝执行旧审批；
3. 回执已写入但检查点未保存时中断，恢复后复用原回执（不新增、不刷新时间）。

全部使用合成任务与合成投递记录，不调用模型、不联网、不触达真实平台。
临时数据库放在系统临时目录，不污染项目的 ``.runtime/``。
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from career.workflows import (
    ApprovalDecision,
    ApprovalTask,
    ApprovalWorkflow,
    ApplicationState,
    WorkflowNotResumableError,
    WorkflowOutcome,
    WorkflowStores,
    sqlite_checkpointer,
)
from career.workflows.sqlite_stores import (
    SqliteApplicationStore,
    SqliteApprovalTaskSource,
    SqliteReceiptStore,
    connect,
)


class SqliteWorkflowTestBase(unittest.TestCase):
    """每个测试一个独立临时目录，两个库文件都放在里面。"""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        base = Path(self._tmpdir.name)
        self.business_path = base / "business.db"
        self.checkpoint_path = base / "checkpoint.db"
        self._connections = []

    def tearDown(self):
        for connection in self._connections:
            connection.close()
        self._tmpdir.cleanup()

    def open_stores(self, *, receipt_store=None):
        """打开一套 SQLite 业务仓储。

        每次调用都新建连接，用来模拟"另一个进程重新打开同一批文件"。
        """
        connection = connect(self.business_path)
        self._connections.append(connection)
        stores = WorkflowStores(
            tasks=SqliteApprovalTaskSource(connection),
            applications=SqliteApplicationStore(connection),
            receipts=receipt_store or SqliteReceiptStore(connection),
        )
        return stores

    def seed(self, stores, task_id, *, version=3, application_id=None):
        application_id = application_id or f"synthetic-app-{task_id}"
        stores.tasks.add(
            ApprovalTask(
                task_id=task_id,
                application_id=application_id,
                material_version=version,
            )
        )
        stores.applications.add(
            ApplicationState(
                application_id=application_id, status="draft", material_version=version
            )
        )
        return application_id

    def workflow(self, stores, saver):
        return ApprovalWorkflow(stores, checkpointer=saver)


class CrossProcessRecoveryTests(SqliteWorkflowTestBase):
    def test_only_the_chosen_task_is_recovered_after_restart(self):
        """两个任务暂停后"退出进程"，新连接里只恢复一个，另一个仍等待审批。"""
        # ---- 进程 1：建两个任务，都停在等待审批 ----
        stores = self.open_stores()
        self.seed(stores, "synthetic-task-a")
        self.seed(stores, "synthetic-task-b")
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores, saver)
            first = workflow.start("synthetic-task-a")
            second = workflow.start("synthetic-task-b")
            self.assertTrue(first.awaiting_approval)
            self.assertTrue(second.awaiting_approval)
        # 离开 with：检查点连接已关闭，模拟进程退出

        # ---- 进程 2：新连接读同一批文件 ----
        stores2 = self.open_stores()
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores2, saver)

            # 重启后两个任务仍在等待审批
            self.assertTrue(workflow.inspect("synthetic-task-a").awaiting_approval)
            self.assertTrue(workflow.inspect("synthetic-task-b").awaiting_approval)

            # 只批准 A
            run = workflow.decide("synthetic-task-a", ApprovalDecision.APPROVED)
            self.assertEqual(run.outcome, WorkflowOutcome.EXECUTED)
            self.assertEqual(run.receipt.channel, "simulated")

            # B 仍停在等待审批，且没有回执
            waiting = workflow.inspect("synthetic-task-b")
            self.assertTrue(waiting.awaiting_approval)
            self.assertIsNone(stores2.receipts.get("synthetic-task-b"))
        self.assertEqual(stores2.receipts.count(), 1)


class StaleMaterialTests(SqliteWorkflowTestBase):
    def test_material_changed_while_paused_blocks_execution(self):
        """暂停期间材料版本变了 → 批准也不执行，且不写回执。"""
        stores = self.open_stores()
        application_id = self.seed(stores, "synthetic-task-a", version=3)
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores, saver)
            workflow.start("synthetic-task-a")

            # 用户在另一个进程里改了材料：版本 3 → 4
            stores.applications.update(
                ApplicationState(
                    application_id=application_id, status="draft", material_version=4
                )
            )

            run = workflow.decide("synthetic-task-a", ApprovalDecision.APPROVED)

            self.assertEqual(run.outcome, WorkflowOutcome.INVALID)
            self.assertIn("材料版本", run.invalid_reason)
            self.assertIsNone(stores.receipts.get("synthetic-task-a"))
        self.assertEqual(stores.receipts.count(), 0)


class InterruptedExecutionTests(SqliteWorkflowTestBase):
    def test_receipt_written_before_checkpoint_failure_is_reused(self):
        """回执已写入、检查点未保存 → 恢复复用原回执，不新增、不刷新时间。

        用最简单的方式注入故障：包一层 ReceiptStore，第一次 ``save`` 成功后
        立刻抛异常，模拟"进程在保存检查点前被杀"。检查点因此停在 ``execute``
        之前，而业务库里已经有回执。
        """
        stores = self.open_stores()
        self.seed(stores, "synthetic-task-a")

        class CrashAfterSave:
            """第一次保存成功后抛异常，之后正常。"""

            def __init__(self, inner):
                self._inner = inner
                self.crashed = False

            def save(self, receipt):
                saved = self._inner.save(receipt)
                if not self.crashed:
                    self.crashed = True
                    raise RuntimeError("注入故障：检查点保存前进程被杀")
                return saved

            def get(self, task_id):
                return self._inner.get(task_id)

        faulty_receipts = CrashAfterSave(SqliteReceiptStore(stores.receipts._connection))
        stores_faulty = WorkflowStores(
            tasks=stores.tasks,
            applications=stores.applications,
            receipts=faulty_receipts,
        )

        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores_faulty, saver)
            workflow.start("synthetic-task-a")
            with self.assertRaises(RuntimeError):
                workflow.decide("synthetic-task-a", ApprovalDecision.APPROVED)

            # 回执已落库，但检查点还指向 execute
            stored = stores.receipts.get("synthetic-task-a")
            self.assertIsNotNone(stored)
            original_time = stored.submitted_at
            interrupted = workflow.inspect("synthetic-task-a")
            self.assertEqual(interrupted.pending_nodes, ("execute",))

        # ---- 新进程：正常存储 + 同一检查点 ----
        stores2 = self.open_stores()
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores2, saver)
            run = workflow.resume("synthetic-task-a")

            self.assertEqual(run.outcome, WorkflowOutcome.EXECUTED)
            # 时间没被刷新，说明复用的是原回执而不是重新写了一条
            self.assertEqual(run.receipt.submitted_at, original_time)
        self.assertEqual(stores2.receipts.count(), 1)

    def test_resume_requires_pending_nodes(self):
        """已正常结束的任务没有待执行节点，resume 必须拒绝。"""
        stores = self.open_stores()
        self.seed(stores, "synthetic-task-a")
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores, saver)
            workflow.start("synthetic-task-a")
            workflow.decide("synthetic-task-a", ApprovalDecision.APPROVED)

            with self.assertRaises(WorkflowNotResumableError):
                workflow.resume("synthetic-task-a")

    def test_task_rebound_to_another_application_blocks_resume(self):
        """中断期间任务被改绑到别的投递记录 → 恢复时不得执行。

        这是 ``_revalidate`` 最容易漏的一项：任务和投递记录各自都"还在"、材料版本
        也可能一样，但批准针对的那条记录已经不是同一条了。如果不比对
        ``task.application_id``，就会把批准顺延到另一个投递目标上。
        """
        stores = self.open_stores()
        self.seed(stores, "synthetic-task-a", version=1)
        # 另一条投递记录，材料版本相同 —— 只靠版本比对发现不了这次改绑。
        stores.applications.add(
            ApplicationState(
                application_id="synthetic-app-other",
                status="draft",
                material_version=1,
            )
        )

        class CrashAfterSave:
            """第一次保存成功后抛异常，制造"回执已写、检查点未推进"。"""

            def __init__(self, inner):
                self._inner = inner
                self.crashed = False

            def save(self, receipt):
                saved = self._inner.save(receipt)
                if not self.crashed:
                    self.crashed = True
                    raise RuntimeError("注入故障：检查点保存前进程被杀")
                return saved

            def get(self, task_id):
                return self._inner.get(task_id)

        faulty = CrashAfterSave(SqliteReceiptStore(stores.receipts._connection))
        stores_faulty = WorkflowStores(
            tasks=stores.tasks,
            applications=stores.applications,
            receipts=faulty,
        )

        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores_faulty, saver)
            workflow.start("synthetic-task-a")
            with self.assertRaises(RuntimeError):
                workflow.decide("synthetic-task-a", ApprovalDecision.APPROVED)

        # 把回执删掉，让恢复必须真的走一遍执行路径而不是直接复用。
        stores.receipts._connection.execute(
            "DELETE FROM simulated_receipts WHERE task_id = ?", ("synthetic-task-a",)
        )
        stores.receipts._connection.commit()

        # 中断期间：任务被改绑到另一条投递记录（材料版本仍然是 1）。
        stores.tasks.add(
            ApprovalTask(
                task_id="synthetic-task-a",
                application_id="synthetic-app-other",
                material_version=1,
            )
        )

        stores2 = self.open_stores()
        with sqlite_checkpointer(self.checkpoint_path) as saver:
            workflow = self.workflow(stores2, saver)
            run = workflow.resume("synthetic-task-a")

            self.assertEqual(run.outcome, WorkflowOutcome.INVALID)
            self.assertIn("关联的投递记录", run.invalid_reason)
            # 关键：没有为改绑后的目标写回执。
            self.assertIsNone(stores2.receipts.get("synthetic-task-a"))
        self.assertEqual(stores2.receipts.count(), 0)


if __name__ == "__main__":
    unittest.main()
