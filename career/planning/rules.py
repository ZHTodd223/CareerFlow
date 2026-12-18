"""L5-A 确定性决策规则：谁保留、为什么保留、候选怎么排序。

这里只写规则，不做时间算术。冲突与空闲全部委托 ``career.schedule.conflict``，
本模块不重新实现区间重叠、缓冲判定或空闲区间计算。

四条边界：

1. ``FIXED`` 永不由系统自动移动；``NEGOTIABLE`` 只表示允许协商，不代表已同意改期；
   ``PREFERRED`` 是用户偏好，但仍然占用时间，不能被静默忽略。
2. 只处理与本次目标直接相关的冲突。别处两条日程互相冲突，不是拒绝本次方案的理由。
3. 候选必须同时满足：目标时长、全部既有日程、缓冲。改期场景额外排除被改期日程的
   自身原区间 —— 允许它移动，不允许任何无关日程凭空消失。
4. 先排除不可行方案，再按用户明确偏好与时间顺序稳定排序；没有偏好就不推断优先级，
   不生成岗位权重或评分。
"""
from datetime import datetime, timedelta, timezone

from career.planning.models import (
    TARGET_ITEM_ID,
    CandidateProposal,
    DecisionReason,
    DecisionRule,
    PlanningInputError,
    PlanningPreference,
    PlanningRequest,
    PreservedSchedule,
    PreferenceDirection,
    RelatedConflict,
)
from career.schedule.conflict import find_free_slots
from career.schedule.models import (
    ConflictKind,
    ConflictResult,
    FreeSlot,
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleValidationError,
)


def _item_by_id(request: PlanningRequest, item_id: str) -> ScheduleItem | None:
    for item in request.snapshot:
        if item.item_id == item_id:
            # 快照是只读的：这里只返回引用，不复制也不修改。
            return item
    return None


def _fmt(moment: datetime) -> str:
    """说明文字里的时间格式：保留原偏移，精确到分钟，避免歧义。"""
    return moment.isoformat(sep=" ", timespec="minutes")


def detection_items(request: PlanningRequest) -> tuple[list[ScheduleItem], str, str]:
    """构造参与冲突检测的日程，并给出"待安排的那一条"的 (item_id, 标题)。

    - 新安排：快照原样 + 一条临时目标日程（保留 ``item_id``，尚未落库）。
    - 改期：把被改期日程的区间替换为目标提出的新时间，其余日程一条不少。
      这样既不会与自身原区间互相冲突，也不会让任何无关日程从计算中消失。
    """
    if request.reschedule_item_id is None:
        return (
            [*request.snapshot, target_as_item(request)],
            TARGET_ITEM_ID,
            request.target.title,
        )
    items = [
        item.model_copy(update={"time_range": request.target.time_range.model_copy(deep=True)})
        if item.item_id == request.reschedule_item_id
        else item.model_copy(deep=True)
        for item in request.snapshot
    ]
    return items, request.reschedule_item_id, request.target.title


def target_as_item(request: PlanningRequest) -> ScheduleItem:
    """把待安排目标包装成一条临时日程，只用于复用 B3 的冲突检测。

    它不写入任何仓储；``item_id`` 使用保留标识，模型校验已禁止快照使用同一标识。
    """
    moment = request.target.time_range.start
    return ScheduleItem(
        item_id=TARGET_ITEM_ID,
        title=request.target.title,
        kind=request.target.kind,
        flexibility=ScheduleFlexibility.NEGOTIABLE,
        time_range=request.target.time_range,
        created_at=moment,
        updated_at=moment,
    )


