"""L5-B1 日程规划 StateGraph 装配。

图结构（与投递审批图完全独立）::

    START → analyze
              ├─ 无冲突 ─────────────→ await_registration_confirmation → END
              ├─ 有冲突且有候选 ─────→ await_candidate_selection ─┬─ 合法候选 → await_communication_confirmation → END
              │                                                       └─ 非法/旧版本 → END（invalid）
              ├─ 无可行候选 ─────────→ END（manual_review）
              └─ 任务缺失/规划失败 ─→ END（invalid）

三个约束直接体现在图结构上：

1. ``analyze`` 的决策分支只来自 L5-A ``ConflictDecisionService`` 的结局，节点内不重算
   时间冲突、空闲区间或候选排序。
2. 三处等待是三个独立节点，各自只接受对应类型与当前方案版本的恢复参数；
   候选选择不合法时没有通往沟通确认节点的边。
3. 图中没有写日程、发邮件或调用模型的节点。
"""
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from career.workflows.planning_nodes import SchedulePlanningNodes
from career.workflows.planning_state import PlanningGraphState, WaitingType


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


def route_after_candidate_selection(state: dict) -> str:
    """候选选择不合法（invalid 终态）时直接结束，不能进入沟通确认。"""
    if state.get("outcome"):
        return "stop"
    if state.get("waiting_type") == WaitingType.COMMUNICATION_CONFIRMATION.value:
        return "await_communication"
    return "stop"


def build_schedule_planning_graph(nodes: SchedulePlanningNodes, *, checkpointer=None):
    """装配并编译日程规划图。

    ``checkpointer`` 省略时用新的 ``InMemorySaver``；传入 LangGraph 检查点
    （如 SQLite saver）即可复用同一图结构，无需改动状态或节点。本阶段只用
    内存检查点做关键测试与演示。
    """
    builder = StateGraph(PlanningGraphState)

    builder.add_node("analyze", nodes.analyze)
    builder.add_node(
        "await_registration_confirmation", nodes.await_registration_confirmation
    )
    builder.add_node("await_candidate_selection", nodes.await_candidate_selection)
    builder.add_node(
        "await_communication_confirmation", nodes.await_communication_confirmation
    )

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
    builder.add_edge("await_registration_confirmation", END)
    builder.add_conditional_edges(
        "await_candidate_selection",
        route_after_candidate_selection,
        {
            "await_communication": "await_communication_confirmation",
            "stop": END,
        },
    )
    builder.add_edge("await_communication_confirmation", END)

    return builder.compile(
        checkpointer=checkpointer if checkpointer is not None else InMemorySaver()
    )

