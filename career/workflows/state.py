"""审批工作流的状态模型与对外结果。

**状态只放必要字段**：任务身份、投递记录身份、材料版本、用户决定、执行尝试次数，
以及校验结果与回执。不放简历、不放岗位正文、不放任何可以直接拿来"证明用户已同意"
的对象 —— 授权只能来自应用层真实收到的决定，见 ``approval.py`` 的说明。

**状态里只存 JSON 友好值**（字符串、整数、dict），不存 Pydantic 实例。原因：
本阶段用内存 checkpointer，看起来存什么都能跑；但换成 SQLite/MySQL 检查点时
需要序列化，届时如果状态里塞了业务对象，就得回头改图。现在守住这条，
以后换 checkpointer 不需要动状态结构。

回执与待确认信息在**图的边界**上转换为 Pydantic 模型（``ApprovalRequest`` /
``SimulatedReceipt``），让调用方拿到的是有类型的东西，而不是裸 dict。
"""
from datetime import datetime
from enum import StrEnum
from typing import TypedDict

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# 与 ``docs/ARCHITECTURE.md`` §5.3 的 ``ApplicationStatus.DRAFT`` 取值一致。
# A2 的 ``career/db/models.py`` 尚未实现，这里不复制一份枚举（那会形成两套真相），
# 只用契约里已经写定的字符串值；A2 合并后改为直接引用其枚举。
DRAFT_STATUS = "draft"

# 本阶段唯一支持的审批动作。它对应"以模拟方式提交投递"这一件事。
# 其他动作（发邮件、改期、建日程）各有自己的执行器与副作用边界，不能复用这条
# 投递路径 —— 因此在 ``validate`` 里显式拒绝，而不是默默按投递处理。
SUBMIT_APPLICATION_ACTION = "submit_application"


class ApprovalGraphState(TypedDict, total=False):
    """审批图的运行时状态。**只放必要字段，且只放 JSON 友好值。**

    字段与用途：

    | 字段 | 作用 |
    |---|---|
    | ``task_id`` | 任务身份；同时也是 thread_id 的来源 |
    | ``application_id`` | 投递记录身份，用于恢复后重新读取当前状态 |
    | ``material_version`` | 审批时确认的材料版本；与当前版本不符即视为过期 |
    | ``material_id`` | 审批绑定的材料记录身份（同版本号的不同材料不能混用） |
    | ``material_fingerprint`` | 审批时已确认材料快照的内容指纹 |
    | ``action`` | 待执行动作标识，写进回执供审计，不参与分支判断 |
    | ``decision`` | 用户决定，取值只有 ``approved`` / ``rejected`` |
    | ``attempt`` | 该任务被启动的次数；用于观察"恢复不会重跑 prepare" |
    | ``validation_error`` | 非空表示校验没过，``execute`` 不得运行 |
    | ``receipt`` | 执行成功后写入的回执（dict 形式，不是 Pydantic 对象） |

    用 ``TypedDict`` 而不是 ``dict``：LangGraph 需要知道键才能把节点返回的**局部**
    更新合并进状态；用裸 ``dict`` 会把状态整体替换掉，节点只能拿到自己刚返回的那
    几个键。用 ``TypedDict`` 还让"状态里有哪些字段"在类型层面可见。

    **不存 Pydantic 对象**：本阶段用内存 checkpointer 看不出问题，但换 SQLite/MySQL
    检查点时状态要序列化。现在守住"只存 JSON 友好值"，以后换 checkpointer 不用改
    状态结构。
    """

    task_id: str
    application_id: str
    material_version: int
    material_id: str
    material_fingerprint: str
    action: str
    decision: str
    attempt: int
    validation_error: str
    receipt: dict
    executed_at: str


class ApprovalDecision(StrEnum):
    """用户在界面上给出的决定。

    ``Command(resume=...)`` 只接受这两个字符串之一；其他任何值（包括 ``True``、
    ``{"approved": True}``）都按拒绝处理，见 ``ApprovalNodes.await_decision``。
    """

    APPROVED = "approved"
    REJECTED = "rejected"


class WorkflowOutcome(StrEnum):
    """一张审批图的结局。

    六种互斥。**不允许用"没有回执"冒充成功，也不允许把无法归因的结束状态说成
    "用户拒绝"** —— 后者会让调用方误以为用户做过决定。
    """

    AWAITING_APPROVAL = "awaiting_approval"
    REJECTED = "rejected"
    INVALID = "invalid"
    EXECUTED = "executed"
    # 用户已批准，但执行没有正常结束（进程中断、节点抛异常、检查点未推进）。
    # 这种任务可以受控恢复，**不需要**伪造一次新的用户批准。
    INTERRUPTED = "interrupted"
    # 图已结束，但既没有回执也没有明确的拒绝决定 —— 无法归因。
    # 不伪装成 rejected，如实告诉调用方"不知道为什么会结束"。
    UNKNOWN = "unknown"


