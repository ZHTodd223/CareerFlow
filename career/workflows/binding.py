"""正式审批任务与 A2/I2 业务数据的共用核对规则。

节点、内存仓储和 MySQL 仓储都调用这里的纯函数，避免三处对"材料是否仍属于
该投递、是否已人工确认、快照指纹是否一致"写出不同判断。
"""
from __future__ import annotations

from career.db.models import Application, ApplicationStatus, StoredMaterial
from career.workflows.fingerprint import confirmed_material_fingerprint
from career.workflows.state import (
    SUBMIT_APPLICATION_ACTION,
    ApplicationState,
    ApprovalTask,
)


def application_state_from_application(application: Application) -> ApplicationState:
    return ApplicationState(
        application_id=application.application_id,
        status=application.status.value,
        material_version=None,
        job_identity=application.job.identity,
    )


def material_selection_error(
    application: ApplicationState,
    material: StoredMaterial | None,
    action: str,
) -> str:
    """发起正式审批时校验任务选择；空字符串表示通过。"""
    if application.status != ApplicationStatus.DRAFT.value:
        return (
            f"投递记录当前状态为 {application.status}，只有 draft 可以发起模拟投递审批。"
        )
    if action != SUBMIT_APPLICATION_ACTION:
        return (
            f"当前只支持模拟投递动作 {SUBMIT_APPLICATION_ACTION}，不支持 {action}。"
        )
    if material is None:
        return "所选材料不存在，无法发起模拟投递审批。"
    if material.application_id != application.application_id:
        return "所选材料不属于当前投递记录，不能发起正式模拟投递审批。"
    if application.job_identity and material.job_identity != application.job_identity:
        return "所选材料的岗位身份与当前投递记录不一致，不能发起正式模拟投递审批。"
    if material.confirmed is None:
        return "所选材料尚未经人工确认，不能发起正式模拟投递审批。"
    return ""


def material_binding_error(
    task: ApprovalTask,
    application: ApplicationState,
    material: StoredMaterial | None,
) -> str:
    """核对审批任务绑定的材料在当前业务数据中是否仍然有效。"""
    if not task.material_id and not task.material_fingerprint:
        return ""
    if not task.material_id or not task.material_fingerprint:
        return "审批任务缺少完整的材料绑定信息（material_id 与指纹），旧审批已失效。"
    if material is None:
        return (
            f"审批绑定的材料 {task.material_id} 不存在或已被删除，旧审批已失效。"
        )
    if material.application_id != task.application_id:
        return "审批绑定的材料不再属于该投递记录，旧审批已失效。"
    if application.job_identity and material.job_identity != application.job_identity:
        return "审批绑定的材料岗位身份与投递记录不一致，旧审批已失效。"
    if material.confirmed is None:
        return "审批绑定的材料已取消确认或没有确认快照，旧审批已失效，请重新确认材料。"
    if material.revision != task.material_version:
        return (
            f"材料版本已从 {task.material_version} 变为 {material.revision}，"
            "审批时确认的内容已失效，请重新发起审批。"
        )
    if confirmed_material_fingerprint(material.confirmed) != task.material_fingerprint:
        return (
            "审批绑定的材料确认快照内容已变化（不是审批时确认的指纹），"
            "旧审批已失效，请重新发起审批。"
        )
    return ""


def approval_event_reason(task_id: str) -> str:
    return f"本地模拟投递审批通过（task_id={task_id}）"


__all__ = [
    "application_state_from_application",
    "approval_event_reason",
    "material_binding_error",
    "material_selection_error",
]
