"""P6-A 合成演示数据初始化的离线回归（不连接 MySQL、不访问真实外部服务）。"""
from tests._test_env import TEST_TMP_ROOT
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest

from career.db.session import MySQLConfig
from career.demo_seed import (
    BEIJING,
    DEMO_EMAIL_MARKER,
    DEMO_META_TABLE,
    DEMO_SCHEDULE_MARKER,
    build_demo_dataset,
    demo_runtime_dir,
    initialize_demo,
    seed_mail_store,
    seed_schedule_repository,
    validate_demo_database_name,
)
from career.mail.event_repository import SqliteMailEventRepository
from career.mail.repository import SqliteMailRepository
from career.schedule.models import ScheduleFlexibility, ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from config import ROOT

RUNTIME_DIR = TEST_TMP_ROOT


class DemoSeedDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(dir=RUNTIME_DIR)
        self.temp = Path(self._temp.name)
        self.generated = datetime(2026, 12, 20, 21, 30, tzinfo=BEIJING)
        self.dataset = build_demo_dataset(generated_at=self.generated)

    def tearDown(self):
        self._temp.cleanup()

    def test_dataset_is_explicitly_synthetic_and_evidence_is_verbatim(self):
        self.assertTrue(DEMO_EMAIL_MARKER.endswith("请勿回复】"))
        self.assertEqual(self.dataset.mail_count, 6)
        self.assertEqual(self.dataset.event_count, 6)
        self.assertEqual(len(self.dataset.schedules), 2)
        for mail in self.dataset.mails:
            message = mail.message
            self.assertIn(DEMO_EMAIL_MARKER, message.body_text)
            self.assertIn("合成", message.subject)
            self.assertIn("虚构", message.body_text)
            self.assertTrue(message.sender.endswith("example.invalid"))
            self.assertLess(message.received_at, self.generated)
            for event in mail.events:
                self.assertTrue(event.warnings)
                self.assertIn("合成", " ".join(event.warnings))
                for value in event.evidence.values():
                    self.assertIn(value, message.body_text)
        for schedule in self.dataset.schedules:
            self.assertTrue(schedule.title.startswith(DEMO_SCHEDULE_MARKER))
            self.assertIn("合成", schedule.title)
            self.assertIn("合成演示", schedule.note)
            self.assertIs(schedule.kind, ScheduleKind.COURSE)
            self.assertIs(schedule.flexibility, ScheduleFlexibility.FIXED)

    def test_dates_are_relative_to_run_day_and_conflict_is_deliberate(self):
        next_day = build_demo_dataset(generated_at=self.generated + timedelta(days=1))
        self.assertEqual(
            next_day.schedules[0].time_range.start - self.dataset.schedules[0].time_range.start,
            timedelta(days=1),
        )
        self.assertEqual(
            next_day.mails[0].events[0].event_time - self.dataset.mails[0].events[0].event_time,
            timedelta(days=1),
        )
        self.assertEqual(self.dataset.seed_date.isoformat(), "2026-12-20")
        self.assertEqual(
            self.dataset.mails[0].events[0].event_time,
            datetime(2026, 12, 23, 14, 0, tzinfo=BEIJING),
        )
        first_course = self.dataset.schedules[0].time_range
        invite = self.dataset.mails[0].events[0].event_time
        self.assertTrue(first_course.start < invite + timedelta(hours=1))
        self.assertTrue(invite < first_course.end)
        self.assertEqual(
            self.dataset.mails[2].events[0].event_time,
            datetime(2026, 12, 24, 15, 0, tzinfo=BEIJING),
        )
        self.assertTrue(all(item.events[0].event_time is None for item in self.dataset.mails[3:]))

    def test_dataset_ids_are_stable_for_a_given_run(self):
        again = build_demo_dataset(generated_at=self.generated)
        self.assertEqual(
            [item.message.message_id for item in again.mails],
            [item.message.message_id for item in self.dataset.mails],
        )
        self.assertEqual(
            [event.event_id for item in again.mails for event in item.events],
            [event.event_id for item in self.dataset.mails for event in item.events],
        )
        self.assertEqual(
            [item.item_id for item in again.schedules],
            [item.item_id for item in self.dataset.schedules],
        )

    def test_database_and_runtime_names_are_demo_only(self):
        for valid in ("careerflow_demo", "demo_careerflow_20261220", "CareerFlow_demo"):
            self.assertEqual(validate_demo_database_name(valid), valid)
        for invalid in (
            "",
            "careerflow",
            "careerflow_l6_test",
            "careerflow_demo2",
            "careerflow demo",
            "careerflow_demo ",
            "careerflow_demo;DROP",
            "x" * 65,
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    validate_demo_database_name(invalid)
        self.assertEqual(
            demo_runtime_dir("careerflow_demo", self.temp),
            (self.temp / "careerflow_demo").resolve(),
        )

    def test_initialize_demo_rejects_real_database_name_before_connecting(self):
        # 名字不合格时应在任何 MySQL 连接之前拒绝；不需要真实 MySQL。
        config = MySQLConfig(host="127.0.0.1", port=1, user="nobody", password="x", database="careerflow")
        with self.assertRaises(ValueError):
            initialize_demo(config, home_dir=self.temp)
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_seed_mail_store_roundtrip_and_never_overwrites_existing_file(self):
        mail_db = self.temp / "mail.db"
        counts = seed_mail_store(mail_db, self.dataset)
        self.assertEqual(counts, {"mail_messages": 6, "mail_events": 6})
        with SqliteMailRepository(mail_db) as repository:
            messages = repository.list_messages()
            self.assertEqual(len(messages), 6)
            self.assertEqual([item.uid for item in messages], [1, 2, 3, 4, 5, 6])
            self.assertTrue(all(DEMO_EMAIL_MARKER in item.subject or "合成演示" in item.subject for item in messages))
            self.assertTrue(all(item.mailbox.account_id == "primary" for item in messages))
            self.assertEqual(repository.count_messages(), 6)
        with SqliteMailEventRepository(mail_db) as repository:
            events = repository.list_events()
            self.assertEqual(len(events), 6)
            self.assertEqual(len({item.event_id for item in events}), 6)
            for event in events:
                for value in event.evidence.values():
                    source = next(item for item in messages if item.message_id == event.source_message_id)
                    self.assertIn(value, source.body_text)
        snapshot = mail_db.read_bytes()
        with self.assertRaises(ValueError):
            seed_mail_store(mail_db, self.dataset)
        self.assertEqual(mail_db.read_bytes(), snapshot)

        other = self.temp / "not-empty.db"
        other.write_bytes(b"keep this")
        with self.assertRaises(ValueError):
            seed_mail_store(other, self.dataset)
        self.assertEqual(other.read_bytes(), b"keep this")

    def test_seed_schedules_via_repository_contract(self):
        repository = MemoryScheduleRepository()
        saved = seed_schedule_repository(repository, self.dataset)
        self.assertEqual(len(saved), 2)
        self.assertEqual([item.item_id for item in saved], [item.item_id for item in self.dataset.schedules])
        self.assertEqual(len(repository.list_all()), 2)
        self.assertTrue(all(item.flexibility is ScheduleFlexibility.FIXED for item in repository.list_all()))
        self.assertEqual(DEMO_META_TABLE, "p6a_demo_seed_meta")


if __name__ == "__main__":
    unittest.main()