def flexibility_reason(item: ScheduleItem) -> DecisionReason:
    """把用户标注翻译成"保留原因"。三种取值都不构成自动移动的许可。"""
    if item.flexibility is ScheduleFlexibility.FIXED:
        return DecisionReason(
            rule=DecisionRule.FIXED_SCHEDULE_PRESERVED,
            detail=f"「{item.title}」标注为不可移动，系统不会自动改动它。",
            item_id=item.item_id,
        )
    if item.flexibility is ScheduleFlexibility.NEGOTIABLE:
        return DecisionReason(
            rule=DecisionRule.NEGOTIABLE_NOT_AGREED,
            detail=(
                f"「{item.title}」标注为可协商，但可协商只表示允许沟通，"
                "目前没有任何一方同意改期，原时段仍然被占用。"
            ),
            item_id=item.item_id,
        )
    return DecisionReason(
        rule=DecisionRule.PREFERRED_STILL_OCCUPIED,
        detail=(f"「{item.title}」是用户标注的偏好时段；偏好不等于可以忽略，它仍然占用这段时间。"),
        item_id=item.item_id,
    )


def conflict_text(conflict: ConflictResult, other_title: str) -> str:
    """只复述 B3 给出的秒数事实，不添加任何推断。"""
    if conflict.kind is ConflictKind.OVERLAP:
        return f"与「{other_title}」实际重叠 {conflict.overlap_seconds} 秒。"
    return (
        f"与「{other_title}」之间只有 {conflict.gap_seconds} 秒间隔，"
        f"少于要求的 {conflict.required_buffer_seconds} 秒缓冲，"
        f"还差 {conflict.buffer_shortfall_seconds} 秒。"
    )


def related_conflicts(
    request: PlanningRequest,
    conflicts: list[ConflictResult],
    *,
    subject_id: str,
    subject_title: str,
) -> list[RelatedConflict]:
    """只保留"待安排的那一条"参与的冲突；另一条配对日程就是冲突的另一方。"""
    related: list[RelatedConflict] = []
    for conflict in conflicts:
        if conflict.first_item_id == subject_id:
            counterpart_id = conflict.second_item_id
        elif conflict.second_item_id == subject_id:
            counterpart_id = conflict.first_item_id
        else:
            continue
        counterpart = _item_by_id(request, counterpart_id)
        if counterpart is None:
            # 冲突对端必须来自本次快照；查不到说明调用方传入了别的集合。
            raise PlanningInputError(f"冲突涉及快照之外的日程：{counterpart_id}")
        related.append(
            RelatedConflict(
                scope=request.scope,
                conflict=conflict,
                counterpart_item_id=counterpart_id,
                counterpart_title=counterpart.title,
                reasons=[
                    flexibility_reason(counterpart),
                    DecisionReason(
                        rule=DecisionRule.TARGET_DIRECT_CONFLICT,
                        detail=conflict_text(conflict, subject_title),
                        item_id=counterpart_id,
                    ),
                ],
            )
        )
    related.sort(key=lambda entry: (entry.conflict.first_item_id, entry.conflict.second_item_id))
    return related


def preserved_schedules(
    request: PlanningRequest, conflicts: list[RelatedConflict], *, subject_title: str
) -> list[PreservedSchedule]:
    """列出本次必须保留原时段的日程，并给出可核对的原因。

    保留的是冲突中"另一方"的原时段。系统不会自动移动它，也不会因为它是
    ``NEGOTIABLE`` 就替用户做主。
    """
    involved: dict[str, ScheduleItem] = {}
    for related in conflicts:
        counterpart = _item_by_id(request, related.counterpart_item_id)
        if counterpart is not None:
            involved.setdefault(counterpart.item_id, counterpart)

    preserved: list[PreservedSchedule] = []
    for item in request.snapshot:
        if item.item_id not in involved:
            continue
        reasons = [flexibility_reason(item)]
        reasons.extend(
            DecisionReason(
                rule=DecisionRule.TARGET_DIRECT_CONFLICT,
                detail=conflict_text(related.conflict, subject_title),
                item_id=item.item_id,
            )
            for related in conflicts
            if related.counterpart_item_id == item.item_id
        )
        preserved.append(
            PreservedSchedule(
                item_id=item.item_id,
                title=item.title,
                kind=item.kind,
                flexibility=item.flexibility,
                time_range=item.time_range.model_copy(deep=True),
                reasons=reasons,
            )
        )
    return preserved


