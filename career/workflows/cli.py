"""L4-B 跨进程演示 CLI：SQLite 检查点 + SQLite 业务仓储。

**演示脚本，不是生产入口。** 数据全部合成，回执全部是 ``channel=simulated`` 的本地
记录，**不触达任何真实招聘平台**。业务仓储是 ``sqlite_stores`` 里的演示实现，
A2 的 MySQL 仓储合并后应替换掉它。

与 ``demo.py`` 的区别：``demo.py`` 用内存替身，一个进程跑完整个流程；
本脚本用两个 SQLite 文件，**真的分两次独立进程**运行，中途连接全部关闭。

两个数据库文件（都在已 gitignore 的 ``.runtime/`` 下）：

| 文件 | 内容 | 谁负责 |
|---|---|---|
| ``.runtime/workflows/demo/checkpoint.db`` | 图执行到哪一步、中断载荷、待执行节点 | ``langgraph-checkpoint-sqlite`` |
| ``.runtime/workflows/demo/business.db`` | 任务、投递记录、模拟回执 | 本模块的演示仓储 |

**演示库放在独立的 ``demo/`` 子目录**：正式任务用 ``.runtime/workflows/`` 下的
同名文件，两者互不干扰。``reset`` 只删 ``demo/``，不会碰到正式任务的数据。

**两者是独立连接、独立事务。** 一次操作里它们先后提交，不保证原子。

用法（在项目根目录）::

    # 第一次进程：建两个任务，都停在等待审批，然后退出
    .venv\\Scripts\\python.exe -m career.workflows.cli start

    # 查看状态（新进程，读的是磁盘上的 SQLite）
    .venv\\Scripts\\python.exe -m career.workflows.cli status

    # 第二次进程：只批准任务 A，任务 B 仍等待
    .venv\\Scripts\\python.exe -m career.workflows.cli approve synthetic-task-a

    # 再查看：A 已执行，B 仍等待
    .venv\\Scripts\\python.exe -m career.workflows.cli status

    # 拒绝任务 B
    .venv\\Scripts\\python.exe -m career.workflows.cli reject synthetic-task-b

    # 受控恢复一个执行中断的任务（演示见 reset-interrupted）
    .venv\\Scripts\\python.exe -m career.workflows.cli resume synthetic-task-c

    # 清理：删掉两个数据库文件，回到干净状态
    .venv\\Scripts\\python.exe -m career.workflows.cli reset
"""
import sqlite3
import sys
from pathlib import Path

from career.workflows import (
    DEMO_CHECKPOINT_PATH,
    ApprovalDecision,
    ApprovalTask,
    ApprovalWorkflow,
    ApplicationState,
    WorkflowStores,
    sqlite_checkpointer,
)
from career.workflows.errors import WorkflowError
from career.workflows.sqlite_stores import (
    DEFAULT_STORE_PATH,
    SqliteApplicationStore,
    SqliteApprovalTaskSource,
    SqliteReceiptStore,
    connect,
)

BANNER = "=" * 68

# 演示用的两个合成任务。ID 带 synthetic- 前缀，一眼能看出不是真实数据。
DEMO_TASKS = [
    ("synthetic-task-a", "synthetic-app-a", 3),
    ("synthetic-task-b", "synthetic-app-b", 3),
]


def _print_header(title):
    print()
    print(BANNER)
    print(title)
    print(BANNER)


def _print_disclaimer():
    print()
    print("【合成数据 / 模拟投递】")
    print("  任务、投递记录、回执全部是虚构的；回执 channel 恒为 simulated。")
    print("  本脚本不调用任何真实招聘平台，也不发送任何邮件。")
    print(f"  检查点库：{DEMO_CHECKPOINT_PATH}")
    print(f"  业务库  ：{DEFAULT_STORE_PATH}")


def _show(run):
    print(f"    任务      : {run.task_id}")
    print(f"    stage     : {run.stage.value}")
    print(f"    outcome   : {run.outcome.value if run.outcome else '-'}")
    if run.request is not None:
        print(
            f"    待确认    : 记录 {run.request.application_id} / "
            f"材料版本 {run.request.material_version} / 动作 {run.request.action}"
        )
    if run.receipt is not None:
        print(f"    回执      : {run.receipt.message}")
        print(f"    提交时间  : {run.receipt.submitted_at.isoformat()}")
        print(f"    渠道      : {run.receipt.channel}")
    if run.invalid_reason:
        print(f"    失效原因  : {run.invalid_reason}")
    if run.pending_nodes:
        print(f"    待执行节点: {', '.join(run.pending_nodes)}")


def _seed_demo_tasks(tasks, applications):
    """写入两个合成任务与对应投递记录。幂等：重复调用只是覆盖同样的值。"""
    for task_id, application_id, version in DEMO_TASKS:
        tasks.add(
            ApprovalTask(
                task_id=task_id,
                application_id=application_id,
                material_version=version,
            )
        )
        applications.add(
            ApplicationState(
                application_id=application_id, status="draft", material_version=version
            )
        )


def _open_workflow():
    """打开业务库并构造工作流。

    调用方负责关闭返回的连接。检查点连接由 ``sqlite_checkpointer`` 上下文管理，
    因此这里把两者一起交出去，让调用方用 ``with`` 管理完整生命周期。
    """
    connection = connect()
    stores = WorkflowStores(
        tasks=SqliteApprovalTaskSource(connection),
        applications=SqliteApplicationStore(connection),
        receipts=SqliteReceiptStore(connection),
    )
    return connection, stores


# ---- 子命令 ------------------------------------------------------------


