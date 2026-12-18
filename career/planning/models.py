"""L5-A 确定性冲突决策的输入与输出模型。

本模块只定义结构与规则标识：不做时间算术（复用 ``career.schedule``），不读当前
时间、不访问存储、不调用模型。

三条不可让步的语义：

- **冲突是客观事实，偏好是用户标注。** ``ConflictResult`` 只说明重叠或缓冲差多少秒；
  ``ScheduleFlexibility`` 只说明用户怎么标注，不代表谁可以被移动。
- **``NEGOTIABLE`` 不等于已经同意改期。** 它只说明"允许协商"，协商完成前原时段
  仍然是已占用时间。
- **``PREFERRED`` 也是已占用时间。** 它是用户偏好信息，不能被静默忽略。

本轮所有候选方案都只是建议：不写日程、不发邮件、不代表招聘方已接受改期。
"""
from datetime import timezone
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from career.schedule.models import (
    ConflictResult,
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)

# 待安排目标在冲突检测中使用的保留标识。目标尚未写入日程库，不能与既有 item_id 相同。
TARGET_ITEM_ID = "__planning_target__"

# 输出里固定附带的口径说明，避免界面把建议讲成既成事实。
ADVISORY_DISCLAIMER = (
    "以上均为建议方案：不修改任何日程、不发送邮件，也不代表招聘方已经接受改期。"
)


class PlanningError(ValueError):
    """规划模块可向调用方说明的错误基类。"""


class PlanningInputError(PlanningError):
    """输入不满足规划前提：目标时长为非整分钟、快照身份重复、改期目标不存在等。"""


class PreferenceDirection(StrEnum):
    """用户明确给出的时间偏好方向；未提供时按时间升序，不做推断。"""

    EARLIER = "earlier"
    LATER = "later"


class DecisionScope(StrEnum):
    """本次决策处理的对象。"""

    TARGET = "target"          # 为一条尚未落库的面试/笔试找时间
    RESCHEDULE = "reschedule"  # 为快照中已有的一条日程找新的时间


class DecisionOutcome(StrEnum):
    """三种互斥的决策结局，不设中间态。"""

    NO_CONFLICT = "no_conflict"                # 目标时段本身可用，可直接安排
    CANDIDATES_FOUND = "candidates_found"      # 有冲突，且存在满足全部约束的候选时段
    MANUAL_REQUIRED = "manual_required"        # 有冲突，且没有可行时段，转人工


class DecisionRule(StrEnum):
    """每条判断、排除与排序都能回指一条明确规则，便于审查与面试讲解。"""

    FIXED_SCHEDULE_PRESERVED = "fixed_schedule_preserved"
    NEGOTIABLE_NOT_AGREED = "negotiable_not_agreed"
    PREFERRED_STILL_OCCUPIED = "preferred_still_occupied"
    TARGET_DIRECT_CONFLICT = "target_direct_conflict"
    UNRELATED_CONFLICT_IGNORED = "unrelated_conflict_ignored"
    NO_CONFLICT_FOUND = "no_conflict_found"
    DURATION_NOT_SATISFIED = "duration_not_satisfied"
    BUFFER_NOT_SATISFIED = "buffer_not_satisfied"
    CANDIDATE_VERIFIED = "candidate_verified"
    SORTED_BY_PREFERRED_WINDOW = "sorted_by_preferred_window"
    SORTED_BY_PREFERENCE_DIRECTION = "sorted_by_preference_direction"
    SORTED_BY_TIME = "sorted_by_time"
    MANUAL_REVIEW_REQUIRED = "manual_review_required"
    RESCHEDULE_NEEDS_AGREEMENT = "reschedule_needs_agreement"


