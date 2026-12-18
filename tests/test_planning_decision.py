"""L5-A 合成数据测试：确定性冲突决策与候选方案生成。

只测本模块的决策规则：冲突与空闲的底层算术已由 B3 的 ``tests.test_schedule`` /
``tests.test_schedule_service`` 覆盖，这里不重复。
"""
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from career.planning import (
    CandidateProposal,
    ConflictDecisionService,
    DecisionOutcome,
    DecisionRule,
    PlanningError,
    PlanningInputError,
    PlanningPreference,
    PlanningRequest,
    PreferenceDirection,
    PreservedSchedule,
    TargetSchedule,
    decide,
)
from career.schedule import ScheduleItem, TimeRange
from career.schedule.models import ScheduleFlexibility, ScheduleKind

BEIJING = ZoneInfo("Asia/Shanghai")
WEDNESDAY = 16
THURSDAY = 17
CREATED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING)
PLANNED_AT = datetime(2026, 12, 15, 9, 0, tzinfo=BEIJING)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def span(day: int, start_hour: int, end_hour: int, start_minute: int = 0, end_minute: int = 0) -> TimeRange:
    return TimeRange(start=at(day, start_hour, start_minute), end=at(day, end_hour, end_minute))


def make_item(
    item_id: str,
    title: str,
    kind: ScheduleKind,
    flexibility: ScheduleFlexibility,
    time_range: TimeRange,
) -> ScheduleItem:
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=flexibility,
        time_range=time_range,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


def course() -> ScheduleItem:
    """周三 14:00–16:00 必修课，不可移动。"""
    return make_item(
        "synthetic-course-db",
        "数据库系统（必修课）",
        ScheduleKind.COURSE,
        ScheduleFlexibility.FIXED,
        span(WEDNESDAY, 14, 16),
    )


def exam() -> ScheduleItem:
    """周三 16:00–17:00 笔试，不可移动。"""
    return make_item(
        "synthetic-exam-a",
        "A 公司线上笔试",
        ScheduleKind.EXAM,
        ScheduleFlexibility.FIXED,
        span(WEDNESDAY, 16, 17),
    )


def _gap_between(start, end, item: ScheduleItem) -> timedelta:
    """时段与某条日程之间的真实间隔；重叠时为 0。只用于测试断言。"""
    item_start = item.time_range.start
    item_end = item.time_range.end
    if end <= item_start:
        return item_start - end
    if item_end <= start:
        return start - item_end
    return timedelta(0)


def service() -> ConflictDecisionService:
    return ConflictDecisionService(clock=lambda: PLANNED_AT)


def scenario_request(**overrides) -> PlanningRequest:
    """验收剧本：周三 14:30–15:30 面试邀请，周四上午/下午可协商。"""
    fields = {
        "target": TargetSchedule(
            title="B 公司技术面试",
            kind=ScheduleKind.INTERVIEW,
            time_range=span(WEDNESDAY, 14, 15, start_minute=30, end_minute=30),
        ),
        "snapshot": [course(), exam()],
        "candidate_windows": [span(THURSDAY, 9, 12), span(THURSDAY, 14, 17)],
        "buffer_minutes": 15,
    }
    fields.update(overrides)
    return PlanningRequest(**fields)


