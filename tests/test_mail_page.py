"""B4 邮件页面测试：AppTest 驱动真实页面脚本，模型/IMAP 用合成替身，全部离线。"""
from tests._test_env import TEST_TMP_ROOT
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from pydantic import SecretStr
from streamlit.testing.v1 import AppTest

from career.mail import (
    JobMailEvent,
    MailEventService,
    MailEventStatus,
    MailEventType,
    MailMessage,
)
from career.mail.event_repository import MemoryMailEventRepository, SqliteMailEventRepository
from career.mail.events import MailEventDraft, MailEventExtraction
from career.mail.fake_provider import FakeMailProvider
from career.mail.models import MailAccountConfig, MailboxKey
from career.mail.repository import SqliteMailRepository
from career.pages.mail import SCHEDULE_DRAFT_KEY
from career.mail.recognition_service import (
    MailEventRecognitionService,
    MailRecognitionConsentRequired,
)
from career.schedule.models import ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from career.pages.schedule import SCHEDULE_REPO_KEY
from career.ui import md

BEIJING = timezone(timedelta(hours=8))
CLOCK = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
MAILBOX = MailboxKey(account_id="primary", mailbox="INBOX")
MAIL_PAGE = (
    "import streamlit as st\n"
    "from career.pages.mail import render_mail_page\n"
    "render_mail_page()\n"
)
FLOW_PAGE = (
    "import streamlit as st\n"
    "from career.pages.mail import render_mail_page\n"
    "from career.pages.schedule import render_schedule_page\n"
    "render_mail_page()\n"
    "st.divider()\n"
    "render_schedule_page()\n"
)


def synthetic_message(uid: int, subject: str, body: str) -> MailMessage:
    return MailMessage(
        mailbox=MAILBOX,
        message_id=f"<synthetic-b4-mail-{uid}@example.invalid>",
        uid=uid,
        uid_validity=1,
        subject=subject,
        sender="hr@qinghe-synthetic.example.invalid",
        received_at=datetime(2026, 12, 10, 9, 0, tzinfo=BEIJING),
        body_text=body,
        is_read=False,
    )


class FakeMailSettings:
    def __init__(self, db_path: Path, *, configured: bool) -> None:
        self.is_configured = configured
        self.database_path = str(db_path)
        self.mail_account_id = "primary"
        self.mail_mailbox = "INBOX"
        self.mail_username = "synthetic-user@example.invalid"
        self.mail_password = SecretStr("synthetic-password")
        self.mail_timeout_seconds = 5.0
        self.mail_rescan_max_messages = 500
        self.account_config = MailAccountConfig(
            account_id="primary", host="imap.example.invalid", port=993, use_ssl=True
        )


class SequenceFakeModel:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []
        self.schemas = []

    def with_structured_output(self, schema):
        self.schemas.append(schema)
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return self.results.pop(0)


def visible_text(at: AppTest) -> str:
    parts = []
    for kind in (
        "caption", "markdown", "info", "warning", "error", "success",
        "subheader", "header", "text",
    ):
        parts.extend(str(element.value) for element in getattr(at, kind))
    return "\n".join(parts)


