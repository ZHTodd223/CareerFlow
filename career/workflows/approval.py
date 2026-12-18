"""审批工作流的调用入口。

应用层（Streamlit 页面、FastAPI 路由、命令行演示）只跟这个类打交道，不直接操作
图的内部状态。三类操作：

- ``start(task_id)`` —— 启动一个任务，走到 ``interrupt()`` 就停下，返回待确认信息。
- ``decide(task_id, ApprovalDecision.APPROVED)`` —— 用原 thread_id 恢复，返回结果。
- ``inspect(task_id)`` —— 只看当前状态，不推进图。

**用户决定只能来自应用层**：``decide`` 的 ``decision`` 参数是 ``ApprovalDecision``
枚举，调用方必须真的收到用户的点击才能传 ``APPROVED``。工作流里没有任何"默认批准"
或"模型说可以就批准"的路径；``_normalize_decision`` 还会把任何非 ``"approved"``
的值（包括 ``True`` 与 dict）收敛成拒绝。

**thread_id 不等于聊天会话 ID**：一个审批任务一个 thread_id，由调用方按任务生成。
本类不提供"用会话 ID 当 thread_id"的便捷方法，就是为了避免这种混用。

**状态推进是有边界的**：``start`` 对已启动任务直接返回现有进度；``decide`` 只对
等待审批中的任务生效。这两条保证"已拒绝的任务不会被重新批准""已执行的任务不会
被重复授权"，而不仅仅是"看起来幂等"。
"""
from langgraph.types import Command

from career.workflows.errors import (
    WorkflowNotResumableError,
    WorkflowNotStartedError,
    WorkflowCheckpointAnomalyError,
)
from career.workflows.graph import build_approval_graph
from career.workflows.nodes import ApprovalNodes, WorkflowStores
from career.workflows.state import (
    ApprovalDecision,
    ApprovalRequest,
    RunStage,
    SimulatedReceipt,
    WorkflowOutcome,
    WorkflowRun,
)


