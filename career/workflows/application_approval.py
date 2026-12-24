"""正式模拟投递审批服务：把 A2/I2 业务仓储接入 L4-A/B 的 LangGraph 审批图。

审批图与 SQLite 检查点继续复用原实现；本模块只做三件事：

1. 创建绑定 application/material/version/确认快照指纹的正式审批任务；
2. 让人工决定在正式仓储中首次写入即生效（行锁 + 条件更新），再交原图恢复；
3. 提供列表/恢复查询，业务事务与检查点相互独立，恢复时复用已有业务回执。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, RLock

from career.db.models import ApplicationStatus
from career.workflows.approval import ApprovalWorkflow
from career.workflows.binding import material_binding_error
from career.workflows.checkpoint import default_checkpoint_path, sqlite_checkpointer
from career.workflows.errors import (
    ApprovalTaskNotFoundError,
    WorkflowCheckpointAnomalyError,
    WorkflowNotResumableError,
    WorkflowNotStartedError,
)
from career.workflows.nodes import WorkflowStores
from career.workflows.fingerprint import confirmed_material_fingerprint
from career.workflows.state import (
    SUBMIT_APPLICATION_ACTION,
    ApprovalDecision,
    ApprovalTaskRecord,
    RunStage,
    WorkflowOutcome,
    WorkflowRun,
)

TASK_LOCKS: dict[tuple[str, str], RLock] = {}
TASK_LOCKS_GUARD = Lock()
CREATE_LOCKS: dict[tuple[str, str, str], RLock] = {}
CREATE_LOCKS_GUARD = Lock()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _task_lock(checkpoint_path: Path, task_id: str) -> RLock:
    key = (str(checkpoint_path.resolve()), task_id)
    with TASK_LOCKS_GUARD:
        lock = TASK_LOCKS.get(key)
        if lock is None:
            lock = RLock()
            TASK_LOCKS[key] = lock
        return lock


def _create_lock(checkpoint_path: Path, application_id: str, material_id: str) -> RLock:
    """同一 (检查点, 投递, 材料) 的“查重 → 创建 → 启动”在进程内互斥。"""
    key = (str(checkpoint_path.resolve()), application_id, material_id)
    with CREATE_LOCKS_GUARD:
        lock = CREATE_LOCKS.get(key)
        if lock is None:
            lock = RLock()
            CREATE_LOCKS[key] = lock
        return lock


@dataclass(frozen=True)
class ApprovalTaskView:
    """审批任务、当前图状态与等待期间失效原因（仅页面/调用方只读展示）。"""

    record: ApprovalTaskRecord
    run: WorkflowRun
    stale_reason: str = ""

    @property
    def task(self):
        return self.record.task

    @property
    def receipt(self):
        return self.run.receipt


class _TaskAdapter:
    def __init__(self, store):
        self._store = store

    def get_task(self, task_id: str):
        return self._store.get_task(task_id)


class _ApplicationAdapter:
    def __init__(self, store):
        self._store = store

    def get(self, application_id: str):
        return self._store.get_application(application_id)


class _MaterialAdapter:
    def __init__(self, store):
        self._store = store

    def get(self, material_id: str):
        return self._store.get_material(material_id)


class _ReceiptAdapter:
    def __init__(self, store):
        self._store = store

    def get(self, task_id: str):
        return self._store.get_receipt(task_id)

    def save(self, receipt):
        return self._store.save_receipt(receipt)


class ApplicationApprovalService:
    """正式审批任务与模拟提交的事务门面（由 I2 公共业务装配注入）。"""

    def __init__(self, store, *, checkpoint_path=None, clock=None):
        self._store = store
        self._checkpoint_path = (
            Path(checkpoint_path) if checkpoint_path is not None else default_checkpoint_path()
        )
        self._clock = clock or _utc_now

    def workflow_stores(self) -> WorkflowStores:
        """供测试/恢复路径构造同一组正式仓储适配器的稳定入口。"""
        return WorkflowStores(
            tasks=_TaskAdapter(self._store),
            applications=_ApplicationAdapter(self._store),
            materials=_MaterialAdapter(self._store),
            receipts=_ReceiptAdapter(self._store),
        )

    def _workflow(self, saver) -> ApprovalWorkflow:
        return ApprovalWorkflow(
            self.workflow_stores(), checkpointer=saver, clock=self._clock
        )

    def _stale_reason(self, record: ApprovalTaskRecord) -> str:
        application = self._store.get_application(record.task.application_id)
        if application is None:
            return "投递记录不存在或已被删除，审批已失效。"
        if application.status != ApplicationStatus.DRAFT.value:
            return (
                f"投递记录当前状态为 {application.status}，只有 draft 可以提交模拟投递。"
            )
        material = self._store.get_material(record.task.material_id)
        return material_binding_error(record.task, application, material)

    def _view(self, record: ApprovalTaskRecord, run: WorkflowRun) -> ApprovalTaskView:
        stale = ""
        if record.decision is None and run.awaiting_approval:
            stale = self._stale_reason(record)
        return ApprovalTaskView(record=record, run=run, stale_reason=stale)

    def create_task(
        self,
        *,
        application_id: str,
        material_id: str,
        action: str = SUBMIT_APPLICATION_ACTION,
        task_id: str | None = None,
    ) -> ApprovalTaskRecord:
        """创建绑定材料 ID/版本/确认快照指纹的正式审批任务（尚无任何业务提交）。"""
        return self._store.create_task(
            application_id=application_id,
            material_id=material_id,
            action=action,
            at=self._clock(),
            task_id=task_id,
        )

    def start_task(self, task_id: str) -> WorkflowRun:
        """启动/读取任务图；已启动任务由原 ``ApprovalWorkflow.start`` 直接返回现进度。"""
        with _task_lock(self._checkpoint_path, task_id):
            with sqlite_checkpointer(self._checkpoint_path) as saver:
                workflow = self._workflow(saver)
                return workflow.start(task_id)

    def _reusable_view(
        self, *, application_id: str, material_id: str, action: str
    ) -> ApprovalTaskView | None:
        """只复用绑定当前材料版本与确认指纹、且仍有效的任务。

        - awaiting_approval 且未失效：重复点击/并发请求复用它；
        - 已批准但执行中断且可恢复：复用它，避免再发一次审批；
        - 已有业务回执（已执行）：复用原回执；
        - 已拒绝、失效、异常未知态或材料版本/指纹不匹配：不复用。
          （拒绝后的再次申请是合法的新审批，会创建新任务；旧任务保留为历史。）
        """
        material = self._store.get_material(material_id)
        if material is None or getattr(material, "confirmed", None) is None:
            return None
        expected = (
            application_id,
            material_id,
            material.revision,
            confirmed_material_fingerprint(material.confirmed),
            action,
        )
        for view in self.list_task_views(application_id=application_id, limit=100):
            task = view.task
            binding = (
                task.application_id,
                task.material_id,
                task.material_version,
                task.material_fingerprint,
                task.action,
            )
            if binding != expected:
                continue
            if (
                view.record.decision is ApprovalDecision.REJECTED
                or view.run.outcome is WorkflowOutcome.REJECTED
            ):
                continue
            if view.run.receipt is not None:
                return view
            if (
                view.record.decision is None
                and view.run.awaiting_approval
                and not view.stale_reason
            ):
                return view
            if (
                view.record.decision is ApprovalDecision.APPROVED
                and view.run.interrupted
                and not view.run.checkpoint_error
            ):
                return view
        return None

    def _create_new_and_start(
        self,
        *,
        application_id: str,
        material_id: str,
        action: str = SUBMIT_APPLICATION_ACTION,
    ) -> ApprovalTaskView:
        record = self.create_task(
            application_id=application_id, material_id=material_id, action=action
        )
        run = self.start_task(record.task.task_id)
        return self._view(record, run)

    def create_or_reuse_task(
        self,
        *,
        application_id: str,
        material_id: str,
        action: str = SUBMIT_APPLICATION_ACTION,
    ) -> tuple[ApprovalTaskView, bool]:
        """并发安全的创建入口：同一投递/材料的同一绑定复用一个有效任务。

        “先查后建”必须在同一把锁内完成，否则并发请求都能查到空列表并各自建出
        一个 awaiting_approval 任务。锁是本地单进程的，与现有 SQLite/MySQL 单机部署匹配。
        返回 ``(view, created)``：created=False 表示复用了已有有效任务。
        """
        with _create_lock(self._checkpoint_path, application_id, material_id):
            existing = self._reusable_view(
                application_id=application_id, material_id=material_id, action=action
            )
            if existing is not None:
                return existing, False
            return self._create_new_and_start(
                application_id=application_id, material_id=material_id, action=action
            ), True

    def create_and_start_task(
        self,
        *,
        application_id: str,
        material_id: str,
        action: str = SUBMIT_APPLICATION_ACTION,
    ) -> ApprovalTaskView:
        """幂等创建/启动：同一业务绑定已存在有效任务时复用它，拒绝后可新建。"""
        view, _created = self.create_or_reuse_task(
            application_id=application_id, material_id=material_id, action=action
        )
        return view

    def decide_task(self, task_id: str, decision: ApprovalDecision) -> WorkflowRun:
        """记录首次有效决定并恢复原审批图；批准路径由事务仓储完成原子模拟提交。"""
        if not isinstance(decision, ApprovalDecision):
            raise ValueError(
                "decision 必须是 ApprovalDecision 枚举成员"
                "（ApprovalDecision.APPROVED 或 ApprovalDecision.REJECTED）。"
            )
        lock = _task_lock(self._checkpoint_path, task_id)
        with lock:
            with sqlite_checkpointer(self._checkpoint_path) as saver:
                workflow = self._workflow(saver)
                existing = workflow.inspect(task_id)
                if existing.stage is RunStage.NOT_STARTED:
                    raise WorkflowNotStartedError(
                        f"任务 {task_id} 尚未启动，没有待审批的等待点。请先调用 start_task()。"
                    )
                if not existing.awaiting_approval:
                    return existing
                record, _won = self._store.claim_decision(
                    task_id=task_id, decision=decision, at=self._clock()
                )
                first_decision = record.decision
                if first_decision is None:
                    raise WorkflowNotResumableError(
                        "审批决定未能写入正式仓储，不能恢复执行。"
                    )
                # 用仓储中的首次决定恢复；并发请求只能沿用首次决定，不能覆盖它。
                return workflow.decide(task_id, first_decision)

    def resume_task(self, task_id: str) -> WorkflowRun:
        """受控恢复已批准但执行/检查点未完成的任务；没有批准决定不得恢复。"""
        record = self._store.get_task_record(task_id)
        with _task_lock(self._checkpoint_path, task_id):
            with sqlite_checkpointer(self._checkpoint_path) as saver:
                workflow = self._workflow(saver)
                existing = workflow.inspect(task_id)
                if existing.checkpoint_error:
                    raise WorkflowCheckpointAnomalyError(existing.checkpoint_error)
                if record is None:
                    raise ApprovalTaskNotFoundError(f"审批任务 {task_id} 不存在。")
                if existing.stage is RunStage.NOT_STARTED:
                    raise WorkflowNotStartedError(
                        f"任务 {task_id} 尚未启动，没有可恢复的执行点。"
                    )
                if record.decision is not ApprovalDecision.APPROVED:
                    raise WorkflowNotResumableError(
                        "任务没有已持久化的批准决定，不能通过恢复绕过人工审批。"
                    )
                return workflow.resume(task_id)

    def inspect_task(self, task_id: str) -> WorkflowRun:
        with sqlite_checkpointer(self._checkpoint_path) as saver:
            return self._workflow(saver).inspect(task_id)

    def list_task_views(
        self, *, application_id: str | None = None, limit: int = 50
    ) -> list[ApprovalTaskView]:
        records = self._store.list_task_records(
            application_id=application_id, limit=limit
        )
        if not records:
            return []
        with sqlite_checkpointer(self._checkpoint_path) as saver:
            workflow = self._workflow(saver)
            views: list[ApprovalTaskView] = []
            for record in records:
                run = workflow.inspect(record.task.task_id)
                views.append(self._view(record, run))
            return views

    def get_task_record(self, task_id: str) -> ApprovalTaskRecord | None:
        return self._store.get_task_record(task_id)

    def get_task_view(self, task_id: str) -> ApprovalTaskView | None:
        """读取单个正式审批任务的最新图状态与失效说明（只读）。"""
        record = self._store.get_task_record(task_id)
        if record is None:
            return None
        run = self.inspect_task(task_id)
        return self._view(record, run)


__all__ = ["ApplicationApprovalService", "ApprovalTaskView"]
