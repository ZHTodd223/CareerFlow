"""L5-A 规划服务入口：读快照 → 判冲突 → 定保留 → 出候选 → 转人工。

职责边界：

- **不写 Repository。** 快照由调用方读取后传入，服务只读不写，也不修改传入对象。
- **不调用模型、不发邮件、不改日程。** 输出全部是建议。
- **不做时间算术。** 冲突检测用 ``detect_conflicts``，空闲计算用 ``find_free_slots``，
  两者都来自 B3；本模块只负责"保留谁、为什么、候选怎么排序"。

一次决策的固定顺序（每一步都是纯函数，相同输入必然相同输出）：

1. 把待安排目标包装成临时日程，与快照一起交给 B3 做冲突检测。
2. 只挑出与本次目标直接相关的冲突；无关冲突写进说明，不参与判定。
3. 按 ``FIXED`` / ``NEGOTIABLE`` / ``PREFERRED`` 给出保留原因，系统不移动任何日程。
4. 无冲突时直接给出可直接安排的建议；有冲突时逐窗口算空闲、裁剪、排序。
5. 一个可行时段都没有时转人工，不编造空档。
"""
from collections.abc import Callable
from datetime import datetime, timezone

from career.planning.models import (
    CandidateProposal,
    DecisionOutcome,
    DecisionReason,
    DecisionRule,
    PlanningDecision,
    PlanningInputError,
    PlanningRequest,
)
from career.planning.rules import (
    build_candidates,
    detection_items,
    ignored_conflict_note,
    in_preferred_window,
    preserved_schedules,
    related_conflicts,
    reschedule_notice,
    sorting_reasons,
)
from career.schedule.conflict import detect_conflicts
from career.schedule.models import ScheduleValidationError

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _chronological(items) -> list:
    """按真实开始时刻、结束时刻、item_id 排序；与 B3 的排序口径一致。"""
    return sorted(
        items,
        key=lambda item: (
            item.time_range.start.astimezone(timezone.utc),
            item.time_range.end.astimezone(timezone.utc),
            item.item_id,
        ),
    )