class ApprovalWorkflow:
    """一条审批工作流的门面。

    ``checkpointer`` 省略时用 ``InMemorySaver``（进程内，退出即丢），适合离线测试
    与单进程演示；需要跨进程恢复时由调用方传入 ``sqlite_checkpointer()`` 产出的
    ``SqliteSaver``。图结构与状态不随检查点类型变化 —— 状态只存 JSON 友好值，
    换检查点不用改代码。
    """

    def __init__(self, stores: WorkflowStores, *, checkpointer=None, clock=None):
        kwargs = {} if clock is None else {"clock": clock}
        self._nodes = ApprovalNodes(stores, **kwargs)
        self._stores = stores
        self._graph = build_approval_graph(self._nodes, checkpointer=checkpointer)

    # ---- 配置 ----------------------------------------------------------

    @staticmethod
    def thread_config(task_id: str) -> dict:
        """把任务 ID 变成 LangGraph 的 thread 配置。

        集中在这里，是为了让"一个任务一个 thread"这条约束只有一个实现点；
        调用方不需要知道 ``configurable.thread_id`` 这种细节。
        """
        return {"configurable": {"thread_id": task_id}}

    # ---- 启动 ----------------------------------------------------------

    def start(self, task_id: str) -> WorkflowRun:
        """启动任务，走到等待审批或直接结束。

        **已启动过的任务直接返回现有进度，不重新开启审批。** 先 ``inspect`` 一次：
        如果这个 thread 已经有状态（等待审批、已执行、已拒绝、已失效），原样返回，
        不再调用图。

        为什么必须这样：重新 ``invoke`` 会让图从入口重跑 ``prepare`` 与
        ``await_decision``，把同一个任务重新推回等待审批 —— 已经批准执行过的任务
        会重新出现确认界面，已经拒绝的任务会重新挂起。实测确认过这个行为，因此
        在入口处拦住。

        只有真正"还没有任何状态"的任务才会启动。
        """
        existing = self.inspect(task_id)
        if existing.stage is not RunStage.NOT_STARTED:
            return existing

        config = self.thread_config(task_id)
        self._graph.invoke({"task_id": task_id}, config=config)
        return self.inspect(task_id)

    # ---- 恢复 ----------------------------------------------------------

    def decide(self, task_id: str, decision: ApprovalDecision) -> WorkflowRun:
        """把用户的真实决定送回图里，推进到结束。

        传 ``Command(resume=decision.value)``：只送字符串值，不送布尔或 dict，
        这样图里只需要一套判定逻辑。

        参数必须是 ``ApprovalDecision`` 枚举成员。传裸字符串或布尔会在这里被拒绝，
        而不是让 LangGraph 在内部因为非法 resume 值抛一个难以理解的错误 ——
        授权入口的输入类型应该由我们自己的代码把关。

        **只有处于等待审批状态的任务才能被决定**：

        - 未启动 → 抛 ``WorkflowNotStartedError``（没有可恢复的等待点）；
        - 已结束（执行 / 拒绝 / 失效）→ 返回既有结果，**不重新审批、不重新执行**。

        最后一条是关键：已拒绝的任务如果允许再 ``decide(APPROVED)``，等于绕过了
        "拒绝即结束"。已执行的任务如果允许再决定，等于允许对同一任务重复授权。
        """
        if not isinstance(decision, ApprovalDecision):
            raise ValueError(
                "decision 必须是 ApprovalDecision 枚举成员"
                "（ApprovalDecision.APPROVED 或 ApprovalDecision.REJECTED）。"
            )

        existing = self.inspect(task_id)
        if existing.stage is RunStage.NOT_STARTED:
            raise WorkflowNotStartedError(
                f"任务 {task_id} 尚未启动，没有待审批的等待点。请先调用 start()。"
            )
        if not existing.awaiting_approval:
            # 已经结束：原样返回既有结局。重复批准因此天然返回同一份回执。
            return existing

        config = self.thread_config(task_id)
        self._graph.invoke(Command(resume=decision.value), config=config)
        return self.inspect(task_id)

    def resume(self, task_id: str) -> WorkflowRun:
        """受控恢复一个"已批准但执行没跑完"的任务。

        **不要求用户再批准一次。** 这种任务在检查点里已经有 ``decision=approved``，
        只是执行节点没走完（进程被杀、节点抛异常、检查点没推进）。此时用
        ``invoke(None)`` 让图从待执行节点继续 —— LangGraph 会接着跑 ``next`` 里的
        节点，不会重新询问确认。

        两种会被恢复的情况：

        1. **执行中断**：已批准、没回执、``next`` 非空。
        2. **检查点落后**：回执已写入但检查点没保存成功，``next`` 仍指向 ``execute``。
           这种情况下 ``execute`` 会先看到已有回执并直接复用，因此恢复是安全的，
           而且能让检查点追上业务事实。

        拒绝的情况：

        - 未启动 → ``WorkflowNotStartedError``；
        - 仍在等待审批 → ``WorkflowNotResumableError``（应该走 ``decide``）；
        - 没有待执行节点 → ``WorkflowNotResumableError``（已经正常结束）。

        判断依据是 ``pending_nodes`` 而不是 ``stage``：检查点落后的任务在 ``inspect``
        里已经报 ``executed``（回执是业务事实，更权威），但它仍有待执行节点，
        需要一次恢复把检查点补上。

        业务事实由 ``execute`` 自己重新核对，所以这里不需要（也不应该）假定
        ``validate`` 的旧结论仍然有效。
        """
        existing = self.inspect(task_id)
        if existing.checkpoint_error:
            raise WorkflowCheckpointAnomalyError(existing.checkpoint_error)
        if existing.stage is RunStage.NOT_STARTED:
            raise WorkflowNotStartedError(
                f"任务 {task_id} 尚未启动，没有可恢复的执行点。"
            )
        if existing.stage is RunStage.AWAITING_APPROVAL:
            # 还在等用户决定，恢复执行是不对的 —— 应该先 decide()。
            raise WorkflowNotResumableError(
                f"任务 {task_id} 仍在等待审批，请先调用 decide() 给出批准或拒绝。"
            )
        if not existing.pending_nodes:
            # 图已经走到 END，没有待执行节点。
            raise WorkflowNotResumableError(
                f"任务 {task_id} 已结束（{existing.outcome}），没有待恢复的执行。"
            )

        config = self.thread_config(task_id)
        self._graph.invoke(None, config=config)
        return self.inspect(task_id)

    # ---- 只读 ----------------------------------------------------------

    def inspect(self, task_id: str) -> WorkflowRun:
        """读当前状态，不推进图。

        判定顺序（第三轮修正）。**两个原则**：

        - 回执是业务事实，比检查点权威 —— 检查点可能因为进程在执行后、保存前被杀
          而落后；
        - **没有明确证据时不下"用户拒绝"的结论**。``pending_nodes`` 非空不代表
          "用户已批准"，也可能是在审批之前就中断了。

        判定链（L4-C 审查整改：业务回执优先于任何检查点形态）：

        0. **已有业务回执** → 已执行（回执是业务事实）；检查点缺失/仍处旧等待态/
           其它异常只写 ``checkpoint_error``，不把结论降级为未启动/等待审批。
        1. **有 ``interrupts``** → 等待审批。
        2. **有 ``validation_error``** → 已失效。
        3. **``next`` 停在 ``await_decision``** → 审批前中断，**回到等待审批**。
           这种任务从没拿到过用户决定，不能当作已批准，也不能当作已拒绝 ——
           恢复它的正确方式是重新暂停，让用户确认。
        5. **``next`` 非空且状态里有 ``approved``** → 执行中断，可 ``resume()``。
        6. **``decision == rejected``** → 已拒绝（明确的拒绝决定）。
        7. **其余** → ``UNKNOWN``。图走到 ``END`` 却既没有回执、也没有明确的拒绝
           决定 —— 无法归因。**不伪装成拒绝**：那样会让调用方以为用户做过决定。
        """
        config = self.thread_config(task_id)
        snapshot = self._graph.get_state(config)
        values = snapshot.values or {}
        pending = tuple(snapshot.next or ())
        receipt = self._stores.receipts.get(task_id)
        if receipt is not None:
            return WorkflowRun(
                task_id=task_id,
                stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.EXECUTED,
                receipt=receipt,
                pending_nodes=pending,
                checkpoint_error=_receipt_checkpoint_error(
                    values, pending, snapshot.interrupts
                ),
            )

        if not values:
            return WorkflowRun(task_id=task_id, stage=RunStage.NOT_STARTED)

        decision = values.get("decision", "")

        if snapshot.interrupts:
            request = _read_request(snapshot.interrupts[0].value)
            return WorkflowRun(
                task_id=task_id,
                stage=RunStage.AWAITING_APPROVAL,
                outcome=WorkflowOutcome.AWAITING_APPROVAL,
                request=request,
                pending_nodes=pending,
            )

        invalid_reason = values.get("validation_error", "")
        if invalid_reason:
            return WorkflowRun(
                task_id=task_id,
                stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.INVALID,
                invalid_reason=invalid_reason,
                pending_nodes=pending,
            )

        if pending and _is_pre_approval(pending):
            # 停在等待节点：从没拿到用户决定。恢复方式是重新暂停，不是执行。
            request = _build_request(values)
            return WorkflowRun(
                task_id=task_id,
                stage=RunStage.AWAITING_APPROVAL,
                outcome=WorkflowOutcome.AWAITING_APPROVAL,
                request=request,
                pending_nodes=pending,
            )

        if pending and decision == ApprovalDecision.APPROVED.value:
            # 已批准、没回执、还有节点没跑 —— 执行中途停住了，可受控恢复。
            return WorkflowRun(
                task_id=task_id,
                stage=RunStage.RESUMABLE,
                outcome=WorkflowOutcome.INTERRUPTED,
                pending_nodes=pending,
            )

        if pending:
            # 有待执行节点，但既没批准也没停在等待节点：状态无法安全推进。
            return WorkflowRun(
                task_id=task_id,
                stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.UNKNOWN,
                invalid_reason=(
                    f"任务仍有待执行节点 {', '.join(pending)}，但没有可用的批准"
                    "决定，无法继续执行。"
                ),
                pending_nodes=pending,
            )

        if decision == ApprovalDecision.REJECTED.value:
            return WorkflowRun(
                task_id=task_id,
                stage=RunStage.FINISHED,
                outcome=WorkflowOutcome.REJECTED,
                pending_nodes=pending,
            )

        # 走到 END 却既没回执也没有明确的拒绝决定：无法归因，不伪装成拒绝。
        return WorkflowRun(
            task_id=task_id,
            stage=RunStage.FINISHED,
            outcome=WorkflowOutcome.UNKNOWN,
            invalid_reason=(
                "任务已结束，但既没有执行回执，也没有明确的拒绝决定，"
                "无法判断结束原因。"
            ),
            pending_nodes=pending,
        )


