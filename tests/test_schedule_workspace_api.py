"""P6-C6 智能日程：真实 REST 联调、课程冲突、空闲计算、招聘事件与 LangGraph 确认链。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from career.api.app import create_app
from career.mail.event_repository import MemoryMailEventRepository
from career.mail.events import JobMailEvent, MailEventType, MailEventStatus
from career.mail.fake_provider import FakeMailProvider
from career.mail.models import MailboxKey, MailMessage
from career.mail.repository import SqliteMailRepository
from career.mail.schedule_service import MailScheduleService
from career.mail.settings import MailSettings
from career.mail.sync import MailSyncService
from career.db.planning_repository import MemoryPlanningStore
from career.mail_recognition_service import MailRecognitionConsentRequired, MailEventRecognitionService
from career.schedule.course_parser import build_template_xlsx
from career.schedule.planning_workspace_service import SchedulePlanningWorkspaceService
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.course_repository import MemoryCourseStore
from career.schedule.course_service import CourseScheduleService
from career.schedule.service import ScheduleService
from career.schedule.workspace_service import ScheduleWorkspaceService
from tests.test_course_import import synthetic_xlsx

BEIJING = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=BEIJING)
ACCOUNT = "synthetic-account"
MAILBOX = "INBOX"


class Clock:
    def __init__(self, value: datetime = NOW.astimezone(timezone.utc)) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


class RecordingRecognition:
    """测试替身只显式代替模型调用；真实授权和事件落库路径不变。"""

    def __init__(self, repository: MemoryMailEventRepository, event_factory) -> None:
        self._repository = repository
        self._event_factory = event_factory
        self.calls = 0

    def extract(self, message: MailMessage, *, consented: bool = False):
        if consented is not True:
            raise MailRecognitionConsentRequired("未授权")
        self.calls += 1
        return self._repository.save_extraction(message, [self._event_factory(message)])


def make_message(
    *,
    uid: int = 1,
    message_id: str = "<p6c6-synthetic@example.invalid>",
    subject: str = "合成面试邀请",
    body: str = "您好，邀请您于 12月24日 14:00 参加线上面试。",
) -> MailMessage:
    return MailMessage(
        mailbox=MailboxKey(account_id=ACCOUNT, mailbox=MAILBOX),
        message_id=message_id,
        uid=uid,
        uid_validity=1,
        subject=subject,
        sender="recruiter@example.invalid",
        received_at=datetime(2026, 12, 22, 8, 30, tzinfo=BEIJING),
        body_text=body,
    )


def make_event(
    message: MailMessage,
    *,
    event_id: str = "evt-p6c6-synthetic-1",
    event_type: MailEventType = MailEventType.INTERVIEW,
    event_time: datetime | None = None,
    company: str = "合成科技",
    position: str = "后端实习生",
) -> JobMailEvent:
    moment = event_time or datetime(2026, 12, 24, 14, 0, tzinfo=BEIJING)
    return JobMailEvent(
        event_id=event_id,
        mailbox=message.mailbox,
        source_message_id=message.message_id,
        event_index=0,
        event_type=event_type,
        status=MailEventStatus.EXTRACTED,
        company=company,
        position=position,
        event_time=moment,
        location="线上会议",
        evidence={"event_time": "12月24日 14:00", "location": "线上会议"},
        warnings=["合成测试事件，非真实招聘邮件"],
        extracted_at=NOW,
    )


class ApiHarness:
    def __init__(self, *, event_factory=None) -> None:
        self.clock = Clock()
        self.schedules = MemoryScheduleRepository()
        self.schedule_service = ScheduleService(self.schedules, clock=self.clock)
        self.course_service = CourseScheduleService(
            MemoryCourseStore(self.schedules), self.schedules, clock=self.clock
        )
        self.message = make_message()
        self.mail_repository = SqliteMailRepository(":memory:")
        self.event_repository = MemoryMailEventRepository()
        self.recognition = RecordingRecognition(
            self.event_repository, event_factory or (lambda message: make_event(message))
        )
        self.mailbox = MailboxKey(account_id=ACCOUNT, mailbox=MAILBOX)
        self.mail_provider = FakeMailProvider([self.message])
        self.sync_service = MailSyncService(self.mail_provider, self.mail_repository)
        settings = MailSettings(
            mail_imap_host="imap.example.invalid",
            mail_username="synthetic",
            mail_password="synthetic",
            mail_account_id=ACCOUNT,
            mail_mailbox=MAILBOX,
        )
        self.mail_service = MailScheduleService(
            settings=settings,
            sync_service=self.sync_service,
            mailbox=self.mailbox,
            mail_repository=self.mail_repository,
            event_repository=self.event_repository,
            recognition_service=self.recognition,
        )
        self.planning_store = MemoryPlanningStore()
        self.planning_service = SchedulePlanningWorkspaceService(
            self.planning_store,
            self.schedules,
            mail_service=self.mail_service,
            clock=self.clock,
        )
        self.workspace = ScheduleWorkspaceService(
            self.schedule_service,
            self.course_service,
            self.mail_service,
            self.planning_service,
            clock=self.clock,
        )
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        self._temp = tempfile.TemporaryDirectory(dir=runtime)
        self.app = create_app(
            schedule_workspace=self.workspace,
            assistant_store_path=str(Path(self._temp.name) / "assistant.db"),
            resume_store_path=str(Path(self._temp.name) / "resume.db"),
        )

    def range_params(self) -> dict[str, str]:
        return {"start": "2026-12-21T00:00:00+08:00", "end": "2026-12-28T00:00:00+08:00"}

    def sync_and_extract(self, client: TestClient) -> list[dict]:
        response = client.post("/api/schedule/mail/sync")
        assert response.status_code == 200, response.text
        self.assert_sync_ok = response.json()
        response = client.post(
            "/api/schedule/mail/extract",
            json={"message_id": self.message.message_id, "consented": True},
        )
        assert response.status_code == 200, response.text
        return response.json()

    def import_course(self, client: TestClient) -> dict:
        response = client.get("/api/schedule/course-template?format=xlsx")
        assert response.status_code == 200
        draft_response = client.post(
            "/api/schedule/course-import/files",
            files={"file": ("synthetic.xlsx", synthetic_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert draft_response.status_code == 201, draft_response.text
        draft = draft_response.json()
        confirmed = client.post(
            f"/api/schedule/course-import/{draft['draft_id']}/confirm",
            json={"expected_revision": draft["revision"], "acknowledged": True},
        )
        assert confirmed.status_code == 200, confirmed.text
        return confirmed.json()["table"]

    def close(self) -> None:
        self.mail_service.close()
        self._temp.cleanup()


class ScheduleWorkspaceApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = ApiHarness()
        self.addCleanup(self.h.close)
        self.client = TestClient(self.h.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_real_workspace_course_conflict_free_slots_mail_and_registration(self):
        response = self.client.get("/api/schedule/workspace", params=self.h.range_params())
        self.assertEqual(response.status_code, 200, response.text)
        view = response.json()
        self.assertEqual(view["summary"]["today_count"], 0)
        self.assertEqual(view["mail"]["status"]["configured"], True)
        self.assertEqual(view["course_table"], None)
        self.assertIn("supported", view["vision"])

        sync = self.client.post("/api/schedule/mail/sync")
        self.assertEqual(sync.status_code, 200, sync.text)
        self.assertEqual(sync.json()["new_messages"], 1)
        synced = self.client.get("/api/schedule/workspace", params=self.h.range_params()).json()
        self.assertEqual(synced["mail"]["status"]["message_count"], 1)
        self.assertEqual(synced["mail"]["messages"][0]["event_count"], 0)
        self.assertEqual(synced["mail"]["events"], [])

        denied = self.client.post(
            "/api/schedule/mail/extract",
            json={"message_id": self.h.message.message_id, "consented": False},
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["detail"]["code"], "mail_consent_required")
        self.assertEqual(self.h.recognition.calls, 0)
        allowed = self.client.post(
            "/api/schedule/mail/extract",
            json={"message_id": self.h.message.message_id, "consented": True},
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(self.h.recognition.calls, 1)
        self.assertEqual(allowed.json()[0]["evidence"]["event_time"], "12月24日 14:00")
        extracted = self.client.get("/api/schedule/workspace", params=self.h.range_params()).json()
        self.assertEqual(len(extracted["mail"]["events"]), 1)
        self.assertGreaterEqual(extracted["summary"]["pending_count"], 1)

        template = self.client.get("/api/schedule/course-template?format=xlsx")
        self.assertEqual(template.status_code, 200)
        self.assertEqual(
            template.headers["content-type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        book = load_workbook(BytesIO(template.content))
        self.assertIn("课程表", book.sheetnames)
        book.close()
        table = self.h.import_course(self.client)
        self.assertEqual(table["revision"], 1)
        self.assertEqual(table["schedule_item_count"], 24)
        after_course = self.client.get("/api/schedule/workspace", params=self.h.range_params()).json()
        self.assertEqual(len(after_course["course_table"]["entries"]), 2)
        course_items = [item for item in after_course["items"] if item["kind"] == "course"]
        self.assertEqual(len(course_items), 1)
        self.assertEqual(course_items[0]["title"], "合成数据结构")
        self.assertEqual(course_items[0]["time_range"]["start"], "2026-12-23T10:00:00+08:00")
        self.assertEqual(course_items[0]["time_range"]["end"], "2026-12-23T11:40:00+08:00")

        direct_course = self.client.post(
            "/api/schedule/items",
            json={"title": "绕过课程表的课程", "kind": "course", "start": "2026-12-23T12:00:00+08:00", "end": "2026-12-23T13:00:00+08:00"},
        )
        self.assertEqual(direct_course.status_code, 400)
        self.assertEqual(direct_course.json()["detail"]["code"], "schedule_kind_not_allowed")

        created = self.client.post(
            "/api/schedule/items",
            json={
                "title": "合成冲突面试",
                "kind": "interview",
                "start": "2026-12-23T10:30:00+08:00",
                "end": "2026-12-23T11:30:00+08:00",
                "location": "线上",
                "note": "合成冲突验收",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        created_body = created.json()
        self.assertEqual(len(created_body["conflicts"]), 1)
        conflict = created_body["conflicts"][0]
        self.assertEqual(conflict["overlap_seconds"], 3600)
        self.assertIn(course_items[0]["item_id"], (conflict["first_item_id"], conflict["second_item_id"]))
        conflict_id = created_body["item"]["item_id"]
        after_conflict = self.client.get("/api/schedule/workspace", params=self.h.range_params()).json()
        self.assertGreaterEqual(after_conflict["summary"]["conflict_count"], 1)
        self.assertEqual(len(after_conflict["conflicts"]), 1)

        edited_course = self.client.patch(
            f"/api/schedule/items/{course_items[0]['item_id']}",
            json={"title": "不应允许直接改名"},
        )
        self.assertEqual(edited_course.status_code, 409)
        self.assertEqual(edited_course.json()["detail"]["code"], "course_managed_schedule")
        deleted_course = self.client.delete(f"/api/schedule/items/{course_items[0]['item_id']}")
        self.assertEqual(deleted_course.status_code, 409)

        free = self.client.post(
            "/api/schedule/free-slots",
            json={
                "start": "2026-12-23T08:00:00+08:00",
                "end": "2026-12-23T14:00:00+08:00",
                "min_minutes": 30,
                "buffer_minutes": 0,
            },
        )
        self.assertEqual(free.status_code, 200, free.text)
        slots = free.json()["slots"]
        self.assertEqual(
            [(slot["start"], slot["end"]) for slot in slots],
            [("2026-12-23T08:00:00+08:00", "2026-12-23T10:00:00+08:00"), ("2026-12-23T11:40:00+08:00", "2026-12-23T14:00:00+08:00")],
        )
        for slot in slots:
            self.assertNotEqual(slot["start"], "2026-12-23T10:00:00+08:00")
            self.assertLessEqual(slot["end"], "2026-12-23T14:00:00+08:00")
        conflict_check = self.client.post(
            "/api/schedule/conflicts/check",
            json={"start": "2026-12-23T00:00:00+08:00", "end": "2026-12-24T00:00:00+08:00", "buffer_minutes": 0},
        )
        self.assertEqual(conflict_check.status_code, 200)
        self.assertTrue(conflict_check.json()["has_conflict"])

        # 创建规划任务必须显式确认；没有确认时不落任务。
        planning_body = {
            "event_id": "evt-p6c6-synthetic-1",
            "title": "合成科技后端实习生面试",
            "start": "2026-12-24T14:00:00+08:00",
            "end": "2026-12-24T15:00:00+08:00",
            "candidate_windows": [
                {"start": "2026-12-24T09:00:00+08:00", "end": "2026-12-24T12:00:00+08:00"},
                {"start": "2026-12-24T14:00:00+08:00", "end": "2026-12-24T18:00:00+08:00"},
            ],
            "buffer_minutes": 0,
            "confirmed": False,
        }
        unconfirmed = self.client.post("/api/schedule/planning/tasks/from-event", json=planning_body)
        self.assertEqual(unconfirmed.status_code, 400)
        self.assertEqual(unconfirmed.json()["detail"]["code"], "planning_confirmation_required")
        self.assertEqual(self.h.planning_store.list_task_records(), [])
        planning_body["confirmed"] = True
        task_response = self.client.post("/api/schedule/planning/tasks/from-event", json=planning_body)
        self.assertEqual(task_response.status_code, 201, task_response.text)
        task = task_response.json()
        self.assertEqual(task["run"]["stage"], "awaiting_input")
        self.assertEqual(task["run"]["waiting_type"], "registration_confirmation")
        task_id = task["task_id"]
        plan_version = task["run"]["plan_version"]
        self.assertEqual(self.client.get(f"/api/schedule/planning/tasks/{task_id}").status_code, 200)
        pending_view = self.client.get("/api/schedule/workspace", params=self.h.range_params()).json()
        self.assertEqual(pending_view["summary"]["pending_planning_count"], 1)

        # 未确认批准不得写日程。
        before_register = len(self.h.schedules.list_all())
        denied_register = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/registration",
            json={"plan_version": plan_version, "decision": "approved", "acknowledged": False},
        )
        self.assertEqual(denied_register.status_code, 400)
        self.assertEqual(len(self.h.schedules.list_all()), before_register)
        registered = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/registration",
            json={"plan_version": plan_version, "decision": "approved", "acknowledged": True},
        )
        self.assertEqual(registered.status_code, 200, registered.text)
        run = registered.json()["run"]
        self.assertEqual(run["outcome"], "registered")
        self.assertTrue(run["schedule_written"])
        item_id = run["registered_item_id"]
        self.assertIsNotNone(self.h.schedules.get(item_id))
        self.assertEqual(self.h.schedules.get(item_id).title, "合成科技后端实习生面试")
        count_after_register = len(self.h.schedules.list_all())
        repeated = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/registration",
            json={"plan_version": plan_version, "decision": "approved", "acknowledged": True},
        )
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json()["run"]["registered_item_id"], item_id)
        self.assertEqual(len(self.h.schedules.list_all()), count_after_register)
        final_view = self.client.get("/api/schedule/workspace", params=self.h.range_params()).json()
        self.assertEqual(final_view["summary"]["pending_planning_count"], 0)
        self.assertTrue(any(item["item_id"] == item_id for item in final_view["items"]))
        self.assertTrue(any(item["item_id"] == conflict_id for item in final_view["items"]))

        # 面试准备建议由真实空闲计算产生，只返回建议，不自动写入。
        before_plan = len(self.h.schedules.list_all())
        prep = self.client.post(
            "/api/schedule/preparation-plan",
            json={
                "item_id": item_id,
                "start": "2026-12-23T08:00:00+08:00",
                "end": "2026-12-23T10:00:00+08:00",
                "session_minutes": 45,
                "max_sessions": 2,
                "buffer_minutes": 0,
            },
        )
        self.assertEqual(prep.status_code, 200, prep.text)
        suggestions = prep.json()["suggestions"]
        self.assertGreaterEqual(len(suggestions), 1)
        self.assertEqual(len(self.h.schedules.list_all()), before_plan)
        suggestion = suggestions[0]
        self.assertEqual(suggestion["kind"], "other")
        self.assertIn("准备：", suggestion["title"])
        sug_start = datetime.fromisoformat(suggestion["start"])
        sug_end = datetime.fromisoformat(suggestion["end"])
        self.assertGreaterEqual(sug_start, self.h.clock.value)
        self.assertLessEqual(sug_end, self.h.schedules.get(item_id).time_range.start)
        course_start = datetime.fromisoformat(course_items[0]["time_range"]["start"])
        course_end = datetime.fromisoformat(course_items[0]["time_range"]["end"])
        self.assertFalse(sug_start < course_end and sug_end > course_start)
        created_prep = self.client.post(
            "/api/schedule/items",
            json={
                "title": suggestion["title"],
                "kind": "other",
                "start": suggestion["start"],
                "end": suggestion["end"],
                "note": f"为用户确认的准备任务；关联面试：{item_id}",
            },
        )
        self.assertEqual(created_prep.status_code, 201, created_prep.text)
        self.assertEqual(created_prep.json()["item"]["kind"], "other")
        self.assertEqual(len(self.h.schedules.list_all()), before_plan + 1)
        self.assertEqual(len(created_prep.json()["conflicts"]), 0)
        after_prep = self.client.get("/api/schedule/workspace", params=self.h.range_params()).json()
        self.assertTrue(any(item["title"] == suggestion["title"] for item in after_prep["items"]))
        late_plan = self.client.post(
            "/api/schedule/preparation-plan",
            json={
                "item_id": item_id,
                "start": "2026-12-24T13:00:00+08:00",
                "end": "2026-12-24T16:00:00+08:00",
                "session_minutes": 45,
            },
        )
        self.assertEqual(late_plan.status_code, 422)

        # 普通日程的编辑/删除也必须真实生效；陈旧版本被拒绝，不静默覆盖。
        temp_created = self.client.post(
            "/api/schedule/items",
            json={"title": "临时个人资料整理", "kind": "personal", "start": "2026-12-26T12:00:00+08:00", "end": "2026-12-26T13:00:00+08:00"},
        )
        self.assertEqual(temp_created.status_code, 201, temp_created.text)
        temp_item = temp_created.json()["item"]
        self.h.clock.value += timedelta(seconds=1)
        updated_temp = self.client.patch(
            f"/api/schedule/items/{temp_item['item_id']}",
            json={
                "title": "临时个人资料整理（已编辑）",
                "start": "2026-12-26T12:30:00+08:00",
                "end": "2026-12-26T13:30:00+08:00",
                "expected_updated_at": temp_item["updated_at"],
            },
        )
        self.assertEqual(updated_temp.status_code, 200, updated_temp.text)
        self.assertEqual(updated_temp.json()["item"]["title"], "临时个人资料整理（已编辑）")
        self.assertEqual(updated_temp.json()["item"]["time_range"]["start"], "2026-12-26T12:30:00+08:00")
        self.assertEqual(updated_temp.json()["conflicts"], [])
        stale_update = self.client.patch(
            f"/api/schedule/items/{temp_item['item_id']}",
            json={"title": "陈旧版本不应覆盖", "expected_updated_at": temp_item["updated_at"]},
        )
        self.assertEqual(stale_update.status_code, 409)
        self.assertEqual(stale_update.json()["detail"]["code"], "schedule_concurrency_conflict")
        deleted_temp = self.client.delete(f"/api/schedule/items/{temp_item['item_id']}")
        self.assertEqual(deleted_temp.status_code, 200)
        self.assertTrue(deleted_temp.json()["removed"])
        self.assertIsNone(self.h.schedules.get(temp_item["item_id"]))

        handoff = self.client.post("/api/schedule/assistant-handoff", json={"item_id": item_id})
        self.assertEqual(handoff.status_code, 200, handoff.text)
        handoff_body = handoff.json()
        self.assertIn("合成科技后端实习生面试", handoff_body["prompt"])
        self.assertTrue(handoff_body["requires_schedule_authorization"])
        self.assertFalse(handoff_body["auto_sent"])
        self.assertNotIn("host_token", handoff.text.lower())
        self.assertNotIn("token", handoff_body)
        self.assertNotIn("host_token", final_view.keys())
        plain = self.client.post("/api/schedule/assistant-handoff", json={"request": "帮我安排周三下午的面试准备"})
        self.assertEqual(plain.status_code, 200)
        self.assertFalse(plain.json()["auto_sent"])
        bad_range = self.client.get("/api/schedule/workspace", params={"start": "2026-12-21T00:00:00", "end": "2026-12-28T00:00:00"})
        self.assertEqual(bad_range.status_code, 422)

    def test_cancel_replace_and_remove_keep_other_business_data(self):
        self.h.sync_and_extract(self.client)
        first = self.h.import_course(self.client)
        interview = self.client.post(
            "/api/schedule/items",
            json={"title": "保留合成面试", "kind": "interview", "start": "2026-12-24T14:00:00+08:00", "end": "2026-12-24T15:00:00+08:00"},
        ).json()["item"]
        exam = self.client.post(
            "/api/schedule/items",
            json={"title": "保留合成笔试", "kind": "exam", "start": "2026-12-25T10:00:00+08:00", "end": "2026-12-25T11:30:00+08:00"},
        ).json()["item"]
        personal = self.client.post(
            "/api/schedule/items",
            json={"title": "保留合成个人日程", "kind": "personal", "start": "2026-12-26T09:00:00+08:00", "end": "2026-12-26T10:00:00+08:00"},
        ).json()["item"]
        before = {item.item_id: item.kind for item in self.h.schedules.list_all()}
        course_ids = {item_id for item_id, kind in before.items() if kind.value == "course"}
        cancelled_draft = self.client.post(
            "/api/schedule/course-import/manual",
            json={
                "term_name": "取消不生效学期",
                "first_week_start": "2026-11-30",
                "entries": [{"course_name": "不应写入的课程", "weekday": 5, "start_time": "12:00", "end_time": "13:00", "start_week": 1, "end_week": 16, "week_pattern": "all"}],
            },
        )
        self.assertEqual(cancelled_draft.status_code, 201, cancelled_draft.text)
        cbody = cancelled_draft.json()
        self.assertEqual(cbody["replace_table_id"], first["table_id"])
        cancelled = self.client.post(
            f"/api/schedule/course-import/{cbody['draft_id']}/cancel",
            json={"expected_revision": cbody["revision"]},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        self.assertEqual({item.item_id: item.kind for item in self.h.schedules.list_all()}, before)
        self.assertEqual(self.h.workspace.course.table().table_id, first["table_id"])

        replace_draft = self.client.post(
            "/api/schedule/course-import/manual",
            json={
                "term_name": "2026-2027 第一学期（替换）",
                "first_week_start": "2026-11-30",
                "entries": [
                    {"course_name": "替换后的合成课程", "weekday": 4, "start_time": "09:00", "end_time": "10:40", "location": "线上", "start_week": 1, "end_week": 16, "week_pattern": "all"},
                    {"course_name": "替换后的单周实验", "weekday": 2, "start_time": "14:00", "end_time": "15:40", "start_week": 1, "end_week": 5, "week_pattern": "odd"},
                ],
            },
        ).json()
        replaced = self.client.post(
            f"/api/schedule/course-import/{replace_draft['draft_id']}/confirm",
            json={"expected_revision": replace_draft["revision"], "acknowledged": True},
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        table = replaced.json()["table"]
        self.assertEqual(table["table_id"], first["table_id"])
        self.assertEqual(table["revision"], 2)
        current = {item.item_id: item for item in self.h.schedules.list_all()}
        for keep in (interview, exam, personal):
            self.assertIn(keep["item_id"], current)
        self.assertTrue(course_ids.isdisjoint(current))
        self.assertEqual(
            {item.title for item in current.values() if item.kind.value == "course"},
            {"替换后的合成课程", "替换后的单周实验"},
        )
        self.assertEqual(len([item for item in current.values() if item.kind.value == "course"]), 16 + 3)
        again = self.client.post(
            f"/api/schedule/course-import/{replace_draft['draft_id']}/confirm",
            json={"expected_revision": replace_draft["revision"], "acknowledged": True},
        )
        self.assertEqual(again.status_code, 200)
        self.assertFalse(again.json()["created"])
        self.assertEqual(len(self.h.schedules.list_all()), len(current))

        refused = self.client.request(
            "DELETE",
            f"/api/schedule/course-tables/{first['table_id']}",
            json={"acknowledged": False},
        )
        self.assertEqual(refused.status_code, 400)
        removed = self.client.request(
            "DELETE",
            f"/api/schedule/course-tables/{first['table_id']}",
            json={"acknowledged": True},
        )
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertTrue(removed.json()["removed"])
        remaining = {item.item_id for item in self.h.schedules.list_all()}
        self.assertEqual(remaining, {interview["item_id"], exam["item_id"], personal["item_id"]})

    def test_screenshot_endpoint_blocks_non_vision_model_without_draft(self):
        png = b"\x89PNG\r\n\x1a\n" + b"synthetic-image-data"
        response = self.client.post(
            "/api/schedule/course-import/screenshot",
            files={"file": ("schedule.png", png, "image/png")},
            data={"consented": "true"},
        )
        self.assertIn(response.status_code, (403, 422))
        if response.status_code == 422:
            self.assertEqual(response.json()["detail"]["code"], "course_vision_unavailable")
            self.assertNotIn("data:image", response.text)
        self.assertEqual(self.h.mail_service.status().message_count, 0)


class ConflictingPlanningWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = ApiHarness()
        self.addCleanup(self.h.close)
        self.client = TestClient(self.h.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_candidate_selection_simulated_reply_and_confirmed_registration(self):
        self.h.sync_and_extract(self.client)
        self.h.import_course(self.client)
        body = {
            "event_id": "evt-p6c6-synthetic-1",
            "title": "合成科技后端实习生面试",
            "start": "2026-12-23T10:30:00+08:00",
            "end": "2026-12-23T11:30:00+08:00",
            "candidate_windows": [
                {"start": "2026-12-23T08:00:00+08:00", "end": "2026-12-23T10:00:00+08:00"},
                {"start": "2026-12-23T14:00:00+08:00", "end": "2026-12-23T16:00:00+08:00"},
                {"start": "2026-12-24T09:00:00+08:00", "end": "2026-12-24T12:00:00+08:00"},
            ],
            "buffer_minutes": 0,
            "confirmed": True,
        }
        initial = self.client.post("/api/schedule/planning/tasks/from-event", json=body)
        self.assertEqual(initial.status_code, 201, initial.text)
        task = initial.json()
        task_id = task["task_id"]
        run = task["run"]
        self.assertEqual(run["waiting_type"], "candidate_selection")
        self.assertGreaterEqual(len(run["candidates"]), 1)
        before_items = {item.item_id for item in self.h.schedules.list_all()}
        course_start = datetime(2026, 12, 23, 10, 0, tzinfo=BEIJING)
        course_end = datetime(2026, 12, 23, 11, 40, tzinfo=BEIJING)
        for candidate in run["candidates"]:
            start = datetime.fromisoformat(candidate["start"])
            end = datetime.fromisoformat(candidate["end"])
            self.assertFalse(start < course_end and end > course_start)

        chosen = run["candidates"][0]
        bad = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/choose-candidate",
            json={"plan_version": run["plan_version"], "candidate_id": chosen["candidate_id"], "confirmed": False},
        )
        self.assertEqual(bad.status_code, 400)
        chosen_response = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/choose-candidate",
            json={"plan_version": run["plan_version"], "candidate_id": chosen["candidate_id"], "confirmed": True},
        )
        self.assertEqual(chosen_response.status_code, 200, chosen_response.text)
        run = chosen_response.json()["run"]
        self.assertEqual(run["waiting_type"], "communication_confirmation")
        self.assertEqual(len([item for item in self.h.schedules.list_all() if item.item_id not in before_items]), 0)

        communication = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/communication",
            json={"plan_version": run["plan_version"], "decision": "approved", "acknowledged": True},
        )
        self.assertEqual(communication.status_code, 200, communication.text)
        run = communication.json()["run"]
        self.assertEqual(run["waiting_type"], "recruiter_reply")
        self.assertEqual(run["simulated_communication"]["channel"], "simulated")
        self.assertFalse(run["simulated_communication"]["real_email_sent"])

        wrong_reply = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/reply",
            json={"reply_type": "propose_new_time", "confirmed": True},
        )
        self.assertEqual(wrong_reply.status_code, 422)
        reply = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/reply",
            json={"reply_type": "accept", "confirmed": True},
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        run = reply.json()["run"]
        self.assertEqual(run["waiting_type"], "registration_confirmation")
        self.assertIsNone(run["registered_item_id"])
        self.assertEqual(len([item for item in self.h.schedules.list_all() if item.item_id not in before_items]), 0)

        registered = self.client.post(
            f"/api/schedule/planning/tasks/{task_id}/registration",
            json={"plan_version": run["plan_version"], "decision": "approved", "acknowledged": True},
        )
        self.assertEqual(registered.status_code, 200, registered.text)
        final_run = registered.json()["run"]
        self.assertEqual(final_run["outcome"], "registered")
        self.assertTrue(final_run["schedule_written"])
        written = self.h.schedules.get(final_run["registered_item_id"])
        self.assertIsNotNone(written)
        self.assertFalse(written.time_range.start < course_end and written.time_range.end > course_start)
        task_list = self.client.get("/api/schedule/planning/tasks")
        self.assertEqual(task_list.status_code, 200)
        self.assertEqual(task_list.json()[0]["task_id"], task_id)


if __name__ == "__main__":
    unittest.main()