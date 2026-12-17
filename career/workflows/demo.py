"""L4-A 最小演示入口：观察审批任务启动、暂停、恢复与终止。

这是**演示脚本，不是生产入口**。它使用 ``career.workflows.memory_stores`` 里的内存
替身，数据全部是合成的，且不会触达任何真实投递平台。A2 的 Repository 合并后，
生产入口应注入真实实现，而不是复用本脚本。

运行方式（在项目根目录）::

    .venv\\Scripts\\python.exe -m career.workflows.demo

也可以指定场景::

    .venv\\Scripts\\python.exe -m career.workflows.demo approve
    .venv\\Scripts\\python.exe -m career.workflows.demo reject
    .venv\\Scripts\\python.exe -m career.workflows.demo expired
    .venv\\Scripts\\python.exe -m career.workflows.demo two-tasks

不带参数时依次跑完四个场景，每个场景打印「启动 → 暂停 → 恢复 → 结局」。
"""
import sys

from career.workflows import (
    ApprovalDecision,
    ApprovalTask,
    ApprovalWorkflow,
    ApplicationState,
    WorkflowOutcome,
    WorkflowStores,
)
from career.workflows.memory_stores import (
    MemoryApplicationStore,
    MemoryApprovalTaskSource,
    MemoryReceiptStore,
)

BANNER = "=" * 68


def _build():
    """搭一套内存环境。任务与投递记录都是合成数据。"""
    tasks = MemoryApprovalTaskSource()
    applications = MemoryApplicationStore()
    receipts = MemoryReceiptStore()
    workflow = ApprovalWorkflow(
        WorkflowStores(tasks=tasks, applications=applications, receipts=receipts)
    )
    return tasks, applications, receipts, workflow


def _seed(tasks, applications, task_id, *, version=3, status="draft"):
    """放入一个合成任务与其投递记录。"""
    application_id = f"app-{task_id}"
    tasks.add(
        ApprovalTask(
            task_id=task_id, application_id=application_id, material_version=version
        )
    )
    applications.add(
        ApplicationState(
            application_id=application_id, status=status, material_version=version
        )
    )
    return application_id


def _show(title, run):
    print(f"  {title}")
    print(f"    stage   : {run.stage.value}")
    print(f"    outcome : {run.outcome.value if run.outcome else '-'}")
    if run.request is not None:
        print(f"    待确认   : 任务 {run.request.task_id} / 记录 "
              f"{run.request.application_id} / 材料版本 {run.request.material_version}")
    if run.receipt is not None:
        print(f"    回执     : {run.receipt.message}")
        print(f"    渠道     : {run.receipt.channel}（本阶段不触达真实平台）")
    if run.invalid_reason:
        print(f"    失效原因 : {run.invalid_reason}")


def scenario_approve():
    print(BANNER)
    print("场景 1：批准 → 模拟执行")
    print(BANNER)
    tasks, applications, receipts, workflow = _build()
    task_id = "synthetic-demo-approve"
    _seed(tasks, applications, task_id, version=3)

    print("\n[1] 启动任务：图会走到 interrupt() 并停下")
    run = workflow.start(task_id)
    _show("启动后", run)
    print(f"    回执条数 : {receipts.count()}（暂停阶段必须为 0）")

    print("\n[2] 用户批准，用同一 thread_id 恢复")
    run = workflow.decide(task_id, ApprovalDecision.APPROVED)
    _show("恢复后", run)
    print(f"    回执条数 : {receipts.count()}")

    print("\n[3] 再次批准（任务已结束 → 直接返回既有结果，不重新执行）")
    again = workflow.decide(task_id, ApprovalDecision.APPROVED)
    print(f"    结局     : {again.outcome.value}")
    print(f"    回执条数 : {receipts.count()}")
    print(f"    回执时间未变 : {again.receipt.submitted_at == run.receipt.submitted_at}")

    print("\n[4] 再调一次 start（已启动任务不重新开启审批）")
    restarted = workflow.start(task_id)
    print(f"    结局     : {restarted.outcome.value}")
    print(f"    回执条数 : {receipts.count()}")
    print()


def scenario_reject():
    print(BANNER)
    print("场景 2：拒绝 → 什么都不执行")
    print(BANNER)
    tasks, applications, receipts, workflow = _build()
    task_id = "synthetic-demo-reject"
    _seed(tasks, applications, task_id, version=1)

    print("\n[1] 启动任务")
    _show("启动后", workflow.start(task_id))

    print("\n[2] 用户拒绝")
    run = workflow.decide(task_id, ApprovalDecision.REJECTED)
    _show("拒绝后", run)
    print(f"    回执条数 : {receipts.count()}（拒绝不得执行投递）")
    print()


def scenario_expired():
    print(BANNER)
    print("场景 3：批准但材料版本已过期 → 仍不执行")
    print(BANNER)
    tasks, applications, receipts, workflow = _build()
    task_id = "synthetic-demo-expired"
    application_id = _seed(tasks, applications, task_id, version=3)

    print("\n[1] 启动任务，用户看到「材料版本 3」")
    _show("启动后", workflow.start(task_id))

    print("\n[2] 等待期间材料被改成版本 4")
    applications.update(
        ApplicationState(
            application_id=application_id, status="draft", material_version=4
        )
    )

    print("\n[3] 用户点了批准，但校验节点发现版本已变")
    run = workflow.decide(task_id, ApprovalDecision.APPROVED)
    _show("恢复后", run)
    print(f"    回执条数 : {receipts.count()}（过期审批不得执行）")
    print()


def scenario_two_tasks():
    print(BANNER)
    print("场景 4：两个任务并行暂停，只恢复其中一个")
    print(BANNER)
    tasks, applications, receipts, workflow = _build()
    first = "synthetic-demo-a"
    second = "synthetic-demo-b"
    _seed(tasks, applications, first, version=1)
    _seed(tasks, applications, second, version=1)

    print("\n[1] 先后启动两个任务，各自停在等待审批")
    _show("任务 A", workflow.start(first))
    _show("任务 B", workflow.start(second))
    print(f"    回执条数 : {receipts.count()}")

    print("\n[2] 只批准任务 A")
    _show("任务 A", workflow.decide(first, ApprovalDecision.APPROVED))

    print("\n[3] 任务 B 不受影响，仍在等待审批")
    _show("任务 B", workflow.inspect(second))
    print(f"    回执条数 : {receipts.count()}")

    print("\n[4] 拒绝任务 B")
    _show("任务 B", workflow.decide(second, ApprovalDecision.REJECTED))
    print(f"    回执条数 : {receipts.count()}（只有 A 的那一条）")
    print()


SCENARIOS = {
    "approve": scenario_approve,
    "reject": scenario_reject,
    "expired": scenario_expired,
    "two-tasks": scenario_two_tasks,
}


def main(argv):
    if len(argv) > 1 and argv[1] not in SCENARIOS:
        print(f"未知场景：{argv[1]}")
        print(f"可用场景：{', '.join(SCENARIOS)}")
        return 1

    print()
    print("L4-A 审批工作流演示 —— 全部为合成数据，回执为本地模拟，不触达真实平台。")
    print()

    chosen = [argv[1]] if len(argv) > 1 else list(SCENARIOS)
    for name in chosen:
        SCENARIOS[name]()

    print(BANNER)
    print("演示结束。以上回执均为 channel=simulated 的本地记录。")
    print(BANNER)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