def button(at: AppTest, label: str):
    matches = [element for element in at.button if element.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一按钮 {label!r}；实际 {[x.label for x in at.button]}")
    return matches[0]


def field(at: AppTest, label: str):
    matches = [element for element in at.text_input if element.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一文本框 {label!r}；实际 {[x.label for x in at.text_input]}")
    return matches[0]


class MailPageTests(unittest.TestCase):
    def setUp(self):
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        self._folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(self._folder.cleanup)
        self.db_path = Path(self._folder.name) / "mail.db"

    def _make_page(self, configured: bool) -> AppTest:
        settings = FakeMailSettings(self.db_path, configured=configured)
        settings_patch = patch("career.pages.mail.MailSettings", side_effect=lambda: settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        return settings_patch

    def test_event_recognition_service_requires_strict_true_consent_before_model(self):
        message = synthetic_message(
            9,
            "面试邀请",
            "青禾合成科技有限公司后端开发实习生面试邀请：2026年12月18日 14:00（北京时间）。",
        )
        model = SequenceFakeModel(
            [
                MailEventExtraction(
                    events=[
                        MailEventDraft(
                            event_type=MailEventType.INTERVIEW,
                            company="青禾合成科技有限公司",
                            position="后端开发实习生",
                            event_time="2026-12-18T14:00:00+08:00",
                            evidence={
                                "event_type": "面试邀请",
                                "company": "青禾合成科技有限公司",
                                "position": "后端开发实习生",
                                "event_time": "2026年12月18日 14:00（北京时间）",
                            },
                        )
                    ]
                )
            ]
        )
        repository = MemoryMailEventRepository()
        event_service = MailEventService(
            model=model, event_repository=repository, clock=lambda: CLOCK
        )
        guard = MailEventRecognitionService(event_service)
        for value in (False, None, "yes", 1):
            with self.subTest(consented=value):
                with self.assertRaises(MailRecognitionConsentRequired):
                    guard.extract(message, consented=value)
        self.assertEqual(model.calls, [])
        self.assertEqual(repository.list_events(), [])
        events = guard.extract(message, consented=True)
        self.assertEqual(len(events), 1)
        self.assertEqual(len(model.calls), 1)

    def test_unconfigured_mail_page_shows_config_status_and_stored_synthetic_review(self):
        message = synthetic_message(
            1,
            "面试安排通知",
            "青禾合成科技有限公司邀请您参加面试，具体岗位另行通知。",
        )
        event = JobMailEvent(
            event_id=str(uuid4()),
            mailbox=MAILBOX,
            source_message_id=message.message_id,
            event_index=0,
            event_type=MailEventType.INTERVIEW,
            status=MailEventStatus.NEEDS_REVIEW,
            company="青禾合成科技有限公司",
            evidence={"event_type": "面试", "company": "青禾合成科技有限公司"},
            warnings=["缺少岗位信息，请人工核对"],
            extracted_at=CLOCK,
        )
        with SqliteMailRepository(self.db_path) as mail_repository:
            self.assertEqual(mail_repository.commit_sync([message], None), 1)
        with SqliteMailEventRepository(self.db_path) as event_repository:
            event_repository.save_extraction(message, [event])
        self._make_page(configured=False)
        at = AppTest.from_string(MAIL_PAGE).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        text = visible_text(at)
        self.assertIn("邮箱配置状态：未配置", text)
        self.assertIn("面试安排通知", text)
        self.assertIn("面试邀请", text)
        self.assertIn("待人工核对", text)
        self.assertIn("缺少岗位信息，请人工核对", text)
        self.assertIn("青禾合成科技有限公司", text)
        sync_button = button(at, "立即同步邮箱（只读）")
        self.assertTrue(sync_button.disabled)
        self.assertEqual(len(at.checkbox), 0)

    def test_configured_sync_consent_recognition_and_manual_schedule_chain(self):
        interview_body = (
            "青禾合成科技有限公司后端开发实习生面试邀请："
            "2026年12月18日 14:00（北京时间），地点：线上（腾讯会议）。"
        )
        missing_body = "您好：关于后续面试安排，具体时间、地点和岗位信息将另行通知。"
        first = synthetic_message(1, "面试邀请 - 后端开发实习生", interview_body)
        second = synthetic_message(2, "面试安排通知", missing_body)
        provider = FakeMailProvider([first, second])
        model = SequenceFakeModel(
            [
                MailEventExtraction(
                    events=[
                        MailEventDraft(
                            event_type=MailEventType.INTERVIEW,
                            company="青禾合成科技有限公司",
                            position="后端开发实习生",
                            event_time="2026-12-18T14:00:00+08:00",
                            location="线上（腾讯会议）",
                            evidence={
                                "event_type": "面试邀请",
                                "company": "青禾合成科技有限公司",
                                "position": "后端开发实习生",
                                "event_time": "2026年12月18日 14:00（北京时间）",
                                "location": "线上（腾讯会议）",
                            },
                        )
                    ]
                ),
                MailEventExtraction(events=[MailEventDraft(event_type=MailEventType.UNKNOWN)]),
            ]
        )
        self._make_page(configured=True)
        provider_patch = patch(
            "career.pages.mail.ImapMailProvider", side_effect=lambda *args, **kwargs: provider
        )
        provider_patch.start()
        self.addCleanup(provider_patch.stop)
        real_service = MailEventService
        service_patch = patch(
            "career.pages.mail.MailEventService",
            side_effect=lambda *, event_repository: real_service(
                model=model, event_repository=event_repository
            ),
        )
        service_patch.start()
        self.addCleanup(service_patch.stop)

        at = AppTest.from_string(FLOW_PAGE).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertIsInstance(at.session_state[SCHEDULE_REPO_KEY], MemoryScheduleRepository)
        self.assertIn("邮箱配置状态：已配置（只读 TLS IMAP）", visible_text(at))
        self.assertIn("暂无日程", visible_text(at))
        self.assertEqual(model.calls, [])
        self.assertEqual(provider.calls, [])

        button(at, "立即同步邮箱（只读）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(model.calls, [])
        text = visible_text(at)
        self.assertIn("同步完成：本次读取 2 封，新入库 2 封", text)
        self.assertIn(md("面试邀请 - 后端开发实习生"), text)
        self.assertIn("面试安排通知", text)
        self.assertEqual(len(at.checkbox), 2)
        extract_buttons = [x for x in at.button if x.label == "识别招聘事件"]
        self.assertEqual(len(extract_buttons), 2)
        self.assertTrue(all(x.disabled for x in extract_buttons))
        self.assertEqual(model.calls, [])

        at.checkbox[0].check().run(timeout=30)
        self.assertEqual(model.calls, [])
        enabled_buttons = [
            x for x in at.button if x.label == "识别招聘事件" and not x.disabled
        ]
        self.assertEqual(len(enabled_buttons), 1)
        enabled_buttons[0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(len(model.calls), 1)
        text = visible_text(at)
        self.assertIn("面试邀请", text)
        self.assertIn("已抽取", text)
        self.assertIn(md("2026-12-18 14:00 +0800"), text)
        self.assertIn("2026年12月18日 14:00（北京时间）", text)
        self.assertIn("原文证据", text)
        self.assertEqual(len(at.checkbox), 1)

        at.checkbox[0].check().run(timeout=30)
        enabled_buttons = [
            x for x in at.button if x.label == "识别招聘事件" and not x.disabled
        ]
        self.assertEqual(len(enabled_buttons), 1)
        enabled_buttons[0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(len(model.calls), 2)
        text = visible_text(at)
        self.assertIn("共有 1 个事件需要人工核对", text)
        self.assertIn("未知事件", text)
        self.assertIn("待人工核对", text)
        self.assertIn("事件类型无法确定，请人工核对", text)

        draft_buttons = [x for x in at.button if x.label.startswith("填入日程草稿")]
        self.assertEqual(len(draft_buttons), 2)
        draft_buttons[0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        draft = at.session_state[SCHEDULE_DRAFT_KEY]
        self.assertIn("面试邀请", draft["title"])
        self.assertEqual(draft["kind"], "interview")
        self.assertEqual(draft["date"], "2026-12-18")
        self.assertEqual(draft["start"], "14:00")
        self.assertEqual(draft["end_date"], "")
        self.assertEqual(draft["end"], "")
        self.assertEqual(draft["location"], "线上（腾讯会议）")
        self.assertEqual(at.session_state[SCHEDULE_REPO_KEY].list_all(), [])
        self.assertIn("已从邮件事件预填日程草稿", visible_text(at))
        self.assertEqual(field(at, "日程标题").value, draft["title"])
        self.assertEqual(field(at, "开始日期（YYYY-MM-DD）").value, "2026-12-18")
        self.assertEqual(field(at, "开始时间（HH:MM）").value, "14:00")
        self.assertEqual(field(at, "结束日期（YYYY-MM-DD）").value, "")
        self.assertEqual(field(at, "结束时间（HH:MM）").value, "")

        field(at, "结束日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "结束时间（HH:MM）").set_value("15:00")
        button(at, "添加日程").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("已添加日程。", visible_text(at))
        stored = at.session_state[SCHEDULE_REPO_KEY].list_all()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].title, draft["title"])
        self.assertIs(stored[0].kind, ScheduleKind.INTERVIEW)
        self.assertEqual(stored[0].time_range.start, datetime(2026, 12, 18, 14, 0, tzinfo=BEIJING))
        self.assertEqual(stored[0].time_range.end, datetime(2026, 12, 18, 15, 0, tzinfo=BEIJING))
        self.assertEqual(stored[0].location, "线上（腾讯会议）")
        self.assertIn(first.message_id, stored[0].note)
        self.assertNotIn(SCHEDULE_DRAFT_KEY, at.session_state)
        self.assertEqual(len(model.calls), 2)

    def test_partial_sync_is_shown_as_partial_and_recovers_on_next_sync(self):
        provider = FakeMailProvider(
            [
                synthetic_message(1, "面试邀请 - 部分同步", "合成正文一"),
                synthetic_message(2, "笔试通知 - 待重试", "合成正文二"),
            ],
            parse_failed_uids={2},
        )
        self._make_page(configured=True)
        provider_patch = patch(
            "career.pages.mail.ImapMailProvider", side_effect=lambda *args, **kwargs: provider
        )
        provider_patch.start()
        self.addCleanup(provider_patch.stop)

        at = AppTest.from_string(MAIL_PAGE).run(timeout=30)
        button(at, "立即同步邮箱（只读）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        text = visible_text(at)
        self.assertIn("同步部分成功", text)
        self.assertIn("UID 2", text)
        self.assertIn(md("面试邀请 - 部分同步"), text)
        self.assertNotIn(md("笔试通知 - 待重试"), text)
        self.assertNotIn("同步完成：本次读取", text)

        provider.parse_failed_uids.clear()
        button(at, "立即同步邮箱（只读）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        recovered_text = visible_text(at)
        self.assertIn("同步完成：本次读取 1 封，新入库 1 封", recovered_text)
        self.assertIn(md("笔试通知 - 待重试"), recovered_text)


if __name__ == "__main__":
    unittest.main()