def cmd_start():
    """第一次进程：建两个任务，都停在等待审批，然后退出。"""
    _print_header("步骤 1：启动两个任务（本进程结束后状态留在磁盘上）")
    _print_disclaimer()

    connection, stores = _open_workflow()
    try:
        _seed_demo_tasks(stores.tasks, stores.applications)
        print("\n  已写入两个合成任务与投递记录。")

        with sqlite_checkpointer(DEMO_CHECKPOINT_PATH) as saver:
            workflow = ApprovalWorkflow(stores, checkpointer=saver)
            for task_id, _, _ in DEMO_TASKS:
                print(f"\n  启动 {task_id}：")
                _show(workflow.start(task_id))
        # 离开 with：检查点连接已关闭
    finally:
        connection.close()

    print("\n  两个任务都停在等待审批。本进程即将退出。")
    print("  请在新进程里执行：")
    print("    .venv\\Scripts\\python.exe -m career.workflows.cli status")
    print("    .venv\\Scripts\\python.exe -m career.workflows.cli approve synthetic-task-a")


def cmd_status():
    """新进程：只读当前状态，不推进图。"""
    _print_header("查看任务状态（新进程，读取磁盘上的两个 SQLite 文件）")
    _print_disclaimer()

    connection, stores = _open_workflow()
    try:
        with sqlite_checkpointer(DEMO_CHECKPOINT_PATH) as saver:
            workflow = ApprovalWorkflow(stores, checkpointer=saver)
            for task_id, _, _ in DEMO_TASKS:
                print(f"\n  {task_id}：")
                _show(workflow.inspect(task_id))
        print(f"\n  已写入的模拟回执条数：{stores.receipts.count()}")
    finally:
        connection.close()


def cmd_decide(task_id, decision):
    """新进程：批准或拒绝指定任务。"""
    label = "批准" if decision is ApprovalDecision.APPROVED else "拒绝"
    _print_header(f"{label}任务 {task_id}（新进程）")

    connection, stores = _open_workflow()
    try:
        with sqlite_checkpointer(DEMO_CHECKPOINT_PATH) as saver:
            workflow = ApprovalWorkflow(stores, checkpointer=saver)
            print(f"\n  决定前：")
            _show(workflow.inspect(task_id))
            print(f"\n  执行 {label}：")
            _show(workflow.decide(task_id, decision))
            print("\n  另一个任务不受影响：")
            other = next(
                (tid for tid, _, _ in DEMO_TASKS if tid != task_id), None
            )
            if other is not None:
                _show(workflow.inspect(other))
    except WorkflowError as exc:
        print(f"\n  操作被拒绝：{exc}")
        return 1
    finally:
        connection.close()
    return 0


def cmd_resume(task_id):
    """新进程：受控恢复一个"已批准但执行没跑完"的任务。"""
    _print_header(f"受控恢复任务 {task_id}（不要求重新批准）")

    connection, stores = _open_workflow()
    try:
        with sqlite_checkpointer(DEMO_CHECKPOINT_PATH) as saver:
            workflow = ApprovalWorkflow(stores, checkpointer=saver)
            print("\n  恢复前：")
            _show(workflow.inspect(task_id))
            print("\n  恢复执行：")
            _show(workflow.resume(task_id))
    except WorkflowError as exc:
        print(f"\n  无法恢复：{exc}")
        return 1
    finally:
        connection.close()
    return 0


def cmd_reset():
    """只删演示目录下的两个数据库，**不碰正式任务**。

    演示库在 ``.runtime/workflows/demo/``，正式任务在 ``.runtime/workflows/``。
    这里删除的是前者的整个目录，后者即使存在也不会被碰到。
    """
    _print_header("清理演示数据（只影响 .runtime/workflows/demo/）")

    demo_dir = DEMO_CHECKPOINT_PATH.parent
    if not demo_dir.exists():
        print("  没有需要删除的文件。")
        return 0

    removed = []
    for name in ("checkpoint.db", "business.db"):
        path = demo_dir / name
        if path.exists():
            path.unlink()
            removed.append(str(path))

    # 目录空了就一并删掉；还有别的文件则保留，避免误删他人数据。
    try:
        demo_dir.rmdir()
    except OSError:
        pass

    if removed:
        for item in removed:
            print(f"  已删除 {item}")
    else:
        print("  演示目录存在，但没有数据库文件需要删除。")
    return 0


USAGE = """用法：
  python -m career.workflows.cli start              建两个任务并停在等待审批
  python -m career.workflows.cli status             查看所有任务状态
  python -m career.workflows.cli approve <task_id>  批准指定任务
  python -m career.workflows.cli reject <task_id>   拒绝指定任务
  python -m career.workflows.cli resume <task_id>   受控恢复执行中断的任务
  python -m career.workflows.cli reset              删除演示数据库
"""


def main(argv):
    if len(argv) < 2:
        print(USAGE)
        return 1

    command = argv[1]

    if command == "start":
        cmd_start()
        return 0
    if command == "status":
        cmd_status()
        return 0
    if command == "reset":
        return cmd_reset()
    if command in {"approve", "reject", "resume"}:
        if len(argv) < 3:
            print(f"{command} 需要一个 task_id。\n")
            print(USAGE)
            return 1
        task_id = argv[2]
        if command == "approve":
            return cmd_decide(task_id, ApprovalDecision.APPROVED)
        if command == "reject":
            return cmd_decide(task_id, ApprovalDecision.REJECTED)
        return cmd_resume(task_id)

    print(f"未知命令：{command}\n")
    print(USAGE)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
