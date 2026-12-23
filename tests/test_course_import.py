"""P6-C6 课程表导入：解析、人工核验、事务确认、幂等替换与视觉授权边界。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
import threading
import unittest
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from career.schedule.course_models import (
    CourseConfirmationRequiredError,
    CourseDraftExpiredError,
    CourseError,
    CourseDraftInvalidError,
    CourseDraftPatch,
    CourseDraftStatus,
    CourseEntryDraft,
    CourseFileError,
    CourseNotFoundError,
    CourseRevisionConflictError,
    CourseScreenshotConsentRequiredError,
    CourseScreenshotUnavailableError,
    PeriodTime,
    WeekPattern,
)
from career.schedule.course_parser import (
    build_template_csv,
    build_template_xlsx,
    parse_course_file,
)
from career.schedule.course_repository import MemoryCourseStore
from career.schedule.course_rules import occurrence_dates, validate_course_draft
from career.schedule.course_service import CourseScheduleService
from career.schedule.models import (
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.schedule.vision import ScreenshotCourseRecognizer

BEIJING = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=BEIJING)


class MutableClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def entry(
    name: str,
    weekday: int = 3,
    start: str = "10:00",
    end: str = "11:40",
    *,
    start_week: int = 1,
    end_week: int = 16,
    pattern: WeekPattern = WeekPattern.ALL,
    specific: list[int] | None = None,
    location: str = "教学楼 A101",
) -> CourseEntryDraft:
    return CourseEntryDraft(
        course_name=name,
        weekday=weekday,
        start_time=start,
        end_time=end,
        location=location,
        start_week=start_week,
        end_week=end_week,
        week_pattern=pattern,
        specific_weeks=specific or [],
    )


def manual_draft(service: CourseScheduleService, entries, *, term: str = "2026 秋季学期") -> "object":
    return service.create_manual(
        term_name=term,
        first_week_start=date(2026, 11, 30),
        timezone_name="Asia/Shanghai",
        entries=entries,
    )


def make_stack(clock: MutableClock | None = None):
    clock = clock or MutableClock(NOW)
    schedules = MemoryScheduleRepository()
    store = MemoryCourseStore(schedules)
    service = CourseScheduleService(store, schedules, clock=clock)
    return service, ScheduleService(schedules, clock=clock), schedules, clock


def make_item(item_id: str, title: str, kind: ScheduleKind, start: datetime, end: datetime) -> ScheduleItem:
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=ScheduleFlexibility.NEGOTIABLE,
        time_range=TimeRange(start=start, end=end),
        created_at=NOW,
        updated_at=NOW,
    )


def synthetic_xlsx() -> bytes:
    workbook = load_workbook(BytesIO(build_template_xlsx()))
    sheet = workbook["课程表"]
    sheet.delete_rows(2, sheet.max_row)
    sheet.append(["合成数据结构", "周三", "10:00", "11:40", "", "", "教学楼 B203", 1, 16, "每周", ""])
    sheet.append(["合成操作系统", "周五", "", "", 3, 4, "线上", 1, 16, "单周", ""])
    workbook["学期信息"]["B1"] = "2026-2027 第一学期"
    workbook["学期信息"]["B2"] = date(2026, 11, 30)
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


class CourseFileParserTests(unittest.TestCase):
    def test_standard_templates_parse_without_fake_course_rows(self):
        xlsx = parse_course_file("template.xlsx", build_template_xlsx())
        self.assertEqual(xlsx.term_name, "2026-2027学年第一学期")
        self.assertEqual(xlsx.first_week_start, date(2026, 9, 7))
        self.assertEqual(xlsx.entries, [])
        self.assertEqual(xlsx.period_times[0].start_time, "08:00")
        csv_doc = parse_course_file("template.csv", build_template_csv())
        self.assertEqual(csv_doc.term_name, "2026-2027学年第一学期")
        self.assertEqual(csv_doc.entries, [])
        self.assertEqual(csv_doc.period_times[2].end_time, "10:45")

    def test_flat_csv_with_metadata_columns_and_mixed_bad_row_is_retained_for_review(self):
        text = "\n".join([
            "学期名称,第一教学周起始日期,时区,课程名称,星期,开始时间,结束时间,开始节次,结束节次,上课地点,起始周,结束周,周次模式,指定周次",
            "合成学期,2026-11-30,Asia/Shanghai,合成编译原理,周一,08:00,09:40,,,,1,16,每周,",
            "合成学期,2026-11-30,Asia/Shanghai,合成坏行,周八,25:99,09:40,,,,1,16,每周,",
        ]).encode("utf-8-sig")
        parsed = parse_course_file("flat.csv", text)
        self.assertEqual(parsed.term_name, "合成学期")
        self.assertEqual(parsed.first_week_start, date(2026, 11, 30))
        self.assertEqual(len(parsed.entries), 2)
        self.assertIsNone(parsed.entries[1].weekday)
        self.assertTrue(any("无法识别星期" in message for message in parsed.messages))

    def test_invalid_files_and_missing_columns_are_readable_errors(self):
        for data in (b"", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            with self.subTest(data=data[:4]):
                with self.assertRaises(CourseFileError):
                    parse_course_file("bad.xlsx", data)
        with self.assertRaises(CourseFileError):
            parse_course_file("bad.pdf", b"%PDF-1.4")
        with self.assertRaises(CourseFileError):
            parse_course_file("missing.csv", "课程名称,星期\n合成课程,周一\n".encode("utf-8"))
        with self.assertRaises(CourseFileError):
            parse_course_file("huge.csv", b"x" * (5 * 1024 * 1024 + 1))

    def test_gb18030_csv_is_supported(self):
        text = "\n".join([
            "学期名称,2026 秋",
            "第一教学周起始日期,2026-11-30",
            "课程名称,星期,开始时间,结束时间,上课地点,起始周,结束周,周次模式,指定周次",
            "合成数据库,周二,09:00,10:40,线上,1,16,每周,",
        ]).encode("gb18030")
        parsed = parse_course_file("gb.csv", text)
        self.assertEqual(parsed.entries[0].course_name, "合成数据库")
        self.assertEqual(parsed.first_week_start, date(2026, 11, 30))


class CourseDraftRulesTests(unittest.TestCase):
    def test_validation_messages_are_human_readable_and_specific_weeks_checked(self):
        draft = service_draft = manual_draft(
            make_stack()[0],
            [entry("合成课程", weekday=9, start="11:40", end="10:00", start_week=5, end_week=2, pattern=WeekPattern.SPECIFIC, specific=[1, 8])],
        )
        self.assertEqual(draft.term_name, "2026 秋季学期")
        self.assertTrue(any("星期必须" in error for error in draft.validation_errors))
        self.assertTrue(any("结束时间必须晚于开始时间" in error for error in draft.validation_errors))
        self.assertTrue(any("结束教学周不能早于" in error for error in draft.validation_errors))
        self.assertTrue(any("指定周次必须位于" in error for error in draft.validation_errors))

    def test_specific_all_odd_even_patterns_expand_to_real_dates(self):
        _, resolved, errors = (None, [], [])
        service, _, _, _ = make_stack()
        entries = [
            entry("每周", weekday=1, pattern=WeekPattern.ALL, start_week=1, end_week=6),
            entry("单周", weekday=2, pattern=WeekPattern.ODD, start_week=1, end_week=6),
            entry("双周", weekday=3, pattern=WeekPattern.EVEN, start_week=1, end_week=6),
            entry("指定", weekday=4, pattern=WeekPattern.SPECIFIC, start_week=1, end_week=6, specific=[1, 4]),
        ]
        draft = manual_draft(service, entries)
        resolved, errors = validate_course_draft(draft)
        self.assertEqual(errors, [])
        self.assertEqual([len(occurrence_dates(item, draft.first_week_start)) for item in resolved], [6, 3, 3, 2])
        odd_dates = occurrence_dates(resolved[1], date(2026, 11, 30))
        self.assertEqual(odd_dates, [date(2026, 12, 1), date(2026, 12, 15), date(2026, 12, 29)])
        specific_dates = occurrence_dates(resolved[3], date(2026, 11, 30))
        self.assertEqual(specific_dates, [date(2026, 12, 3), date(2026, 12, 24)])


class CourseImportServiceTests(unittest.TestCase):
    def test_xlsx_import_edit_confirm_idempotent_and_actual_schedule_rows(self):
        service, schedule_service, repo, _ = make_stack()
        draft = service.create_from_file("synthetic.xlsx", synthetic_xlsx())
        self.assertEqual(draft.source.value, "xlsx")
        self.assertEqual(draft.validation_errors, [])
        self.assertEqual(draft.revision, 0)
        edited_entries = [draft.entries[0].model_copy(update={"course_name": "合成数据结构（人工改名）"}), draft.entries[1]]
        updated = service.update_draft(
            draft.draft_id,
            CourseDraftPatch(entries=edited_entries),
            expected_revision=draft.revision,
        )
        self.assertEqual(updated.revision, 1)
        self.assertEqual(updated.entries[0].course_name, "合成数据结构（人工改名）")
        with self.assertRaises(CourseConfirmationRequiredError):
            service.confirm_draft(draft.draft_id, expected_revision=updated.revision, acknowledged=False)
        self.assertEqual(repo.list_all(), [])
        table, created = service.confirm_draft(draft.draft_id, expected_revision=updated.revision, acknowledged=True)
        self.assertTrue(created)
        self.assertEqual(table.revision, 1)
        self.assertEqual(table.schedule_item_count, 24)
        items = repo.list_all()
        self.assertEqual(len(items), 24)
        self.assertTrue(all(item.kind is ScheduleKind.COURSE for item in items))
        first = next(item for item in items if item.title == "合成数据结构（人工改名）")
        self.assertEqual(first.time_range.start.astimezone(BEIJING).date(), date(2026, 12, 2))
        self.assertEqual(first.time_range.start.astimezone(BEIJING).strftime("%H:%M"), "10:00")
        self.assertEqual(first.location, "教学楼 B203")
        self.assertIn("2026-2027 第一学期", first.note)
        again, created_again = service.confirm_draft(draft.draft_id, expected_revision=updated.revision, acknowledged=True)
        self.assertFalse(created_again)
        self.assertEqual(again, table)
        self.assertEqual(len(repo.list_all()), 24)

    def test_revision_and_expiry_and_cancel_do_not_change_confirmed_table(self):
        clock = MutableClock(NOW)
        service, _, repo, _ = make_stack(clock)
        draft = manual_draft(service, [entry("合成课程")])
        with self.assertRaises(CourseRevisionConflictError):
            service.update_draft(draft.draft_id, CourseDraftPatch(term_name="另一个学期"), expected_revision=7)
        current = service.get_draft(draft.draft_id)
        self.assertEqual(current.revision, 0)
        saved = service.update_draft(draft.draft_id, CourseDraftPatch(term_name="合成新名称"), expected_revision=0)
        self.assertEqual(saved.revision, 1)
        with self.assertRaises(CourseRevisionConflictError):
            service.confirm_draft(draft.draft_id, expected_revision=0, acknowledged=True)
        table, _ = service.confirm_draft(draft.draft_id, expected_revision=1, acknowledged=True)
        before_ids = {item.item_id for item in repo.list_all()}
        with self.assertRaises(CourseRevisionConflictError):
            service.cancel_draft(draft.draft_id, expected_revision=1)
        self.assertEqual({item.item_id for item in repo.list_all()}, before_ids)
        self.assertEqual(service.table().table_id, table.table_id)
        draft2 = manual_draft(service, [entry("尚未确认课程")])
        cancelled = service.cancel_draft(draft2.draft_id, expected_revision=0)
        self.assertIs(cancelled.status, CourseDraftStatus.CANCELLED)
        with self.assertRaises(CourseError):
            service.confirm_draft(draft2.draft_id, expected_revision=0, acknowledged=True)
        self.assertEqual(len(repo.list_all()), 16)
        draft3 = manual_draft(service, [entry("将过期课程")])
        clock.now = NOW + timedelta(hours=25)
        expired_view = service.get_draft(draft3.draft_id)
        self.assertTrue(any("已过期" in error for error in expired_view.validation_errors))
        with self.assertRaises(CourseDraftExpiredError):
            service.confirm_draft(draft3.draft_id, expected_revision=0, acknowledged=True)
        with self.assertRaises(CourseDraftExpiredError):
            service.update_draft(draft3.draft_id, CourseDraftPatch(term_name="过期后更新"), expected_revision=0)
        self.assertEqual(service.table().table_id, table.table_id)

    def test_replace_remove_preserves_interview_exam_personal_and_persisted_course_only(self):
        service, schedule_service, repo, _ = make_stack()
        first = manual_draft(service, [entry("合成第一版课程", weekday=3)])
        old_table, _ = service.confirm_draft(first.draft_id, expected_revision=0, acknowledged=True)
        old_course_ids = {item.item_id for item in repo.list_all()}
        extras = [
            make_item("keep-interview", "保留面试", ScheduleKind.INTERVIEW, datetime(2026, 12, 23, 18, 0, tzinfo=BEIJING), datetime(2026, 12, 23, 19, 0, tzinfo=BEIJING)),
            make_item("keep-exam", "保留笔试", ScheduleKind.EXAM, datetime(2026, 12, 25, 14, 0, tzinfo=BEIJING), datetime(2026, 12, 25, 15, 0, tzinfo=BEIJING)),
            make_item("keep-personal", "保留个人日程", ScheduleKind.PERSONAL, datetime(2026, 12, 26, 9, 0, tzinfo=BEIJING), datetime(2026, 12, 26, 10, 0, tzinfo=BEIJING)),
        ]
        for item in extras:
            schedule_service.create(item)
        cancel_draft = manual_draft(service, [entry("取消不生效课程", weekday=5)])
        service.cancel_draft(cancel_draft.draft_id, expected_revision=0)
        self.assertEqual(service.table().table_id, old_table.table_id)
        self.assertEqual(len(service.table().entries), 1)
        self.assertEqual(repo.get("keep-interview").title, "保留面试")
        replace_draft = manual_draft(service, [entry("合成第二版课程", weekday=4), entry("合成单周实验", weekday=2, pattern=WeekPattern.ODD, start_week=1, end_week=5)])
        self.assertEqual(replace_draft.replace_table_id, old_table.table_id)
        self.assertEqual(replace_draft.base_table_revision, 1)
        new_table, created = service.confirm_draft(replace_draft.draft_id, expected_revision=0, acknowledged=True)
        self.assertTrue(created)
        self.assertEqual(new_table.table_id, old_table.table_id)
        self.assertEqual(new_table.revision, 2)
        # 旧草稿只能幂等返回它确认过的版本，不能借重复确认返回后续替换出的新版本。
        with self.assertRaises(CourseRevisionConflictError):
            service.confirm_draft(first.draft_id, expected_revision=0, acknowledged=True)
        self.assertEqual(len(repo.list_all()), 3 + 19)
        self.assertEqual(service.table().revision, 2)
        current_items = {item.item_id: item for item in repo.list_all()}
        for keep in ("keep-interview", "keep-exam", "keep-personal"):
            self.assertIn(keep, current_items)
        self.assertTrue(old_course_ids.isdisjoint(current_items))
        new_course_titles = {item.title for item in current_items.values() if item.kind is ScheduleKind.COURSE}
        self.assertEqual(new_course_titles, {"合成第二版课程", "合成单周实验"})
        self.assertEqual(len([item for item in current_items.values() if item.kind is ScheduleKind.COURSE]), 16 + 3)
        # 重复确认不重复写入。
        again, created_again = service.confirm_draft(replace_draft.draft_id, expected_revision=0, acknowledged=True)
        self.assertFalse(created_again)
        self.assertEqual(again.revision, 2)
        self.assertEqual(len(repo.list_all()), 3 + 19)
        with self.assertRaises(CourseConfirmationRequiredError):
            service.remove_table(new_table.table_id, expected_revision=2, acknowledged=False)
        # 旧页面持有的 revision=1 不能移除已被替换为 revision=2 的课程表。
        with self.assertRaises(CourseRevisionConflictError):
            service.remove_table(new_table.table_id, expected_revision=1, acknowledged=True)
        self.assertEqual(service.table().revision, 2)
        self.assertEqual(len(repo.list_all()), 3 + 19)
        self.assertTrue(service.remove_table(new_table.table_id, expected_revision=2, acknowledged=True))
        remaining = {item.item_id for item in repo.list_all()}
        self.assertEqual(remaining, {"keep-interview", "keep-exam", "keep-personal"})
        self.assertIsNone(service.table())
        with self.assertRaises(CourseNotFoundError):
            service.confirm_draft(replace_draft.draft_id, expected_revision=0, acknowledged=True)

    def test_concurrent_idempotent_confirmation_writes_once(self):
        service, _, repo, _ = make_stack()
        draft = manual_draft(service, [entry("合成并发课程")])
        barrier = threading.Barrier(2)

        def confirm():
            barrier.wait(timeout=5)
            return service.confirm_draft(draft.draft_id, expected_revision=0, acknowledged=True)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result(timeout=10) for future in [pool.submit(confirm), pool.submit(confirm)]]
        self.assertEqual(sorted(created for _, created in results), [False, True])
        self.assertEqual(len(repo.list_all()), 16)
        self.assertEqual(service.table().schedule_item_count, 16)

    def test_invalid_draft_cannot_be_confirmed_and_entries_can_be_fixed(self):
        service, _, repo, _ = make_stack()
        draft = manual_draft(service, [entry("", weekday=None, start="", end="", start_week=None, end_week=None)])
        self.assertTrue(draft.validation_errors)
        with self.assertRaises(CourseDraftInvalidError):
            service.confirm_draft(draft.draft_id, expected_revision=0, acknowledged=True)
        self.assertEqual(repo.list_all(), [])
        fixed = service.update_draft(
            draft.draft_id,
            CourseDraftPatch(entries=[entry("人工补齐课程")]),
            expected_revision=0,
        )
        self.assertEqual(fixed.validation_errors, [])
        table, _ = service.confirm_draft(draft.draft_id, expected_revision=1, acknowledged=True)
        self.assertEqual(table.entries[0].course_name, "人工补齐课程")


class ScreenshotBoundaryTests(unittest.TestCase):
    class _FakeVisionModel:
        def __init__(self) -> None:
            self.calls = 0
            self.messages = None

        def with_structured_output(self, _schema):
            return self

        def invoke(self, messages):
            self.calls += 1
            self.messages = messages
            return {
                "term_name": "截图合成学期",
                "first_week_start": "2026-11-30",
                "timezone": "Asia/Shanghai",
                "entries": [{"course_name": "截图合成课程", "weekday": 3, "start_time": "10:00", "end_time": "11:40", "location": "线上", "start_week": 1, "end_week": 16, "week_pattern": "all"}],
                "warnings": ["第一教学周由用户核对"],
            }

    PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic-test-bytes"

    def test_current_non_vision_model_is_blocked_before_any_call(self):
        fake = self._FakeVisionModel()
        recognizer = ScreenshotCourseRecognizer(model=fake, model_name="deepseek-flash", api_configured=True)
        capability = recognizer.capability()
        self.assertFalse(capability.supported)
        with self.assertRaises(CourseScreenshotUnavailableError):
            recognizer.recognize("schedule.png", self.PNG, consented=True)
        self.assertEqual(fake.calls, 0)

    def test_vision_model_requires_explicit_consent_then_uses_current_model(self):
        fake = self._FakeVisionModel()
        recognizer = ScreenshotCourseRecognizer(model=fake, model_name="qwen-vl-max", api_configured=True)
        self.assertTrue(recognizer.capability().supported)
        with self.assertRaises(CourseScreenshotConsentRequiredError):
            recognizer.recognize("schedule.png", self.PNG, consented=False)
        self.assertEqual(fake.calls, 0)
        parsed = recognizer.recognize("schedule.png", self.PNG, consented=True)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(parsed.entries[0].course_name, "截图合成课程")
        content = fake.messages[0].content
        self.assertTrue(any(part.get("type") == "image_url" for part in content if isinstance(part, dict)))

    def test_unknown_model_is_conservatively_unsupported(self):
        recognizer = ScreenshotCourseRecognizer(model=object(), model_name="vendor-mystery-v1", api_configured=True)
        self.assertFalse(recognizer.capability().supported)
        with self.assertRaises(CourseScreenshotUnavailableError):
            recognizer.recognize("schedule.png", self.PNG, consented=True)


class SchemaBootstrapTests(unittest.TestCase):
    def test_demo_fresh_init_manifest_includes_course_schema_and_ddl_is_additive(self):
        from career.demo_seed import DEMO_SCHEMA_FILES
        from pathlib import Path

        paths = [Path(item) for item in DEMO_SCHEMA_FILES]
        expected = (Path(__file__).resolve().parents[1] / "career" / "db" / "course_schema.sql").resolve()
        self.assertIn(expected, [path.resolve() for path in paths])
        sql = (Path(__file__).resolve().parents[1] / "career" / "db" / "course_schema.sql").read_text(encoding="utf-8")
        import re

        statements = [part.strip() for part in re.sub(r"--[^\n]*", "", sql).split(";") if part.strip()]
        self.assertEqual(len(statements), 3)
        for statement in statements:
            self.assertTrue(statement.upper().startswith("CREATE TABLE IF NOT EXISTS "))
        self.assertIn("CREATE TABLE IF NOT EXISTS course_drafts", sql)
        self.assertIn("CREATE TABLE IF NOT EXISTS course_tables", sql)
        self.assertIn("CREATE TABLE IF NOT EXISTS course_table_schedules", sql)

if __name__ == "__main__":
    unittest.main()