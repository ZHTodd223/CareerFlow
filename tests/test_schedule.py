"""B3 合成数据测试：日程模型与确定性纯函数。

全部时间、人员与日程均为虚构测试数据；不联网、不调用模型、不使用当前时间。
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import unittest
from pydantic import ValidationError

from career.schedule import ConflictResult, FreeSlot, ScheduleItem, TimeRange
from career.schedule.conflict import (
    MAX_BUFFER_MINUTES,
    detect_conflicts,
    find_free_slots,
    suggest_candidate_slots,
)
from career.schedule.models import (
    ConflictCheckResult,
    ConflictKind,
    ScheduleConflictError,
    ScheduleError,
    ScheduleFlexibility,
    ScheduleKind,
    ScheduleValidationError,
)

BEIJING = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")
UTC = timezone.utc
DAY = 17
FIXED = datetime(2026, 12, DAY, 8, 0, tzinfo=BEIJING)


def at(hour: int, minute: int = 0, second: int = 0, *, day: int = DAY, microsecond: int = 0) -> datetime:
    """合成北京时间，默认 2026-12-17。"""
    return datetime(2026, 12, day, hour, minute, second, microsecond, tzinfo=BEIJING)


def span(start: datetime, end: datetime) -> TimeRange:
    return TimeRange(start=start, end=end)


def make_item(item_id: str, start: datetime, end: datetime, **overrides) -> ScheduleItem:
    """构造一条合成日程；overrides 可替换模型字段以测试边界。"""
    fields = {
        "item_id": item_id,
        "title": f"合成日程 {item_id}",
        "time_range": span(start, end),
        "created_at": FIXED,
        "updated_at": FIXED,
    }
    fields.update(overrides)
    return ScheduleItem(**fields)


class ScheduleModelTests(unittest.TestCase):
    def test_time_range_accepts_aware_half_open_endpoints(self):
        value = span(at(9), at(10))
        self.assertEqual(value.start, at(9))
        self.assertEqual(value.end, at(10))

    def test_time_range_rejects_naive_endpoints(self):
        for start, end in [
            (datetime(2026, 12, DAY, 9), at(10)),
            (at(9), datetime(2026, 12, DAY, 10)),
            (datetime(2026, 12, DAY, 9), datetime(2026, 12, DAY, 10)),
        ]:
            with self.subTest(start=start, end=end), self.assertRaises(ValidationError):
                TimeRange(start=start, end=end)

    def test_time_range_rejects_zero_or_reversed_duration(self):
        for start, end in [(at(9), at(9)), (at(10), at(9))]:
            with self.subTest(start=start, end=end), self.assertRaises(ValidationError):
                span(start, end)

    def test_time_range_forbids_extra_fields(self):
        with self.assertRaises(ValidationError):
            TimeRange(start=at(9), end=at(10), label="合成")

    def test_time_range_enforces_reasonable_year_bounds(self):
        for start, end in [
            (datetime(1899, 12, 31, 23, tzinfo=UTC), datetime(1900, 1, 1, 1, tzinfo=UTC)),
            (datetime(2200, 12, 31, 23, tzinfo=UTC), datetime(2201, 1, 1, 1, tzinfo=UTC)),
        ]:
            with self.subTest(start=start, end=end), self.assertRaises(ValidationError):
                span(start, end)
        self.assertEqual(span(datetime(1900, 1, 1, tzinfo=UTC), datetime(1900, 1, 1, 1, tzinfo=UTC)).start.year, 1900)
        self.assertEqual(span(datetime(2200, 12, 31, 23, tzinfo=UTC), datetime(2200, 12, 31, 23, 30, tzinfo=UTC)).end.year, 2200)

    def test_schedule_item_defaults_whitespace_and_values(self):
        item = ScheduleItem(
            item_id="  synthetic-1  ",
            title="  合成面试  ",
            time_range=span(at(10), at(11)),
            location="  线上  ",
            note="  仅用于测试  ",
            created_at=FIXED,
            updated_at=FIXED,
        )
        self.assertEqual(item.item_id, "synthetic-1")
        self.assertEqual(item.title, "合成面试")
        self.assertEqual(item.location, "线上")
        self.assertEqual(item.note, "仅用于测试")
        self.assertIs(item.kind, ScheduleKind.OTHER)
        self.assertIs(item.flexibility, ScheduleFlexibility.NEGOTIABLE)
        self.assertIsNone(item.linked_application_id)

    def test_schedule_item_accepts_all_documented_enums(self):
        self.assertEqual(
            [kind.value for kind in ScheduleKind],
            ["course", "exam", "interview", "personal", "other"],
        )
        self.assertEqual(
            [value.value for value in ScheduleFlexibility],
            ["fixed", "negotiable", "preferred"],
        )

    def test_schedule_item_rejects_invalid_text_and_lengths(self):
        invalid_fields = [
            {"title": "   "},
            {"title": "测" * 201},
            {"location": "地" * 201},
            {"note": "注" * 1001},
            {"unexpected": "禁止"},
        ]
        for overrides in invalid_fields:
            with self.subTest(overrides=overrides), self.assertRaises(ValidationError):
                make_item("synthetic-1", at(9), at(10), **overrides)

    def test_schedule_item_requires_aware_timestamps(self):
        naive = datetime(2026, 12, DAY, 8)
        for overrides in [
            {"created_at": naive},
            {"updated_at": naive},
            {"created_at": datetime(2026, 12, DAY, 8)},
        ]:
            with self.subTest(overrides=overrides), self.assertRaises(ValidationError):
                make_item("synthetic-1", at(9), at(10), **overrides)

    def test_conflict_result_valid_overlap_and_buffer_shapes(self):
        overlap = ConflictResult(
            kind=ConflictKind.OVERLAP,
            first_item_id="a",
            second_item_id="b",
            overlap_start=at(10),
            overlap_end=at(11),
            overlap_seconds=3600,
            gap_seconds=0,
            required_buffer_seconds=900,
            buffer_shortfall_seconds=0,
        )
        self.assertIsNone(overlap.gap_start)
        buffered = ConflictResult(
            kind=ConflictKind.BUFFER_VIOLATION,
            first_item_id="a",
            second_item_id="b",
            overlap_seconds=0,
            gap_start=at(10),
            gap_end=at(10, 10),
            gap_seconds=600,
            required_buffer_seconds=900,
            buffer_shortfall_seconds=300,
        )
        self.assertIsNone(buffered.overlap_start)
        self.assertIsNone(buffered.overlap_end)

    def test_conflict_result_rejects_contradictory_facts(self):
        overlap = {
            "kind": ConflictKind.OVERLAP,
            "first_item_id": "a",
            "second_item_id": "b",
            "overlap_start": at(10),
            "overlap_end": at(11),
            "overlap_seconds": 3600,
            "gap_seconds": 0,
            "required_buffer_seconds": 0,
            "buffer_shortfall_seconds": 0,
        }
        buffered = {
            "kind": ConflictKind.BUFFER_VIOLATION,
            "first_item_id": "a",
            "second_item_id": "b",
            "overlap_seconds": 0,
            "gap_start": at(10),
            "gap_end": at(10, 10),
            "gap_seconds": 600,
            "required_buffer_seconds": 900,
            "buffer_shortfall_seconds": 300,
        }
        invalid = [
            overlap | {"overlap_seconds": 0},
            overlap | {"overlap_start": None},
            overlap | {"overlap_end": None},
            overlap | {"gap_seconds": 1},
            overlap | {"buffer_shortfall_seconds": 1},
            overlap | {"gap_start": at(10)},
            buffered | {"overlap_seconds": 1},
            buffered | {"overlap_start": at(10)},
            buffered | {"gap_start": None},
            buffered | {"gap_end": None},
            buffered | {"buffer_shortfall_seconds": 0},
            buffered | {"required_buffer_seconds": 1000},
        ]
        for values in invalid:
            with self.subTest(kind=values["kind"], values=values), self.assertRaises(
                ValidationError
            ):
                ConflictResult(**values)

    def test_free_slot_requires_positive_seconds_and_aware_times(self):
        self.assertEqual(FreeSlot(start=at(9), end=at(10), duration_seconds=3600).duration_seconds, 3600)
        for values in [
            {"start": at(9), "end": at(10), "duration_seconds": 0},
            {"start": datetime(2026, 12, DAY, 9), "end": at(10), "duration_seconds": 3600},
        ]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                FreeSlot(**values)

    def test_conflict_check_result_enforces_summary_consistency(self):
        checked = ConflictCheckResult(
            has_conflict=False, conflicts=[], checked_at=FIXED, buffer_minutes=15
        )
        self.assertFalse(checked.has_conflict)
        with self.assertRaises(ValidationError):
            ConflictCheckResult(has_conflict=True, conflicts=[], checked_at=FIXED)
        with self.assertRaises(ValidationError):
            ConflictCheckResult(has_conflict=False, checked_at=FIXED, buffer_minutes=-1)
        conflict = detect_conflicts(
            [make_item("a", at(9), at(9, 50)), make_item("b", at(9, 55), at(10, 30))],
            buffer_minutes=15,
        )[0]
        with self.assertRaises(ValidationError):
            ConflictCheckResult(
                has_conflict=True,
                conflicts=[conflict],
                checked_at=FIXED,
                buffer_minutes=10,
            )

    def test_public_package_exports_only_contract_names(self):
        import career.schedule as schedule

        self.assertEqual(
            schedule.__all__,
            ["ScheduleItem", "TimeRange", "ConflictResult", "FreeSlot", "ScheduleService"],
        )
        self.assertIs(schedule.ScheduleItem, ScheduleItem)
        self.assertIs(schedule.TimeRange, TimeRange)
        self.assertIs(schedule.ConflictResult, ConflictResult)
        self.assertIs(schedule.FreeSlot, FreeSlot)

    def test_schedule_error_hierarchy_keeps_standard_exception_compatibility(self):
        self.assertTrue(issubclass(ScheduleError, ValueError))
        self.assertTrue(issubclass(ScheduleValidationError, ScheduleError))
        self.assertTrue(issubclass(ScheduleConflictError, ScheduleError))
        with self.assertRaises(ScheduleValidationError):
            detect_conflicts([], buffer_minutes=-1)


class DetectConflictTests(unittest.TestCase):
    def test_empty_and_single_item_have_no_conflict(self):
        self.assertEqual(detect_conflicts([]), [])
        self.assertEqual(detect_conflicts([], buffer_minutes=15), [])
        self.assertEqual(detect_conflicts([make_item("a", at(9), at(10))], buffer_minutes=15), [])

    def test_adjacent_ranges_do_not_conflict_without_buffer(self):
        items = [make_item("a", at(9), at(10)), make_item("b", at(10), at(11))]
        self.assertEqual(detect_conflicts(items), [])
        self.assertEqual(detect_conflicts(items, buffer_minutes=0), [])

    def test_user_example_is_buffer_violation_not_overlap(self):
        items = [
            make_item("course", at(9), at(10), kind=ScheduleKind.COURSE),
            make_item("interview", at(10, 10), at(11), kind=ScheduleKind.INTERVIEW),
        ]
        conflicts = detect_conflicts(items, buffer_minutes=15)
        self.assertEqual(len(conflicts), 1)
        conflict = conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual((conflict.first_item_id, conflict.second_item_id), ("course", "interview"))
        self.assertEqual(conflict.overlap_seconds, 0)
        self.assertIsNone(conflict.overlap_start)
        self.assertIsNone(conflict.overlap_end)
        self.assertEqual(conflict.gap_start, at(10))
        self.assertEqual(conflict.gap_end, at(10, 10))
        self.assertEqual(conflict.gap_seconds, 600)
        self.assertEqual(conflict.required_buffer_seconds, 900)
        self.assertEqual(conflict.buffer_shortfall_seconds, 300)

    def test_adjacent_with_positive_buffer_is_buffer_violation(self):
        items = [make_item("a", at(9), at(10)), make_item("b", at(10), at(11))]
        conflict = detect_conflicts(items, buffer_minutes=15)[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual(conflict.overlap_seconds, 0)
        self.assertEqual(conflict.gap_start, at(10))
        self.assertEqual(conflict.gap_end, at(10))
        self.assertEqual(conflict.gap_seconds, 0)
        self.assertEqual(conflict.required_buffer_seconds, 900)
        self.assertEqual(conflict.buffer_shortfall_seconds, 900)

    def test_exact_buffer_is_enough_and_one_second_short_is_not(self):
        enough = [make_item("a", at(9), at(10)), make_item("b", at(10, 15), at(11))]
        self.assertEqual(detect_conflicts(enough, buffer_minutes=15), [])
        short = [
            make_item("a", at(9), at(10)),
            make_item("b", at(10, 14, 59), at(11)),
        ]
        conflict = detect_conflicts(short, buffer_minutes=15)[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual(conflict.gap_seconds, 899)
        self.assertEqual(conflict.buffer_shortfall_seconds, 1)

    def test_buffer_zero_reports_no_buffer_violations_even_with_tiny_gap(self):
        items = [make_item("a", at(9), at(10)), make_item("b", at(10, 0, 1), at(11))]
        self.assertEqual(detect_conflicts(items, buffer_minutes=0), [])

    def test_complete_containment_overlap_seconds(self):
        conflicts = detect_conflicts(
            [make_item("outer", at(9), at(12)), make_item("inner", at(10), at(11))],
            buffer_minutes=15,
        )
        self.assertEqual(len(conflicts), 1)
        conflict = conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.OVERLAP)
        self.assertEqual(conflict.overlap_start, at(10))
        self.assertEqual(conflict.overlap_end, at(11))
        self.assertEqual(conflict.overlap_seconds, 3600)
        self.assertEqual(conflict.gap_seconds, 0)
        self.assertIsNone(conflict.gap_start)
        self.assertIsNone(conflict.gap_end)
        self.assertEqual(conflict.required_buffer_seconds, 900)
        self.assertEqual(conflict.buffer_shortfall_seconds, 0)

    def test_partial_overlap_seconds(self):
        conflict = detect_conflicts(
            [make_item("a", at(9), at(10, 30)), make_item("b", at(10), at(11))]
        )[0]
        self.assertIs(conflict.kind, ConflictKind.OVERLAP)
        self.assertEqual(conflict.overlap_seconds, 1800)
        self.assertEqual((conflict.overlap_start, conflict.overlap_end), (at(10), at(10, 30)))

    def test_subminute_overlap_is_not_truncated_to_zero(self):
        conflict = detect_conflicts(
            [make_item("a", at(9), at(10)), make_item("b", at(9, 59, 30), at(10, 30))]
        )[0]
        self.assertIs(conflict.kind, ConflictKind.OVERLAP)
        self.assertEqual(conflict.overlap_seconds, 30)
        self.assertEqual(conflict.overlap_start, at(9, 59, 30))
        self.assertEqual(conflict.overlap_end, at(10))

    def test_one_second_and_full_identical_interval_are_overlaps(self):
        one = detect_conflicts(
            [make_item("a", at(9), at(10)), make_item("b", at(9, 59, 59), at(10, 30))]
        )[0]
        self.assertEqual(one.overlap_seconds, 1)
        same = detect_conflicts(
            [make_item("a", at(9), at(10)), make_item("b", at(9), at(10))]
        )[0]
        self.assertEqual(same.overlap_seconds, 3600)

    def test_overlap_wins_over_buffer_violation_and_is_reported_once(self):
        items = [make_item("a", at(9), at(10, 10)), make_item("b", at(10), at(11))]
        conflicts = detect_conflicts(items, buffer_minutes=15)
        self.assertEqual(len(conflicts), 1)
        conflict = conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.OVERLAP)
        self.assertEqual(conflict.overlap_seconds, 600)
        self.assertEqual((conflict.overlap_start, conflict.overlap_end), (at(10), at(10, 10)))
        self.assertEqual(conflict.required_buffer_seconds, 900)
        self.assertEqual(conflict.buffer_shortfall_seconds, 0)
        self.assertEqual(conflict.gap_seconds, 0)

    def test_disjoint_with_enough_gap_has_no_conflict(self):
        items = [make_item("a", at(9), at(10)), make_item("b", at(11), at(12))]
        self.assertEqual(detect_conflicts(items, buffer_minutes=30), [])

    def test_reverse_input_reports_chronological_gap_but_keeps_input_pair_order(self):
        items = [make_item("interview", at(10, 10), at(11)), make_item("course", at(9), at(10))]
        conflict = detect_conflicts(items, buffer_minutes=15)[0]
        self.assertEqual((conflict.first_item_id, conflict.second_item_id), ("interview", "course"))
        self.assertEqual((conflict.gap_start, conflict.gap_end), (at(10), at(10, 10)))

    def test_conflicts_sorted_by_pair_ids_and_repeatable(self):
        items = [
            make_item("z", at(9), at(11)),
            make_item("a", at(9, 30), at(12)),
            make_item("m", at(10), at(10, 30)),
        ]
        first = detect_conflicts(items)
        second = detect_conflicts(items)
        self.assertEqual(first, second)
        self.assertEqual(
            [(c.first_item_id, c.second_item_id) for c in first],
            [("a", "m"), ("z", "a"), ("z", "m")],
        )
        self.assertTrue(all(c.kind is ConflictKind.OVERLAP for c in first))

    def test_suggested_conflict_pair_ids_are_input_order_before_sorting(self):
        items = [
            make_item("z", at(9), at(11)),
            make_item("a", at(9, 30), at(12)),
        ]
        conflict = detect_conflicts(items)[0]
        self.assertEqual((conflict.first_item_id, conflict.second_item_id), ("z", "a"))
        # 输出仍然按 (first_item_id, second_item_id) 排序，这里只有一个元素。
        self.assertEqual(len(detect_conflicts(items)), 1)

    def test_timezone_mismatch_raises_value_error(self):
        utc_item = make_item(
            "utc",
            datetime(2026, 12, DAY, 1, 30, tzinfo=UTC),
            datetime(2026, 12, DAY, 2, 0, tzinfo=UTC),
        )
        with self.assertRaises(ValueError):
            detect_conflicts([make_item("bj", at(9), at(10)), utc_item])

    def test_mismatched_timezones_inside_one_range_raise_value_error(self):
        item = make_item(
            "mixed",
            at(9),
            datetime(2026, 12, DAY, 2, 0, tzinfo=UTC),
        )
        self.assertEqual(item.time_range.end, at(10))
        with self.assertRaises(ValueError):
            detect_conflicts([item])

    def test_naive_constructed_input_is_rejected_defensively(self):
        naive = TimeRange.model_construct(
            start=datetime(2026, 12, DAY, 9), end=datetime(2026, 12, DAY, 10)
        )
        item = make_item("x", at(9), at(10)).model_copy(update={"time_range": naive})
        with self.assertRaises(ValueError):
            detect_conflicts([item])

    def test_subsecond_time_is_rejected_not_silently_truncated(self):
        items = [
            make_item("a", at(9), at(10)),
            make_item("b", at(9, 59, 59, microsecond=500000), at(10, 30)),
        ]
        with self.assertRaises(ValueError):
            detect_conflicts(items)
        with self.assertRaises(ValueError):
            find_free_slots([], span(at(9), at(10, microsecond=1)))

    def test_invalid_buffer_values_are_rejected(self):
        for value in [-1, 1.5, True, "15", None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                detect_conflicts([], buffer_minutes=value)

    def test_duplicate_item_ids_are_rejected_instead_of_self_conflict(self):
        first = make_item("duplicate", at(9), at(10))
        second = make_item("duplicate", at(11), at(12))
        with self.assertRaises(ScheduleConflictError):
            detect_conflicts([first, second])
        with self.assertRaises(ScheduleConflictError):
            detect_conflicts([first, first])

    def test_extreme_buffer_parameters_are_validation_errors_not_overflow(self):
        window = span(at(9), at(10))
        for value in [MAX_BUFFER_MINUTES + 1, 10**30, 10**100]:
            with self.subTest(digits=len(str(value))):
                with self.assertRaises(ScheduleValidationError):
                    detect_conflicts([], buffer_minutes=value)
                with self.assertRaises(ScheduleValidationError):
                    find_free_slots([], window, buffer_minutes=value)
                with self.assertRaises(ScheduleValidationError):
                    find_free_slots(
                        [window], span(at(8), at(11)), buffer_minutes=value
                    )
                with self.assertRaises(ScheduleValidationError):
                    suggest_candidate_slots(
                        [], window, duration_minutes=30, buffer_minutes=value
                    )

    def test_largest_supported_buffer_remains_computable_without_overflow(self):
        busy = span(at(10), at(11))
        window = span(at(9), at(12))
        self.assertEqual(
            find_free_slots(
                [busy], window, min_minutes=0, buffer_minutes=MAX_BUFFER_MINUTES
            ),
            [],
        )
        conflicts = detect_conflicts(
            [make_item("a", at(9), at(10)), make_item("b", at(12), at(13))],
            buffer_minutes=MAX_BUFFER_MINUTES,
        )
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0].required_buffer_seconds, MAX_BUFFER_MINUTES * 60)


class FreeSlotTests(unittest.TestCase):
    def assertSlot(self, slot: FreeSlot, start: datetime, end: datetime, seconds: int):
        self.assertEqual(slot.start, start)
        self.assertEqual(slot.end, end)
        self.assertEqual(slot.duration_seconds, seconds)
        self.assertEqual(slot.end - slot.start, timedelta(seconds=seconds))

    def test_empty_busy_returns_whole_window_with_seconds(self):
        slots = find_free_slots([], span(at(9), at(10, 30)))
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(9), at(10, 30), 5400)

    def test_window_shorter_than_min_threshold_is_filtered(self):
        self.assertEqual(find_free_slots([], span(at(9), at(9, 20))), [])
        slots = find_free_slots([], span(at(9), at(9, 20)), min_minutes=20)
        self.assertSlot(slots[0], at(9), at(9, 20), 1200)

    def test_minimum_threshold_is_inclusive_to_the_second(self):
        included = find_free_slots(
            [span(at(9, 30), at(10))], span(at(9), at(10)), min_minutes=30
        )
        self.assertEqual(len(included), 1)
        self.assertSlot(included[0], at(9), at(9, 30), 1800)
        excluded = find_free_slots(
            [span(at(9, 29, 59), at(10))], span(at(9), at(10)), min_minutes=30
        )
        self.assertEqual(excluded, [])

    def test_min_zero_keeps_short_positive_gaps(self):
        slots = find_free_slots(
            [span(at(9), at(9, 30)), span(at(9, 30, 1), at(10))],
            span(at(9), at(10)),
            min_minutes=0,
        )
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(9, 30), at(9, 30, 1), 1)

    def test_busy_interval_splits_window_into_ordered_gaps(self):
        slots = find_free_slots(
            [span(at(10), at(11))], span(at(9), at(12)), min_minutes=30
        )
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(9), at(10), 3600)
        self.assertSlot(slots[1], at(11), at(12), 3600)

    def test_short_subminute_busy_and_gaps_keep_second_precision(self):
        slots = find_free_slots(
            [span(at(10), at(10, 0, 30))],
            span(at(9), at(10, 1)),
            min_minutes=0,
        )
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(9), at(10), 3600)
        self.assertSlot(slots[1], at(10, 0, 30), at(10, 1), 30)

    def test_outside_busy_does_not_affect_free_time_without_buffer(self):
        busy = [span(at(7), at(8)), span(at(9), at(10)), span(at(13), at(14))]
        slots = find_free_slots(busy, span(at(9), at(12)))
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(10), at(12), 7200)

    def test_touching_window_boundaries_do_not_occupy_window(self):
        busy = [span(at(8), at(9)), span(at(12), at(13))]
        slots = find_free_slots(busy, span(at(9), at(12)))
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(9), at(12), 10800)

    def test_partial_overlap_and_covering_busy_are_clipped(self):
        partial = find_free_slots(
            [span(at(8, 30), at(9, 30)), span(at(11, 30), at(13))],
            span(at(9), at(12)),
            min_minutes=0,
        )
        self.assertEqual(len(partial), 1)
        self.assertSlot(partial[0], at(9, 30), at(11, 30), 7200)
        self.assertEqual(
            find_free_slots([span(at(8), at(13))], span(at(9), at(12))), []
        )
        self.assertEqual(
            find_free_slots([span(at(9), at(12))], span(at(9), at(12))), []
        )

    def test_buffer_expands_both_sides_of_busy(self):
        slots = find_free_slots(
            [span(at(10), at(10, 30))],
            span(at(9), at(12)),
            min_minutes=0,
            buffer_minutes=15,
        )
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(9), at(9, 45), 2700)
        self.assertSlot(slots[1], at(10, 45), at(12), 4500)
        self.assertEqual(
            find_free_slots(
                [span(at(9, 15), at(10, 45))],
                span(at(9), at(11)),
                min_minutes=0,
                buffer_minutes=15,
            ),
            [],
        )

    def test_buffer_from_outside_busy_intrudes_into_window(self):
        slots = find_free_slots(
            [span(at(8), at(9)), span(at(12), at(13))],
            span(at(9), at(12)),
            min_minutes=30,
            buffer_minutes=15,
        )
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(9, 15), at(11, 45), 9000)

    def test_contained_overlapping_and_unsorted_busy_are_merged(self):
        busy = [
            span(at(11), at(12)),
            span(at(10), at(11)),
            span(at(10, 30), at(10, 45)),
            span(at(9, 45), at(10, 15)),
        ]
        slots = find_free_slots(busy, span(at(9), at(13)), min_minutes=0)
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(9), at(9, 45), 2700)
        self.assertSlot(slots[1], at(12), at(13), 3600)

    def test_busy_buffers_merge_before_complement(self):
        slots = find_free_slots(
            [span(at(11, 15), at(12)), span(at(10), at(11))],
            span(at(9), at(13)),
            min_minutes=0,
            buffer_minutes=15,
        )
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(9), at(9, 45), 2700)
        self.assertSlot(slots[1], at(12, 15), at(13), 2700)

    def test_cross_midnight_window_and_busy(self):
        window = span(at(23, 30), at(1, 0, day=18))
        busy = [span(at(0, day=18), at(0, 30, day=18))]
        slots = find_free_slots(busy, window)
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(23, 30), at(0, day=18), 1800)
        self.assertSlot(slots[1], at(0, 30, day=18), at(1, day=18), 1800)
        self.assertEqual(find_free_slots(busy, window, min_minutes=31), [])
        self.assertEqual(find_free_slots([], window, min_minutes=91), [])

    def test_cross_midnight_buffer_can_remove_both_sides(self):
        slots = find_free_slots(
            [span(at(0, day=18), at(0, 20, day=18))],
            span(at(23, 45), at(0, 35, day=18)),
            min_minutes=0,
            buffer_minutes=15,
        )
        self.assertEqual(slots, [])

    def test_no_free_slots_returns_empty_list(self):
        self.assertEqual(
            find_free_slots(
                [span(at(8), at(12)), span(at(11), at(14))],
                span(at(9), at(13)),
            ),
            [],
        )

    def test_find_free_does_not_mutate_busy(self):
        busy = [span(at(10), at(11)), span(at(9), at(9, 30))]
        before = [item.model_dump() for item in busy]
        find_free_slots(busy, span(at(8), at(12)), min_minutes=0, buffer_minutes=15)
        self.assertEqual([item.model_dump() for item in busy], before)

    def test_invalid_numeric_arguments_raise_value_error(self):
        window = span(at(9), at(12))
        invalid = [
            {"min_minutes": -1},
            {"min_minutes": 1.5},
            {"min_minutes": True},
            {"buffer_minutes": -1},
            {"buffer_minutes": False},
            {"buffer_minutes": "15"},
        ]
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                find_free_slots([], window, **kwargs)

    def test_timezone_mismatch_between_busy_and_window_raises(self):
        with self.assertRaises(ValueError):
            find_free_slots(
                [span(datetime(2026, 12, DAY, 1, tzinfo=UTC), datetime(2026, 12, DAY, 2, tzinfo=UTC))],
                span(at(9), at(12)),
            )
        with self.assertRaises(ValueError):
            find_free_slots(
                [],
                span(at(9), datetime(2026, 12, DAY, 4, tzinfo=UTC)),
            )

    def test_naive_busy_is_rejected_defensively(self):
        naive = TimeRange.model_construct(
            start=datetime(2026, 12, DAY, 10), end=datetime(2026, 12, DAY, 11)
        )
        with self.assertRaises(ValueError):
            find_free_slots([naive], span(at(9), at(12)))

    def test_absurdly_large_buffer_is_a_validation_error_not_overflow(self):
        with self.assertRaises(ScheduleValidationError):
            find_free_slots(
                [span(at(10), at(11))],
                span(at(9), at(12)),
                buffer_minutes=5_000_000_000,
            )


class CandidateSlotTests(unittest.TestCase):
    def test_empty_schedule_returns_whole_window_not_clipped_to_demand(self):
        slots = suggest_candidate_slots(
            [], span(at(9), at(12)), duration_minutes=45
        )
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0].start, at(9))
        self.assertEqual(slots[0].end, at(12))
        self.assertEqual(slots[0].duration_seconds, 10800)

    def test_candidates_are_chronological_regardless_of_input_order_and_kind(self):
        items = [
            make_item("later", at(14, 30), at(15), kind=ScheduleKind.PERSONAL, flexibility=ScheduleFlexibility.PREFERRED),
            make_item("first", at(9, 30), at(10), kind=ScheduleKind.COURSE, flexibility=ScheduleFlexibility.FIXED),
            make_item("middle", at(12), at(13), kind=ScheduleKind.EXAM, flexibility=ScheduleFlexibility.NEGOTIABLE),
        ]
        slots = suggest_candidate_slots(
            items, span(at(9), at(16)), duration_minutes=45
        )
        self.assertEqual([(slot.start, slot.end) for slot in slots], [
            (at(10), at(12)),
            (at(13), at(14, 30)),
            (at(15), at(16)),
        ])
        self.assertEqual([slot.duration_seconds for slot in slots], [7200, 5400, 3600])

    def test_every_kind_and_flexibility_blocks_time_equally(self):
        window = span(at(9), at(11))
        fixed = suggest_candidate_slots(
            [make_item("x", at(9), at(11), kind=ScheduleKind.COURSE, flexibility=ScheduleFlexibility.FIXED)],
            window,
            duration_minutes=30,
        )
        preferred = suggest_candidate_slots(
            [make_item("y", at(9), at(11), kind=ScheduleKind.PERSONAL, flexibility=ScheduleFlexibility.PREFERRED)],
            window,
            duration_minutes=30,
        )
        self.assertEqual(fixed, [])
        self.assertEqual(preferred, [])

    def test_duration_threshold_excludes_short_gaps_and_includes_exact(self):
        items = [
            make_item("a", at(9, 30), at(10)),
            make_item("b", at(10, 44, 59), at(12)),
        ]
        slots = suggest_candidate_slots(
            items, span(at(9), at(12)), duration_minutes=45
        )
        # 10:00–10:44:59 只有 2699 秒，不够 45 分钟；第二段末尾无更多满足项。
        self.assertEqual(slots, [])
        items[1] = make_item("b", at(10, 45), at(12))
        slots = suggest_candidate_slots(
            items, span(at(9), at(12)), duration_minutes=45
        )
        self.assertEqual(len(slots), 1)
        self.assertEqual((slots[0].start, slots[0].duration_seconds), (at(10), 2700))

    def test_limit_returns_earliest_n_and_zero_returns_empty(self):
        items = [
            make_item("a", at(9, 30), at(10)),
            make_item("b", at(12), at(13)),
            make_item("c", at(14, 30), at(15)),
        ]
        window = span(at(9), at(16))
        two = suggest_candidate_slots(items, window, duration_minutes=45, limit=2)
        self.assertEqual([(slot.start, slot.end) for slot in two], [(at(10), at(12)), (at(13), at(14, 30))])
        self.assertEqual(suggest_candidate_slots(items, window, duration_minutes=45, limit=0), [])
        self.assertEqual(len(suggest_candidate_slots(items, window, duration_minutes=45, limit=99)), 3)

    def test_candidate_generation_reserves_buffer_and_filters_demand(self):
        items = [make_item("interview", at(10), at(11), kind=ScheduleKind.INTERVIEW)]
        window = span(at(9), at(12))
        exact = suggest_candidate_slots(
            items, window, duration_minutes=45, buffer_minutes=15
        )
        self.assertEqual([(slot.start, slot.end) for slot in exact], [(at(9), at(9, 45)), (at(11, 15), at(12))])
        self.assertEqual(
            suggest_candidate_slots(items, window, duration_minutes=46, buffer_minutes=15),
            [],
        )

    def test_candidates_span_midnight_and_are_deterministic(self):
        items = [make_item("busy", at(23, 45), at(0, 15, day=18))]
        window = span(at(23, 30), at(1, 0, day=18))
        first = suggest_candidate_slots(items, window, duration_minutes=20, buffer_minutes=0)
        second = suggest_candidate_slots(items, window, duration_minutes=20, buffer_minutes=0)
        self.assertEqual(first, second)
        self.assertEqual([(slot.start, slot.end) for slot in first], [(at(0, 15, day=18), at(1, day=18))])
        self.assertEqual(first[0].duration_seconds, 2700)

    def test_invalid_candidate_parameters_raise_value_error(self):
        window = span(at(9), at(12))
        invalid = [
            {"duration_minutes": 0},
            {"duration_minutes": -5},
            {"duration_minutes": True},
            {"duration_minutes": 30.0},
            {"duration_minutes": 30, "buffer_minutes": -1},
            {"duration_minutes": 30, "limit": -1},
            {"duration_minutes": 30, "limit": True},
        ]
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                suggest_candidate_slots([], window, **kwargs)

    def test_candidate_timezone_mismatch_and_subsecond_are_rejected(self):
        with self.assertRaises(ValueError):
            suggest_candidate_slots(
                [make_item("a", at(9), at(10))],
                span(datetime(2026, 12, DAY, 1, tzinfo=UTC), datetime(2026, 12, DAY, 4, tzinfo=UTC)),
                duration_minutes=30,
            )
        with self.assertRaises(ValueError):
            suggest_candidate_slots(
                [make_item("a", at(9), at(10, microsecond=500000))],
                span(at(8), at(11)),
                duration_minutes=30,
            )


class DstAndEquivalentTimezoneTests(unittest.TestCase):
    """合成时区边界：同一 IANA 时区在夏令时切换日按真实时刻计算。"""

    @staticmethod
    def ny(month: int, day: int, hour: int, minute: int = 0, *, fold: int = 0) -> datetime:
        return datetime(2026, month, day, hour, minute, tzinfo=NEW_YORK, fold=fold)

    def test_fall_back_adjacent_wall_times_are_one_real_hour_apart(self):
        a = make_item("a", self.ny(11, 1, 0, 30, fold=0), self.ny(11, 1, 1, 30, fold=0))
        b = make_item("b", self.ny(11, 1, 1, 30, fold=1), self.ny(11, 1, 2, 30, fold=1))
        self.assertEqual(a.time_range.end.utcoffset(), timedelta(hours=-4))
        self.assertEqual(b.time_range.start.utcoffset(), timedelta(hours=-5))
        self.assertEqual(detect_conflicts([a, b], buffer_minutes=15), [])
        conflict = detect_conflicts([a, b], buffer_minutes=90)[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual(conflict.gap_seconds, 3600)
        self.assertEqual(conflict.buffer_shortfall_seconds, 1800)
        self.assertEqual(conflict.overlap_seconds, 0)
        self.assertEqual(conflict.gap_start.tzinfo, UTC)
        self.assertEqual(conflict.gap_end - conflict.gap_start, timedelta(hours=1))
        self.assertEqual(conflict.gap_start.astimezone(UTC), a.time_range.end.astimezone(UTC))
        self.assertEqual(conflict.gap_end.astimezone(UTC), b.time_range.start.astimezone(UTC))

    def test_fall_back_overlap_uses_real_elapsed_seconds(self):
        x = make_item("x", self.ny(11, 1, 0, 30, fold=0), self.ny(11, 1, 1, 30, fold=1))
        y = make_item("y", self.ny(11, 1, 0, 45, fold=0), self.ny(11, 1, 1, 45, fold=1))
        self.assertEqual((x.time_range.end - x.time_range.start), timedelta(hours=1))  # 墙钟差不是时长
        conflict = detect_conflicts([x, y])[0]
        self.assertIs(conflict.kind, ConflictKind.OVERLAP)
        self.assertEqual(conflict.overlap_seconds, 6300)
        self.assertEqual(conflict.overlap_start.astimezone(UTC), datetime(2026, 11, 1, 4, 45, tzinfo=UTC))
        self.assertEqual(conflict.overlap_end.astimezone(UTC), datetime(2026, 11, 1, 6, 30, tzinfo=UTC))
        # 输出跨回拨区间改用 UTC，原生比较/相减与 overlap_seconds 一致。
        self.assertEqual(conflict.overlap_start.tzinfo, UTC)
        self.assertEqual(conflict.overlap_end.tzinfo, UTC)
        self.assertLess(conflict.overlap_start, conflict.overlap_end)
        self.assertEqual(conflict.overlap_end - conflict.overlap_start, timedelta(seconds=6300))

    def test_spring_forward_window_has_real_two_hours_not_three(self):
        window = span(self.ny(3, 8, 1), self.ny(3, 8, 4))
        self.assertEqual(window.end.utcoffset(), timedelta(hours=-4))
        self.assertEqual(window.start.utcoffset(), timedelta(hours=-5))
        self.assertEqual(find_free_slots([], window, min_minutes=121), [])
        slots = find_free_slots([], window, min_minutes=120)
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0].duration_seconds, 7200)
        self.assertEqual(slots[0].start.tzinfo, UTC)
        self.assertLess(slots[0].start, slots[0].end)
        self.assertEqual(slots[0].end - slots[0].start, timedelta(seconds=7200))
        self.assertEqual(slots[0].start.astimezone(UTC), window.start.astimezone(UTC))
        self.assertEqual(slots[0].end.astimezone(UTC), window.end.astimezone(UTC))

    def test_ambiguous_hour_with_different_fold_is_a_valid_one_hour_range(self):
        window = span(self.ny(11, 1, 1, 30, fold=0), self.ny(11, 1, 1, 30, fold=1))
        slots = find_free_slots([], window, min_minutes=60)
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0].duration_seconds, 3600)
        self.assertEqual(slots[0].start.tzinfo, UTC)
        self.assertEqual(slots[0].end.tzinfo, UTC)
        self.assertLess(slots[0].start, slots[0].end)
        self.assertEqual(slots[0].end - slots[0].start, timedelta(hours=1))
        excluded = find_free_slots([], window, min_minutes=61)
        self.assertEqual(excluded, [])
        self.assertEqual(detect_conflicts([make_item("a", window.start, window.end)]), [])

    def test_fixed_standard_offset_and_iana_zone_mixed_across_seasons_is_order_independent(self):
        fixed_minus_five = timezone(timedelta(hours=-5))
        winter_fixed = make_item(
            "winter-fixed",
            datetime(2026, 1, 15, 9, tzinfo=fixed_minus_five),
            datetime(2026, 1, 15, 10, tzinfo=fixed_minus_five),
        )
        summer_iana = make_item("summer-iana", self.ny(7, 15, 9), self.ny(7, 15, 10))
        self.assertEqual(detect_conflicts([winter_fixed, summer_iana]), [])
        self.assertEqual(detect_conflicts([summer_iana, winter_fixed]), [])
        # 用同一组时间做窗口和忙区间，正向/反向都能正常计算空闲。
        window = span(
            datetime(2026, 1, 1, tzinfo=NEW_YORK),
            datetime(2026, 8, 1, tzinfo=NEW_YORK),
        )
        forward = find_free_slots([winter_fixed.time_range, summer_iana.time_range], window, min_minutes=0)
        backward = find_free_slots([summer_iana.time_range, winter_fixed.time_range], window, min_minutes=0)
        self.assertEqual(forward, backward)
        self.assertEqual(len(forward), 3)

    def test_all_fixed_seasonal_offsets_accepted_by_calculation_and_fixed_window(self):
        fixed_minus_five = timezone(timedelta(hours=-5))
        fixed_minus_four = timezone(timedelta(hours=-4))
        winter = make_item(
            "winter-fixed",
            datetime(2026, 1, 15, 9, tzinfo=fixed_minus_five),
            datetime(2026, 1, 15, 10, tzinfo=fixed_minus_five),
        )
        summer = make_item(
            "summer-fixed",
            datetime(2026, 7, 15, 9, tzinfo=fixed_minus_four),
            datetime(2026, 7, 15, 10, tzinfo=fixed_minus_four),
        )
        self.assertEqual(detect_conflicts([winter, summer]), [])
        self.assertEqual(detect_conflicts([summer, winter]), [])
        fixed_winter_window = span(
            datetime(2026, 1, 1, tzinfo=fixed_minus_five),
            datetime(2026, 2, 1, tzinfo=fixed_minus_five),
        )
        slots = find_free_slots(
            [winter.time_range, summer.time_range],
            fixed_winter_window,
            min_minutes=0,
        )
        self.assertEqual(len(slots), 2)
        self.assertTrue(all(slot.start.tzinfo == fixed_minus_five for slot in slots))
        candidates = suggest_candidate_slots(
            [summer, winter],
            fixed_winter_window,
            duration_minutes=60,
            limit=5,
        )
        self.assertEqual(len(candidates), 2)
        self.assertEqual([slot.start for slot in candidates], [slot.start for slot in slots])

    def test_equivalent_iana_aliases_for_same_rules_are_accepted(self):
        utc_alias = make_item(
            "utc",
            datetime(2026, 12, DAY, 1, 0, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 12, DAY, 2, 0, tzinfo=ZoneInfo("UTC")),
        )
        etc_alias = make_item(
            "etc",
            datetime(2026, 12, DAY, 1, 30, tzinfo=ZoneInfo("Etc/UTC")),
            datetime(2026, 12, DAY, 2, 30, tzinfo=ZoneInfo("Etc/UTC")),
        )
        self.assertEqual(detect_conflicts([utc_alias, etc_alias])[0].overlap_seconds, 1800)
        self.assertEqual(detect_conflicts([etc_alias, utc_alias])[0].overlap_seconds, 1800)

    def test_utc_fixed_and_iana_utc_are_equivalent_representations(self):
        fixed_a = make_item(
            "fixed",
            datetime(2026, 12, DAY, 1, 30, tzinfo=UTC),
            datetime(2026, 12, DAY, 2, 30, tzinfo=UTC),
        )
        iana_b = make_item(
            "iana",
            datetime(2026, 12, DAY, 2, 0, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 12, DAY, 3, 0, tzinfo=ZoneInfo("UTC")),
        )
        conflict = detect_conflicts([fixed_a, iana_b])[0]
        self.assertIs(conflict.kind, ConflictKind.OVERLAP)
        self.assertEqual(conflict.overlap_seconds, 1800)
        self.assertEqual(conflict.overlap_start.tzinfo, UTC)
        slots = find_free_slots(
            [iana_b.time_range],
            span(datetime(2026, 12, DAY, 1, tzinfo=UTC), datetime(2026, 12, DAY, 4, tzinfo=UTC)),
            min_minutes=0,
        )
        self.assertEqual([slot.duration_seconds for slot in slots], [3600, 3600])
        self.assertTrue(all(slot.start.tzinfo == UTC for slot in slots))

    def test_fixed_plus_eight_and_shanghai_are_equivalent_only_at_matching_offsets(self):
        plus_eight = timezone(timedelta(hours=8))
        fixed_item = make_item(
            "fixed",
            datetime(2026, 12, DAY, 9, tzinfo=plus_eight),
            datetime(2026, 12, DAY, 10, tzinfo=plus_eight),
        )
        shanghai_item = make_item("shanghai", at(9, 30), at(11))
        conflict = detect_conflicts([fixed_item, shanghai_item])[0]
        self.assertEqual(conflict.overlap_seconds, 1800)
        self.assertEqual(conflict.overlap_start.utcoffset(), timedelta(hours=8))
        slots = find_free_slots(
            [fixed_item.time_range], span(at(9), at(12)), min_minutes=0
        )
        self.assertEqual([slot.duration_seconds for slot in slots], [7200])
        self.assertEqual(slots[0].start, at(10))
        self.assertEqual(slots[0].end, at(12))
        # 不同真实偏移仍必须拒绝。
        with self.assertRaises(ScheduleValidationError):
            detect_conflicts([fixed_item, make_item("utc", datetime(2026, 12, DAY, 2, tzinfo=UTC), datetime(2026, 12, DAY, 3, tzinfo=UTC))])

    def test_fixed_zone_that_does_not_match_iana_offset_is_rejected(self):
        winter_ny = make_item("ny", self.ny(1, 15, 9), self.ny(1, 15, 10))
        fixed_plus_eight = make_item(
            "plus8",
            datetime(2026, 1, 15, 9, tzinfo=timezone(timedelta(hours=8))),
            datetime(2026, 1, 15, 10, tzinfo=timezone(timedelta(hours=8))),
        )
        with self.assertRaises(ScheduleValidationError):
            detect_conflicts([winter_ny, fixed_plus_eight])
