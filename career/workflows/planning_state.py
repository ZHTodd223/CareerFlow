"""L5-B2 日程规划工作流的状态模型、中断请求、回复输入与对外结果。

本模块与 ``career.workflows.state``（投递审批图）相互独立：两条业务流程不共用
图、不共用状态字段，也不共用恢复参数。**状态里只存 JSON 友好值**（字符串、
整数、布尔、dict、list），不存 Pydantic 实例；请求与结果模型只在图的边界上使用。

状态字段刻意保持最小：任务身份、方案版本、候选标识、等待类型、用户决定、
重规划计数与已拒绝候选、受控登记所需的批准与登记槽位、以及模拟沟通记录。
"""
from datetime import timezone
from enum import StrEnum
from typing import Literal, TypedDict

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from career.planning import (
    DecisionOutcome,
    PlanningPreference,
    PlanningRequest,
    TargetSchedule,
)
from career.schedule import ScheduleItem, TimeRange
from career.schedule.models import ScheduleKind


class PlanningGraphState(TypedDict, total=False):
    """日程规划图的运行时状态。只放必要字段，且全部 JSON 友好。

    | 字段 | 作用 |
    |---|---|
    | ``task_id`` | 任务身份；thread_id 为 ``planning:{task_id}`` |
    | ``plan_version`` | 方案版本；每次分析递增，恢复必须回传当前值 |
    | ``decision_outcome`` | L5-A 的决策结局（no_conflict / candidates_found / manual_required） |
    | ``target`` | 当前规划目标（TargetSchedule JSON；初始为原始邀请，招聘方提议新时间或接受候选后更新；原始邀请仍在 PlanningTask.target） |
    | ``waiting_type`` | 当前等待类型；没有等待时为空字符串 |
    | ``candidates`` | 当前方案版本的真实候选（候选标识、名次、ISO 起止时间、时长） |
    | ``conflict_details`` | 与目标相关的冲突说明（纯文本） |
    | ``manual_reasons`` | 转人工原因（纯文本） |
    | ``selected_candidate_id`` | 用户在当前版本中选中的真实候选标识 |
    | ``registration_decision`` | 用户对登记的最终决定 |
    | ``approved_plan_version`` | 登记批准所绑定的方案版本；未批准为 0 |
    | ``recruiter_accepted_slot`` | 当前计划中招聘方明确认可的时段（重规划/新分析清除；旧认可不延续） |
    | ``registration_slot`` | 最终要登记的时段（start/end ISO + duration_minutes） |
    | ``registration_source`` | 登记来源：no_conflict / recruiter_accepted |
    | ``communication_decision`` | 模拟改期沟通确认的用户决定 |
    | ``simulated_communication`` | 已确认的模拟沟通记录（含 communication_id） |
    | ``replan_count`` | 已执行的重规划次数（首次分析不计） |
    | ``plan_signature`` | 当前方案摘要，用于识别原样重复方案 |
    | ``rejected_slots`` | 招聘方已拒绝的候选时段（start/end ISO），不得原样再推荐 |
    | ``needs_replan`` | 需要进入 ``replan`` 节点的标记 |
    | ``replan_reason`` | 触发本次重规划的原因（用于转人工说明） |
    | ``registered_item_id`` / ``registered_at`` | 成功登记后的日程记录 ID 与登记时间 |
    | ``outcome`` | 任务终态；等待输入或可恢复的执行中断时为空字符串 |
    | ``invalid_reason`` | outcome=invalid 时的原因 |
    """

    task_id: str
    plan_version: int
    decision_outcome: str
    target: dict
    waiting_type: str
    candidates: list[dict]
    conflict_details: list[str]
    manual_reasons: list[str]
    selected_candidate_id: str
    registration_decision: str
    approved_plan_version: int
    recruiter_accepted_slot: dict
    registration_slot: dict
    registration_source: str
    communication_decision: str
    simulated_communication: dict
    replan_count: int
    plan_signature: str
    rejected_slots: list[dict]
    needs_replan: bool
    replan_reason: str
    registered_item_id: str
    registered_at: str
    outcome: str
    invalid_reason: str


class ConfirmationDecision(StrEnum):
    """用户在确认节点给出的决定。只认与枚举值完全一致的字符串。"""

    APPROVED = "approved"
    REJECTED = "rejected"


class RecruiterReplyType(StrEnum):
    """招聘方的三种模拟回复。"""

    ACCEPT = "accept"
    REJECT = "reject"
    PROPOSE_NEW_TIME = "propose_new_time"


class WaitingType(StrEnum):
    """任务当前在等什么。四种取值互斥，恢复参数不能混用。"""

    REGISTRATION_CONFIRMATION = "registration_confirmation"
    CANDIDATE_SELECTION = "candidate_selection"
    COMMUNICATION_CONFIRMATION = "communication_confirmation"
    RECRUITER_REPLY = "recruiter_reply"


class PlanningOutcome(StrEnum):
    """任务终态。等待输入时没有终态。"""

    REGISTERED = "registered"
    MANUAL_REVIEW = "manual_review"
    REJECTED = "rejected"
    INVALID = "invalid"