def ignored_conflict_note(
    request: PlanningRequest, all_conflicts: list[ConflictResult], *, subject_id: str
) -> DecisionReason | None:
    """快照里与本次目标无关的冲突只做说明，不据此拒绝本次方案。"""
    unrelated = [
        conflict
        for conflict in all_conflicts
        if subject_id not in (conflict.first_item_id, conflict.second_item_id)
    ]
    if not unrelated:
        return None
    return DecisionReason(
        rule=DecisionRule.UNRELATED_CONFLICT_IGNORED,
        detail=(
            f"快照中另有 {len(unrelated)} 处与本次目标无关的日程冲突；"
            "它们不影响本次判断，但需要用户另行处理。"
        ),
    )


def occupied_items(
    request: PlanningRequest, *, exclude_item_id: str | None
) -> list[ScheduleItem]:
    """参与候选计算的全部占用日程。

    改期场景只在计算候选时排除被改期日程的自身原区间：它允许移动，但其余日程
    一条都不能少。``PREFERRED`` 与 ``NEGOTIABLE`` 一律照常占用时间。
    """
    if exclude_item_id is None:
        return [item.model_copy(deep=True) for item in request.snapshot]
    return [
        item.model_copy(deep=True)
        for item in request.snapshot
        if item.item_id != exclude_item_id
    ]


def trim_slot(slot: FreeSlot, duration_minutes: int) -> tuple[datetime, datetime]:
    """把完整空闲区间按目标时长裁剪成具体候选时段。

    与 B3 的时间语义一致：结束时间在 UTC 真实时刻上相加，再换回该空闲区间的
    输出时区（B3 已保证跨夏令时的区间用 UTC 表示）。裁剪结果不越过原空闲区间，
    实际经过的秒数恰好等于目标时长；不满足时说明 B3 返回值与约定不符，明确报错
    而不是交出一个看似可行、实际不满足约束的候选。
    """
    start_utc = slot.start.astimezone(timezone.utc)
    slot_end_utc = slot.end.astimezone(timezone.utc)
    required_seconds = duration_minutes * 60
    delta = slot_end_utc - start_utc
    if delta.days * 86400 + delta.seconds < required_seconds:
        raise PlanningInputError("空闲区间短于目标时长，不能裁剪出可行候选")
    end_utc = start_utc + timedelta(seconds=required_seconds)
    if end_utc > slot_end_utc:
        raise PlanningInputError("裁剪后的候选超出原空闲区间")
    return slot.start, end_utc.astimezone(slot.start.tzinfo)


def reschedule_notice(request: PlanningRequest) -> DecisionReason | None:
    """改期建议统一附带的口径：原日程仍有效，新时段需用户与对方确认。

    有冲突换时段时是必须说明；无冲突直接给出新时段时同样必须说明。
    """
    if request.reschedule_item_id is None:
        return None
    return DecisionReason(
        rule=DecisionRule.RESCHEDULE_NEEDS_AGREEMENT,
        detail=(
            "改期只是建议：原日程仍然有效，新时段需要用户与对方确认；"
            "确认前不会移动或取消任何已有安排。"
        ),
        item_id=request.reschedule_item_id,
    )


def in_preferred_window(
    start: datetime, end: datetime, preference: PlanningPreference | None
) -> bool:
    """时段是否与用户明确给出的偏好窗口有非空交集；没有偏好时恒为 False。"""
    if preference is None or preference.preferred_window is None:
        return False
    window = preference.preferred_window
    return start.astimezone(timezone.utc) < window.end.astimezone(timezone.utc) and (
        end.astimezone(timezone.utc) > window.start.astimezone(timezone.utc)
    )


