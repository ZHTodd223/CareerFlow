"""L4-A 审批工作流离线测试：全部使用合成任务与合成投递记录，不调用模型、不联网。

覆盖四个关键场景（其余边界交给实现自查，不做穷举）：

1. 启动后进入等待审批，模拟执行尚未发生；
2. 批准有效材料后恢复，产生模拟回执；
3. 拒绝与材料版本过期都不执行投递；
4. 两个不同 thread_id 互不影响。

合成数据命名遵循 ``DEVELOPMENT_GUIDE.md`` §7.5：任务/记录 ID 带 ``synthetic-`` 前缀。
"""
import unittest

from career.workflows import (
    ApprovalDecision,
    ApprovalTask,
    ApprovalWorkflow,
    ApplicationState,
    WorkflowNotStartedError,
    WorkflowOutcome,
    WorkflowStores,
)
from career.workflows.memory_stores import (
    MemoryApplicationStore,
    MemoryApprovalTaskSource,
    MemoryReceiptStore,
)


def make_task(
    task_id="synthetic-task-1",
    *,
    application_id="synthetic-app-1",
    version=3,
    action="submit_application",
):
    return ApprovalTask(
        task_id=task_id,
        application_id=application_id,
        material_version=version,
        action=action,
    )


def make_application(application_id="synthetic-app-1", *, version=3, status="draft"):
    return ApplicationState(
        application_id=application_id, status=status, material_version=version
    )


class WorkflowTestBase(unittest.TestCase):
    """搭一套内存协作对象与一个工作流实例。"""

    def setUp(self):
        self.tasks = MemoryApprovalTaskSource()
        self.applications = MemoryApplicationStore()
        self.receipts = MemoryReceiptStore()
        self.workflow = ApprovalWorkflow(
            WorkflowStores(
                tasks=self.tasks,
                applications=self.applications,
                receipts=self.receipts,
            )
        )

    def seed(self, task_id="synthetic-task-1", *, version=3, status="draft"):
        """放入一个任务与其投递记录，材料版本默认一致。"""
        application_id = f"synthetic-app-{task_id}"
        self.tasks.add(make_task(task_id, application_id=application_id, version=version))
        self.applications.add(
            make_application(application_id, version=version, status=status)
        )
        return task_id, application_id


class StartTests(WorkflowTestBase):
    def test_start_pauses_before_any_execution(self):
        """启动后停在等待审批，回执一条都没有。"""
        task_id, application_id = self.seed()

        run = self.workflow.start(task_id)

        self.assertTrue(run.awaiting_approval)
        self.assertEqual(run.outcome, WorkflowOutcome.AWAITING_APPROVAL)
        self.assertIsNotNone(run.request)
        self.assertEqual(run.request.task_id, task_id)
        self.assertEqual(run.request.application_id, application_id)
        self.assertEqual(run.request.material_version, 3)
        # 关键断言：暂停阶段绝不产生回执。
        self.assertEqual(self.receipts.count(), 0)
        self.assertIsNone(run.receipt)

    def test_missing_task_ends_without_pausing(self):
        """任务不存在时不暂停、不执行，直接给出 invalid。"""
        run = self.workflow.start("synthetic-task-missing")

        self.assertFalse(run.awaiting_approval)
        self.assertEqual(run.outcome, WorkflowOutcome.INVALID)
        self.assertIn("不存在", run.invalid_reason)
        self.assertEqual(self.receipts.count(), 0)

    def test_restarting_a_waiting_task_returns_the_same_request(self):
        """重复 start 不重新开启审批：仍是原来那个等待点。"""
        task_id, _ = self.seed()
        first = self.workflow.start(task_id)

        second = self.workflow.start(task_id)

        self.assertTrue(second.awaiting_approval)
        self.assertEqual(second.request.task_id, first.request.task_id)
        self.assertEqual(second.request.material_version, first.request.material_version)
        self.assertEqual(self.receipts.count(), 0)


class ApproveTests(WorkflowTestBase):
    def test_approval_resumes_and_writes_simulated_receipt(self):
        """批准有效材料 → 恢复 → 产生一条模拟回执。"""
        task_id, application_id = self.seed()
        self.workflow.start(task_id)

        run = self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        self.assertEqual(run.outcome, WorkflowOutcome.EXECUTED)
        self.assertIsNotNone(run.receipt)
        self.assertEqual(run.receipt.task_id, task_id)
        self.assertEqual(run.receipt.application_id, application_id)
        self.assertEqual(run.receipt.material_version, 3)
        # 回执必须自证是模拟的，不能被误当成真实投递。
        self.assertEqual(run.receipt.channel, "simulated")
        self.assertEqual(self.receipts.count(), 1)

    def test_deciding_twice_keeps_a_single_receipt(self):
        """重复批准返回同一份回执，不会重新执行、也不会刷新提交时间。"""
        task_id, _ = self.seed()
        self.workflow.start(task_id)
        first = self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        second = self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        self.assertEqual(self.receipts.count(), 1)
        self.assertEqual(second.outcome, WorkflowOutcome.EXECUTED)
        # 返回的是同一条回执，不是"又写了一条时间更新的"。
        self.assertEqual(second.receipt.submitted_at, first.receipt.submitted_at)

    def test_restarting_a_finished_task_does_not_reopen_approval(self):
        """已执行的任务再 start，不会重新挂起审批。"""
        task_id, _ = self.seed()
        self.workflow.start(task_id)
        self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        again = self.workflow.start(task_id)

        self.assertFalse(again.awaiting_approval)
        self.assertEqual(again.outcome, WorkflowOutcome.EXECUTED)
        self.assertEqual(self.receipts.count(), 1)

    def test_deciding_an_unstarted_task_is_rejected(self):
        """未启动的任务没有等待点，decide 必须明确拒绝而不是让框架内部报错。"""
        task_id, _ = self.seed()

        with self.assertRaises(WorkflowNotStartedError):
            self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        self.assertEqual(self.receipts.count(), 0)

    def test_decision_must_be_an_enum_member(self):
        """裸字符串/布尔不能作为决定传入，避免"看起来像批准"的输入生效。"""
        task_id, _ = self.seed()
        self.workflow.start(task_id)

        with self.assertRaises(ValueError):
            self.workflow.decide(task_id, "approved")

        self.assertEqual(self.receipts.count(), 0)


