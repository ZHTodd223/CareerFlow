"""日程规划工作流的内存任务来源替身（测试与演示用）。

显式标成 Memory：它只是 ``PlanningTaskSource`` 的一个进程内实现，不是持久化
仓储。任务读写在边界做深拷贝，避免调用方修改影响工作流读到的任务。
"""
from career.workflows.planning_nodes import PlanningTaskSource
from career.workflows.planning_state import PlanningTask


class MemoryPlanningTaskSource:
    """进程内任务表：按 task_id 存 ``PlanningTask``，不做持久化或事务保证。"""

    def __init__(self) -> None:
        self._tasks: dict[str, PlanningTask] = {}

    def add(self, task: PlanningTask) -> PlanningTask:
        if task.task_id in self._tasks:
            raise ValueError(f"规划任务已存在：{task.task_id}")
        stored = task.model_copy(deep=True)
        self._tasks[task.task_id] = stored
        return stored.model_copy(deep=True)

    def get_task(self, task_id: str) -> PlanningTask | None:
        task = self._tasks.get(task_id)
        return None if task is None else task.model_copy(deep=True)

