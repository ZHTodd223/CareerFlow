"""B3 合成数据测试：内存 Repository 与 ScheduleService。"""
from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo

from career.schedule import FreeSlot, ScheduleItem, ScheduleService, TimeRange
from career.schedule.conflict import MAX_BUFFER_MINUTES, detect_conflicts
from career.schedule.models import (
    ConflictKind,
    ScheduleConcurrencyError,
    ScheduleFlexibility,
    ScheduleKind,
    ScheduleValidationError,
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

    def test_delete_with_expected_version_rejects_stale_and_keeps_newer_item(self):
        self.repository.create(self.item)
        newer = self.item.model_copy(
            update={"title": "其他页面修改后的日程", "updated_at": FIXED + timedelta(seconds=1)}
        )
        self.repository.update(newer)
        with self.assertRaises(ScheduleConcurrencyError):
            self.repository.delete(self.item.item_id, expected_updated_at=self.item.updated_at)
        self.assertEqual(self.repository.get(self.item.item_id), newer)
        self.assertTrue(
            self.repository.delete(self.item.item_id, expected_updated_at=newer.updated_at)
        )
        self.assertIsNone(self.repository.get(self.item.item_id))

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

    def test_delete_version_check_delegates_and_blocks_stale(self):
        item = make_item("synthetic-1", at(hour=10), at(hour=11))
        self.service.create(item)
        newer = item.model_copy(update={"updated_at": item.updated_at + timedelta(seconds=1)})
        self.service.update(newer, expected_updated_at=item.updated_at)
        with self.assertRaises(ScheduleConcurrencyError):
            self.service.delete(item.item_id, expected_updated_at=item.updated_at)
        self.assertEqual(self.service.get(item.item_id), newer)
        self.assertTrue(
            self.service.delete(item.item_id, expected_updated_at=newer.updated_at)
        )
        self.assertIsNone(self.service.get(item.item_id))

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
        # 模拟整改前的遗留/直接写入数据：查询侧仍须防御，不能假定库内一定合法。
        repo.create(
            make_item(
                "fractional",
                at(hour=9),
                at(hour=10).replace(microsecond=500000),
            )
        )
        with self.assertRaises(ValueError):
            service.list_between(span(at(hour=9), at(hour=12)))


class ServiceWriteValidationTests(unittest.TestCase):
    """写入前复用纯函数校验：失败不落库、不破坏旧值、不截断、不转时区。"""

    def setUp(self):
        self.repository = MemoryScheduleRepository()
        self.service = ScheduleService(self.repository, clock=lambda: CHECKED_AT)

    def test_create_rejects_fractional_start_or_end_without_leaving_record(self):
        cases = {
            "start": (at(hour=9).replace(microsecond=1), at(hour=10)),
            "end": (at(hour=9), at(hour=10).replace(microsecond=500000)),
        }
        for suffix, (start, end) in cases.items():
            item_id = f"fractional-{suffix}"
            with self.subTest(suffix=suffix):
                with self.assertRaises(ScheduleValidationError):
                    self.service.create(make_item(item_id, start, end))
                self.assertIsNone(self.service.get(item_id))
                self.assertEqual(self.repository.list_all(), [])

    def test_update_rejects_fractional_time_and_keeps_old_record_intact(self):
        original = self.service.create(
            make_item("synthetic-1", at(hour=9), at(hour=10), note="原记录")
        )
        for start, end in [
            (at(hour=11).replace(microsecond=1), at(hour=12)),
            (at(hour=11), at(hour=12).replace(microsecond=999999)),
        ]:
            candidate = original.model_copy(
                update={
                    "title": "不应生效的修改",
                    "note": "不应被保存",
                    "time_range": span(start, end),
                }
            )
            with self.subTest(start_microsecond=start.microsecond, end_microsecond=end.microsecond):
                with self.assertRaises(ScheduleValidationError):
                    self.service.update(candidate)
                self.assertEqual(self.service.get("synthetic-1"), original)
                self.assertEqual(self.repository.list_all(), [original])

    def test_create_rejects_constructed_invalid_ranges_without_writing(self):
        naive_start = datetime(2026, 12, DAY, 10)
        invalid_ranges = {
            "equal": TimeRange.model_construct(start=at(hour=10), end=at(hour=10)),
            "reversed": TimeRange.model_construct(start=at(hour=11), end=at(hour=10)),
            "naive": TimeRange.model_construct(start=naive_start, end=at(hour=12)),
            "out-of-year-range": TimeRange.model_construct(
                start=datetime(1899, 12, 31, 23, tzinfo=UTC),
                end=datetime(1900, 1, 1, 1, tzinfo=UTC),
            ),
            "mixed-timezone-endpoints": span(
                at(hour=9), datetime(2026, 12, DAY, 10, tzinfo=UTC)
            ),
        }
        for name, invalid_range in invalid_ranges.items():
            item_id = f"invalid-{name}"
            candidate = make_item(item_id, at(hour=9), at(hour=12)).model_copy(
                update={"time_range": invalid_range}
            )
            with self.subTest(name=name):
                with self.assertRaises(ScheduleValidationError):
                    self.service.create(candidate)
                self.assertIsNone(self.service.get(item_id))
                self.assertEqual(self.repository.list_all(), [])

    def test_update_rejects_constructed_invalid_range_and_keeps_old_record(self):
        original = self.service.create(
            make_item("synthetic-1", at(hour=9), at(hour=10), note="原记录")
        )
        invalid = TimeRange.model_construct(start=at(hour=11), end=at(hour=10))
        candidate = original.model_copy(
            update={"time_range": invalid, "title": "非法替换"}
        )
        with self.assertRaises(ScheduleValidationError):
            self.service.update(candidate)
        self.assertEqual(self.service.get("synthetic-1"), original)

    def test_metadata_timestamps_are_not_forced_to_whole_seconds(self):
        created_at = FIXED.replace(microsecond=123456)
        updated_at = CHECKED_AT.replace(microsecond=987654)
        item = make_item(
            "metadata-precision",
            at(hour=10),
            at(hour=11),
            created_at=created_at,
            updated_at=updated_at,
        )
        saved = self.service.create(item)
        self.assertEqual(saved.created_at, created_at)
        self.assertEqual(saved.updated_at, updated_at)
        self.assertEqual(saved.created_at.microsecond, 123456)
        self.assertEqual(saved.updated_at.microsecond, 987654)

        new_updated_at = CHECKED_AT.replace(microsecond=500001)
        changed = item.model_copy(
            update={"title": "元数据仍可带微秒", "updated_at": new_updated_at}
        )
        self.assertEqual(self.service.update(changed).updated_at, new_updated_at)
        self.assertEqual(self.service.get("metadata-precision").updated_at.microsecond, 500001)

    def test_valid_write_preserves_original_offset_and_seconds_without_conversion(self):
        offset = timezone(timedelta(hours=5, minutes=30))
        start = datetime(2026, 12, DAY, 9, 0, 30, tzinfo=offset)
        end = datetime(2026, 12, DAY, 10, 15, 45, tzinfo=offset)
        saved = self.service.create(make_item("fixed-offset", start, end))
        self.assertEqual(saved.time_range.start, start)
        self.assertEqual(saved.time_range.end, end)
        self.assertEqual(saved.time_range.start.utcoffset(), timedelta(hours=5, minutes=30))
        self.assertEqual(saved.time_range.start.hour, 9)
        self.assertEqual(saved.time_range.start.second, 30)
        self.assertEqual(saved.time_range.end.second, 45)

    def test_create_rejects_cross_record_timezone_conflict_without_leaving_record(self):
        new_york_item = self.service.create(
            make_item(
                "ny",
                datetime(2026, 12, DAY, 9, tzinfo=NEW_YORK),
                datetime(2026, 12, DAY, 10, tzinfo=NEW_YORK),
            )
        )
        shanghai_item = make_item("shanghai", at(hour=9), at(hour=10))
        with self.assertRaises(ScheduleValidationError):
            self.service.create(shanghai_item)
        self.assertIsNone(self.service.get("shanghai"))
        self.assertEqual(self.repository.list_all(), [new_york_item])
        # 库内仍保持可计算，不会因失败写入永久损坏。
        ny_window = span(
            datetime(2026, 12, DAY, 8, tzinfo=NEW_YORK),
            datetime(2026, 12, DAY, 11, tzinfo=NEW_YORK),
        )
        self.assertEqual(
            [item.item_id for item in self.service.list_between(ny_window)], ["ny"]
        )
        self.assertFalse(self.service.check_conflicts(ny_window).has_conflict)

    def test_update_rejects_cross_record_timezone_conflict_and_keeps_old_state(self):
        first = self.service.create(
            make_item(
                "first",
                datetime(2026, 12, DAY, 9, tzinfo=NEW_YORK),
                datetime(2026, 12, DAY, 10, tzinfo=NEW_YORK),
            )
        )
        second = self.service.create(
            make_item(
                "second",
                datetime(2026, 12, DAY, 11, tzinfo=NEW_YORK),
                datetime(2026, 12, DAY, 12, tzinfo=NEW_YORK),
            )
        )
        invalid_change = second.model_copy(
            update={"time_range": span(at(hour=11), at(hour=12))}
        )
        with self.assertRaises(ScheduleValidationError):
            self.service.update(invalid_change)
        self.assertEqual(self.repository.list_all(), [first, second])

    def test_update_may_change_timezone_when_resulting_repository_is_consistent(self):
        original = self.service.create(
            make_item(
                "only",
                datetime(2026, 12, DAY, 9, tzinfo=NEW_YORK),
                datetime(2026, 12, DAY, 10, tzinfo=NEW_YORK),
            )
        )
        changed = original.model_copy(
            update={"time_range": span(at(hour=9), at(hour=10))}
        )
        self.assertEqual(self.service.update(changed), changed)
        self.assertEqual(self.repository.list_all(), [changed])
        self.assertEqual(
            [item.item_id for item in self.service.list_between(span(at(hour=8), at(hour=11)))],
            ["only"],
        )

    def test_extreme_buffer_is_parameter_validation_error_for_check_conflicts(self):
        self.service.create(make_item("synthetic-1", at(hour=10), at(hour=11)))
        for value in [MAX_BUFFER_MINUTES + 1, 10**30, 10**100]:
            with self.subTest(digits=len(str(value))), self.assertRaises(
                ScheduleValidationError
            ):
                self.service.check_conflicts(
                    span(at(hour=9), at(hour=12)), buffer_minutes=value
                )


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
        # 写入校验由 ServiceWriteValidationTests 覆盖；这里直接塞入遗留数据，验证查询仍防御。
        self.repository.create(
            make_item("fractional", at(hour=9), at(hour=10).replace(microsecond=1))
        )
        with self.assertRaises(ValueError):
            self.service.check_conflicts(self.window)
        repo = MemoryScheduleRepository()
        service = ScheduleService(repo, clock=lambda: CHECKED_AT)
        repo.create(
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
        # 只覆盖冬季的固定偏移窗口也必须能读取同一库，不能要求调用方碰巧使用 IANA 写法。
        winter_window = span(
            datetime(2026, 1, 1, tzinfo=fixed_standard),
            datetime(2026, 2, 1, tzinfo=fixed_standard),
        )
        self.assertEqual(
            [item.item_id for item in self.service.list_between(winter_window)],
            ["winter-fixed"],
        )
        self.assertFalse(self.service.check_conflicts(winter_window).has_conflict)
        winter_slots = self.service.find_free(winter_window, min_minutes=0)
        self.assertEqual(
            [(slot.start, slot.end) for slot in winter_slots],
            [
                (
                    datetime(2026, 1, 1, tzinfo=fixed_standard),
                    datetime(2026, 1, 15, 9, tzinfo=fixed_standard),
                ),
                (
                    datetime(2026, 1, 15, 10, tzinfo=fixed_standard),
                    datetime(2026, 2, 1, tzinfo=fixed_standard),
                ),
            ],
        )

    def test_single_range_with_explicit_offsets_across_dst_does_not_self_conflict(self):
        fixed_standard = timezone(timedelta(hours=-5))
        fixed_daylight = timezone(timedelta(hours=-4))
        dst_day = span(
            datetime(2026, 3, 8, 1, 30, tzinfo=fixed_standard),
            datetime(2026, 3, 8, 4, 30, tzinfo=fixed_daylight),
        )
        legacy_item = make_item("spring-explicit-offsets", dst_day.start, dst_day.end)
        # 起止的固定偏移分别对应纽约冬/夏令时，可被统一 IANA 规则解释，允许写入。
        self.assertEqual(self.service.create(legacy_item), legacy_item)
        day_window = span(
            datetime(2026, 3, 8, tzinfo=NEW_YORK),
            datetime(2026, 3, 9, tzinfo=NEW_YORK),
        )
        self.assertEqual(len(self.service.list_between(day_window)), 1)
        result = self.service.check_conflicts(day_window)
        self.assertFalse(result.has_conflict)
        self.assertEqual(result.conflicts, [])
        self.assertEqual(len(self.service.find_free(day_window, min_minutes=0)), 2)

    def test_window_edge_predecessor_buffer_violation_is_reported(self):
        self.service.create(
            make_item("course", at(hour=9), at(hour=10), kind=ScheduleKind.COURSE)
        )
        self.service.create(
            make_item(
                "interview",
                at(hour=10, minute=10),
                at(hour=11),
                kind=ScheduleKind.INTERVIEW,
            )
        )
        window = span(at(hour=10, minute=10), at(hour=11))
        # list_between 的左闭右开语义保持不变：早十分钟结束的课程不在窗口内。
        self.assertEqual(
            [item.item_id for item in self.service.list_between(window)], ["interview"]
        )
        result = self.service.check_conflicts(window, buffer_minutes=15)
        self.assertTrue(result.has_conflict)
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual(
            (conflict.first_item_id, conflict.second_item_id), ("course", "interview")
        )
        self.assertEqual(conflict.overlap_seconds, 0)
        self.assertEqual(conflict.gap_seconds, 600)
        self.assertEqual(conflict.required_buffer_seconds, 900)
        self.assertEqual(conflict.buffer_shortfall_seconds, 300)
        self.assertIsNone(conflict.overlap_start)
        self.assertIsNone(conflict.overlap_end)
        self.assertEqual(result.buffer_minutes, 15)
        self.assertEqual(result.checked_at, CHECKED_AT)

    def test_window_edge_successor_buffer_violation_is_reported(self):
        self.service.create(make_item("course", at(hour=9), at(hour=10)))
        self.service.create(make_item("interview", at(hour=10, minute=10), at(hour=11)))
        window = span(at(hour=9), at(hour=10))
        self.assertEqual(
            [item.item_id for item in self.service.list_between(window)], ["course"]
        )
        result = self.service.check_conflicts(window, buffer_minutes=15)
        self.assertTrue(result.has_conflict)
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual(
            (conflict.first_item_id, conflict.second_item_id), ("course", "interview")
        )
        self.assertEqual(conflict.gap_seconds, 600)
        self.assertEqual(conflict.buffer_shortfall_seconds, 300)

    def test_window_edge_buffer_exactly_satisfied_on_both_sides(self):
        self.service.create(make_item("course", at(hour=9), at(hour=10)))
        self.service.create(make_item("interview", at(hour=10, minute=15), at(hour=11)))
        front = self.service.check_conflicts(
            span(at(hour=10, minute=15), at(hour=11)), buffer_minutes=15
        )
        rear = self.service.check_conflicts(
            span(at(hour=9), at(hour=10)), buffer_minutes=15
        )
        self.assertFalse(front.has_conflict)
        self.assertEqual(front.conflicts, [])
        self.assertFalse(rear.has_conflict)
        self.assertEqual(rear.conflicts, [])
        self.assertEqual(
            [item.item_id for item in self.service.list_between(span(at(hour=10, minute=15), at(hour=11)))],
            ["interview"],
        )

    def test_window_edge_one_second_short_buffer_is_reported_both_directions(self):
        self.service.create(make_item("course", at(hour=9), at(hour=10)))
        self.service.create(
            make_item("interview", at(hour=10, minute=14, second=59), at(hour=11))
        )
        windows = [
            span(at(hour=10, minute=14, second=59), at(hour=11)),
            span(at(hour=9), at(hour=10)),
        ]
        for window in windows:
            with self.subTest(window=window):
                result = self.service.check_conflicts(window, buffer_minutes=15)
                self.assertTrue(result.has_conflict)
                self.assertEqual(len(result.conflicts), 1)
                self.assertIs(result.conflicts[0].kind, ConflictKind.BUFFER_VIOLATION)
                self.assertEqual(result.conflicts[0].gap_seconds, 899)
                self.assertEqual(result.conflicts[0].buffer_shortfall_seconds, 1)

    def test_outside_only_conflicts_are_filtered_even_when_within_expanded_window(self):
        items = [
            make_item("left-a", at(hour=9, minute=55), at(hour=10)),
            make_item("left-b", at(hour=10), at(hour=10, minute=5)),
            make_item("inside", at(hour=11), at(hour=11, minute=30)),
            make_item("right-c", at(hour=12, minute=5), at(hour=12, minute=10)),
            make_item("right-d", at(hour=12, minute=10), at(hour=12, minute=15)),
        ]
        for item in items:
            self.service.create(item)
        window = span(at(hour=10, minute=10), at(hour=12))
        self.assertEqual(
            [item.item_id for item in self.service.list_between(window)], ["inside"]
        )
        result = self.service.check_conflicts(window, buffer_minutes=15)
        self.assertFalse(result.has_conflict)
        self.assertEqual(result.conflicts, [])
        # 对照：同一缓冲下直接对全部五条做两两检测，确实存在纯窗口外冲突。
        outside_pairs = {
            (conflict.first_item_id, conflict.second_item_id)
            for conflict in detect_conflicts(items, buffer_minutes=15)
        }
        self.assertIn(("left-a", "left-b"), outside_pairs)
        self.assertIn(("right-c", "right-d"), outside_pairs)

    def test_window_item_reports_both_adjacent_neighbors_once(self):
        self.service.create(make_item("before", at(hour=9), at(hour=10)))
        self.service.create(make_item("inside", at(hour=10, minute=10), at(hour=11)))
        self.service.create(make_item("after", at(hour=11, minute=10), at(hour=12)))
        result = self.service.check_conflicts(
            span(at(hour=10, minute=10), at(hour=11)), buffer_minutes=15
        )
        self.assertTrue(result.has_conflict)
        self.assertEqual(
            [(c.first_item_id, c.second_item_id) for c in result.conflicts],
            [("before", "inside"), ("inside", "after")],
        )
        self.assertTrue(all(c.kind is ConflictKind.BUFFER_VIOLATION for c in result.conflicts))
        self.assertEqual([c.buffer_shortfall_seconds for c in result.conflicts], [300, 300])

    def test_long_in_window_item_reports_overlap_outside_window_extension(self):
        self.service.create(make_item("long", at(hour=9), at(hour=12)))
        self.service.create(make_item("early", at(hour=9, minute=10), at(hour=9, minute=40)))
        window = span(at(hour=10, minute=10), at(hour=11))
        self.assertEqual(
            [item.item_id for item in self.service.list_between(window)], ["long"]
        )
        result = self.service.check_conflicts(window, buffer_minutes=0)
        self.assertTrue(result.has_conflict)
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.OVERLAP)
        self.assertEqual(
            (conflict.first_item_id, conflict.second_item_id), ("long", "early")
        )
        self.assertEqual(conflict.overlap_seconds, 1800)
        self.assertEqual(
            (conflict.overlap_start, conflict.overlap_end),
            (at(hour=9, minute=10), at(hour=9, minute=40)),
        )

    def test_long_in_window_item_reports_buffer_conflict_with_predecessor(self):
        self.service.create(make_item("long", at(hour=8), at(hour=11)))
        self.service.create(make_item("before", at(hour=7, minute=50), at(hour=8)))
        window = span(at(hour=10, minute=10), at(hour=11))
        self.assertEqual(
            [item.item_id for item in self.service.list_between(window)], ["long"]
        )
        result = self.service.check_conflicts(window, buffer_minutes=15)
        self.assertTrue(result.has_conflict)
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual(
            (conflict.first_item_id, conflict.second_item_id), ("before", "long")
        )
        self.assertEqual(conflict.gap_seconds, 0)
        self.assertEqual(conflict.required_buffer_seconds, 900)
        self.assertEqual(conflict.buffer_shortfall_seconds, 900)

    def test_long_in_window_item_reports_buffer_conflict_with_successor(self):
        self.service.create(make_item("long", at(hour=8), at(hour=11)))
        self.service.create(make_item("after", at(hour=11, minute=10), at(hour=12)))
        window = span(at(hour=9), at(hour=10))
        self.assertEqual(
            [item.item_id for item in self.service.list_between(window)], ["long"]
        )
        result = self.service.check_conflicts(window, buffer_minutes=15)
        self.assertTrue(result.has_conflict)
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertIs(conflict.kind, ConflictKind.BUFFER_VIOLATION)
        self.assertEqual(
            (conflict.first_item_id, conflict.second_item_id), ("long", "after")
        )
        self.assertEqual(conflict.gap_seconds, 600)
        self.assertEqual(conflict.buffer_shortfall_seconds, 300)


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
        # 模拟遗留/直接写入数据，查询侧不能假定一定合法。
        repo.create(
            make_item("fractional", at(hour=10), at(hour=11).replace(microsecond=5))
        )
        with self.assertRaises(ValueError):
            service.find_free(self.window)
