"""B3 合成数据测试：内存 Repository 与 ScheduleService。"""
from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from career.schedule import FreeSlot, ScheduleItem, ScheduleService, TimeRange
from career.schedule.models import (
    ConflictKind,
    ScheduleFlexibility,
    ScheduleKind,
)
from career.schedule.repository import MemoryScheduleRepository, ScheduleRepository

BEIJING = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")
UTC = timezone.utc
DAY = 17
FIXED = datetime(2026, 12, DAY, 8, 0, tzinfo=BEIJING)
CHECKED_AT = datetime(2026, 12, DAY, 5, 30, tzinfo=UTC)


def at(day: int = DAY, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, second, tzinfo=BEIJING)


def span(start: datetime, end: datetime) -> TimeRange:
    return TimeRange(start=start, end=end)


def make_item(item_id: str, start: datetime, end: datetime, **overrides) -> ScheduleItem:
    fields = {
        "item_id": item_id,
        "title": f"合成日程 {item_id}",
        "time_range": span(start, end),
        "created_at": FIXED,
        "updated_at": FIXED,
    }
    fields.update(overrides)
    return ScheduleItem(**fields)


class MemoryRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryScheduleRepository()
        self.item = make_item("synthetic-1", at(hour=9), at(hour=10))

    def test_is_concrete_schedule_repository_and_abstract_is_not_instantiable(self):
        self.assertIsInstance(self.repository, ScheduleRepository)
        with self.assertRaises(TypeError):
            ScheduleRepository()

    def test_create_get_and_missing_get(self):
        created = self.repository.create(self.item)
        self.assertEqual(created, self.item)
        self.assertIsNot(created, self.item)
        self.assertEqual(self.repository.get("synthetic-1"), self.item)
        self.assertIsNot(self.repository.get("synthetic-1"), created)
        self.assertIsNone(self.repository.get("missing"))

    def test_duplicate_create_does_not_overwrite(self):
        self.repository.create(self.item)
        duplicate = self.item.model_copy(update={"title": "冲突的重复 ID"})
        with self.assertRaises(ValueError):
            self.repository.create(duplicate)
        self.assertEqual(self.repository.get(self.item.item_id).title, self.item.title)

    def test_update_replaces_whole_existing_item_and_missing_raises_key_error(self):
        self.repository.create(self.item)
        changed = self.item.model_copy(
            update={"title": "改期后的合成日程", "time_range": span(at(hour=10), at(hour=11))}
        )
        self.assertEqual(self.repository.update(changed), changed)
        self.assertEqual(self.repository.get(self.item.item_id), changed)
        with self.assertRaises(KeyError):
            self.repository.update(make_item("missing", at(hour=9), at(hour=10)))

    def test_delete_reports_whether_anything_was_removed_and_allows_recreate(self):
        self.repository.create(self.item)
        self.assertTrue(self.repository.delete(self.item.item_id))
        self.assertFalse(self.repository.delete(self.item.item_id))
        self.assertIsNone(self.repository.get(self.item.item_id))
        self.repository.create(self.item)
        self.assertEqual(self.repository.get(self.item.item_id), self.item)

    def test_list_all_returns_isolated_copies_in_insertion_order(self):
        second = make_item("synthetic-2", at(hour=8), at(hour=8, minute=30))
        self.repository.create(self.item)
        self.repository.create(second)
        listed = self.repository.list_all()
        self.assertEqual([item.item_id for item in listed], ["synthetic-1", "synthetic-2"])
        listed[0].title = "外部修改"
        listed.clear()
        self.assertEqual(self.repository.get("synthetic-1").title, self.item.title)
        self.assertEqual(len(self.repository.list_all()), 2)

    def test_mutating_caller_item_or_returned_item_does_not_change_store(self):
        created = self.repository.create(self.item)
        self.item.title = "调用方修改原对象"
        self.repository.get("synthetic-1").title = "调用方修改读出副本"
        created.title = "调用方修改创建返回值"
        self.assertEqual(self.repository.get("synthetic-1").title, "合成日程 synthetic-1")


class ServiceCrudTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryScheduleRepository()
        self.service = ScheduleService(self.repository, clock=lambda: CHECKED_AT)

    def test_create_get_list_update_delete_roundtrip(self):
        item = make_item("synthetic-1", at(hour=10), at(hour=11))
        self.assertEqual(self.service.create(item), item)
        self.assertEqual(self.service.get("synthetic-1"), item)
        window = span(at(hour=9), at(hour=12))
        self.assertEqual(self.service.list_between(window), [item])
        changed = item.model_copy(update={"title": "更新后的合成日程", "location": "线上"})
        self.assertEqual(self.service.update(changed), changed)
        self.assertEqual(self.service.get("synthetic-1"), changed)
        self.assertTrue(self.service.delete("synthetic-1"))
        self.assertIsNone(self.service.get("synthetic-1"))
        self.assertFalse(self.service.delete("synthetic-1"))
        self.assertEqual(self.service.list_between(window), [])

    def test_crud_error_semantics_delegate_to_repository(self):
        item = make_item("synthetic-1", at(hour=10), at(hour=11))
        self.service.create(item)
        with self.assertRaises(ValueError):
            self.service.create(item)
        with self.assertRaises(KeyError):
            self.service.update(make_item("missing", at(hour=10), at(hour=11)))
        self.assertIsNone(self.service.get("missing"))
        self.assertFalse(self.service.delete("missing"))

    def test_service_returns_isolated_copies(self):
        item = make_item("synthetic-1", at(hour=10), at(hour=11))
        returned = self.service.create(item)
        returned.title = "外部改名"
        self.assertEqual(self.service.get("synthetic-1").title, self.item_title("synthetic-1"))
        read = self.service.get("synthetic-1")
        read.time_range = span(at(hour=8), at(hour=9))
        self.assertEqual(self.service.get("synthetic-1").time_range, span(at(hour=10), at(hour=11)))

    @staticmethod
    def item_title(item_id: str) -> str:
        return f"合成日程 {item_id}"

    def test_list_between_is_chronological_with_stable_ties(self):
        entries = [
            make_item("z-late", at(hour=10), at(hour=11)),
            make_item("early-start", at(hour=8, minute=30), at(hour=9, minute=30)),
            make_item("z-short", at(hour=10), at(hour=10, minute=30)),
            make_item("c-same", at(hour=10, minute=30), at(hour=11, minute=30)),
            make_item("b-same", at(hour=10, minute=30), at(hour=11, minute=30)),
        ]
        for item in entries:
            self.service.create(item)
        result = self.service.list_between(span(at(hour=9), at(hour=12)))
        self.assertEqual(
            [item.item_id for item in result],
            ["early-start", "z-short", "z-late", "b-same", "c-same"],
        )
        # 返回值也是副本；修改它不影响后续查询。
        result[0].title = "列表结果被改写"
        self.assertEqual(self.service.get("early-start").title, "合成日程 early-start")

    def test_list_between_uses_half_open_overlap_not_containment(self):
        entries = [
            make_item("before", at(hour=7), at(hour=8)),
            make_item("ends-at-start", at(hour=8), at(hour=9)),
            make_item("overlaps-start", at(hour=8, minute=30), at(hour=9, minute=30)),
            make_item("inside", at(hour=10), at(hour=11)),
            make_item("covers-window", at(hour=8), at(hour=13)),
            make_item("overlaps-end", at(hour=11, minute=30), at(hour=12, minute=30)),
            make_item("starts-at-end", at(hour=12), at(hour=13)),
            make_item("after", at(hour=14), at(hour=15)),
        ]
        for item in entries:
            self.service.create(item)
        result = self.service.list_between(span(at(hour=9), at(hour=12)))
        self.assertEqual(
            [item.item_id for item in result],
            ["covers-window", "overlaps-start", "inside", "overlaps-end"],
        )

    def test_list_between_empty_and_invalid_window_order(self):
        self.assertEqual(self.service.list_between(span(at(hour=9), at(hour=12))), [])
        with self.assertRaises(ValueError):
            TimeRange(start=at(hour=12), end=at(hour=9))

    def test_list_between_rejects_mixed_timezone_or_fractional_stored_time(self):
        self.service.create(
            make_item(
                "utc-item",
                datetime(2026, 12, DAY, 1, tzinfo=UTC),
                datetime(2026, 12, DAY, 2, tzinfo=UTC),
            )
        )
        with self.assertRaises(ValueError):
            self.service.list_between(span(at(hour=9), at(hour=12)))

        repo = MemoryScheduleRepository()
        service = ScheduleService(repo)
        service.create(
            make_item(
                "fractional",
                at(hour=9),
                at(hour=10).replace(microsecond=500000),
            )
        )
        with self.assertRaises(ValueError):
            service.list_between(span(at(hour=9), at(hour=12)))


class ServiceConflictTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryScheduleRepository()
        self.service = ScheduleService(self.repository, clock=lambda: CHECKED_AT)
        self.window = span(at(hour=9), at(hour=12))

    def test_empty_repository_has_no_conflict_and_records_injected_time(self):
        result = self.service.check_conflicts(self.window, buffer_minutes=15)
        self.assertFalse(result.has_conflict)
        self.assertEqual(result.conflicts, [])
        self.assertEqual(result.checked_at, CHECKED_AT)
        self.assertEqual(result.buffer_minutes, 15)

    def test_default_clock_returns_aware_utc_observation_time(self):
        service = ScheduleService(self.repository)
        before = datetime.now(UTC)
        result = service.check_conflicts(self.window)
        after = datetime.now(UTC)
        self.assertIsNotNone(result.checked_at.tzinfo)
        self.assertEqual(result.checked_at.utcoffset(), timedelta(0))
        self.assertLessEqual(before, result.checked_at)
        self.assertLessEqual(result.checked_at, after)

    def test_injected_clock_must_return_aware_datetime(self):
        for bad_clock in [
            lambda: datetime(2026, 12, DAY, 5, 30),
            lambda: "2026-12-17T05:30:00+00:00",
        ]:
            service = ScheduleService(self.repository, clock=bad_clock)
            with self.subTest(bad_clock=bad_clock), self.assertRaises(ValueError):
                service.check_conflicts(self.window)

    def test_user_example_through_service(self):
        self.service.create(make_item("course", at(hour=9), at(hour=10), kind=ScheduleKind.COURSE))
        self.service.create(
            make_item(
                "interview",
                at(hour=10, minute=10),
                at(hour=11),
                kind=ScheduleKind.INTERVIEW,
                flexibility=ScheduleFlexibility.NEGOTIABLE,
            )
        )
        result = self.service.check_conflicts(self.window, buffer_minutes=15)
        self.assertTrue(result.has_conflict)
        self.assertTrue(result.has_conflict == bool(result.conflicts))
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual((conflict.first_item_id, conflict.second_item_id), ("course", "interview"))
        self.assertEqual(conflict.overlap_seconds, 0)
        self.assertEqual(conflict.gap_seconds, 600)
        self.assertEqual(conflict.required_buffer_seconds, 900)
        self.assertEqual(conflict.buffer_shortfall_seconds, 300)
        self.assertEqual(result.buffer_minutes, 15)
        self.assertEqual(result.checked_at, CHECKED_AT)

    def test_overlap_inside_window_reported_once_even_when_buffer_also_short(self):
        self.service.create(make_item("a", at(hour=9), at(hour=10, minute=10)))
        self.service.create(make_item("b", at(hour=10), at(hour=11)))
        result = self.service.check_conflicts(self.window, buffer_minutes=15)
        self.assertTrue(result.has_conflict)
        self.assertEqual(len(result.conflicts), 1)
        self.assertIs(result.conflicts[0].kind, ConflictKind.OVERLAP)
        self.assertEqual(result.conflicts[0].overlap_seconds, 600)

    def test_schedules_outside_window_are_not_checked(self):
        self.service.create(make_item("old-a", at(hour=6), at(hour=7, minute=30)))
        self.service.create(make_item("old-b", at(hour=7), at(hour=8)))
        self.service.create(make_item("future-a", at(hour=12), at(hour=13)))
        self.service.create(make_item("future-b", at(hour=12, minute=30), at(hour=14)))
        result = self.service.check_conflicts(self.window, buffer_minutes=15)
        self.assertFalse(result.has_conflict)
        self.assertEqual(result.conflicts, [])

    def test_schedules_partially_overlapping_window_participate(self):
        self.service.create(make_item("before", at(hour=8, minute=30), at(hour=9, minute=30)))
        self.service.create(make_item("inside", at(hour=9, minute=15), at(hour=10, minute=30)))
        self.service.create(make_item("after", at(hour=11, minute=45), at(hour=12, minute=30)))
        result = self.service.check_conflicts(self.window)
        self.assertTrue(result.has_conflict)
        self.assertEqual(len(result.conflicts), 1)
        first = result.conflicts[0]
        self.assertEqual((first.first_item_id, first.second_item_id), ("before", "inside"))
        self.assertEqual(first.overlap_seconds, 900)
        self.assertEqual((first.overlap_start, first.overlap_end), (at(hour=9, minute=15), at(hour=9, minute=30)))

    def test_conflict_ordering_is_deterministic(self):
        for item in [
            make_item("z", at(hour=9), at(hour=11)),
            make_item("a", at(hour=9, minute=30), at(hour=12)),
            make_item("m", at(hour=10), at(hour=10, minute=30)),
        ]:
            self.service.create(item)
        first = self.service.check_conflicts(self.window)
        second = self.service.check_conflicts(self.window)
        self.assertEqual(first, second)
        self.assertEqual(
            [(c.first_item_id, c.second_item_id) for c in first.conflicts],
            [("a", "m"), ("z", "a"), ("z", "m")],
        )
        self.assertTrue(first.has_conflict)

    def test_invalid_buffer_minutes_raises_value_error(self):
        for value in [-1, True, 1.5]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.service.check_conflicts(self.window, buffer_minutes=value)

    def test_stored_fractional_or_mixed_timezone_is_rejected_by_conflict_query(self):
        self.service.create(make_item("fractional", at(hour=9), at(hour=10).replace(microsecond=1)))
        with self.assertRaises(ValueError):
            self.service.check_conflicts(self.window)
        repo = MemoryScheduleRepository()
        service = ScheduleService(repo, clock=lambda: CHECKED_AT)
        service.create(
            make_item(
                "utc",
                datetime(2026, 12, DAY, 1, tzinfo=UTC),
                datetime(2026, 12, DAY, 2, tzinfo=UTC),
            )
        )
        with self.assertRaises(ValueError):
            service.check_conflicts(self.window)

    def test_equivalent_utc_representations_work_across_query_window(self):
        self.service.create(
            make_item(
                "iana-utc",
                datetime(2026, 12, DAY, 1, tzinfo=ZoneInfo("UTC")),
                datetime(2026, 12, DAY, 2, tzinfo=ZoneInfo("UTC")),
            )
        )
        utc_window = span(
            datetime(2026, 12, DAY, 0, 30, tzinfo=UTC),
            datetime(2026, 12, DAY, 3, tzinfo=UTC),
        )
        listed = self.service.list_between(utc_window)
        self.assertEqual([item.item_id for item in listed], ["iana-utc"])
        result = self.service.check_conflicts(utc_window)
        self.assertFalse(result.has_conflict)
        slots = self.service.find_free(utc_window, min_minutes=0)
        self.assertEqual([slot.duration_seconds for slot in slots], [1800, 3600])
        self.assertTrue(all(slot.start.tzinfo == UTC for slot in slots))

    def test_mixed_fixed_and_iana_zone_works_for_conflict_and_free_queries(self):
        fixed_minus_five = timezone(timedelta(hours=-5))
        self.service.create(
            make_item(
                "winter-fixed",
                datetime(2026, 1, 15, 9, tzinfo=fixed_minus_five),
                datetime(2026, 1, 15, 10, tzinfo=fixed_minus_five),
            )
        )
        self.service.create(
            make_item(
                "summer-iana",
                datetime(2026, 7, 15, 9, tzinfo=NEW_YORK),
                datetime(2026, 7, 15, 10, tzinfo=NEW_YORK),
            )
        )
        season_window = span(
            datetime(2026, 1, 1, tzinfo=NEW_YORK),
            datetime(2026, 8, 1, tzinfo=NEW_YORK),
        )
        listed = self.service.list_between(season_window)
        self.assertEqual([item.item_id for item in listed], ["winter-fixed", "summer-iana"])
        result = self.service.check_conflicts(season_window)
        self.assertFalse(result.has_conflict)
        slots = self.service.find_free(season_window, min_minutes=0)
        self.assertEqual(len(slots), 3)
        self.assertTrue(all(slot.duration_seconds > 0 for slot in slots))

    def test_conflict_query_keeps_window_timezone_rule_for_fixed_offset_items(self):
        fixed_standard = timezone(timedelta(hours=-5))
        fixed_daylight = timezone(timedelta(hours=-4))
        self.service.create(
            make_item(
                "winter-fixed",
                datetime(2026, 1, 15, 9, tzinfo=fixed_standard),
                datetime(2026, 1, 15, 10, tzinfo=fixed_standard),
            )
        )
        self.service.create(
            make_item(
                "summer-fixed",
                datetime(2026, 7, 15, 9, tzinfo=fixed_daylight),
                datetime(2026, 7, 15, 10, tzinfo=fixed_daylight),
            )
        )
        season_window = span(
            datetime(2026, 1, 1, tzinfo=NEW_YORK),
            datetime(2026, 8, 1, tzinfo=NEW_YORK),
        )
        listed = self.service.list_between(season_window)
        self.assertEqual([item.item_id for item in listed], ["winter-fixed", "summer-fixed"])
        result = self.service.check_conflicts(season_window)
        self.assertFalse(result.has_conflict)
        self.assertEqual(result.conflicts, [])
        slots = self.service.find_free(season_window, min_minutes=0)
        self.assertEqual(len(slots), 3)

    def test_single_range_with_explicit_offsets_across_dst_does_not_self_conflict(self):
        fixed_standard = timezone(timedelta(hours=-5))
        fixed_daylight = timezone(timedelta(hours=-4))
        dst_day = span(
            datetime(2026, 3, 8, 1, 30, tzinfo=fixed_standard),
            datetime(2026, 3, 8, 4, 30, tzinfo=fixed_daylight),
        )
        self.service.create(make_item("spring-explicit-offsets", dst_day.start, dst_day.end))
        day_window = span(
            datetime(2026, 3, 8, tzinfo=NEW_YORK),
            datetime(2026, 3, 9, tzinfo=NEW_YORK),
        )
        self.assertEqual(len(self.service.list_between(day_window)), 1)
        result = self.service.check_conflicts(day_window)
        self.assertFalse(result.has_conflict)
        self.assertEqual(result.conflicts, [])
        self.assertEqual(len(self.service.find_free(day_window, min_minutes=0)), 2)


class ServiceFreeQueryTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryScheduleRepository()
        self.service = ScheduleService(self.repository, clock=lambda: CHECKED_AT)
        self.window = span(at(hour=9), at(hour=12))

    def assertSlot(self, slot: FreeSlot, start: datetime, end: datetime, seconds: int):
        self.assertEqual((slot.start, slot.end, slot.duration_seconds), (start, end, seconds))

    def test_empty_repository_returns_entire_window(self):
        slots = self.service.find_free(self.window)
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(hour=9), at(hour=12), 10800)

    def test_free_query_uses_stored_schedules_and_reserves_buffer(self):
        self.service.create(make_item("synthetic-busy", at(hour=10), at(hour=11)))
        slots = self.service.find_free(self.window, min_minutes=30, buffer_minutes=15)
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(hour=9), at(hour=9, minute=45), 2700)
        self.assertSlot(slots[1], at(hour=11, minute=15), at(hour=12), 2700)

    def test_minimum_duration_filter_is_applied_by_service(self):
        self.service.create(make_item("a", at(hour=9, minute=20), at(hour=10)))
        self.service.create(make_item("b", at(hour=10, minute=45), at(hour=12)))
        default_slots = self.service.find_free(self.window)
        self.assertEqual(len(default_slots), 1)
        self.assertSlot(default_slots[0], at(hour=10), at(hour=10, minute=45), 2700)
        exact = self.service.find_free(self.window, min_minutes=20)
        self.assertEqual(len(exact), 2)
        self.assertSlot(exact[0], at(hour=9), at(hour=9, minute=20), 1200)
        self.assertSlot(exact[1], at(hour=10), at(hour=10, minute=45), 2700)

    def test_busy_just_outside_window_still_reserves_buffer_inside_window(self):
        self.service.create(make_item("before", at(hour=8), at(hour=9)))
        self.service.create(make_item("after", at(hour=12), at(hour=13)))
        slots = self.service.find_free(self.window, min_minutes=30, buffer_minutes=15)
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(hour=9, minute=15), at(hour=11, minute=45), 9000)

    def test_far_outside_schedules_do_not_change_window(self):
        self.service.create(make_item("too-early", at(hour=6), at(hour=7)))
        self.service.create(make_item("too-late", at(hour=14), at(hour=15)))
        slots = self.service.find_free(self.window, buffer_minutes=15)
        self.assertEqual(len(slots), 1)
        self.assertSlot(slots[0], at(hour=9), at(hour=12), 10800)

    def test_overlapping_stored_schedules_are_unioned(self):
        self.service.create(make_item("a", at(hour=9, minute=30), at(hour=10, minute=30)))
        self.service.create(make_item("b", at(hour=10), at(hour=11)))
        self.service.create(make_item("c", at(hour=10, minute=45), at(hour=11, minute=15)))
        slots = self.service.find_free(self.window, min_minutes=0)
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(hour=9), at(hour=9, minute=30), 1800)
        self.assertSlot(slots[1], at(hour=11, minute=15), at(hour=12), 2700)

    def test_cross_midnight_query_through_service(self):
        window = span(at(hour=23, minute=30), at(DAY + 1, hour=1))
        self.service.create(make_item("midnight", at(DAY + 1), at(DAY + 1, minute=30)))
        slots = self.service.find_free(window, min_minutes=30)
        self.assertEqual(len(slots), 2)
        self.assertSlot(slots[0], at(hour=23, minute=30), at(DAY + 1), 1800)
        self.assertSlot(slots[1], at(DAY + 1, minute=30), at(DAY + 1, hour=1), 1800)

    def test_find_free_propagates_argument_validation(self):
        for kwargs in [
            {"min_minutes": -1},
            {"buffer_minutes": -1},
            {"min_minutes": True},
            {"buffer_minutes": 1.5},
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.service.find_free(self.window, **kwargs)

    def test_find_free_rejects_mismatched_timezone_or_fractional_stored_range(self):
        self.service.create(make_item("synthetic", at(hour=10), at(hour=11)))
        with self.assertRaises(ValueError):
            self.service.find_free(
                span(datetime(2026, 12, DAY, 1, tzinfo=UTC), datetime(2026, 12, DAY, 4, tzinfo=UTC))
            )
        repo = MemoryScheduleRepository()
        service = ScheduleService(repo)
        service.create(make_item("fractional", at(hour=10), at(hour=11).replace(microsecond=5)))
        with self.assertRaises(ValueError):
            service.find_free(self.window)