class AcceptanceScenarioTests(unittest.TestCase):
    """P5 验收剧本：识别课程冲突、保留现有日程、给出周四可行时段。"""

    def setUp(self):
        self.decision = service().plan(scenario_request())

    def test_outcome_is_candidates_found_with_conflict(self):
        self.assertIs(self.decision.outcome, DecisionOutcome.CANDIDATES_FOUND)
        self.assertTrue(self.decision.has_conflict)
        self.assertEqual(len(self.decision.conflicts), 1)

    def test_conflict_points_at_the_course_only(self):
        related = self.decision.conflicts[0]
        self.assertEqual(related.counterpart_item_id, "synthetic-course-db")
        # 15:30 与 16:00 之间还有 30 分钟，笔试不构成冲突，不应被卷进来。
        self.assertEqual(related.conflict.overlap_seconds, 3600)

    def test_existing_schedules_are_preserved_not_moved(self):
        preserved = {entry.item_id: entry for entry in self.decision.preserved}
        self.assertEqual(set(preserved), {"synthetic-course-db"})
        course_entry = preserved["synthetic-course-db"]
        self.assertIs(course_entry.flexibility, ScheduleFlexibility.FIXED)
        self.assertEqual(course_entry.time_range, course().time_range)
        rules = {reason.rule for reason in course_entry.reasons}
        self.assertIn(DecisionRule.FIXED_SCHEDULE_PRESERVED, rules)
        self.assertIn(DecisionRule.TARGET_DIRECT_CONFLICT, rules)

    def test_candidates_are_thursday_and_free_of_conflict(self):
        self.assertEqual(len(self.decision.candidates), 2)
        for candidate in self.decision.candidates:
            self.assertEqual(candidate.start.date(), at(THURSDAY, 0).date())
            self.assertEqual(candidate.duration_minutes, 60)
            self.assertEqual(candidate.end - candidate.start, timedelta(minutes=60))
        self.assertEqual(
            [candidate.start for candidate in self.decision.candidates],
            [at(THURSDAY, 9), at(THURSDAY, 14)],
        )

    def test_candidates_do_not_touch_any_existing_schedule_or_buffer(self):
        for candidate in self.decision.candidates:
            for item in scenario_request().snapshot:
                gap = _gap_between(candidate.start, candidate.end, item)
                self.assertGreaterEqual(gap, timedelta(minutes=15))

    def test_candidates_are_ranked_from_one_without_gaps(self):
        self.assertEqual([candidate.rank for candidate in self.decision.candidates], [1, 2])

    def test_output_declares_it_is_advisory_only(self):
        self.assertIn("不修改任何日程", self.decision.disclaimer)

    def test_snapshot_is_not_modified(self):
        request = scenario_request()
        before = [item.model_copy(deep=True) for item in request.snapshot]
        service().plan(request)
        self.assertEqual(request.snapshot, before)
        self.assertEqual(request.target.time_range, span(WEDNESDAY, 14, 15, 30, 30))

    def test_same_input_yields_same_output(self):
        first = service().plan(scenario_request())
        second = service().plan(scenario_request())
        self.assertEqual(first.model_dump(), second.model_dump())


class NoConflictTests(unittest.TestCase):
    """没有冲突时直接给出可以安排的建议，不额外制造候选。"""

    def test_direct_suggestion_when_target_is_free(self):
        request = scenario_request(
            target=TargetSchedule(
                title="B 公司技术面试", time_range=span(THURSDAY, 10, 11)
            )
        )
        decision = service().plan(request)
        self.assertIs(decision.outcome, DecisionOutcome.NO_CONFLICT)
        self.assertFalse(decision.has_conflict)
        self.assertEqual(decision.conflicts, [])
        self.assertEqual(decision.preserved, [])
        self.assertEqual(len(decision.candidates), 1)
        suggestion = decision.candidates[0]
        self.assertEqual(suggestion.start, at(THURSDAY, 10))
        self.assertEqual(suggestion.end, at(THURSDAY, 11))
        self.assertEqual(suggestion.rank, 1)
        self.assertIn(DecisionRule.NO_CONFLICT_FOUND, {r.rule for r in suggestion.reasons})

    def test_buffer_violation_is_a_conflict_not_a_free_slot(self):
        """相邻但不重叠、缓冲不足时仍算冲突，不能被当成"没有冲突"。"""
        request = scenario_request(
            target=TargetSchedule(
                title="C 公司技术面试", time_range=span(THURSDAY, 16, 17)
            ),
            snapshot=[
                *scenario_request().snapshot,
                make_item(
                    "synthetic-club",
                    "社团例会",
                    ScheduleKind.PERSONAL,
                    ScheduleFlexibility.NEGOTIABLE,
                    span(THURSDAY, 17, 18),
                ),
            ],
            candidate_windows=[span(THURSDAY, 16, 18)],
        )
        decision = service().plan(request)
        self.assertTrue(decision.has_conflict)
        self.assertEqual(decision.conflicts[0].conflict.buffer_shortfall_seconds, 900)


