"""审批图的业务节点。

一张图只做一件事：把"用户确认过的投递动作"落到本地模拟回执上。节点按职责分成
三段，**副作用只允许出现在最后一段**：

1. ``prepare`` —— 读取任务与投递记录，产出待确认信息。无副作用。
2. ``await_decision`` —— ``interrupt()`` 暂停，等应用层把真实决定送回来。无副作用。
3. ``validate`` —— 恢复后重新核对任务、投递记录与材料版本。无副作用。
4. ``execute`` —— 写一条模拟回执。**唯一有副作用的节点。**

**为什么 ``await_decision`` 里不能有副作用**：LangGraph 恢复中断时会从该节点开头
重新执行（这一点已用探针实测确认：``interrupt`` 之前的语句会跑两次）。如果在那里
写库、发信或推进状态，每次恢复都会重复一次。因此它只做一件事 —— 把
``interrupt()`` 的返回值记进状态。

**为什么校验单独成一个节点**：用户可能在"看到确认界面"和"点确认"之间改了简历、
换了材料版本，或者任务被别处取消。恢复后必须重新读一遍当前状态，而不是信任暂停
那一刻的快照。
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from langgraph.types import interrupt

from career.db.models import StoredMaterial
from career.workflows.binding import material_binding_error
from career.workflows.errors import ApprovalExecutionRejected
from career.workflows.state import (
    DRAFT_STATUS,
    SUBMIT_APPLICATION_ACTION,
    ApprovalDecision,
    ApprovalRequest,
    ApplicationState,
    ApprovalTask,
    SimulatedReceipt,
)


class ApprovalTaskSource(Protocol):
    """审批任务来源。A2 合并后由 Repository 实现，本阶段用内存替身。"""

    def get_task(self, task_id: str) -> ApprovalTask | None: ...


class ApplicationStore(Protocol):
    """投递记录读取端。对应契约 §5.5 ``ApplicationRepository.get`` 的最小只读部分。"""

    def get(self, application_id: str) -> ApplicationState | None: ...


class ReceiptStore(Protocol):
    """模拟回执的写入端。

    ``save`` 的约定：**同一 ``task_id`` 已存在回执时返回既有那条，不覆盖。**
    真实实现用唯一键 + 事务做到这一点；内存实现用"先查再写"近似。
    这不是并发事务级幂等，详见 ``MemoryReceiptStore`` 的说明。
    """

    def save(self, receipt: SimulatedReceipt) -> SimulatedReceipt: ...

    def get(self, task_id: str) -> SimulatedReceipt | None: ...


class ApprovalMaterialSource(Protocol):
    """正式审批绑定的材料读取端；按 material_id 取当前服务端材料记录。"""

    def get(self, material_id: str) -> StoredMaterial | None: ...


@dataclass(frozen=True)
class WorkflowStores:
    """三个协作对象打成一包，避免每个节点都传三个参数。"""

    tasks: ApprovalTaskSource
    applications: ApplicationStore
    receipts: ReceiptStore
    materials: ApprovalMaterialSource | None = None


def _now() -> datetime:
    """回执时间。单独抽成函数，测试可以替换它避免时间抖动。"""
    return datetime.now(timezone.utc)


class ApprovalNodes:
    """审批图的四个节点。

    做成类而不是四个游离函数，是因为它们都要用同一组 stores 与时钟；这样调用方
    只需注入一次，节点签名保持 ``(state) -> dict`` 的 LangGraph 约定。
    """

    def __init__(self, stores: WorkflowStores, *, clock=_now):
        self._stores = stores
        self._clock = clock

    # ---- 1. 准备 ------------------------------------------------------

    def prepare(self, state: dict) -> dict:
        """读取任务与投递记录，组装待确认信息。

        这里**不**判断"能不能执行"，那是 ``validate`` 的职责：暂停前只做展示，
        真正的把关放在恢复之后，因为暂停期间业务事实可能已经变了。

        任务或投递记录在启动时就不存在时，写 ``validation_error`` 并直接走校验
        分支（不暂停），由校验节点给出明确的 invalid 结局 —— 不能挂在一个永远
        不该到来的确认上。
        """
        task_id = state["task_id"]
        task = self._stores.tasks.get_task(task_id)
        if task is None:
            return {
                "validation_error": f"任务 {task_id} 不存在或已被删除，无法进入审批。",
                "attempt": state.get("attempt", 0) + 1,
            }

        application = self._stores.applications.get(task.application_id)
        if application is None:
            return {
                "validation_error": (
                    f"投递记录 {task.application_id} 不存在，无法进入审批。"
                ),
                "attempt": state.get("attempt", 0) + 1,
            }

        return {
            "application_id": task.application_id,
            "material_version": task.material_version,
            "material_id": task.material_id,
            "material_fingerprint": task.material_fingerprint,
            "action": task.action,
            "attempt": state.get("attempt", 0) + 1,
            "validation_error": "",
        }

    # ---- 2. 等待人工确认 ----------------------------------------------

    def await_decision(self, state: dict) -> dict:
        """``interrupt()`` 暂停，等应用层送决定回来。

        **本节点会在恢复时整体重跑**，所以这里只能读状态、不能写任何外部系统。
        把决定记进状态这一步本身是幂等的（同一个值覆盖同一个键），重复执行无害。

        返回值只认 ``ApprovalDecision`` 的两个字符串。其他任何东西 —— ``True``、
        ``{"approved": True}``、模型编造的 ``"approved=true"`` —— 一律记成
        ``REJECTED``：宁可让用户重来一次，也不能让一个含义不明的值变成"已批准"。

        走到这里时 ``prepare`` 已经成功，所以待确认信息里的字段都是有效的。
        """
        request = ApprovalRequest(
            task_id=state["task_id"],
            application_id=state["application_id"],
            material_version=state["material_version"],
            material_id=state.get("material_id", ""),
            material_fingerprint=state.get("material_fingerprint", ""),
            action=state["action"],
            message=(
                "即将以模拟方式提交该投递（不会触达真实平台）。"
                "请确认任务与材料版本无误后选择批准或拒绝。"
            ),
        )
        raw = interrupt(request.model_dump())
        return {"decision": _normalize_decision(raw)}

    # ---- 3. 批准后校验 -------------------------------------------------

    def validate(self, state: dict) -> dict:
        """恢复后重新核对：任务仍在、记录仍在、材料版本没变、状态仍是草稿。

        任一不满足就把 ``validation_error`` 写进状态，``execute`` 便不会运行。
        这里用的是**当前**读取到的事实，不是暂停那一刻的快照。

        只有"用户批准过"才会走到这里（拒绝的边直接结束），因此本节点不需要再判
        决定值。
        """
        task_id = state["task_id"]
        task = self._stores.tasks.get_task(task_id)
        if task is None:
            return {"validation_error": f"任务 {task_id} 在等待期间已被删除。"}

        application = self._stores.applications.get(task.application_id)
        if application is None:
            return {
                "validation_error": (
                    f"投递记录 {task.application_id} 在等待期间已被删除。"
                ),
            }

        if task.application_id != state["application_id"]:
            return {
                "validation_error": "任务指向的投递记录与审批时不一致，已中止。",
            }

        material_error = self._material_binding_check(state, task, application)
        if material_error:
            return {"validation_error": material_error}

        # 动作一致性：审批时确认的动作必须仍是任务当前要求的动作。
        # 用户在等待期间把任务改成别的动作时，原来那次批准不能顺延到新动作上。
        if task.action != state["action"]:
            return {
                "validation_error": (
                    f"任务动作已从 {state['action']} 变为 {task.action}，"
                    "审批时确认的动作已失效，请重新发起审批。"
                ),
            }

        # 本轮只支持模拟投递。其他动作没有对应的执行器，不能按投递处理。
        if state["action"] != SUBMIT_APPLICATION_ACTION:
            return {
                "validation_error": (
                    f"动作 {state['action']} 不在本阶段支持范围内；"
                    f"目前只支持 {SUBMIT_APPLICATION_ACTION}（模拟投递）。"
                ),
            }

        if application.status != DRAFT_STATUS:
            return {
                "validation_error": (
                    f"投递记录当前状态为 {application.status}，只有 draft 可以提交。"
                ),
            }

        return {}

    # ---- 4. 模拟执行 ---------------------------------------------------

    def execute(self, state: dict) -> dict:
        """写一条模拟回执。**整张图唯一有副作用的节点。**

        **本节点会在恢复时重跑，因此不能假定 ``validate`` 的结论仍然有效。**
        进程中断后用 ``invoke(None)`` 续跑时，LangGraph 只会重跑待执行节点
        （实测确认：``validate`` 不会再跑一遍）。所以这里必须自己重新核对业务
        事实 —— 否则"暂停时材料是版本 3，恢复时已变成版本 4"就会被漏掉。

        三道门，按顺序：

        1. **已有回执就复用**：回执已写入但检查点没推进时（进程在执行后、保存前
           被杀），恢复会再进本节点。直接返回原回执，不新增、不刷新时间。
        2. **重新核对业务事实**：任务与投递记录都重新读，比对材料版本、动作与
           ``draft`` 状态。不通过就写 ``validation_error`` 并且**不写回执**。
        3. 都通过才写回执。

        注意幂等只做到**首次保存后复用**，**不是并发事务级幂等**：两个进程同时进入
        本节点时，两边都可能读到"还没有回执"，然后各写一次。真正的幂等需要唯一
        动作键 + 数据库唯一约束 + 事务，属 L4-C。
        """
        # 1. 回执已存在 → 复用，不再核对也不再写。
        existing = self._stores.receipts.get(state["task_id"])
        if existing is not None:
            return {
                "receipt": existing.model_dump(mode="json"),
                "executed_at": existing.submitted_at.isoformat(),
            }

        # 2. 重新核对业务事实（恢复时 validate 不会重跑）。
        stale_reason = self._revalidate(state)
        if stale_reason:
            return {"validation_error": stale_reason}

        # 3. 写回执。存储的 save 遇到已有记录会返回旧的，所以这里用返回值更新状态。
        receipt = SimulatedReceipt(
            task_id=state["task_id"],
            application_id=state["application_id"],
            material_version=state["material_version"],
            material_id=state.get("material_id", ""),
            material_fingerprint=state.get("material_fingerprint", ""),
            submitted_at=self._clock(),
            message=(
                f"已以模拟方式提交投递记录 {state['application_id']}"
                + (
                    f"（材料 {state['material_id']}，版本 {state['material_version']}）"
                    if state.get("material_id")
                    else f"（材料版本 {state['material_version']}）"
                )
                + "。本阶段不触达真实平台。"
            ),
        )
        try:
            saved = self._stores.receipts.save(receipt)
        except ApprovalExecutionRejected as exc:
            return {"validation_error": exc.reason}
        return {
            "receipt": saved.model_dump(mode="json"),
            "executed_at": saved.submitted_at.isoformat(),
        }

    def _revalidate(self, state: dict) -> str:
        """执行前重新核对业务事实，返回失效原因（空字符串表示通过）。

        与 ``validate`` 的区别：``validate`` 在审批刚批准时跑一次，本方法在**每次
        真正执行前**跑。恢复流程不会重跑 ``validate``，所以这里是最后一道防线。

        核对项必须覆盖执行真正依赖的全部事实，缺一项就可能按过期或错误的依据执行：

        1. 状态里确实保存了 ``approved`` 决定 —— 没有批准就没有执行意图；
        2. 任务仍然存在，且 ``task_id`` 与状态一致；
        3. **任务的 ``application_id`` 与状态一致** —— 任务在中断期间被改绑到别的
           投递记录时，原来那次批准不能顺延过去；
        4. 投递记录仍然存在；
        5. 投递记录与任务的材料版本都等于审批时的版本；
        6. 任务当前动作等于审批时的动作；
        7. 动作是本阶段支持的类型；
        8. 投递记录仍是 ``draft``。
        """
        # 1. 必须有已保存的批准。恢复路径可能在没有批准的情况下被误调用。
        if state.get("decision") != ApprovalDecision.APPROVED.value:
            return "状态中没有已保存的批准决定，未执行。"

        # 2. 任务身份。
        task = self._stores.tasks.get_task(state["task_id"])
        if task is None:
            return f"任务 {state['task_id']} 在执行前已被删除。"
        if task.task_id != state["task_id"]:
            return "任务身份与状态不一致，未执行。"

        # 3. 关联的投递记录身份：中断期间被改绑则批准失效。
        if task.application_id != state["application_id"]:
            return (
                f"任务关联的投递记录已从 {state['application_id']} 变为 "
                f"{task.application_id}，批准时的目标已改变，未执行。"
            )

        # 4. 投递记录身份与存在性。
        application = self._stores.applications.get(state["application_id"])
        if application is None:
            return f"投递记录 {state['application_id']} 在执行前已被删除。"
        if application.application_id != state["application_id"]:
            return "投递记录身份与状态不一致，未执行。"

        # 5. 材料：旧演示任务仅比版本；正式任务必须比 material_id、版本、确认指纹。
        material_error = self._material_binding_check(state, task, application)
        if material_error:
            return material_error

        # 6. 动作一致性。
        if task.action != state["action"]:
            return f"任务动作已从 {state['action']} 变为 {task.action}，未执行。"

        # 7. 动作类型必须是本阶段支持的那一种。
        if state["action"] != SUBMIT_APPLICATION_ACTION:
            return (
                f"动作 {state['action']} 不在本阶段支持范围内，未执行。"
            )

        # 8. 业务状态。
        if application.status != DRAFT_STATUS:
            return (
                f"投递记录当前状态为 {application.status}，只有 draft 可以提交。"
            )

        return ""


    def _material_binding_check(self, state: dict, task: ApprovalTask, application: ApplicationState) -> str:
        """同时兼容旧演示任务（只有版本）与正式材料绑定任务（ID+版本+指纹）。"""
        material_bound = bool(
            task.material_id
            or task.material_fingerprint
            or state.get("material_id")
            or state.get("material_fingerprint")
        )
        if not material_bound:
            if (
                application.material_version is not None
                and application.material_version != state["material_version"]
            ):
                return (
                    f"材料版本已从 {state['material_version']} 变为 "
                    f"{application.material_version}，审批时确认的内容已失效，"
                    "请重新发起审批。"
                )
            if task.material_version != state["material_version"]:
                return (
                    f"任务的材料版本已从 {state['material_version']} 变为 "
                    f"{task.material_version}，审批已过期。"
                )
            return ""

        if task.material_id != state.get("material_id", ""):
            return "任务的材料标识与审批时不一致，旧审批已失效。"
        if task.material_fingerprint != state.get("material_fingerprint", ""):
            return "任务的材料确认快照指纹与审批时不一致，旧审批已失效。"
        if task.material_version != state["material_version"]:
            return (
                f"任务的材料版本已从 {state['material_version']} 变为 "
                f"{task.material_version}，审批已过期。"
            )
        if self._stores.materials is None:
            return "材料来源未注入，无法核对审批材料，旧审批已失效。"
        material = self._stores.materials.get(task.material_id)
        return material_binding_error(task, application, material)


def _normalize_decision(raw) -> str:
    """把 ``Command(resume=...)`` 的原始值收敛成两个合法决定之一。

    只接受与 ``ApprovalDecision.APPROVED.value`` **完全相等**的字符串。其余一切
    都算拒绝，包括：

    - 布尔 ``True`` —— 布尔无法证明"某个真人在界面上点了批准"；
    - ``{"approved": True}`` 之类的 dict —— 同上，且它可能来自模型输出；
    - ``"APPROVED"``、``" approved "`` 等变体 —— 不做大小写或空白容错，
      免得"看起来像批准"的输入被当成批准。

    宁可让用户重来一次，也不能让一个含义不明的值变成"已批准"。
    """
    if isinstance(raw, str) and raw == ApprovalDecision.APPROVED.value:
        return ApprovalDecision.APPROVED.value
    return ApprovalDecision.REJECTED.value
