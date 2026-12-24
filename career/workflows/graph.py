"""审批工作流的 StateGraph 装配。

图的结构（与 ``docs/ARCHITECTURE.md`` 的流程图一致）::

    START
      │
      ▼
    prepare ──────────────> END（任务或投递记录不存在，未暂停、未执行）
      │
      ▼
    await_decision            ← interrupt() 在此暂停，等应用层送决定
      │
      ├── rejected ────────> END（拒绝：不校验、不执行）
      │
      └── approved
            │
            ▼
         validate ─────────> END（材料版本过期 / 任务已变 / 状态非 draft）
            │
            ▼
         execute ──────────> END（写一条模拟回执）

三条约束在图结构上直接可见：

1. **拒绝没有任何通往 ``execute`` 的路径。** 拒绝边直接到 ``END``，不是"进 validate
   再由条件边拦住"——少一个可能出错的地方。
2. **``execute`` 只有一个入边，来自 ``validate``。** 想跳过校验就得改图，不是改参数。
3. **``interrupt()`` 只出现在 ``await_decision``**，且该节点里没有任何外部写操作。

**thread_id 与任务一一对应**：一个审批任务一个稳定的 thread_id，**不复用聊天会话
ID**。聊天会话可以有多轮对话和多个任务，用它当 thread_id 会让两个任务的检查点
互相覆盖。
"""
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from career.workflows.nodes import ApprovalNodes
from career.workflows.state import ApprovalDecision, ApprovalGraphState


def route_after_prepare(state: dict) -> str:
    """启动时任务或投递记录就不存在 → 不暂停，直接结束。"""
    return "abort" if state.get("validation_error") else "await"


def route_after_decision(state: dict) -> str:
    """只有严格的 ``"approved"`` 才走向校验分支。

    其余一切（拒绝，以及被 ``_normalize_decision`` 收敛成 rejected 的任何异常输入）
    都直接结束，不进入 ``validate``，更不可能到 ``execute``。
    """
    if state.get("decision") == ApprovalDecision.APPROVED.value:
        return "validate"
    return "reject"


def route_after_validate(state: dict) -> str:
    """``validate`` 之后：校验通过才允许执行。"""
    return "stop" if state.get("validation_error") else "execute"


def build_approval_graph(nodes: ApprovalNodes, *, checkpointer=None):
    """装配并编译审批图。

    ``checkpointer`` 省略时用内存实现（单测与演示用）。换成持久化 checkpointer
    时只替换这一个参数，图结构与状态都不变 —— 这正是把状态限制为 JSON 友好值的
    原因。
    """
    builder = StateGraph(ApprovalGraphState)

    builder.add_node("prepare", nodes.prepare)
    builder.add_node("await_decision", nodes.await_decision)
    builder.add_node("validate", nodes.validate)
    builder.add_node("execute", nodes.execute)

    builder.add_edge(START, "prepare")
    builder.add_conditional_edges(
        "prepare",
        route_after_prepare,
        {"await": "await_decision", "abort": END},
    )
    builder.add_conditional_edges(
        "await_decision",
        route_after_decision,
        {"validate": "validate", "reject": END},
    )
    builder.add_conditional_edges(
        "validate",
        route_after_validate,
        {"execute": "execute", "stop": END},
    )
    builder.add_edge("execute", END)

    return builder.compile(
        checkpointer=checkpointer if checkpointer is not None else InMemorySaver()
    )