class ManualRequiredTests(unittest.TestCase):
    """没有可行空档时转人工，不编造空档。"""

    def test_no_free_slot_returns_manual_required(self):
        request = scenario_request(candidate_windows=[span(WEDNESDAY, 16, 17)])
        decision = service().plan(request)
        self.assertIs(decision.outcome, DecisionOutcome.MANUAL_REQUIRED)
        self.assertTrue(decision.has_conflict)
        self.assertEqual(decision.candidates, [])
        self.assertTrue(decision.manual_reasons)
        rules = {reason.rule for reason in decision.manual_reasons}
        self.assertIn(DecisionRule.MANUAL_REVIEW_REQUIRED, rules)

    def test_each_infeasible_window_is_explained(self):
        """多个窗口都没方案时，逐窗口说明，不只给一句笼统结论。"""
        request = scenario_request(
            candidate_windows=[span(WEDNESDAY, 16, 17), span(WEDNESDAY, 15, 16)]
        )
        decision = service().plan(request)
        self.assertIs(decision.outcome, DecisionOutcome.MANUAL_REQUIRED)
        shortfall_rules = [
            reason.rule
            for reason in decision.manual_reasons
            if reason.rule is DecisionRule.DURATION_NOT_SATISFIED
        ]
        self.assertEqual(len(shortfall_rules), 2)

    def test_infeasible_window_note_survives_when_other_windows_work(self):
        """有候选时不丢弃其他窗口的不可行说明。"""
        request = scenario_request(
            candidate_windows=[span(WEDNESDAY, 16, 17), span(THURSDAY, 9, 12)]
        )
        decision = service().plan(request)
        self.assertIs(decision.outcome, DecisionOutcome.CANDIDATES_FOUND)
        self.assertIn(
            DecisionRule.DURATION_NOT_SATISFIED,
            {reason.rule for reason in decision.notes},
        )

    def test_manual_required_still_preserves_existing_schedules(self):
        request = scenario_request(candidate_windows=[span(WEDNESDAY, 16, 17)])
        decision = service().plan(request)
        self.assertEqual(
            [entry.item_id for entry in decision.preserved], ["synthetic-course-db"]
        )


class BufferRuleTests(unittest.TestCase):
    """缓冲不足的候选不能通过。"""

    def test_short_buffer_candidate_is_rejected(self):
        """窗口正好一小时：无缓冲时可用，要求 15 分钟缓冲后就不够了。"""
        base = {
            "target": TargetSchedule(
                title="B 公司技术面试", time_range=span(WEDNESDAY, 14, 15, 30, 30)
            ),
            # 周四 10:00 起有一条不可移动日程：窗口 [09:00, 10:00) 正好贴着它。
            "snapshot": [
                course(),
                exam(),
                make_item(
                    "synthetic-meeting",
                    "组会",
                    ScheduleKind.PERSONAL,
                    ScheduleFlexibility.FIXED,
                    span(THURSDAY, 10, 11),
                ),
            ],
            "candidate_windows": [span(THURSDAY, 9, 10)],
        }
        without_buffer = service().plan(PlanningRequest(**base, buffer_minutes=0))
        self.assertIs(without_buffer.outcome, DecisionOutcome.CANDIDATES_FOUND)
        self.assertEqual(without_buffer.candidates[0].start, at(THURSDAY, 9))

        with_buffer = service().plan(PlanningRequest(**base, buffer_minutes=15))
        self.assertIs(with_buffer.outcome, DecisionOutcome.MANUAL_REQUIRED)
        self.assertEqual(with_buffer.candidates, [])

    def test_candidate_respects_buffer_on_both_sides(self):
        request = scenario_request(
            snapshot=[
                course(),
                exam(),
                make_item(
                    "synthetic-meeting",
                    "组会",
                    ScheduleKind.PERSONAL,
                    ScheduleFlexibility.FIXED,
                    span(THURSDAY, 12, 13),
                ),
            ],
            candidate_windows=[span(THURSDAY, 9, 13)],
            buffer_minutes=90,
        )
        decision = service().plan(request)
        self.assertTrue(decision.candidates)
        for candidate in decision.candidates:
            self.assertLessEqual(candidate.end, at(THURSDAY, 10, 30))