def build_candidates(
    request: PlanningRequest,
    *,
    duration_minutes: int,
    exclude_item_id: str | None,
) -> tuple[list[CandidateProposal], list[DecisionReason]]:
    """逐窗口计算空闲、按目标时长裁剪、验证约束，再稳定排序。

    返回 (排序后的候选, 逐窗口的不可行说明)。说明只描述事实，不改变判定；
    调用方在没有候选时把它们作为转人工的理由，有候选时作为说明保留。

    B3 返回的是完整空闲区间，不是固定长度的安排；这里按目标时长裁出具体时段，
    所以 ``available_seconds`` 可能大于 ``duration_minutes × 60``。
    """
    busy = [
        item.time_range for item in occupied_items(request, exclude_item_id=exclude_item_id)
    ]
    proposals: list[CandidateProposal] = []
    shortfalls: list[DecisionReason] = []
    seen: set[tuple[datetime, datetime]] = set()
    for window_index, window in enumerate(request.candidate_windows):
        try:
            slots = find_free_slots(
                busy,
                window,
                min_minutes=duration_minutes,
                buffer_minutes=request.buffer_minutes,
            )
        except ScheduleValidationError as error:
            raise PlanningInputError(f"候选窗口 {window_index} 无法计算：{error}") from error
        if not slots:
            shortfalls.append(
                DecisionReason(
                    rule=DecisionRule.DURATION_NOT_SATISFIED,
                    detail=(
                        f"候选窗口 {window_index}（{_fmt(window.start)} 至 {_fmt(window.end)}）内"
                        f"没有能容纳 {duration_minutes} 分钟、且满足 {request.buffer_minutes} 分钟"
                        "缓冲的空档。"
                    ),
                )
            )
        for slot in slots:
            start, end = trim_slot(slot, duration_minutes)
            key = (start.astimezone(timezone.utc), end.astimezone(timezone.utc))
            if key in seen:
                # 相邻/重叠的候选窗口可能给出同一段空档；同一时段只建议一次。
                continue
            seen.add(key)
            proposals.append(
                CandidateProposal(
                    start=start,
                    end=end,
                    duration_minutes=duration_minutes,
                    available_seconds=slot.duration_seconds,
                    window_index=window_index,
                    in_preferred_window=in_preferred_window(start, end, request.preferences),
                    reasons=[
                        DecisionReason(
                            rule=DecisionRule.CANDIDATE_VERIFIED,
                            detail=(
                                f"该时段与全部 {len(busy)} 条既有日程都不重叠，"
                                f"前后各留出 {request.buffer_minutes} 分钟缓冲，"
                                f"并满足 {duration_minutes} 分钟时长。"
                            ),
                        )
                    ],
                )
            )
    return sort_candidates(proposals, request.preferences), shortfalls


def sort_candidates(
    proposals: list[CandidateProposal], preference: PlanningPreference | None
) -> list[CandidateProposal]:
    """稳定排序：偏好窗口优先 → 用户方向 → 时间先后 → 窗口下标。

    只使用用户明确给出的偏好；没有偏好时一律按开始时间升序，不引入权重或评分。
    """
    direction = None if preference is None else preference.direction

    def key(candidate: CandidateProposal):
        moment = candidate.start.astimezone(timezone.utc)
        # 用时间戳而非 datetime 做方向键，避免 EARLIER/LATER 两种分支返回不同类型。
        directional = -moment.timestamp() if direction is PreferenceDirection.LATER else moment.timestamp()
        return (
            0 if candidate.in_preferred_window else 1,
            directional,
            moment,
            -1 if candidate.window_index is None else candidate.window_index,
        )

    ordered = sorted(proposals, key=key)
    for index, candidate in enumerate(ordered, start=1):
        candidate.rank = index
    return ordered


def sorting_reasons(preference: PlanningPreference | None) -> list[DecisionReason]:
    """把排序口径写成可核对的原因，避免看起来像打分。"""
    reasons: list[DecisionReason] = []
    if preference is not None and preference.preferred_window is not None:
        reasons.append(
            DecisionReason(
                rule=DecisionRule.SORTED_BY_PREFERRED_WINDOW,
                detail="用户给出了偏好时段，落在其中的候选排在前面。",
            )
        )
    if preference is not None and preference.direction is not None:
        label = "更早" if preference.direction is PreferenceDirection.EARLIER else "更晚"
        reasons.append(
            DecisionReason(
                rule=DecisionRule.SORTED_BY_PREFERENCE_DIRECTION,
                detail=f"用户明确偏好{label}的时段，同组内按该方向排序。",
            )
        )
    reasons.append(
        DecisionReason(
            rule=DecisionRule.SORTED_BY_TIME,
            detail="其余候选按开始时间先后排序；没有使用任何岗位权重或评分。",
        )
    )
    return reasons
