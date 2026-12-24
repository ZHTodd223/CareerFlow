"""L4 工作流模块的公共入口。

只导出稳定契约：状态模型、节点协作对象的协议、调用门面。

**不导出内存替身**（``memory_stores`` 里的三个类）：它们是单测与演示用的显式替身，
正式入口要求调用方注入真实 Repository。需要时请从
``career.workflows.memory_stores`` 显式导入，让"这是替身"在 import 语句上就看得见。
"""
from career.workflows.approval import ApprovalWorkflow
from career.workflows.application_approval import (
    ApplicationApprovalService,
    ApprovalTaskView,
)
from career.workflows.checkpoint import (
    DEFAULT_CHECKPOINT_PATH,
    DEMO_CHECKPOINT_PATH,
    default_checkpoint_path,
    memory_checkpointer,
    sqlite_checkpointer,
)
from career.workflows.errors import (
    ApplicationApprovalRequiredError,
    ApprovalTaskNotFoundError,
    ApprovalTaskValidationError,
    WorkflowActionNotSupported,
    WorkflowCheckpointAnomalyError,
    WorkflowError,
    WorkflowNotResumableError,
    WorkflowNotStartedError,
)
from career.workflows.graph import build_approval_graph
from career.workflows.nodes import (
    ApprovalMaterialSource,
    ApplicationStore,
    ApprovalNodes,
    ApprovalTaskSource,
    ReceiptStore,
    WorkflowStores,
)
from career.workflows.state import (
    SUBMIT_APPLICATION_ACTION,
    ApprovalDecision,
    ApprovalRequest,
    ApprovalTask,
    ApprovalTaskRecord,
    ApplicationState,
    RunStage,
    SimulatedReceipt,
    WorkflowOutcome,
    WorkflowRun,
)

__all__ = [
    "ApplicationState",
    "ApplicationStore",
    "ApplicationApprovalRequiredError",
    "ApplicationApprovalService",
    "ApprovalDecision",
    "ApprovalMaterialSource",
    "ApprovalNodes",
    "ApprovalRequest",
    "ApprovalTask",
    "ApprovalTaskNotFoundError",
    "ApprovalTaskRecord",
    "ApprovalTaskSource",
    "ApprovalTaskValidationError",
    "ApprovalTaskView",
    "ApprovalWorkflow",
    "DEFAULT_CHECKPOINT_PATH",
    "DEMO_CHECKPOINT_PATH",
    "ReceiptStore",
    "RunStage",
    "SUBMIT_APPLICATION_ACTION",
    "SimulatedReceipt",
    "WorkflowActionNotSupported",
    "WorkflowCheckpointAnomalyError",
    "WorkflowError",
    "WorkflowNotResumableError",
    "WorkflowNotStartedError",
    "WorkflowOutcome",
    "WorkflowRun",
    "WorkflowStores",
    "build_approval_graph",
    "default_checkpoint_path",
    "memory_checkpointer",
    "sqlite_checkpointer",
]
