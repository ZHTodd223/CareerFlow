"""P6-C6 独立 MySQL 测试：课程表事务、并发、重启恢复与仅归属课程清理。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from tests._test_env import require_mysql_test_database
from career.db.session import MySQLConfig, MySQLDatabase
from career.schedule.course_models import (
    CourseDraftPatch,
    CourseDraftStatus,
    CourseNotFoundError,
    CourseRevisionConflictError,
    CourseTable,
    CourseEntryDraft,
    WeekPattern,
)
from career.schedule.course_repository import MySQLCourseStore
from career.schedule.course_service import CourseScheduleService
from career.schedule.models import (
    ScheduleConcurrencyError,
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)
from career.schedule.mysql_repository import MySQLScheduleRepository
from career.schedule.service import ScheduleService

ROOT = Path(__file__).resolve().parents[1]
MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"
BEIJING = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=BEIJING)


class Clock:
    def __call__(self) -> datetime:
        return NOW


def _statements(path: Path) -> list[str]:
    lines = [
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def entry(name: str, weekday: int = 3, *, start_week: int = 1, end_week: int = 16, pattern: WeekPattern = WeekPattern.ALL) -> CourseEntryDraft:
    return CourseEntryDraft(
        course_name=name,
        weekday=weekday,
        start_time="10:00",
        end_time="11:40",
        location="合成教学楼",
        start_week=start_week,
        end_week=end_week,
        week_pattern=pattern,
    )


@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class MySQLCourseImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = MySQLConfig.from_env()
        require_mysql_test_database(config)
        cls.config = config
        cls.database = MySQLDatabase(config)
        cls.schema = _statements(ROOT / "career" / "db" / "planning_schema.sql") + _statements(ROOT / "career" / "db" / "course_schema.sql")

    def setUp(self) -> None:
        with self.database.transaction() as cursor:
            for table in (
                "course_table_schedules",
                "course_tables",
                "course_drafts",
                "planning_registrations",
                "planning_reply_consumptions",
                "planning_tasks",
                "schedule_mail_sources",
                "schedules",
                "schedule_write_locks",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in self.schema:
                cursor.execute(statement)

    def tearDown(self) -> None:
        with self.database.transaction() as cursor:
            for table in (
                "course_table_schedules",
                "course_tables",
                "course_drafts",
                "planning_registrations",
                "planning_reply_consumptions",
                "planning_tasks",
                "schedule_mail_sources",
                "schedules",
                "schedule_write_locks",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")

    def make_stack(self):
        database = MySQLDatabase(self.config)
        schedules = MySQLScheduleRepository(database)
        store = MySQLCourseStore(database)
        return CourseScheduleService(store, schedules, clock=Clock()), schedules, store

    def create_draft(self, service: CourseScheduleService, entries: list[CourseEntryDraft], term: str = "2026 秋 MySQL 合成学期"):
        return service.create_manual(
            term_name=term,
            first_week_start=date(2026, 11, 30),
            timezone_name="Asia/Shanghai",
            entries=entries,
        )

    @staticmethod
    def non_course(item_id: str, title: str, kind: ScheduleKind, day: int, hour: int) -> ScheduleItem:
        start = datetime(2026, 12, day, hour, 0, tzinfo=BEIJING)
        return ScheduleItem(
            item_id=item_id,
            title=title,
            kind=kind,
            flexibility=ScheduleFlexibility.NEGOTIABLE,
            time_range=TimeRange(start=start, end=start + timedelta(hours=1)),
            created_at=NOW,
            updated_at=NOW,
        )

    def test_draft_confirm_persists_across_new_connections_and_restart_is_idempotent(self):
        service, schedules, _ = self.make_stack()
        draft = self.create_draft(service, [entry("MySQL 合成课程")])
        updated = service.update_draft(
            draft.draft_id,
            CourseDraftPatch(term_name="重启恢复学期"),
            expected_revision=0,
        )
        self.assertEqual(updated.revision, 1)
        table, created = service.confirm_draft(draft.draft_id, expected_revision=1, acknowledged=True)
        self.assertTrue(created)
        self.assertEqual(table.schedule_item_count, 16)
        interview = self.non_course("mysql-keep-interview", "MySQL 保留面试", ScheduleKind.INTERVIEW, 24, 14)
        ScheduleService(schedules).create(interview)

        # 模拟进程重启：全部连接、仓储、服务重新构造，不共享任何内存状态。
        restarted, restarted_schedules, restarted_store = self.make_stack()
        persisted = restarted.get_draft(draft.draft_id)
        self.assertIs(persisted.status, CourseDraftStatus.CONFIRMED)
        self.assertEqual(persisted.confirmed_table_id, table.table_id)
        self.assertEqual(persisted.confirmed_table_revision, 1)
        self.assertEqual(persisted.revision, 1)
        loaded_table = restarted.table()
        self.assertEqual(loaded_table.table_id, table.table_id)
        self.assertEqual(loaded_table.term_name, "重启恢复学期")
        self.assertEqual(loaded_table.schedule_item_count, 16)
        all_items = restarted_schedules.list_all()
        self.assertEqual(len(all_items), 17)
        self.assertEqual(len([item for item in all_items if item.kind is ScheduleKind.COURSE]), 16)
        self.assertIsNotNone(restarted_schedules.get("mysql-keep-interview"))
        again, created_again = restarted.confirm_draft(draft.draft_id, expected_revision=1, acknowledged=True)
        self.assertFalse(created_again)
        self.assertEqual(again.table_id, table.table_id)
        self.assertEqual(len(restarted_schedules.list_all()), 17)
        self.assertIsNotNone(restarted_store.get_table())

    def test_replacement_rolls_back_all_course_writes_on_insert_failure(self):
        service, schedules, _ = self.make_stack()
        first = self.create_draft(service, [entry("事务前课程", weekday=3)])
        old_table, _ = service.confirm_draft(first.draft_id, expected_revision=0, acknowledged=True)
        schedule_service = ScheduleService(schedules)
        schedule_service.create(self.non_course("mysql-keep-exam", "MySQL 保留笔试", ScheduleKind.EXAM, 25, 10))
        schedule_service.create(self.non_course("mysql-keep-personal", "MySQL 保留个人日程", ScheduleKind.PERSONAL, 26, 9))
        before_items = {item.item_id: item.model_dump_json() for item in schedules.list_all()}
        replacement = self.create_draft(
            service,
            [entry("事务替换课程 A", weekday=4), entry("事务替换课程 B", weekday=2, pattern=WeekPattern.ODD, end_week=5)],
            term="事务替换学期",
        )
        self.assertEqual(replacement.base_table_revision, 1)

        from career.schedule import course_repository as repository_module

        original_insert = repository_module._insert_schedule
        calls = {"count": 0}

        def failing_insert(cursor, item):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("synthetic insert failure after partial write")
            return original_insert(cursor, item)

        with patch.object(repository_module, "_insert_schedule", side_effect=failing_insert):
            with self.assertRaises(RuntimeError):
                service.confirm_draft(replacement.draft_id, expected_revision=0, acknowledged=True)
        self.assertEqual(calls["count"], 2)

        # 事务回滚后：旧课程表/旧课程仍在，其他业务数据未变，草稿仍可重试。
        fresh_service, fresh_schedules, _ = self.make_stack()
        table = fresh_service.table()
        self.assertEqual(table.table_id, old_table.table_id)
        self.assertEqual(table.revision, 1)
        self.assertEqual(table.schedule_item_count, 16)
        self.assertEqual(table.term_name, "2026 秋 MySQL 合成学期")
        after_failed = {item.item_id: item.model_dump_json() for item in fresh_schedules.list_all()}
        self.assertEqual(after_failed, before_items)
        draft_row = fresh_service.get_draft(replacement.draft_id)
        self.assertIs(draft_row.status, CourseDraftStatus.ACTIVE)
        self.assertEqual(draft_row.revision, 0)
        self.assertIsNotNone(fresh_schedules.get("mysql-keep-exam"))
        self.assertIsNotNone(fresh_schedules.get("mysql-keep-personal"))

        saved, created = fresh_service.confirm_draft(replacement.draft_id, expected_revision=0, acknowledged=True)
        self.assertTrue(created)
        self.assertEqual(saved.revision, 2)
        self.assertEqual(saved.term_name, "事务替换学期")
        self.assertEqual(saved.schedule_item_count, 16 + 3)
        items = fresh_schedules.list_all()
        self.assertEqual(
            {item.title for item in items if item.kind is ScheduleKind.COURSE},
            {"事务替换课程 A", "事务替换课程 B"},
        )
        self.assertIsNotNone(fresh_schedules.get("mysql-keep-exam"))
        self.assertIsNotNone(fresh_schedules.get("mysql-keep-personal"))

    def test_concurrent_confirm_and_concurrent_replacements_are_serialized(self):
        service, schedules, _ = self.make_stack()
        draft = self.create_draft(service, [entry("MySQL 并发课程")])
        barrier = threading.Barrier(2)

        def confirm_once():
            local_service, _, _ = self.make_stack()
            barrier.wait(timeout=10)
            return local_service.confirm_draft(draft.draft_id, expected_revision=0, acknowledged=True)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result(timeout=20) for future in [pool.submit(confirm_once), pool.submit(confirm_once)]]
        self.assertEqual(sorted(created for _, created in results), [False, True])
        table_id = results[0][0].table_id
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(len(schedules.list_all()), 16)
        schedule_service = ScheduleService(schedules)
        schedule_service.create(self.non_course("mysql-keep-during-concurrency", "MySQL 并发保留面试", ScheduleKind.INTERVIEW, 24, 16))

        first_replace = self.create_draft(service, [entry("并发替换版本 A", weekday=4)], term="并发 A")
        second_replace = self.create_draft(service, [entry("并发替换版本 B", weekday=5)], term="并发 B")
        barrier2 = threading.Barrier(2)

        def replace(draft_id: str):
            local_service, _, _ = self.make_stack()
            barrier2.wait(timeout=10)
            try:
                return ("ok", local_service.confirm_draft(draft_id, expected_revision=0, acknowledged=True)[0])
            except Exception as exc:
                return ("error", type(exc).__name__)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [future.result(timeout=20) for future in [pool.submit(replace, first_replace.draft_id), pool.submit(replace, second_replace.draft_id)]]
        self.assertEqual(sorted(outcome[0] for outcome in outcomes), ["error", "ok"])
        errors = [value for state, value in outcomes if state == "error"]
        self.assertEqual(errors, ["CourseRevisionConflictError"])
        winner = next(value for state, value in outcomes if state == "ok")
        self.assertEqual(winner.table_id, table_id)
        self.assertEqual(winner.revision, 2)
        self.assertIn(winner.term_name, {"并发 A", "并发 B"})
        persisted = service.table()
        self.assertEqual(persisted.revision, 2)
        items = schedules.list_all()
        self.assertEqual(len(items), 17)
        self.assertEqual(len([item for item in items if item.kind is ScheduleKind.COURSE]), 16)
        self.assertEqual(
            {item.title for item in items if item.kind is ScheduleKind.COURSE},
            {"并发替换版本 A"} if winner.term_name == "并发 A" else {"并发替换版本 B"},
        )
        self.assertIsNotNone(schedules.get("mysql-keep-during-concurrency"))

    def test_remove_only_owned_courses_and_expired_draft_is_persistent(self):
        service, schedules, _ = self.make_stack()
        old_draft = self.create_draft(service, [entry("MySQL 待移除课程")])
        table, _ = service.confirm_draft(
            old_draft.draft_id,
            expected_revision=0,
            acknowledged=True,
        )
        schedule_service = ScheduleService(schedules)
        keep = self.non_course("mysql-keep-after-remove", "MySQL 移除后保留面试", ScheduleKind.INTERVIEW, 24, 14)
        schedule_service.create(keep)
        cancelled = self.create_draft(service, [entry("MySQL 取消导入")])
        cancelled_row = service.cancel_draft(cancelled.draft_id, expected_revision=0)
        self.assertIs(cancelled_row.status, CourseDraftStatus.CANCELLED)
        self.assertEqual(service.table().table_id, table.table_id)
        from career.schedule.course_models import CourseConfirmationRequiredError

        with self.assertRaises(CourseConfirmationRequiredError):
            service.remove_table(table.table_id, expected_revision=1, acknowledged=False)
        with self.assertRaises(CourseRevisionConflictError):
            service.remove_table(table.table_id, expected_revision=2, acknowledged=True)
        self.assertEqual(service.table().revision, 1)
        removed = service.remove_table(table.table_id, expected_revision=1, acknowledged=True)
        self.assertTrue(removed)
        fresh_service, fresh_schedules, _ = self.make_stack()
        self.assertIsNone(fresh_service.table())
        self.assertEqual([item.item_id for item in fresh_schedules.list_all()], ["mysql-keep-after-remove"])
        self.assertIsNotNone(fresh_schedules.get(keep.item_id))
        # 旧草稿已确认但课程表已移除，不能通过重复确认恢复。
        with self.assertRaises(CourseNotFoundError):
            fresh_service.confirm_draft(old_draft.draft_id, expected_revision=0, acknowledged=True)
        self.assertIsNone(fresh_service.table())
        # 过期时间持久化并由重启后的服务再次判定。
        expired = fresh_service.create_manual(
            term_name="过期测试",
            first_week_start=date(2026, 11, 30),
            entries=[entry("MySQL 过期草稿")],
        )
        with self.database.transaction() as cursor:
            cursor.execute(
                "UPDATE course_drafts SET expires_at=%s, draft_json=JSON_SET(draft_json, '$.expires_at', %s) WHERE draft_id=%s",
                (datetime(2026, 12, 20, tzinfo=BEIJING).astimezone(__import__("datetime").timezone.utc).replace(tzinfo=None), "2026-12-20T00:00:00Z", expired.draft_id),
            )
        restarted, _, _ = self.make_stack()
        self.assertTrue(any("已过期" in error for error in restarted.get_draft(expired.draft_id).validation_errors))
        from career.schedule.course_models import CourseDraftExpiredError

        with self.assertRaises(CourseDraftExpiredError):
            restarted.confirm_draft(expired.draft_id, expected_revision=0, acknowledged=True)


    def test_old_draft_repeat_and_stale_remove_do_not_affect_new_revision(self):
        service, schedules, _ = self.make_stack()
        old_draft = self.create_draft(service, [entry("MySQL 版本一课程", weekday=3)])
        first_table, created = service.confirm_draft(old_draft.draft_id, expected_revision=0, acknowledged=True)
        self.assertTrue(created)
        self.assertEqual(first_table.revision, 1)
        # 模拟升级前已确认草稿（JSON 中尚无 confirmed_table_revision）：revision=1 时仍可幂等重复确认。
        with self.database.transaction() as cursor:
            cursor.execute(
                "UPDATE course_drafts SET draft_json=JSON_REMOVE(draft_json, '$.confirmed_table_revision') WHERE draft_id=%s",
                (old_draft.draft_id,),
            )
        legacy_again, legacy_created = service.confirm_draft(old_draft.draft_id, expected_revision=0, acknowledged=True)
        self.assertFalse(legacy_created)
        self.assertEqual(legacy_again.revision, 1)
        replacement = self.create_draft(service, [entry("MySQL 版本二课程", weekday=4)], term="2026 秋 MySQL 第二版")
        second_table, created = service.confirm_draft(replacement.draft_id, expected_revision=0, acknowledged=True)
        self.assertTrue(created)
        self.assertEqual(second_table.table_id, first_table.table_id)
        self.assertEqual(second_table.revision, 2)
        before_items = {item.item_id: item.model_dump_json() for item in schedules.list_all()}
        restarted, restarted_schedules, _ = self.make_stack()
        # 重复确认旧草稿不能返回 revision=2 的新课程表。
        with self.assertRaises(CourseRevisionConflictError):
            restarted.confirm_draft(old_draft.draft_id, expected_revision=0, acknowledged=True)
        self.assertEqual(restarted.table().revision, 2)
        self.assertEqual(restarted.table().term_name, "2026 秋 MySQL 第二版")
        self.assertEqual({item.item_id: item.model_dump_json() for item in restarted_schedules.list_all()}, before_items)
        # 旧页面仍持有 revision=1，不能删除事务替换后的 revision=2 课程表。
        with self.assertRaises(CourseRevisionConflictError):
            restarted.remove_table(first_table.table_id, expected_revision=1, acknowledged=True)
        self.assertEqual(restarted.table().revision, 2)
        self.assertEqual({item.item_id: item.model_dump_json() for item in restarted_schedules.list_all()}, before_items)
        # 当前版本可以重复确认且保持幂等。
        repeated, created_again = restarted.confirm_draft(replacement.draft_id, expected_revision=0, acknowledged=True)
        self.assertFalse(created_again)
        self.assertEqual(repeated.revision, 2)
        self.assertTrue(restarted.remove_table(second_table.table_id, expected_revision=2, acknowledged=True))
        self.assertIsNone(restarted.table())
        self.assertEqual(restarted_schedules.list_all(), [])

    def test_concurrent_same_version_schedule_update_only_one_succeeds_and_version_changes(self):
        schedules = MySQLScheduleRepository(self.database)
        service = ScheduleService(schedules, clock=Clock())
        created = schedules.create(
            ScheduleItem(
                item_id="mysql-concurrent-schedule",
                title="MySQL 并发初始标题",
                kind=ScheduleKind.PERSONAL,
                flexibility=ScheduleFlexibility.NEGOTIABLE,
                time_range=TimeRange(
                    start=datetime(2026, 12, 27, 9, 0, tzinfo=BEIJING),
                    end=datetime(2026, 12, 27, 10, 0, tzinfo=BEIJING),
                ),
                created_at=NOW,
                updated_at=NOW,
            )
        )
        seen_version = created.updated_at
        original_update = schedules.update
        barrier = threading.Barrier(2)
        outcomes: list[tuple[str, str]] = []
        lock = threading.Lock()

        def synchronized_update(item, *, expected_updated_at=None):
            barrier.wait(timeout=5)
            return original_update(item, expected_updated_at=expected_updated_at)

        schedules.update = synchronized_update

        def rename(title: str) -> None:
            candidate = created.model_copy(
                update={"title": title, "updated_at": NOW + timedelta(seconds=1)}
            )
            try:
                saved = service.update(candidate, expected_updated_at=seen_version)
                with lock:
                    outcomes.append(("ok", saved.title))
            except ScheduleConcurrencyError:
                with lock:
                    outcomes.append(("conflict", title))

        threads = [
            threading.Thread(target=rename, args=("MySQL 并发标题甲",)),
            threading.Thread(target=rename, args=("MySQL 并发标题乙",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(outcomes), 2, outcomes)
        successes = [title for status, title in outcomes if status == "ok"]
        conflicts = [title for status, title in outcomes if status == "conflict"]
        self.assertEqual(len(successes), 1, outcomes)
        self.assertEqual(len(conflicts), 1, outcomes)
        stored = MySQLScheduleRepository(self.database).get(created.item_id)
        self.assertIsNotNone(stored)
        self.assertEqual(stored.title, successes[0])
        self.assertGreater(stored.updated_at, seen_version)

    def test_stale_delete_is_rejected_in_mysql_and_newer_delete_succeeds(self):
        _, schedules, _ = self.make_stack()
        schedule_service = ScheduleService(schedules)
        created = schedule_service.create(
            self.non_course("mysql-delete-version", "MySQL 删除版本", ScheduleKind.PERSONAL, 25, 10)
        )
        newer = created.model_copy(
            update={
                "title": "MySQL 已修改日程",
                "updated_at": created.updated_at + timedelta(seconds=1),
            }
        )
        saved = schedule_service.update(newer, expected_updated_at=created.updated_at)
        with self.assertRaises(ScheduleConcurrencyError):
            schedules.delete(created.item_id, expected_updated_at=created.updated_at)
        stored = MySQLScheduleRepository(self.database).get(created.item_id)
        self.assertIsNotNone(stored)
        self.assertEqual(stored.title, "MySQL 已修改日程")
        self.assertEqual(stored.updated_at, saved.updated_at)
        self.assertTrue(schedules.delete(created.item_id, expected_updated_at=saved.updated_at))
        self.assertIsNone(schedules.get(created.item_id))

    def test_course_schema_is_repeatable_and_keeps_existing_course_and_schedule_data(self):
        service, schedules, _ = self.make_stack()
        draft = self.create_draft(service, [entry("DDL 幂等保留课程")])
        table, _ = service.confirm_draft(draft.draft_id, expected_revision=0, acknowledged=True)
        schedule_service = ScheduleService(schedules)
        schedule_service.create(self.non_course("ddl-keep-interview", "DDL 保留面试", ScheduleKind.INTERVIEW, 24, 14))
        before_items = {item.item_id: item.model_dump_json() for item in schedules.list_all()}
        before_draft = service.get_draft(draft.draft_id).model_dump_json()
        for _ in range(2):
            with self.database.transaction() as cursor:
                for statement in _statements(ROOT / "career" / "db" / "course_schema.sql"):
                    cursor.execute(statement)
        restarted, restarted_schedules, _ = self.make_stack()
        self.assertEqual(restarted.table().table_id, table.table_id)
        self.assertEqual(restarted.table().revision, 1)
        self.assertEqual(restarted.table().schedule_item_count, 16)
        self.assertEqual(restarted.get_draft(draft.draft_id).model_dump_json(), before_draft)
        self.assertEqual({item.item_id: item.model_dump_json() for item in restarted_schedules.list_all()}, before_items)
        self.assertIsNotNone(restarted_schedules.get("ddl-keep-interview"))

if __name__ == "__main__":
    unittest.main()