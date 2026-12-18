"""L5-B1 日程规划工作流的状态模型、中断请求与对外结果。

本模块与 ``career.workflows.state``（投递审批图）相互独立：两条业务流程不共用
图、不共用状态字段，也不共用恢复参数。**状态里只存 JSON 友好值**（字符串、
整数、dict、list），不存 Pydantic 实例；请求与结果模型只在图的边界上使用。

状态字段刻意保持最小：任务身份、方案版本、候选标识、等待类型、用户决定、
决定性结果与模拟沟通记录。完整决策事实（冲突明细、候选起止时间）以 JSON
字符串形态保存，供恢复后的确认请求与调用方查看。
"""
from enum import StrEnum
from typing import Literal, TypedDict

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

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
    | ``task_id`` | 任务身份；同时是稳定 thread_id 的来源 |
    | ``plan_version`` | 方案版本；用户恢复时提交的版本必须与它一致 |
    | ``decision_outcome`` | L5-A 的决策结局（no_conflict / candidates_found / manual_required） |
    | ``target`` | 待安排目标（TargetSchedule 的 JSON 形态，用于展示与请求重建） |
    | ``waiting_type`` | 当前等待类型；终态里除 recruiter_reply 外为空字符串 |
    | ``candidates`` | 当前方案版本的真实候选（候选标识、名次、起止 ISO 时间、时长） |
    | ``conflict_details`` | 与目标相关的冲突说明（纯文本） |
    | ``manual_reasons`` | 转人工原因（纯文本） |
    | ``selected_candidate_id`` | 用户在当前版本中选中的真实候选标识 |
    | ``registration_decision`` | 无冲突路径的用户登记决定 |
    | ``communication_decision`` | 模拟改期沟通确认的用户决定 |
    | ``simulated_communication`` | 用户批准后记录的模拟沟通（simulated/channel/real_email_sent 明确标记） |
    | ``outcome`` | 任务终态；等待用户或仍在进行时为空字符串 |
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
    communication_decision: str
    simulated_communication: dict
    outcome: str
    invalid_reason: str


class ConfirmationDecision(StrEnum):
    """用户在确认节点给出的决定。只认与枚举值完全一致的字符串。"""

    APPROVED = "approved"
    REJECTED = "rejected"


class WaitingType(StrEnum):
    """任务当前在等什么。四种取值互斥，恢复参数不能混用。"""

    REGISTRATION_CONFIRMATION = "registration_confirmation"
    CANDIDATE_SELECTION = "candidate_selection"
    COMMUNICATION_CONFIRMATION = "communication_confirmation"
    RECRUITER_REPLY = "recruiter_reply"


class PlanningOutcome(StrEnum):
    """任务终态。等待用户输入时没有终态。"""

    PENDING_REGISTRATION = "pending_registration"
    WAITING_RECRUITER_REPLY = "waiting_recruiter_reply"
    MANUAL_REVIEW = "manual_review"
    REJECTED = "rejected"
    INVALID = "invalid"


class PlanningTask(BaseModel):
    """一条日程规划任务的输入。任务来源实现同名的读取方法即可。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=1)
    target: TargetSchedule
    candidate_windows: list[TimeRange] = Field(min_length=1)
    buffer_minutes: int = Field(default=0, ge=0)
    preferences: PlanningPreference | None = None

    def to_request(self, snapshot: list[ScheduleItem]) -> PlanningRequest:
        """把任务与当前日程快照组装成 L5-A 的输入。不修改快照。"""
        return PlanningRequest(
            target=self.target,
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


class RegistrationConfirmationRequest(BaseModel):
    """无冲突时展示给用户的登记确认载荷。只是请求，不构成已写入的证明。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["registration_confirmation"] = "registration_confirmation"
    task_id: str
    plan_version: int = Field(ge=1)
    title: str
    schedule_kind: ScheduleKind
    start: AwareDatetime
    end: AwareDatetime
    duration_minutes: int = Field(ge=1)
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

    task_id: str
    plan_version: int = Field(ge=1)
    title: str
    candidate: CandidateOption
    simulated: Literal[True] = True
    channel: Literal["simulated"] = "simulated"
    real_email_sent: Literal[False] = False
    content: str
    recorded_at: AwareDatetime


PlanningConfirmationRequest = (
    RegistrationConfirmationRequest
    | CandidateSelectionRequest
    | CommunicationConfirmationRequest
)


class PlanningRun(BaseModel):
    """一次 start / 恢复 / inspect 之后的可观察结果。纯数据，无副作用。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    plan_version: int = Field(default=0, ge=0)
    decision_outcome: DecisionOutcome | None = None
    target: TargetSchedule | None = None
    waiting_type: WaitingType | None = None
    outcome: PlanningOutcome | None = None
    request: PlanningConfirmationRequest | None = None
    candidates: list[CandidateOption] = Field(default_factory=list)
    conflict_details: list[str] = Field(default_factory=list)
    manual_reasons: list[str] = Field(default_factory=list)
    selected_candidate_id: str | None = None
    simulated_communication: SimulatedRescheduleCommunication | None = None
    invalid_reason: str = ""
    note: str = ""
    schedule_written: bool = Field(
        default=False, description="本阶段恒为 False：确认登记只进入待登记状态，不写入日程"
    )

    @property
    def awaiting_user(self) -> bool:
        """是否正停在一个 interrupt 上等待用户输入。"""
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