class RescheduleScopeTests(unittest.TestCase):
    """改期只在候选计算时排除自身原区间，无关日程一条都不能少。"""

    def _request(self, **overrides) -> PlanningRequest:
        fields = {
            "target": TargetSchedule(
                title="C 公司技术面试（改期）",
                time_range=span(WEDNESDAY, 14, 15, 30, 30),
            ),
            "snapshot": [
                course(),
                exam(),
                make_item(
                    "synthetic-interview-c",
                    "C 公司技术面试",
                    ScheduleKind.INTERVIEW,
                    ScheduleFlexibility.NEGOTIABLE,
                    span(WEDNESDAY, 14, 15, 30, 30),
                ),
            ],
            "candidate_windows": [span(THURSDAY, 9, 12)],
            "buffer_minutes": 15,
            "reschedule_item_id": "synthetic-interview-c",
        }
        fields.update(overrides)
        return PlanningRequest(**fields)

    def test_reschedule_conflicts_with_the_course_not_with_itself(self):
        decision = service().plan(self._request())
        self.assertTrue(decision.has_conflict)
        self.assertEqual(
            [entry.counterpart_item_id for entry in decision.conflicts],
            ["synthetic-course-db"],
        )

    def test_reschedule_keeps_unrelated_schedules_occupied(self):
        # 周四 09:00–12:00 里插入一条不可移动日程，候选必须绕开它。
        request = self._request(
            snapshot=[
                *self._request().snapshot,
                make_item(
                    "synthetic-lab",
                    "实验课",
                    ScheduleKind.COURSE,
                    ScheduleFlexibility.FIXED,
                    span(THURSDAY, 9, 10, 30, 30),
                ),
            ]
        )
        decision = service().plan(request)
        self.assertTrue(decision.candidates)
        for candidate in decision.candidates:
            self.assertGreaterEqual(candidate.start, at(THURSDAY, 10, 45))

    def test_reschedule_does_not_move_anything_by_itself(self):
        decision = service().plan(self._request())
        rules = {reason.rule for reason in decision.notes}
        self.assertIn(DecisionRule.RESCHEDULE_NEEDS_AGREEMENT, rules)
        # 原日程仍在快照里，输出只给建议。
        self.assertEqual(
            sorted(decision.snapshot_item_ids),
            ["synthetic-course-db", "synthetic-exam-a", "synthetic-interview-c"],
        )


class FlexibilitySemanticsTests(unittest.TestCase):
    """NEGOTIABLE 不等于已同意；PREFERRED 仍然占用时间。"""

    def _snapshot_with(self, flexibility: ScheduleFlexibility) -> list[ScheduleItem]:
        return [
            make_item(
                "synthetic-flexible",
                "可协商日程",
                ScheduleKind.PERSONAL,
                flexibility,
                span(WEDNESDAY, 14, 16),
            ),
            exam(),
        ]

    def test_negotiable_schedule_is_preserved_and_not_moved(self):
        request = scenario_request(snapshot=self._snapshot_with(ScheduleFlexibility.NEGOTIABLE))
        decision = service().plan(request)
        self.assertTrue(decision.has_conflict)
        preserved = decision.preserved[0]
        self.assertEqual(preserved.time_range, span(WEDNESDAY, 14, 16))
        self.assertIn(
            DecisionRule.NEGOTIABLE_NOT_AGREED,
            {reason.rule for reason in preserved.reasons},
        )

    def test_preferred_schedule_still_occupies_time(self):
        request = scenario_request(snapshot=self._snapshot_with(ScheduleFlexibility.PREFERRED))
        decision = service().plan(request)
        self.assertTrue(decision.has_conflict)
        self.assertIn(
            DecisionRule.PREFERRED_STILL_OCCUPIED,
            {reason.rule for reason in decision.preserved[0].reasons},
        )
        for candidate in decision.candidates:
            self.assertFalse(
                candidate.start < at(WEDNESDAY, 16) and candidate.end > at(WEDNESDAY, 14)
            )


class UnrelatedConflictTests(unittest.TestCase):
    """只处理与本次目标相关的冲突。"""

    def test_unrelated_snapshot_conflict_does_not_block_the_plan(self):
        overlapping_a = make_item(
            "synthetic-other-a",
            "无关日程 A",
            ScheduleKind.PERSONAL,
            ScheduleFlexibility.FIXED,
            span(THURSDAY, 9, 10),
        )
        overlapping_b = make_item(
            "synthetic-other-b",
            "无关日程 B",
            ScheduleKind.PERSONAL,
            ScheduleFlexibility.FIXED,
            span(THURSDAY, 9, 10, 30, 30),
        )
        request = scenario_request(
            target=TargetSchedule(
                title="B 公司技术面试", time_range=span(THURSDAY, 14, 15)
            ),
            snapshot=[course(), exam(), overlapping_a, overlapping_b],
        )
        decision = service().plan(request)
        self.assertIs(decision.outcome, DecisionOutcome.NO_CONFLICT)
        self.assertFalse(decision.has_conflict)
        self.assertIn(
            DecisionRule.UNRELATED_CONFLICT_IGNORED,
            {reason.rule for reason in decision.notes},
        )