class RunStage(StrEnum):
    """调用方视角：这个 thread 现在处于哪一步。"""

    NOT_STARTED = "not_started"
    AWAITING_APPROVAL = "awaiting_approval"
    # 有已保存的批准，但还有待执行节点没跑完。可调用 resume() 继续。
    RESUMABLE = "resumable"
    FINISHED = "finished"


class ApprovalTask(BaseModel):
    """一条待审批任务，由任务来源（Repository）提供。

    这是工作流对外的**只读**输入契约：工作流不会修改它，只在每次恢复时重新读取，
    用来判断"用户当初同意的那个任务和那份材料是否还是当前的"。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(description="审批任务 ID，一个任务对应一个稳定 thread_id")
    application_id: str = Field(description="对应的投递记录 ID")
    material_version: int = Field(
        ge=0, description="任务创建时的材料版本；与当前版本不一致说明任务已过期"
    )
    material_id: str = Field(
        default="", description="审批绑定的材料记录 ID（同版本号的不同材料不能混用）"
    )
    material_fingerprint: str = Field(
        default="", description="审批时已确认材料快照的内容指纹（SHA-256）"
    )
    action: str = Field(
        default=SUBMIT_APPLICATION_ACTION,
        description=(
            "待执行动作的标识。本阶段只支持 submit_application（模拟投递）；"
            "其他动作会在校验节点被拒绝"
        ),
    )


class ApplicationState(BaseModel):
    """投递记录的最小只读视图（A2 的 ``ApplicationRepository.get`` 的替身契约）。

    只带审批校验真正需要的三个字段：身份、状态、材料版本。不复制完整 ``Application``
    模型，避免在 A2 合并前制造第二套定义。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    application_id: str
    status: str = Field(description="取值见契约 §5.3 的 ApplicationStatus，如 draft")
    material_version: int | None = Field(
        default=None,
        ge=0,
        description="旧版演示事务的最小视图；正式材料绑定使用 material_id + 指纹核对",
    )
    job_identity: str = Field(default="", description="投递岗位快照 identity（用于核对材料所属岗位）")


class ApprovalRequest(BaseModel):
    """``interrupt()`` 抛给应用层的待确认信息。

    应用层拿它渲染确认界面；用户稍后用同一个 thread_id 和 ``Command(resume=...)``
    把决定送回来。**它不携带任何授权结论**，只是一个"请确认"的载荷。
    """

    model_config = ConfigDict(extra="forbid")

    task_id: str
    application_id: str
    material_version: int
    material_id: str = ""
    material_fingerprint: str = ""
    action: str
    message: str = Field(description="给人看的一句话说明，标明是模拟执行")


class SimulatedReceipt(BaseModel):
    """模拟执行产生的回执。

    ``channel`` 固定为 ``simulated``：本阶段不触达任何真实投递平台，回执只是本地
    记录。界面与日志都必须能看出这一点，避免被误当成真实投递成功。
    """

    model_config = ConfigDict(extra="forbid")

    task_id: str
    application_id: str
    material_version: int
    material_id: str = ""
    material_fingerprint: str = ""
    channel: str = "simulated"
    submitted_at: datetime
    message: str


class ApprovalTaskRecord(BaseModel):
    """正式审批任务的持久化视图：任务绑定 + 首次决定与时间。"""

    model_config = ConfigDict(extra="forbid")

    task: ApprovalTask
    decision: ApprovalDecision | None = None
    created_at: AwareDatetime
    decided_at: AwareDatetime | None = None


class WorkflowRun(BaseModel):
    """调用入口的统一返回：一次 start / decide / inspect 之后的可观察结果。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    stage: RunStage
    outcome: WorkflowOutcome | None = None
    request: ApprovalRequest | None = Field(
        default=None, description="仍在等待审批时给出的待确认信息"
    )
    receipt: SimulatedReceipt | None = Field(
        default=None, description="仅执行成功后存在"
    )
    invalid_reason: str = Field(
        default="", description="outcome=invalid 时说明哪一项校验没过"
    )
    pending_nodes: tuple[str, ...] = Field(
        default=(),
        description=(
            "LangGraph 快照里尚未执行的节点名。非空且没有待确认信息时，说明任务"
            "在执行中途停住了，可调用 resume() 受控继续"
        ),
    )
    checkpoint_error: str = Field(
        default="",
        description=(
            "业务回执已存在但检查点缺失或仍为旧等待状态时的异常说明；"
            "业务结论仍以回执为准，不伪造检查点可恢复"
        ),
    )

    @property
    def awaiting_approval(self) -> bool:
        return self.stage is RunStage.AWAITING_APPROVAL

    @property
    def executed(self) -> bool:
        return self.outcome is WorkflowOutcome.EXECUTED

    @property
    def interrupted(self) -> bool:
        """用户已批准但执行没跑完，可以 resume()。"""
        return self.stage is RunStage.RESUMABLE

    @property
    def checkpoint_syncable(self) -> bool:
        """有可安全同步的待执行节点，且检查点没有被标记为异常。"""
        return bool(self.pending_nodes) and not self.checkpoint_error