def _read_request(raw) -> ApprovalRequest:
    """把 ``interrupt()`` 的载荷还原成 ``ApprovalRequest``。

    载荷本来就是 ``ApprovalRequest.model_dump()``，这里只是反向还原，让调用方拿到
    有类型的对象而不是裸 dict。
    """
    if isinstance(raw, ApprovalRequest):
        return raw
    return ApprovalRequest(**raw)


def _receipt_checkpoint_error(values: dict, pending: tuple[str, ...], interrupts) -> str:
    """有业务回执时检查 LangGraph 检查点是否还能正常同步；无异常返回空串。"""
    if not values:
        return (
            "SQLite 检查点缺失：未找到该任务的 LangGraph 状态。"
            "MySQL 业务回执已提交并已执行，以业务回执为准；检查点无法同步。"
        )
    decision = values.get("decision", "")
    if interrupts or _is_pre_approval(pending):
        return (
            "SQLite 检查点仍停留在旧的人工审批等待状态。"
            "MySQL 业务回执已提交并已执行，以业务回执为准；"
            "该检查点不能按正常待执行节点同步。"
        )
    if values.get("validation_error"):
        return (
            "SQLite 检查点记录了失效错误，但 MySQL 业务回执已提交并已执行；"
            "以业务回执为准，检查点状态异常且无法同步。"
        )
    if pending:
        if decision == ApprovalDecision.APPROVED.value:
            return ""
        return (
            "SQLite 检查点仍有待执行节点，但没有已保存的批准决定。"
            "MySQL 业务回执已提交并已执行，以业务回执为准；检查点状态异常，无法同步。"
        )
    if values.get("receipt"):
        return ""
    if decision == ApprovalDecision.REJECTED.value:
        return (
            "SQLite 检查点记录为已拒绝，但 MySQL 业务回执已提交并已执行；"
            "以业务回执为准，检查点状态异常。"
        )
    return (
        "SQLite 检查点已结束，但没有与业务回执一致的成功状态；"
        "MySQL 业务回执已提交并已执行，以业务回执为准，检查点状态异常。"
    )


def _is_pre_approval(pending: tuple[str, ...]) -> bool:
    """待执行节点是否停在"还没拿到用户决定"的位置。

    ``await_decision`` 是唯一产生用户决定的节点。它出现在 ``next`` 里，说明图在
    等待确认之前就中断了（进程被杀、节点抛异常），用户从未做过决定。
    """
    return "await_decision" in pending


def _build_request(values: dict) -> ApprovalRequest | None:
    """用状态里已有的字段重建待确认信息。

    审批前中断的任务没有 ``interrupt`` 载荷可用，但状态里已经有任务与材料版本，
    足以重新展示确认界面。字段不全时返回 ``None``，调用方据此判断"无法重建"。
    """
    required = ("task_id", "application_id", "material_version", "action")
    if any(key not in values for key in required):
        return None
    return ApprovalRequest(
        task_id=values["task_id"],
        application_id=values["application_id"],
        material_version=values["material_version"],
        material_id=values.get("material_id", ""),
        material_fingerprint=values.get("material_fingerprint", ""),
        action=values["action"],
        message=(
            "上一次在等待确认前中断，尚未收到你的决定。"
            "即将以模拟方式提交该投递（不会触达真实平台）。"
        ),
    )
