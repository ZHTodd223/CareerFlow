"""审批工作流可向调用方说明的错误。

与 ``career/matching/errors.py`` 同一定位：只表达"调用方用错了"，不表达业务结局。
业务上的拒绝、材料过期、任务失效都是**状态**（``WorkflowOutcome``），不是异常 ——
调用方需要拿到"为什么没执行"的完整结果，异常做不到这一点。

因此这里只有两类：调用了不该调用的时机、传了不支持的动作。
"""


class WorkflowError(ValueError):
    """工作流调用错误的基类。"""


class WorkflowNotStartedError(WorkflowError):
    """对一个还没启动过的任务调用 ``decide``。

    没有检查点就没有可恢复的等待点，强行 resume 会让 LangGraph 在内部抛一个
    难以理解的错误（实测是 ``KeyError: 'task_id'``），因此在这里先拦下来。
    """


class WorkflowActionNotSupported(WorkflowError):
    """任务要求的动作不在本阶段支持范围内。

    本轮只支持模拟投递 ``submit_application``。其他动作（发邮件、改期、建日程）
    需要各自的执行器与副作用边界，不能复用投递这条路径。
    """


class WorkflowNotResumableError(WorkflowError):
    """对不可恢复的任务调用 ``resume``。

    只有"已保存有效批准、且还有待执行节点"的任务才能恢复执行。仍在等待审批的
    任务应该走 ``decide``；已经结束的任务没有待执行的节点。强行恢复这两种，
    等于凭空执行一个用户没同意（或已经结束）的动作。
    """


class ApplicationApprovalRequiredError(WorkflowError):
    """普通状态更新入口不能绕过正式模拟投递审批完成 draft → submitted。"""


class ApprovalTaskNotFoundError(WorkflowError):
    """正式审批任务不存在。"""


class ApprovalTaskValidationError(WorkflowError):
    """发起审批时选择的任务/材料/动作不满足前置条件。"""


class ApprovalExecutionRejected(Exception):
    """事务内复核不通过：节点把它转成 ``validation_error``，不产生回执。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class WorkflowCheckpointAnomalyError(WorkflowError):
    """业务回执已提交但检查点缺失/异常，无法按正常待执行节点同步。"""