class DecisionReason(BaseModel):
    """一条可核对的判断依据。``rule`` 是机器可读的规则，``detail`` 是给人看的话。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rule: DecisionRule
    detail: str = Field(min_length=1, description="面向用户的具体说明，含实际秒数等事实")
    item_id: str | None = Field(
        default=None, description="相关日程的 item_id；与具体日程无关时为 None"
    )


class TargetSchedule(BaseModel):
    """待安排的面试或笔试。只有时间与时长参与计算，其余字段用于展示。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    kind: ScheduleKind = Field(
        default=ScheduleKind.INTERVIEW,
        description="面试或笔试；不据此推断优先级，只用于展示",
    )
    time_range: TimeRange = Field(description="对方给出的时间；冲突时以它为基准找替代方案")

    @property
    def duration_seconds(self) -> int:
        """目标时长（秒），由区间按真实时刻相减得到。"""
        start = self.time_range.start.astimezone(timezone.utc)
        end = self.time_range.end.astimezone(timezone.utc)
        delta = end - start
        return delta.days * 86400 + delta.seconds

    @property
    def duration_minutes(self) -> int:
        """目标时长（分钟）；模型已保证是整分钟。"""
        return self.duration_seconds // 60

    @model_validator(mode="after")
    def _check_kind_is_plannable(self):
        if self.kind not in (ScheduleKind.INTERVIEW, ScheduleKind.EXAM):
            raise ValueError("待安排目标只支持面试或笔试")
        return self

    @model_validator(mode="after")
    def _check_whole_minutes(self):
        seconds = self.duration_seconds
        if seconds <= 0:
            raise ValueError("目标时长必须大于 0")
        if seconds % 60 != 0:
            raise ValueError("目标时长必须是整分钟；不做静默取整")
        return self


class PlanningPreference(BaseModel):
    """用户明确提供的时间偏好。只影响排序，不影响可行性判定。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    direction: PreferenceDirection | None = Field(
        default=None, description="偏好更早还是更晚的时段；None 表示没有方向偏好"
    )
    preferred_window: TimeRange | None = Field(
        default=None, description="用户希望尽量落在其中的时段；None 表示没有窗口偏好"
    )
    note: str = Field(default="", max_length=500, description="用户原话或说明，仅用于展示")

    @model_validator(mode="after")
    def _check_not_empty(self):
        if self.direction is None and self.preferred_window is None:
            raise ValueError("偏好至少要给出方向或偏好窗口之一")
        return self


class PlanningRequest(BaseModel):
    """一次决策的完整输入。快照由调用方读取，规划过程不访问 Repository。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target: TargetSchedule
    snapshot: list[ScheduleItem] = Field(
        default_factory=list, description="当前真实日程快照；只读，规划过程不修改"
    )
    candidate_windows: list[TimeRange] = Field(
        min_length=1, description="用户允许协商的候选时间窗口；至少一个"
    )
    buffer_minutes: int = Field(default=0, ge=0, description="与所有既有日程之间要求的缓冲分钟数")
    preferences: PlanningPreference | None = Field(
        default=None, description="用户明确提供的优先级/时间偏好；不提供则不推断"
    )
    reschedule_item_id: str | None = Field(
        default=None,
        description="改期场景：快照中允许协商的那条日程；为 None 表示新安排一条目标日程",
    )

    @property
    def scope(self) -> DecisionScope:
        return DecisionScope.TARGET if self.reschedule_item_id is None else DecisionScope.RESCHEDULE

    @model_validator(mode="after")
    def _check_snapshot(self):
        ids = [item.item_id for item in self.snapshot]
        if len(set(ids)) != len(ids):
            raise ValueError("日程快照中 item_id 不能重复")
        if TARGET_ITEM_ID in ids:
            raise ValueError(f"item_id {TARGET_ITEM_ID} 是规划保留标识，不能出现在快照中")
        if self.reschedule_item_id is not None:
            target_item = next(
                (item for item in self.snapshot if item.item_id == self.reschedule_item_id),
                None,
            )
            if target_item is None:
                raise ValueError("reschedule_item_id 必须指向快照中已有的日程")
            if target_item.flexibility is ScheduleFlexibility.FIXED:
                raise ValueError("FIXED 日程不可移动，不能作为自动规划的改期目标")
            if target_item.flexibility is not ScheduleFlexibility.NEGOTIABLE:
                raise ValueError("改期目标必须是允许协商（NEGOTIABLE）的日程")
            if target_item.kind is not self.target.kind:
                raise ValueError("改期目标类型必须与待安排目标类型一致")
        return self


class RelatedConflict(BaseModel):
    """与本次目标直接相关的冲突。只保留目标参与的那一条，不做泛化报告。"""

    model_config = ConfigDict(extra="forbid")

    scope: DecisionScope
    conflict: ConflictResult = Field(description="B3 的客观冲突事实，原样保留，不改写")
    counterpart_item_id: str = Field(description="冲突的另一方")
    counterpart_title: str
    reasons: list[DecisionReason] = Field(default_factory=list)


