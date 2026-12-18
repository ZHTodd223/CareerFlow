"""L5-B2 日程规划 StateGraph 装配。

图结构（仍与投递审批图完全独立，thread_id 为 ``planning:{task_id}``）::

    START → analyze
              ├─ 无冲突 ────────────→ await_registration_confirmation ─┬─ 批准 → register_schedule → END
              │                                                        └─ 拒绝/非法 → END
              ├─ 有冲突且有候选 ────→ await_candidate_selection → await_communication_confirmation
              │                                                        │ 批准
              │                                                        ▼
              │                                               await_recruiter_reply ◄──────────────┐
              │                                                        ├─ 接受 → await_registration_confirmation
              │                                                        ├─ 拒绝 ─┐                     │
              │                                                        └─ 提议新时段 ─┤               │
              │                                                                       ▼               │
              │                                                                     replan ──→ analyze ─┘
              ├─ 无可行候选 ────────→ END(manual_review)
              └─ 任务缺失/规划失败 ─→ END(invalid)

    register_schedule 发现新冲突 → replan → analyze → 重新等待人工确认
    replan 达到上限 / 重复方案无法推进 → END(manual_review)

三条约束直接体现在图结构上：

1. ``analyze`` 的决策分支只来自 L5-A ``ConflictDecisionService`` 的结局；图里不重算
   时间冲突、空闲区间或候选排序。
2. ``register_schedule`` 只能由 ``await_registration_confirmation`` 批准后进入；
   它在写入前重新核对任务、方案版本、有效批准与当前日程，发现新冲突就禁止登记并
   回到 ``replan``。
3. 每个等待节点都是独立 interrupt，只接受对应类型与当前方案版本的恢复参数；
   回复必须绑定任务、方案版本与已确认模拟沟通记录。图里没有邮件发送或模型节点。
"""
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from career.workflows.planning_nodes import SchedulePlanningNodes
from career.workflows.planning_state import (
    ConfirmationDecision,
    PlanningGraphState,
    WaitingType,
)


def route_after_analyze(state: dict) -> str:
    """按等待类型路由；manual_review / invalid 已是终态，直接结束。"""
    if state.get("outcome"):
        return "stop"
    waiting = state.get("waiting_type")
    if waiting == WaitingType.REGISTRATION_CONFIRMATION.value:
        return "await_registration"
    if waiting == WaitingType.CANDIDATE_SELECTION.value:
        return "await_candidate"
    return "stop"


def route_after_registration_confirmation(state: dict) -> str:
    """只有对当前方案版本的有效批准才进入执行节点。"""
    if state.get("outcome"):
        return "stop"
    if (
        state.get("registration_decision") == ConfirmationDecision.APPROVED.value
        and state.get("approved_plan_version") == state.get("plan_version")
    ):
        return "register"
    return "stop"


def route_after_register_schedule(state: dict) -> str:
    """登记前发现新冲突（needs_replan）时进入重规划，其余直接结束。"""
    return "replan" if state.get("needs_replan") else "stop"


def route_after_replan(state: dict) -> str:
    """未达上限时重新分析；达到上限已是 manual_review 终态。"""
    return "stop" if state.get("outcome") else "analyze"


def route_after_candidate_selection(state: dict) -> str:
    """候选选择不合法（invalid 终态）时直接结束，不能进入沟通确认。"""
    if state.get("outcome"):
        return "stop"
    if state.get("waiting_type") == WaitingType.COMMUNICATION_CONFIRMATION.value:
        return "await_communication"
    return "stop"


def route_after_communication_confirmation(state: dict) -> str:
    """批准模拟改期沟通后进入等待招聘方回复；拒绝/非法直接结束。"""
    if state.get("outcome"):
        return "stop"
    if state.get("waiting_type") == WaitingType.RECRUITER_REPLY.value:
        return "await_recruiter"
    return "stop"


def route_after_recruiter_reply(state: dict) -> str:
    """接受 → 等待用户最终确认登记；拒绝/提议新时段 → 重规划；否则结束。"""
    if state.get("outcome"):
        return "stop"
    if state.get("waiting_type") == WaitingType.REGISTRATION_CONFIRMATION.value:
        return "await_registration"
    if state.get("needs_replan"):
        return "replan"
    return "stop"


def build_schedule_planning_graph(nodes: SchedulePlanningNodes, *, checkpointer=None):
    """装配并编译日程规划图。

    ``checkpointer`` 省略时用新的 ``InMemorySaver``；传入 LangGraph 的持久化
    checkpointer（如 ``sqlite_checkpointer()`` 的 ``SqliteSaver``）即可复用同一图
    结构，无需改动状态或节点。
    """
    builder = StateGraph(PlanningGraphState)

    builder.add_node("analyze", nodes.analyze)
    builder.add_node("replan", nodes.replan)
    builder.add_node(
        "await_registration_confirmation", nodes.await_registration_confirmation
    )
    builder.add_node("await_candidate_selection", nodes.await_candidate_selection)
    builder.add_node(
        "await_communication_confirmation", nodes.await_communication_confirmation
    )
    builder.add_node("await_recruiter_reply", nodes.await_recruiter_reply)
    builder.add_node("register_schedule", nodes.register_schedule)

    builder.add_edge(START, "analyze")
    builder.add_conditional_edges(
        "analyze",
        route_after_analyze,
        {
            "await_registration": "await_registration_confirmation",
            "await_candidate": "await_candidate_selection",
            "stop": END,
        },
    )
    builder.add_conditional_edges(
        "await_registration_confirmation",
        route_after_registration_confirmation,
        {"register": "register_schedule", "stop": END},
    )
    builder.add_conditional_edges(
        "register_schedule",
        route_after_register_schedule,
        {"replan": "replan", "stop": END},
    )
    builder.add_conditional_edges(
        "replan",
        route_after_replan,
        {"analyze": "analyze", "stop": END},
    )
    builder.add_conditional_edges(
        "await_candidate_selection",
        route_after_candidate_selection,
        {
            "await_communication": "await_communication_confirmation",
            "stop": END,
        },
    )
    builder.add_conditional_edges(
        "await_communication_confirmation",
        route_after_communication_confirmation,
        {
            "await_recruiter": "await_recruiter_reply",
            "stop": END,
        },
    )
    builder.add_conditional_edges(
        "await_recruiter_reply",
        route_after_recruiter_reply,
        {
            "await_registration": "await_registration_confirmation",
            "replan": "replan",
            "stop": END,
        },
    )

    return builder.compile(
        checkpointer=checkpointer if checkpointer is not None else InMemorySaver()
    )

