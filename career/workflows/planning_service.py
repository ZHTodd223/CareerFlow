"""正式 MySQL 模式下规划工作流的生命周期入口。

每次操作打开一次 sqlite_checkpointer（退出即关闭连接），不把 SQLite 连接长期存进
st.session_state；同一检查点文件+任务使用进程内 RLock 串行。图、状态机与节点仍复用
L5-B2 SchedulePlanningWorkflow，thread_id 保持 ``planning:{task_id}``。
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator
import threading

from career.workflows.checkpoint import default_checkpoint_path, sqlite_checkpointer
from career.workflows.planning_errors import PlanningRecruiterReplyRejectedError
from career.workflows.planning_state import (
    PlanningRun,
    PlanningStage,
    RecruiterReply,
    ReplyConsumptionStatus,
    WaitingType,
)
from career.workflows.schedule_planning import SchedulePlanningWorkflow

_LOCKS: dict[tuple[str, str], threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _planning_task_lock(checkpoint_path: str | Path, task_id: str) -> threading.RLock:
    key = (str(Path(checkpoint_path).resolve()), task_id)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


class PlanningWorkflowService:
    """与 SchedulePlanningWorkflow 同名方法的持久化门面；不改变图/节点/状态机。"""

    def __init__(
        self,
        store,
        schedules,
        *,
        checkpoint_path: str | Path | None = None,
        clock=None,
        max_replans: int = 3,
    ) -> None:
        self._store = store
        self._schedules = schedules
        self._checkpoint_path = (
            Path(checkpoint_path) if checkpoint_path is not None else default_checkpoint_path()
        )
        self._clock = clock
        self._max_replans = max_replans

    @contextmanager
    def _open_workflow(self) -> Iterator[SchedulePlanningWorkflow]:
        with sqlite_checkpointer(self._checkpoint_path) as saver:
            yield SchedulePlanningWorkflow(
                self._store,
                self._schedules,
                checkpointer=saver,
                clock=self._clock,
                max_replans=self._max_replans,
                registrations=self._store,
            )

    def _call(self, task_id: str, operation):
        with _planning_task_lock(self._checkpoint_path, task_id):
            with self._open_workflow() as workflow:
                return operation(workflow)

    def inspect(self, task_id: str) -> PlanningRun:
        return self._call(task_id, lambda workflow: workflow.inspect(task_id))

    def start(self, task_id: str) -> PlanningRun:
        return self._call(task_id, lambda workflow: workflow.start(task_id))

    def choose_candidate(self, task_id: str, *, plan_version: int, candidate_id: str) -> PlanningRun:
        return self._call(
            task_id,
            lambda workflow: workflow.choose_candidate(
                task_id, plan_version=plan_version, candidate_id=candidate_id
            ),
        )

    def decide_communication(self, task_id: str, *, plan_version: int, decision) -> PlanningRun:
        return self._call(
            task_id,
            lambda workflow: workflow.decide_communication(
                task_id, plan_version=plan_version, decision=decision
            ),
        )

    def decide_registration(self, task_id: str, *, plan_version: int, decision) -> PlanningRun:
        return self._call(
            task_id,
            lambda workflow: workflow.decide_registration(
                task_id, plan_version=plan_version, decision=decision
            ),
        )

    def submit_recruiter_reply(self, task_id: str, reply: RecruiterReply) -> PlanningRun:
        return self._call(
            task_id, lambda workflow: workflow.submit_recruiter_reply(task_id, reply)
        )

    def resume_execution(self, task_id: str) -> PlanningRun:
        return self._call(
            task_id, lambda workflow: workflow.resume_execution(task_id)
        )

    @staticmethod
    def thread_config(task_id: str) -> dict:
        return SchedulePlanningWorkflow.thread_config(task_id)


def recover_confirmed_reply_with(store, workflow, operation_id: str) -> PlanningRun:
    """受控恢复已确认回复；仅当前等待点仍匹配原绑定时才投递，不重复使用旧回复。"""
    record = store.get_reply(operation_id)
    if record is None:
        raise ValueError("未找到已确认回复记录。")
    if record.status is ReplyConsumptionStatus.APPLIED:
        return workflow.inspect(record.task_id)
    run = workflow.inspect(record.task_id)
    communication = run.simulated_communication
    matches_waiting = (
        record.status is ReplyConsumptionStatus.PENDING
        and run.stage is PlanningStage.AWAITING_INPUT
        and run.waiting_type is WaitingType.RECRUITER_REPLY
        and run.plan_version == record.plan_version
        and communication is not None
        and communication.communication_id == record.communication_id
    )
    if not matches_waiting:
        if record.status is ReplyConsumptionStatus.PENDING:
            store.update_reply_result(operation_id, status=ReplyConsumptionStatus.MANUAL_REVIEW)
        raise PlanningRecruiterReplyRejectedError(
            "已确认回复记录与当前任务等待点/方案版本/沟通记录不匹配（工作流可能已推进）；"
            "不会再次投递或用于新方案，请人工核对处理。"
        )
    reply = RecruiterReply(
        task_id=record.task_id,
        plan_version=record.plan_version,
        communication_id=record.communication_id,
        reply_type=record.reply_type,
        proposed_time=record.proposed_time,
    )
    updated = workflow.submit_recruiter_reply(record.task_id, reply)
    store.update_reply_result(
        operation_id,
        status=ReplyConsumptionStatus.APPLIED,
        result_stage=updated.stage.value,
        result_plan_version=updated.plan_version,
        result_waiting_type=updated.waiting_type.value if updated.waiting_type else "",
        result_outcome=updated.outcome.value if updated.outcome else "",
    )
    return updated


def inspect_planning_tasks(
    workflow: PlanningWorkflowService | SchedulePlanningWorkflow, task_ids: list[str]
) -> dict[str, PlanningRun | Exception]:
    """同一批只读请求共用检查点连接，各任务单独加锁、单独报告失败。"""
    if not task_ids:
        return {}
    results: dict[str, PlanningRun | Exception] = {}

    def read(inspect: Callable[[str], PlanningRun]) -> None:
        for task_id in task_ids:
            try:
                results[task_id] = inspect(task_id)
            except Exception as exc:
                results[task_id] = exc

    if isinstance(workflow, PlanningWorkflowService):
        try:
            with workflow._open_workflow() as reader:
                def locked_inspect(task_id: str) -> PlanningRun:
                    with _planning_task_lock(workflow._checkpoint_path, task_id):
                        return reader.inspect(task_id)

                read(locked_inspect)
        except Exception as exc:
            return {task_id: exc for task_id in task_ids}
    else:
        read(workflow.inspect)
    return results


__all__ = ["PlanningWorkflowService", "recover_confirmed_reply_with", "inspect_planning_tasks"]