class PlanningStage(StrEnum):
    """调用方视角的阶段：区分 interrupt 等待、执行中断、正常终态。"""

    NOT_STARTED = "not_started"
    AWAITING_INPUT = "awaiting_input"
    INTERRUPTED = "interrupted"
    FINISHED = "finished"


class PlanningTask(BaseModel):
    """一条日程规划任务的输入。任务来源实现同名的读取方法即可。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=1)
    target: TargetSchedule
    candidate_windows: list[TimeRange] = Field(min_length=1)
    buffer_minutes: int = Field(default=0, ge=0)
    preferences: PlanningPreference | None = None

    def to_request(
        self, snapshot: list[ScheduleItem], *, target: TargetSchedule | None = None
    ) -> PlanningRequest:
        """把任务与当前日程快照组装成 L5-A 的输入。不修改快照。"""
        return PlanningRequest(
            target=self.target if target is None else target,
            snapshot=snapshot,
            candidate_windows=self.candidate_windows,
            buffer_minutes=self.buffer_minutes,
            preferences=self.preferences,
        )


class CandidateOption(BaseModel):
    """当前方案版本里的一个真实候选。``candidate_id`` 由 L5-A 名次确定性生成。"""

    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(min_length=1)
    rank: int = Field(ge=1)
    start: AwareDatetime
    end: AwareDatetime
    duration_minutes: int = Field(ge=1)


class RegistrationSlot(BaseModel):
    """最终要登记的具体时段。"""

    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime
    duration_minutes: int = Field(ge=1)

    @model_validator(mode="after")
    def _check_real_elapsed_duration(self):
        delta = self.end.astimezone(timezone.utc) - self.start.astimezone(timezone.utc)
        elapsed_seconds = delta.days * 86400 + delta.seconds
        if elapsed_seconds != self.duration_minutes * 60:
            raise ValueError("登记时段的实际时长必须等于 duration_minutes（按 UTC 真实时刻计算）")
        return self


class RegistrationConfirmationRequest(BaseModel):
    """等待用户最终确认登记的载荷。批准后才会进入受控登记执行节点。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["registration_confirmation"] = "registration_confirmation"
    task_id: str
    plan_version: int = Field(ge=1)
    title: str
    schedule_kind: ScheduleKind
    start: AwareDatetime
    end: AwareDatetime
    duration_minutes: int = Field(ge=1)
    source: Literal["no_conflict", "recruiter_accepted"] = "no_conflict"
    message: str


class CandidateSelectionRequest(BaseModel):
    """有冲突时展示给用户的选择请求。候选只能来自当前方案版本。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["candidate_selection"] = "candidate_selection"
    task_id: str
    plan_version: int = Field(ge=1)
    candidates: list[CandidateOption]
    conflict_details: list[str] = Field(default_factory=list)
    message: str


class CommunicationConfirmationRequest(BaseModel):
    """模拟改期沟通确认载荷。始终标记 simulated，本阶段不发真实邮件。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["communication_confirmation"] = "communication_confirmation"
    task_id: str
    plan_version: int = Field(ge=1)
    title: str
    candidate: CandidateOption
    simulated: Literal[True] = True
    channel: Literal["simulated"] = "simulated"
    message: str


class SimulatedRescheduleCommunication(BaseModel):
    """用户确认后记录的模拟改期沟通。不触达真实邮箱，也不修改任何日程。"""

    model_config = ConfigDict(extra="forbid")

    communication_id: str = Field(min_length=1, description="本次已确认模拟沟通的稳定标识")
    task_id: str
    plan_version: int = Field(ge=1)
    title: str
    candidate: CandidateOption
    simulated: Literal[True] = True
    channel: Literal["simulated"] = "simulated"
    real_email_sent: Literal[False] = False
    content: str
    recorded_at: AwareDatetime


class RecruiterReplyRequest(BaseModel):
    """等待招聘方回复时展示的 interrupt 载荷。回复必须绑定其中三项。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["recruiter_reply"] = "recruiter_reply"
    task_id: str
    plan_version: int = Field(ge=1)
    communication_id: str = Field(min_length=1)
    candidate: CandidateOption
    simulated: Literal[True] = True
    message: str


class RecruiterReply(BaseModel):
    """招聘方回复的显式输入模型（仅模拟回复，不来自真实邮箱或模型）。

    ``task_id`` / ``plan_version`` / ``communication_id`` 三者必须与当前已确认的
    模拟沟通记录一致，否则门面或节点拒绝，任务不推进。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["recruiter_reply"] = "recruiter_reply"
    task_id: str = Field(min_length=1)
    plan_version: int = Field(ge=1)
    communication_id: str = Field(min_length=1)
    reply_type: RecruiterReplyType
    proposed_time: TimeRange | None = Field(
        default=None, description="仅 reply_type=propose_new_time 时必填的新的具体时段"
    )

    @model_validator(mode="after")
    def _check_proposed_time(self):
        if self.reply_type is RecruiterReplyType.PROPOSE_NEW_TIME:
            if self.proposed_time is None:
                raise ValueError("提议新时段必须给出 proposed_time")
            delta = self.proposed_time.end.astimezone(
                timezone.utc
            ) - self.proposed_time.start.astimezone(timezone.utc)
            seconds = delta.days * 86400 + delta.seconds
            if seconds <= 0 or seconds % 60 != 0:
                raise ValueError("proposed_time 的时长必须是大于 0 的整分钟")
        elif self.proposed_time is not None:
            raise ValueError("只有 reply_type=propose_new_time 才允许携带 proposed_time")
        return self