class RejectTests(WorkflowTestBase):
    def test_rejection_executes_nothing(self):
        """拒绝后不执行投递，也没有回执。"""
        task_id, _ = self.seed()
        self.workflow.start(task_id)

        run = self.workflow.decide(task_id, ApprovalDecision.REJECTED)

        self.assertEqual(run.outcome, WorkflowOutcome.REJECTED)
        self.assertIsNone(run.receipt)
        self.assertEqual(self.receipts.count(), 0)

    def test_expired_material_version_executes_nothing(self):
        """等待期间材料版本变了 → 批准也不执行。"""
        task_id, application_id = self.seed(version=3)
        self.workflow.start(task_id)

        # 用户看到确认界面后，材料被改成了版本 4。
        self.applications.update(make_application(application_id, version=4))

        run = self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        self.assertEqual(run.outcome, WorkflowOutcome.INVALID)
        self.assertIn("材料版本", run.invalid_reason)
        self.assertIsNone(run.receipt)
        self.assertEqual(self.receipts.count(), 0)

    def test_non_draft_application_executes_nothing(self):
        """投递记录已不是 draft → 批准也不执行。"""
        task_id, application_id = self.seed(status="submitted")
        self.workflow.start(task_id)

        run = self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        self.assertEqual(run.outcome, WorkflowOutcome.INVALID)
        self.assertEqual(self.receipts.count(), 0)

    def test_action_changed_during_approval_executes_nothing(self):
        """等待期间任务动作被改掉 → 原来那次批准不能顺延到新动作上。"""
        task_id, application_id = self.seed(version=1)
        self.workflow.start(task_id)

        # 用户看到的是 submit_application 的确认，但等待期间任务改成了别的动作。
        self.tasks.add(
            make_task(
                task_id,
                application_id=application_id,
                version=1,
                action="send_followup_mail",
            )
        )

        run = self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        self.assertEqual(run.outcome, WorkflowOutcome.INVALID)
        self.assertIn("动作", run.invalid_reason)
        self.assertEqual(self.receipts.count(), 0)

    def test_unsupported_action_is_not_executed(self):
        """本轮只支持模拟投递：其他动作即便被批准也不执行。"""
        task_id, application_id = self.seed(version=1)
        self.tasks.add(
            make_task(
                task_id,
                application_id=application_id,
                version=1,
                action="schedule_interview",
            )
        )
        self.workflow.start(task_id)

        run = self.workflow.decide(task_id, ApprovalDecision.APPROVED)

        self.assertEqual(run.outcome, WorkflowOutcome.INVALID)
        self.assertIn("不在本阶段支持范围内", run.invalid_reason)
        self.assertEqual(self.receipts.count(), 0)


class ThreadIsolationTests(WorkflowTestBase):
    def test_two_threads_do_not_interfere(self):
        """两个任务各自暂停、各自恢复，互不影响。"""
        first, _ = self.seed("synthetic-task-a", version=1)
        second, _ = self.seed("synthetic-task-b", version=1)

        run_a = self.workflow.start(first)
        run_b = self.workflow.start(second)

        # 两个都停在等待审批，且各自指向自己的任务。
        self.assertTrue(run_a.awaiting_approval)
        self.assertTrue(run_b.awaiting_approval)
        self.assertEqual(run_a.request.task_id, first)
        self.assertEqual(run_b.request.task_id, second)

        # 只恢复第一个：它执行，第二个仍在等待。
        executed = self.workflow.decide(first, ApprovalDecision.APPROVED)
        self.assertEqual(executed.outcome, WorkflowOutcome.EXECUTED)
        still_waiting = self.workflow.inspect(second)
        self.assertTrue(still_waiting.awaiting_approval)
        self.assertEqual(self.receipts.count(), 1)

        # 第二个被拒绝后仍不产生回执，第一个的回执不受影响。
        rejected = self.workflow.decide(second, ApprovalDecision.REJECTED)
        self.assertEqual(rejected.outcome, WorkflowOutcome.REJECTED)
        self.assertEqual(self.receipts.count(), 1)
        self.assertIsNotNone(self.receipts.get(first))
        self.assertIsNone(self.receipts.get(second))


if __name__ == "__main__":
    unittest.main()