class ConflictDecisionService:
    """确定性冲突决策服务。构造时只注入时钟，不注入 Repository。"""

    def __init__(self, *, clock: Clock | None = None) -> None:
        # clock 只用于 planned_at 的观测时间，不参与任何冲突或候选判定。
        self._clock = clock or _utc_now

    def plan(self, request: PlanningRequest) -> PlanningDecision:
        """对一次待安排的面试/笔试给出完整决策。不产生任何副作用。"""
        if not isinstance(request, PlanningRequest):
            raise PlanningInputError("request 必须是 PlanningRequest")

        duration_minutes = request.target.duration_minutes
        items, subject_id, subject_title = detection_items(request)

        try:
            all_conflicts = detect_conflicts(
                items, buffer_minutes=request.buffer_minutes
            )
        except ScheduleValidationError as error:
            raise PlanningInputError(f"无法用同一时区规则计算日程快照：{error}") from error

        conflicts = related_conflicts(
            request, all_conflicts, subject_id=subject_id, subject_title=subject_title
        )
        preserved = preserved_schedules(request, conflicts, subject_title=subject_title)
        notes = self._notes(request, all_conflicts, subject_id=subject_id)

        if not conflicts:
            return self._no_conflict_decision(
                request,
                duration_minutes=duration_minutes,
                preserved=preserved,
                notes=notes,
            )
        return self._conflicted_decision(
            request,
            duration_minutes=duration_minutes,
            conflicts=conflicts,
            preserved=preserved,
            notes=notes,
        )

    # --- 分支一：目标时段本身可用 -------------------------------------------------

    def _no_conflict_decision(
        self,
        request: PlanningRequest,
        *,
        duration_minutes: int,
        preserved,
        notes: list[DecisionReason],
    ) -> PlanningDecision:
        """无冲突：给出且只给出一条可直接安排的建议，不额外制造候选。"""
        target = request.target
        if request.reschedule_item_id is None:
            detail = (
                f"对方给出的时段与全部 {len(request.snapshot)} 条既有日程都不冲突"
                f"（含 {request.buffer_minutes} 分钟缓冲），可以直接按此安排。"
            )
        else:
            # 改期目标自身不在比较范围内；无冲突也只代表新时段可行，不等于已经改期。
            detail = (
                f"新时段与其余 {len(request.snapshot) - 1} 条既有日程都不冲突"
                f"（含 {request.buffer_minutes} 分钟缓冲），可以作为改期建议。"
            )
        notice = reschedule_notice(request)
        if notice is not None:
            notes = [*notes, notice]
        reasons = [DecisionReason(rule=DecisionRule.NO_CONFLICT_FOUND, detail=detail)]
        proposal = CandidateProposal(
            start=target.time_range.start,
            end=target.time_range.end,
            duration_minutes=duration_minutes,
            available_seconds=None,
            window_index=None,
            rank=1,
            in_preferred_window=in_preferred_window(
                target.time_range.start, target.time_range.end, request.preferences
            ),
            reasons=reasons,
        )
        return PlanningDecision(
            outcome=DecisionOutcome.NO_CONFLICT,
            has_conflict=False,
            scope=request.scope,
            target=target,
            conflicts=[],
            preserved=preserved,
            candidates=[proposal],
            manual_reasons=[],
            notes=notes,
            duration_minutes=duration_minutes,
            buffer_minutes=request.buffer_minutes,
            preferences=request.preferences,
            snapshot_item_ids=[item.item_id for item in _chronological(request.snapshot)],
            planned_at=self._now(),
        )

    # --- 分支二：有冲突，先排除不可行再排序 ---------------------------------------

    def _conflicted_decision(
        self,
        request: PlanningRequest,
        *,
        duration_minutes: int,
        conflicts,
        preserved,
        notes: list[DecisionReason],
    ) -> PlanningDecision:
        """有冲突：算出全部可行候选；一个都没有就转人工。"""
        candidates, shortfalls = build_candidates(
            request,
            duration_minutes=duration_minutes,
            # 改期场景只在候选计算时排除自身原区间，其余日程一条都不少。
            exclude_item_id=request.reschedule_item_id,
        )

        if not candidates:
            manual_reasons = [
                *shortfalls,
                DecisionReason(
                    rule=DecisionRule.MANUAL_REVIEW_REQUIRED,
                    detail=(
                        f"{len(request.candidate_windows)} 个候选窗口里都没有满足时长、"
                        "全部既有日程与缓冲约束的时段，需要人工与对方重新协商时间。"
                    ),
                ),
            ]
            return PlanningDecision(
                outcome=DecisionOutcome.MANUAL_REQUIRED,
                has_conflict=True,
                scope=request.scope,
                target=request.target,
                conflicts=conflicts,
                preserved=preserved,
                candidates=[],
                manual_reasons=manual_reasons,
                notes=notes,
                duration_minutes=duration_minutes,
                buffer_minutes=request.buffer_minutes,
                preferences=request.preferences,
                snapshot_item_ids=[
                    item.item_id for item in _chronological(request.snapshot)
                ],
                planned_at=self._now(),
            )

        # 有候选时，逐窗口的不可行说明不丢弃：它们解释了为什么某些窗口没有方案。
        notes = [*notes, *shortfalls, *sorting_reasons(request.preferences)]
        notice = reschedule_notice(request)
        if notice is not None:
            notes.append(notice)
        return PlanningDecision(
            outcome=DecisionOutcome.CANDIDATES_FOUND,
            has_conflict=True,
            scope=request.scope,
            target=request.target,
            conflicts=conflicts,
            preserved=preserved,
            candidates=candidates,
            manual_reasons=[],
            notes=notes,
            duration_minutes=duration_minutes,
            buffer_minutes=request.buffer_minutes,
            preferences=request.preferences,
            snapshot_item_ids=[item.item_id for item in _chronological(request.snapshot)],
            planned_at=self._now(),
        )

    # --- 辅助 ---------------------------------------------------------------------

    @staticmethod
    def _notes(request: PlanningRequest, all_conflicts, *, subject_id: str):
        """跨条目说明：无关冲突、偏好窗口未命中。全部只做说明，不改变判定。"""
        notes: list[DecisionReason] = []
        unrelated = ignored_conflict_note(request, all_conflicts, subject_id=subject_id)
        if unrelated is not None:
            notes.append(unrelated)
        return notes

    def _now(self) -> datetime:
        moment = self._clock()
        if not isinstance(moment, datetime) or moment.tzinfo is None:
            raise PlanningInputError("clock 必须返回带时区的 datetime")
        if moment.utcoffset() is None:
            raise PlanningInputError("clock 必须返回带时区的 datetime")
        return moment


def decide(
    request: PlanningRequest, *, clock: Clock | None = None
) -> PlanningDecision:
    """函数式入口：不需要持有服务对象时直接调用。"""
    return ConflictDecisionService(clock=clock).plan(request)

