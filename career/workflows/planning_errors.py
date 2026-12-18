"""日程规划工作流可向调用方说明的错误。

业务结局（拒绝、无候选、方案过期、非法候选）是 ``PlanningRun.outcome`` 状态，
不是异常。这里只表达"调用方式不对"：没启动、等待类型不匹配、参数类型不合法。
"""


class PlanningWorkflowError(ValueError):
    """日程规划工作流调用错误的基类。"""


class PlanningNotStartedError(PlanningWorkflowError):
    """对还没启动过的任务调用恢复方法（没有可恢复的等待点）。"""


class PlanningWaitingTypeMismatchError(PlanningWorkflowError):
    """当前等待类型与所调用的恢复方法不匹配。

    等待候选选择、等待沟通确认、等待登记确认各有自己的恢复方法；传错方法
    不会把参数送进图里，也就不会混用恢复参数。
    """
