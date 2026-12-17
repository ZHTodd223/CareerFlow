"""审批工作流的内存协作对象。

本阶段 A2 的 ``ApplicationRepository``（MySQL）尚未实现，因此这里提供**显式标注的
内存实现**，用于单测与最小演示。它们遵守 ``MODULE_CONTRACTS.md`` §5.5 的只读语义：

- ``MemoryApplicationStore.get`` 与契约里 ``ApplicationRepository.get`` 行为一致：
  找不到返回 ``None``，不抛异常。
- ``MemoryReceiptStore.save`` 按 ``task_id`` 覆盖写，对应真实实现的"同一任务只产生
  一条回执"（唯一键 + 事务）。

**这些类不是生产默认实现**：``career/workflows/__init__.py`` 不导出它们，正式入口
要求调用方显式传入真实 Repository。演示入口会打印醒目提示，说明用的是内存数据。
"""
from career.workflows.state import ApplicationState, ApprovalTask, SimulatedReceipt


class MemoryApprovalTaskSource:
    """内存任务来源。"""

    def __init__(self, tasks: list[ApprovalTask] | None = None):
        self._tasks: dict[str, ApprovalTask] = {}
        for task in tasks or []:
            self.add(task)

    def add(self, task: ApprovalTask) -> ApprovalTask:
        self._tasks[task.task_id] = task.model_copy(deep=True)
        return task

    def get_task(self, task_id: str) -> ApprovalTask | None:
        task = self._tasks.get(task_id)
        return task.model_copy(deep=True) if task is not None else None

    def remove(self, task_id: str) -> None:
        """模拟"任务在等待期间被删除"。"""
        self._tasks.pop(task_id, None)


class MemoryApplicationStore:
    """内存投递记录读取端，行为对齐 ``ApplicationRepository.get``。"""

    def __init__(self, applications: list[ApplicationState] | None = None):
        self._applications: dict[str, ApplicationState] = {}
        for application in applications or []:
            self.add(application)

    def add(self, application: ApplicationState) -> ApplicationState:
        self._applications[application.application_id] = application.model_copy(deep=True)
        return application

    def get(self, application_id: str) -> ApplicationState | None:
        application = self._applications.get(application_id)
        return application.model_copy(deep=True) if application is not None else None

    def update(self, application: ApplicationState) -> None:
        """供测试与演示模拟"等待期间材料版本被改"。"""
        self._applications[application.application_id] = application.model_copy(deep=True)


class MemoryReceiptStore:
    """内存回执存储：同一 ``task_id`` 只保留一条，重复保存覆盖。"""

    def __init__(self) -> None:
        self._receipts: dict[str, SimulatedReceipt] = {}

    def save(self, receipt: SimulatedReceipt) -> SimulatedReceipt:
        self._receipts[receipt.task_id] = receipt.model_copy(deep=True)
        return receipt

    def get(self, task_id: str) -> SimulatedReceipt | None:
        receipt = self._receipts.get(task_id)
        return receipt.model_copy(deep=True) if receipt is not None else None

    def count(self) -> int:
        return len(self._receipts)
