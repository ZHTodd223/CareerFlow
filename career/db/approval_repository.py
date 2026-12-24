"""L4-C 正式审批任务与模拟回执仓储（Memory 共用 I2 内存业务库；MySQL 使用 A2 MySQLDatabase）。

本模块只负责正式审批的持久化与原子业务提交：

- 任务绑定 application_id + material_id + material_version + 已确认快照指纹 + action；
- 首次人工决定用行锁/原子更新持久化，后续请求不能覆盖；
- ``save_receipt`` 在 MySQL 同一事务中重新锁定并校验任务/投递/材料，推进 draft→submitted、
  写入 A2 状态事件并插入唯一模拟回执；失败整体回滚。

不执行 DDL；部署前由操作者手工执行 ``career/db/approval_schema.sql``（可重复执行）。
LangGraph 检查点仍是独立 SQLite，不在这里处理。
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from career.applications.rules import ALLOWED_TRANSITIONS
from career.db.memory_repository import MemoryDatabase
from career.db.models import (
    Application,
    ApplicationStatus,
    ApplicationStatusEvent,
    StoredMaterial,
    to_utc,
)
from career.db.mysql_repository import _db_time, _row_to_stored_material, _utc_time
from career.db.session import MySQLDatabase
from career.workflows.binding import (
    application_state_from_application,
    approval_event_reason,
    material_binding_error,
    material_selection_error,
)
from career.workflows.errors import (
    ApprovalExecutionRejected,
    ApprovalTaskNotFoundError,
    ApprovalTaskValidationError,
)
from career.workflows.fingerprint import confirmed_material_fingerprint
from career.workflows.state import (
    SUBMIT_APPLICATION_ACTION,
    ApprovalDecision,
    ApprovalTask,
    ApprovalTaskRecord,
    ApplicationState,
    SimulatedReceipt,
)

_TASK_COLUMNS = (
    "task_id, application_id, material_id, material_version, "
    "material_fingerprint, action, decision, decided_at, created_at"
)
_RECEIPT_COLUMNS = (
    "task_id, application_id, material_id, material_version, "
    "material_fingerprint, channel, submitted_at, message"
)
_MATERIAL_COLUMNS = (
    "material_id, application_id, material_type, version, status, "
    "record_json, created_at, updated_at"
)


def _validate_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 100:
        raise ValueError("limit 必须是 1–100 的整数")


def _task_record_from_row(row: dict) -> ApprovalTaskRecord:
    decision_raw = row.get("decision")
    return ApprovalTaskRecord(
        task=ApprovalTask(
            task_id=row["task_id"],
            application_id=row["application_id"],
            material_id=row["material_id"],
            material_version=int(row["material_version"]),
            material_fingerprint=row["material_fingerprint"],
            action=row["action"],
        ),
        decision=ApprovalDecision(decision_raw) if decision_raw else None,
        created_at=_utc_time(row["created_at"]),
        decided_at=_utc_time(row["decided_at"]) if row.get("decided_at") else None,
    )


def _receipt_from_row(row: dict) -> SimulatedReceipt:
    return SimulatedReceipt(
        task_id=row["task_id"],
        application_id=row["application_id"],
        material_id=row["material_id"],
        material_version=int(row["material_version"]),
        material_fingerprint=row["material_fingerprint"],
        channel=row["channel"],
        submitted_at=_utc_time(row["submitted_at"]),
        message=row["message"],
    )


def _application_state_from_row(row: dict) -> ApplicationState:
    return ApplicationState(
        application_id=row["application_id"],
        status=row["status"],
        material_version=None,
        job_identity=f"{row['job_source']}:{row['job_source_job_id']}",
    )


def _receipt_task_error(record: ApprovalTaskRecord, receipt: SimulatedReceipt) -> str:
    """事务内重新核对任务的决定/动作/材料绑定身份。"""
    task = record.task
    if not task.material_id or not task.material_fingerprint:
        return "审批任务缺少正式材料绑定信息，未执行模拟投递。"
    if record.decision is not ApprovalDecision.APPROVED:
        return "审批任务尚未获得批准决定，未执行模拟投递。"
    if task.action != SUBMIT_APPLICATION_ACTION:
        return f"审批动作 {task.action} 不在本阶段支持范围内，未执行。"
    if task.application_id != receipt.application_id:
        return "审批任务与回执的投递记录不一致，未执行。"
    if task.material_id != receipt.material_id:
        return "审批任务与回执的材料记录不一致，未执行。"
    if task.material_version != receipt.material_version:
        return "审批任务与回执的材料版本不一致，未执行。"
    if task.material_fingerprint != receipt.material_fingerprint:
        return "审批任务与回执的材料快照指纹不一致，未执行。"
    if receipt.channel != "simulated":
        return "只允许写入本地模拟回执（channel=simulated）。"
    return ""


def _submit_status_error(status: ApplicationStatus) -> str:
    if status is ApplicationStatus.DRAFT and ApplicationStatus.SUBMITTED in ALLOWED_TRANSITIONS.get(
        status, frozenset()
    ):
        return ""
    return f"投递记录当前状态为 {status.value}，只有 draft 可以提交。"


class MemoryApprovalStore:
    """与 I2 memory 业务服务共用同一份 ``MemoryDatabase`` 的正式审批仓储。"""

    def __init__(self, database: MemoryDatabase) -> None:
        self._db = database

    def create_task(
        self,
        *,
        application_id: str,
        material_id: str,
        action: str,
        at: datetime,
        task_id: str | None = None,
    ) -> ApprovalTaskRecord:
        at_utc = to_utc(at)
        with self._db.lock:
            application = self._db.applications.get(application_id)
            if application is None or application.user_id != "local":
                raise ApprovalTaskValidationError(
                    f"投递记录 {application_id} 不存在，无法发起审批。"
                )
            application_state = application_state_from_application(application)
            material = self._db.materials.get(material_id)
            error = material_selection_error(application_state, material, action)
            if error:
                raise ApprovalTaskValidationError(error)
            task_id = task_id or str(uuid4())
            if task_id in self._db.application_approval_tasks:
                raise ApprovalTaskValidationError(f"审批任务 {task_id} 已存在。")
            task = ApprovalTask(
                task_id=task_id,
                application_id=application_id,
                material_id=material_id,
                material_version=material.revision,
                material_fingerprint=confirmed_material_fingerprint(material.confirmed),
                action=action,
            )
            record = ApprovalTaskRecord(task=task, created_at=at_utc)
            self._db.application_approval_tasks[task_id] = record.model_copy(deep=True)
            return record

    def get_task(self, task_id: str) -> ApprovalTask | None:
        with self._db.lock:
            record = self._db.application_approval_tasks.get(task_id)
            return record.task.model_copy(deep=True) if record is not None else None

    def get_task_record(self, task_id: str) -> ApprovalTaskRecord | None:
        with self._db.lock:
            record = self._db.application_approval_tasks.get(task_id)
            return record.model_copy(deep=True) if record is not None else None

    def list_task_records(
        self, *, application_id: str | None = None, limit: int = 50
    ) -> list[ApprovalTaskRecord]:
        _validate_limit(limit)
        with self._db.lock:
            records = list(self._db.application_approval_tasks.values())
        if application_id is not None:
            records = [item for item in records if item.task.application_id == application_id]
        records.sort(key=lambda item: (item.created_at, item.task.task_id), reverse=True)
        return [item.model_copy(deep=True) for item in records[:limit]]

    def claim_decision(
        self, *, task_id: str, decision: ApprovalDecision, at: datetime
    ) -> tuple[ApprovalTaskRecord, bool]:
        if not isinstance(decision, ApprovalDecision):
            raise ValueError("decision 必须是 ApprovalDecision 枚举成员")
        at_utc = to_utc(at)
        with self._db.lock:
            record = self._db.application_approval_tasks.get(task_id)
            if record is None:
                raise ApprovalTaskNotFoundError(f"审批任务 {task_id} 不存在。")
            if record.decision is not None:
                return record.model_copy(deep=True), False
            updated = record.model_copy(update={"decision": decision, "decided_at": at_utc})
            self._db.application_approval_tasks[task_id] = updated.model_copy(deep=True)
            return updated, True

    def get_application(self, application_id: str) -> ApplicationState | None:
        with self._db.lock:
            application = self._db.applications.get(application_id)
            if application is None or application.user_id != "local":
                return None
            return application_state_from_application(application)

    def get_material(self, material_id: str) -> StoredMaterial | None:
        with self._db.lock:
            material = self._db.materials.get(material_id)
            return material.model_copy(deep=True) if material is not None else None

    def get_receipt(self, task_id: str) -> SimulatedReceipt | None:
        with self._db.lock:
            receipt = self._db.application_approval_receipts.get(task_id)
            return receipt.model_copy(deep=True) if receipt is not None else None

    def save_receipt(self, receipt: SimulatedReceipt) -> SimulatedReceipt:
        """内存原子提交：同一把 MemoryDatabase 锁内校验并完成状态/事件/回执。"""
        submitted_at = to_utc(receipt.submitted_at)
        with self._db.lock:
            existing = self._db.application_approval_receipts.get(receipt.task_id)
            if existing is not None:
                return existing.model_copy(deep=True)
            record = self._db.application_approval_tasks.get(receipt.task_id)
            if record is None:
                raise ApprovalExecutionRejected(
                    f"审批任务 {receipt.task_id} 不存在，未执行模拟投递。"
                )
            task = record.task
            task_error = _receipt_task_error(record, receipt)
            if task_error:
                raise ApprovalExecutionRejected(task_error)
            application = self._db.applications.get(receipt.application_id)
            if application is None or application.user_id != "local":
                raise ApprovalExecutionRejected("投递记录不存在，未执行模拟投递。")
            application_state = application_state_from_application(application)
            material = self._db.materials.get(receipt.material_id)
            binding_error = material_binding_error(task, application_state, material)
            if binding_error:
                raise ApprovalExecutionRejected(binding_error)
            status_error = _submit_status_error(application.status)
            if status_error:
                raise ApprovalExecutionRejected(status_error)
            event = ApplicationStatusEvent(
                application_id=receipt.application_id,
                from_status=application.status,
                to_status=ApplicationStatus.SUBMITTED,
                reason=approval_event_reason(task.task_id),
                occurred_at=submitted_at,
            )
            updated_application = Application.model_validate(
                {
                    **application.model_dump(),
                    "status": ApplicationStatus.SUBMITTED,
                    "updated_at": submitted_at,
                }
            )
            saved = SimulatedReceipt.model_validate(
                {**receipt.model_dump(), "submitted_at": submitted_at, "channel": "simulated"}
            )
            events_before = len(self._db.status_events.get(receipt.application_id, []))
            try:
                self._db.applications[receipt.application_id] = updated_application.model_copy(
                    deep=True
                )
                self._db.status_events[receipt.application_id].append(event.model_copy(deep=True))
                self._db.application_approval_receipts[receipt.task_id] = saved.model_copy(
                    deep=True
                )
            except Exception:
                self._db.applications[receipt.application_id] = application
                events = self._db.status_events.get(receipt.application_id)
                if events is not None:
                    del events[events_before:]
                self._db.application_approval_receipts.pop(receipt.task_id, None)
                raise
            return saved.model_copy(deep=True)


class MySQLApprovalStore:
    """正式 MySQL 审批仓储：每次操作一个 A2 MySQLDatabase 事务。"""

    def __init__(self, database: MySQLDatabase) -> None:
        self._db = database

    def create_task(
        self,
        *,
        application_id: str,
        material_id: str,
        action: str,
        at: datetime,
        task_id: str | None = None,
    ) -> ApprovalTaskRecord:
        at_utc = to_utc(at)
        task_id = task_id or str(uuid4())
        with self._db.transaction() as cursor:
            cursor.execute(
                "SELECT application_id, user_id, job_source, job_source_job_id, status "
                "FROM applications WHERE application_id = %s FOR UPDATE",
                (application_id,),
            )
            application_row = cursor.fetchone()
            if application_row is None or application_row["user_id"] != "local":
                raise ApprovalTaskValidationError(
                    f"投递记录 {application_id} 不存在，无法发起审批。"
                )
            application_state = _application_state_from_row(application_row)
            cursor.execute(
                f"SELECT {_MATERIAL_COLUMNS} FROM materials "
                "WHERE material_id = %s FOR UPDATE",
                (material_id,),
            )
            material_row = cursor.fetchone()
            material = (
                _row_to_stored_material(material_row) if material_row is not None else None
            )
            error = material_selection_error(application_state, material, action)
            if error:
                raise ApprovalTaskValidationError(error)
            fingerprint = confirmed_material_fingerprint(material.confirmed)
            cursor.execute(
                "INSERT INTO application_approval_tasks "
                "(task_id, application_id, material_id, material_version, "
                "material_fingerprint, action, decision, decided_at, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, NULL, NULL, %s)",
                (
                    task_id,
                    application_id,
                    material_id,
                    material.revision,
                    fingerprint,
                    action,
                    _db_time(at_utc),
                ),
            )
        return ApprovalTaskRecord(
            task=ApprovalTask(
                task_id=task_id,
                application_id=application_id,
                material_id=material_id,
                material_version=material.revision,
                material_fingerprint=fingerprint,
                action=action,
            ),
            created_at=at_utc,
        )

    def get_task(self, task_id: str) -> ApprovalTask | None:
        record = self.get_task_record(task_id)
        return record.task if record is not None else None

    def get_task_record(self, task_id: str) -> ApprovalTaskRecord | None:
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_TASK_COLUMNS} FROM application_approval_tasks WHERE task_id = %s",
                (task_id,),
            )
            row = cursor.fetchone()
            return _task_record_from_row(row) if row is not None else None

    def list_task_records(
        self, *, application_id: str | None = None, limit: int = 50
    ) -> list[ApprovalTaskRecord]:
        _validate_limit(limit)
        sql = f"SELECT {_TASK_COLUMNS} FROM application_approval_tasks"
        params: list[object] = []
        if application_id is not None:
            sql += " WHERE application_id = %s"
            params.append(application_id)
        sql += " ORDER BY created_at DESC, task_id ASC LIMIT %s"
        params.append(limit)
        with self._db.transaction() as cursor:
            cursor.execute(sql, params)
            return [_task_record_from_row(row) for row in cursor.fetchall()]

    def claim_decision(
        self, *, task_id: str, decision: ApprovalDecision, at: datetime
    ) -> tuple[ApprovalTaskRecord, bool]:
        if not isinstance(decision, ApprovalDecision):
            raise ValueError("decision 必须是 ApprovalDecision 枚举成员")
        at_utc = to_utc(at)
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_TASK_COLUMNS} FROM application_approval_tasks "
                "WHERE task_id = %s FOR UPDATE",
                (task_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise ApprovalTaskNotFoundError(f"审批任务 {task_id} 不存在。")
            record = _task_record_from_row(row)
            if record.decision is not None:
                return record, False
            cursor.execute(
                "UPDATE application_approval_tasks SET decision = %s, decided_at = %s "
                "WHERE task_id = %s AND decision IS NULL",
                (decision.value, _db_time(at_utc), task_id),
            )
            if cursor.rowcount != 1:
                raise ApprovalTaskValidationError("审批决定已被并发更新，请刷新后重试。")
            return (
                record.model_copy(update={"decision": decision, "decided_at": at_utc}),
                True,
            )

    def get_application(self, application_id: str) -> ApplicationState | None:
        with self._db.transaction() as cursor:
            cursor.execute(
                "SELECT application_id, user_id, job_source, job_source_job_id, status "
                "FROM applications WHERE application_id = %s",
                (application_id,),
            )
            row = cursor.fetchone()
            if row is None or row["user_id"] != "local":
                return None
            return _application_state_from_row(row)

    def get_material(self, material_id: str) -> StoredMaterial | None:
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_MATERIAL_COLUMNS} FROM materials WHERE material_id = %s",
                (material_id,),
            )
            row = cursor.fetchone()
            return _row_to_stored_material(row) if row is not None else None

    def get_receipt(self, task_id: str) -> SimulatedReceipt | None:
        with self._db.transaction() as cursor:
            cursor.execute(
                f"SELECT {_RECEIPT_COLUMNS} FROM application_approval_receipts "
                "WHERE task_id = %s",
                (task_id,),
            )
            row = cursor.fetchone()
            return _receipt_from_row(row) if row is not None else None

    def save_receipt(self, receipt: SimulatedReceipt) -> SimulatedReceipt:
        """一个 MySQL 事务内锁定任务/投递/材料，校验后推进状态、写事件与唯一回执。"""
        submitted_at = to_utc(receipt.submitted_at)
        with self._db.transaction() as cursor:
            # 先锁任务行，所有同任务操作串行；拿到锁后再查回执以正确处理检查点落后。
            cursor.execute(
                f"SELECT {_TASK_COLUMNS} FROM application_approval_tasks "
                "WHERE task_id = %s FOR UPDATE",
                (receipt.task_id,),
            )
            task_row = cursor.fetchone()
            if task_row is None:
                raise ApprovalExecutionRejected(
                    f"审批任务 {receipt.task_id} 不存在，未执行模拟投递。"
                )
            cursor.execute(
                f"SELECT {_RECEIPT_COLUMNS} FROM application_approval_receipts "
                "WHERE task_id = %s",
                (receipt.task_id,),
            )
            receipt_row = cursor.fetchone()
            if receipt_row is not None:
                return _receipt_from_row(receipt_row)
            record = _task_record_from_row(task_row)
            task = record.task
            task_error = _receipt_task_error(record, receipt)
            if task_error:
                raise ApprovalExecutionRejected(task_error)
            cursor.execute(
                "SELECT application_id, user_id, job_source, job_source_job_id, status "
                "FROM applications WHERE application_id = %s FOR UPDATE",
                (receipt.application_id,),
            )
            application_row = cursor.fetchone()
            if application_row is None or application_row["user_id"] != "local":
                raise ApprovalExecutionRejected("投递记录不存在，未执行模拟投递。")
            application_state = _application_state_from_row(application_row)
            cursor.execute(
                f"SELECT {_MATERIAL_COLUMNS} FROM materials "
                "WHERE material_id = %s FOR UPDATE",
                (receipt.material_id,),
            )
            material_row = cursor.fetchone()
            material = (
                _row_to_stored_material(material_row) if material_row is not None else None
            )
            binding_error = material_binding_error(task, application_state, material)
            if binding_error:
                raise ApprovalExecutionRejected(binding_error)
            try:
                current_status = ApplicationStatus(application_row["status"])
            except ValueError:
                raise ApprovalExecutionRejected("投递记录状态无法识别，未执行模拟投递。") from None
            status_error = _submit_status_error(current_status)
            if status_error:
                raise ApprovalExecutionRejected(status_error)
            event = ApplicationStatusEvent(
                application_id=receipt.application_id,
                from_status=current_status,
                to_status=ApplicationStatus.SUBMITTED,
                reason=approval_event_reason(task.task_id),
                occurred_at=submitted_at,
            )
            saved = SimulatedReceipt.model_validate(
                {**receipt.model_dump(), "submitted_at": submitted_at, "channel": "simulated"}
            )
            cursor.execute(
                "UPDATE applications SET status = %s, updated_at = %s "
                "WHERE application_id = %s AND status = %s",
                (
                    ApplicationStatus.SUBMITTED.value,
                    _db_time(submitted_at),
                    receipt.application_id,
                    current_status.value,
                ),
            )
            if cursor.rowcount != 1:
                raise ApprovalExecutionRejected("投递记录状态已变化，模拟投递未执行。")
            cursor.execute(
                "INSERT INTO application_status_events "
                "(application_id, from_status, to_status, reason, occurred_at) "
                "VALUES (%s, %s, %s, %s, %s)",
                (
                    event.application_id,
                    event.from_status.value,
                    event.to_status.value,
                    event.reason,
                    _db_time(event.occurred_at),
                ),
            )
            self._insert_receipt(cursor, saved)
            return saved

    @staticmethod
    def _insert_receipt(cursor, receipt: SimulatedReceipt) -> None:
        """唯一回执写入点；测试可只在此处注入失败来验证整笔事务回滚。"""
        cursor.execute(
            "INSERT INTO application_approval_receipts "
            "(task_id, application_id, material_id, material_version, "
            "material_fingerprint, channel, submitted_at, message) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                receipt.task_id,
                receipt.application_id,
                receipt.material_id,
                receipt.material_version,
                receipt.material_fingerprint,
                receipt.channel,
                _db_time(receipt.submitted_at),
                receipt.message,
            ),
        )


__all__ = ["MemoryApprovalStore", "MySQLApprovalStore"]
