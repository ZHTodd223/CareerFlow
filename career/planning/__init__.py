"""L5-A 确定性冲突决策的公共入口。

只做一件事：给定"待安排的面试/笔试 + 当前日程快照 + 允许协商的候选窗口 + 缓冲 +
用户明确偏好"，算出是否冲突、保留谁、有哪些可行候选。**不写日程、不发邮件、
不调用模型。**

时间事实全部复用 B3 的 ``career.schedule``：冲突用 ``detect_conflicts``，空闲用
``find_free_slots``；本模块不重新实现时间冲突检测与空闲区间计算。
"""
from career.planning.models import (
    ADVISORY_DISCLAIMER,
    TARGET_ITEM_ID,
    CandidateProposal,
    DecisionOutcome,
    DecisionReason,
    DecisionRule,
    DecisionScope,
    PlanningDecision,
    PlanningError,
    PlanningInputError,
    PlanningPreference,
    PlanningRequest,
    PreferenceDirection,
    PreservedSchedule,
    RelatedConflict,
    TargetSchedule,
)
from career.planning.service import ConflictDecisionService, decide

__all__ = [
    "ADVISORY_DISCLAIMER",
    "CandidateProposal",
    "ConflictDecisionService",
    "DecisionOutcome",
    "DecisionReason",
    "DecisionRule",
    "DecisionScope",
    "PlanningDecision",
    "PlanningError",
    "PlanningInputError",
    "PlanningPreference",
    "PlanningRequest",
    "PreferenceDirection",
    "PreservedSchedule",
    "RelatedConflict",
    "TARGET_ITEM_ID",
    "TargetSchedule",
    "decide",
]