class PreservedSchedule(BaseModel):
    """应当保留原时段的日程及其原因。系统不自动移动任何一条。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    item_id: str
    title: str
    kind: ScheduleKind
    flexibility: ScheduleFlexibility
    time_range: TimeRange
    reasons: list[DecisionReason] = Field(min_length=1)


class CandidateProposal(BaseModel):
    """一个可行的候选时段。只是建议，不写日程、不发邮件。"""

    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime
    duration_minutes: int = Field(ge=1, description="按目标时长裁剪后的实际安排时长")
    available_seconds: int | None = Field(
        default=None,
        ge=1,
        description="所在空闲区间的实际可用秒数（B3 的 FreeSlot.duration_seconds）；无冲突直接建议时为 None",
    )
    window_index: int | None = Field(
        default=None, ge=0, description="命中的候选窗口下标；无冲突直接建议时为 None"
    )
    rank: int = Field(default=1, ge=1, description="排序后的名次，从 1 开始")
    in_preferred_window: bool = Field(
        default=False, description="是否落在用户明确给出的偏好窗口内；无偏好时恒为 False"
    )
    reasons: list[DecisionReason] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_real_elapsed_duration(self):
        """按 UTC 真实时刻核对裁剪结果：实际时长等于目标，且不超过可用空闲。"""
        start = self.start.astimezone(timezone.utc)
        end = self.end.astimezone(timezone.utc)
        if start >= end:
            raise ValueError("候选结束时间必须晚于开始时间（按真实时刻比较）")
        delta = end - start
        elapsed_seconds = delta.days * 86400 + delta.seconds
        if elapsed_seconds != self.duration_minutes * 60:
            raise ValueError("候选的实际时长必须等于 duration_minutes（按 UTC 真实时刻计算）")
        if self.available_seconds is not None and elapsed_seconds > self.available_seconds:
            raise ValueError("裁剪后的候选不能超过所在空闲区间的实际可用时长")
        return self


class PlanningDecision(BaseModel):
    """一次决策的完整输出。不修改任何日程，也不产生任何外部副作用。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    outcome: DecisionOutcome
    has_conflict: bool = Field(description="目标/改期时段是否与既有日程冲突（含缓冲不足）")
    scope: DecisionScope
    target: TargetSchedule
    conflicts: list[RelatedConflict] = Field(
        default_factory=list, description="只含与本次目标直接相关的冲突"
    )
    preserved: list[PreservedSchedule] = Field(
        default_factory=list, description="应保留原时段的日程；系统不会自动移动它们"
    )
    candidates: list[CandidateProposal] = Field(
        default_factory=list, description="按明确规则稳定排序的可行方案"
    )
    manual_reasons: list[DecisionReason] = Field(
        default_factory=list, description="outcome=manual_required 时非空，说明为何无可行方案"
    )
    notes: list[DecisionReason] = Field(
        default_factory=list, description="跨条目的说明，例如被忽略的无关冲突"
    )
    duration_minutes: int = Field(ge=1)
    buffer_minutes: int = Field(ge=0)
    preferences: PlanningPreference | None = None
    snapshot_item_ids: list[str] = Field(
        default_factory=list, description="本次计算实际使用的快照身份，按开始时刻排序"
    )
    planned_at: AwareDatetime = Field(description="由调用方提供的显式时钟，不参与任何判定")
    disclaimer: str = Field(default=ADVISORY_DISCLAIMER)

    @model_validator(mode="after")
    def _check_outcome_consistency(self):
        if self.has_conflict != bool(self.conflicts):
            raise ValueError("has_conflict 必须与 conflicts 是否非空一致")
        if self.outcome is DecisionOutcome.NO_CONFLICT:
            if self.has_conflict:
                raise ValueError("无冲突结局不能带冲突记录")
            if len(self.candidates) != 1:
                raise ValueError("无冲突结局必须给出且只给出一条可直接安排的建议")
            if self.manual_reasons:
                raise ValueError("无冲突结局不应要求人工处理")
        elif self.outcome is DecisionOutcome.CANDIDATES_FOUND:
            if not self.has_conflict:
                raise ValueError("有候选方案的结局必须确实存在冲突")
            if not self.candidates:
                raise ValueError("有候选方案的结局必须给出至少一条候选")
            if self.manual_reasons:
                raise ValueError("有候选方案时不应同时要求人工处理")
        else:
            if self.candidates:
                raise ValueError("转人工时不能同时给出候选方案，不编造空档")
            if not self.manual_reasons:
                raise ValueError("转人工必须说明原因")
        ranks = [candidate.rank for candidate in self.candidates]
        if ranks != list(range(1, len(ranks) + 1)):
            raise ValueError("候选名次必须从 1 连续递增")
        return self