PlanningConfirmationRequest = (
    RegistrationConfirmationRequest
    | CandidateSelectionRequest
    | CommunicationConfirmationRequest
    | RecruiterReplyRequest
)


class PlanningRun(BaseModel):
    """一次 start / 恢复 / inspect 之后的可观察结果。纯数据，无副作用。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    stage: PlanningStage = PlanningStage.NOT_STARTED
    plan_version: int = Field(default=0, ge=0)
    replan_count: int = Field(default=0, ge=0)
    decision_outcome: DecisionOutcome | None = None
    target: TargetSchedule | None = None
    waiting_type: WaitingType | None = None
    outcome: PlanningOutcome | None = None
    request: PlanningConfirmationRequest | None = None
    candidates: list[CandidateOption] = Field(default_factory=list)
    conflict_details: list[str] = Field(default_factory=list)
    manual_reasons: list[str] = Field(default_factory=list)
    selected_candidate_id: str | None = None
    recruiter_accepted_slot: RegistrationSlot | None = None
    registration_slot: RegistrationSlot | None = None
    registration_source: str = ""
    simulated_communication: SimulatedRescheduleCommunication | None = None
    registered_item_id: str | None = None
    registered_at: AwareDatetime | None = None
    pending_nodes: tuple[str, ...] = ()
    invalid_reason: str = ""
    note: str = ""
    schedule_written: bool = Field(
        default=False,
        description="当前日程仓储中是否确实存在本次登记创建的日程记录（不是仅凭检查点状态推断）",
    )
    registration_recorded: bool = Field(
        default=False,
        description="MySQL/业务登记记录是否存在；已登记事实优先于旧检查点",
    )
    checkpoint_error: str = Field(
        default="",
        description=("业务登记记录已存在但 SQLite 检查点缺失或仍停留在旧等待/待执行状态时的异常说明；"
                     "业务结论仍以登记记录为准，不伪造检查点可恢复"),
    )

    @property
    def awaiting_user(self) -> bool:
        """是否正在等待用户输入（兼容旧属性名；也包含等待招聘方回复）。"""
        return self.request is not None

    @property
    def finished(self) -> bool:
        """是否已有终态。"""
        return self.outcome is not None

    @property
    def selected_candidate(self) -> CandidateOption | None:
        """按标识从当前方案版本候选中取回选中项。"""
        for candidate in self.candidates:
            if candidate.candidate_id == self.selected_candidate_id:
                return candidate
        return None


class ReplyConsumptionStatus(StrEnum):
    """人工核对的回复消费记录状态。pending 可受控重试；applied 已推进；manual_review 需人工核对。"""

    PENDING = "pending"
    APPLIED = "applied"
    MANUAL_REVIEW = "manual_review"


class PlanningTaskLink(BaseModel):
    """来源邮件事件与规划任务的结构化关联（不通过 note 文本匹配）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    account_id: str = Field(min_length=1)
    mailbox: str = Field(min_length=1)
    event_id: str = Field(min_length=1)
    source_message_id: str = ""
    event_index: int = 0
    event_type: str = ""


class PlanningTaskRecord(BaseModel):
    """持久化任务及来源关联的读取视图。"""

    model_config = ConfigDict(extra="forbid")

    task: PlanningTask
    link: PlanningTaskLink | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class PlanningReplyConsumption(BaseModel):
    """已人工核对的回复消费记录；operation_id 稳定，event 唯一键由仓储保证。"""

    model_config = ConfigDict(extra="forbid")

    operation_id: str = Field(min_length=1)
    content_fingerprint: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    plan_version: int = Field(ge=1)
    communication_id: str = Field(min_length=1)
    source_account_id: str = Field(min_length=1)
    source_mailbox: str = Field(min_length=1)
    source_event_id: str = Field(min_length=1)
    source_message_id: str = ""
    reply_type: RecruiterReplyType
    proposed_time: TimeRange | None = None
    status: ReplyConsumptionStatus = ReplyConsumptionStatus.PENDING
    result_stage: str = ""
    result_plan_version: int | None = None
    result_waiting_type: str = ""
    result_outcome: str = ""
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @property
    def confirmation_token(self) -> str:
        return self.operation_id

    @property
    def event_key(self) -> tuple[str, str, str]:
        return (self.source_account_id, self.source_mailbox, self.source_event_id)


class PlanningRegistration(BaseModel):
    """最终规划登记记录：任务、方案版本、登记时段与稳定日程 ID。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=1)
    schedule_item_id: str = Field(min_length=1)
    plan_version: int = Field(ge=1)
    registration_source: str = Field(min_length=1)
    slot: RegistrationSlot
    registered_at: AwareDatetime
    created_at: AwareDatetime
