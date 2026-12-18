"""日程规划工作流可向调用方说明的错误。

业务结局（拒绝、无候选、方案过期、非法候选、转人工、已登记）是 ``PlanningRun``
状态，不是异常。这里只表达"调用方式不对"：没启动、等待类型不匹配、参数类型
不合法、重复或过期的招聘方回复、不可恢复的执行中断。
"""


class PlanningWorkflowError(ValueError):
    """日程规划工作流调用错误的基类。"""


class PlanningNotStartedError(PlanningWorkflowError):
    """对还没启动过的任务调用恢复方法（没有可恢复的等待点）。"""


class PlanningWaitingTypeMismatchError(PlanningWorkflowError):
    """当前等待类型与所调用的恢复方法不匹配，或任务不在等待用户/招聘方输入。

    等待候选选择、等待沟通确认、等待登记确认、等待招聘方回复各有自己的恢复方法；
    传错方法不会把参数送进图里，也就不会混用恢复参数。
    """


class PlanningRecruiterReplyRejectedError(PlanningWorkflowError):
    """招聘方回复与当前任务/方案版本/已确认沟通记录不匹配，已拒绝且不改变任务状态。

    用于晚到的旧版本回复、错误任务或未绑定当前沟通记录的回复；任务仍停在原等待点。
    """


class PlanningNotResumableError(PlanningWorkflowError):
    """对不是"执行中断"的任务调用 ``resume_execution``（没有可恢复的执行）。"""


class PlanningCheckpointAnomalyError(PlanningWorkflowError):
    """业务登记记录已存在但 SQLite 检查点缺失/仍为旧等待状态，无法正常同步。"""


class PlanningReplyAlreadyConsumedError(PlanningRecruiterReplyRejectedError):
    """同一邮件事件已有回复消费记录（含待恢复记录），不能重复用于其他任务/方案。"""