class PreferenceSortingTests(unittest.TestCase):
    """先排除不可行方案，再按用户明确偏好与时间顺序稳定排序。"""

    def test_default_order_is_chronological(self):
        decision = service().plan(scenario_request())
        starts = [candidate.start for candidate in decision.candidates]
        self.assertEqual(starts, sorted(starts))

    def test_later_direction_reverses_order(self):
        decision = service().plan(
            scenario_request(
                preferences=PlanningPreference(direction=PreferenceDirection.LATER)
            )
        )
        starts = [candidate.start for candidate in decision.candidates]
        self.assertEqual(starts, sorted(starts, reverse=True))

    def test_preferred_window_sorts_first(self):
        decision = service().plan(
            scenario_request(
                preferences=PlanningPreference(preferred_window=span(THURSDAY, 13, 18))
            )
        )
        self.assertEqual(decision.candidates[0].start, at(THURSDAY, 14))
        self.assertTrue(decision.candidates[0].in_preferred_window)
        self.assertIn(
            DecisionRule.SORTED_BY_PREFERRED_WINDOW,
            {reason.rule for reason in decision.notes},
        )

    def test_preference_never_makes_an_infeasible_slot_feasible(self):
        decision = service().plan(
            scenario_request(
                candidate_windows=[span(WEDNESDAY, 16, 17)],
                preferences=PlanningPreference(preferred_window=span(WEDNESDAY, 16, 17)),
            )
        )
        self.assertIs(decision.outcome, DecisionOutcome.MANUAL_REQUIRED)
        self.assertEqual(decision.candidates, [])


class InputValidationTests(unittest.TestCase):
    """输入不成立时明确报错，不静默降级。"""

    def test_duplicate_snapshot_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            scenario_request(snapshot=[course(), course()])

    def test_reschedule_target_must_exist_in_snapshot(self):
        with self.assertRaises(ValueError):
            scenario_request(reschedule_item_id="missing")

    def test_target_duration_must_be_whole_minutes(self):
        with self.assertRaises(ValueError):
            TargetSchedule(
                title="B 公司技术面试",
                time_range=TimeRange(
                    start=at(THURSDAY, 10, 0), end=at(THURSDAY, 10, 0) + timedelta(seconds=90)
                ),
            )

    def test_reserved_target_id_is_rejected_in_snapshot(self):
        with self.assertRaises(ValueError):
            scenario_request(
                snapshot=[course()],
                reschedule_item_id="__planning_target__",
            )

    def test_empty_candidate_windows_are_rejected(self):
        with self.assertRaises(ValueError):
            scenario_request(candidate_windows=[])

    def test_clock_must_be_timezone_aware(self):
        broken = ConflictDecisionService(clock=lambda: datetime(2026, 12, 15, 9, 0))
        with self.assertRaises(PlanningInputError):
            broken.plan(scenario_request())

    def test_invalid_mixed_timezone_snapshot_is_a_planning_error(self):
        other_zone = make_item(
            "synthetic-ny",
            "纽约日程",
            ScheduleKind.PERSONAL,
            ScheduleFlexibility.FIXED,
            TimeRange(
                start=datetime(2026, 12, 17, 9, 0, tzinfo=ZoneInfo("America/New_York")),
                end=datetime(2026, 12, 17, 10, 0, tzinfo=ZoneInfo("America/New_York")),
            ),
        )
        with self.assertRaises(PlanningInputError):
            service().plan(scenario_request(snapshot=[course(), other_zone]))

    def test_planning_error_is_a_value_error(self):
        self.assertTrue(issubclass(PlanningError, ValueError))


class ServiceSurfaceTests(unittest.TestCase):
    """给 L5-B 用的调用面必须小而稳定。"""

    def test_functional_entry_matches_service_entry(self):
        request = scenario_request()
        self.assertEqual(
            decide(request, clock=lambda: PLANNED_AT).model_dump(),
            service().plan(request).model_dump(),
        )

    def test_planned_at_comes_from_injected_clock(self):
        self.assertEqual(service().plan(scenario_request()).planned_at, PLANNED_AT)

    def test_service_holds_no_repository(self):
        self.assertFalse(hasattr(service(), "_repository"))

    def test_candidate_and_preserved_models_are_the_public_types(self):
        decision = service().plan(scenario_request())
        self.assertIsInstance(decision.candidates[0], CandidateProposal)
        self.assertIsInstance(decision.preserved[0], PreservedSchedule)


if __name__ == "__main__":
    unittest.main()
