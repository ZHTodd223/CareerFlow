"""L4 工作流模块的公共入口。

只导出稳定契约：状态模型、节点协作对象的协议、调用门面。

**不导出内存替身**（``memory_stores`` 里的三个类）：它们是单测与演示用的显式替身，
正式入口要求调用方注入真实 Repository。需要时请从
``career.workflows.memory_stores`` 显式导入，让"这是替身"在 import 语句上就看得见。
"""
from career.workflows.approval import ApprovalWorkflow
from career.workflows.graph import build_approval_graph
from career.workflows.nodes import (
    ApplicationStore,
    ApprovalNodes,
    ApprovalTaskSource,
    ReceiptStore,
    WorkflowStores,
)
from career.workflows.state import (
    ApprovalDecision,
    ApprovalRequest,
    ApprovalTask,
    ApplicationState,
    RunStage,
    SimulatedReceipt,
    WorkflowOutcome,
    WorkflowRun,
)

__all__ = [
    "ApplicationState",
    "ApplicationStore",
    "ApprovalDecision",
    "ApprovalNodes",
    "ApprovalRequest",
    "ApprovalTask",
    "ApprovalTaskSource",
    "ApprovalWorkflow",
    "ReceiptStore",
    "RunStage",
    "SimulatedReceipt",
    "WorkflowOutcome",
    "WorkflowRun",
    "WorkflowStores",
    "build_approval_graph",
]
