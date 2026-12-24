"""L3-B3 招聘邮件事件查询工具的关键离线测试。

仅覆盖：授权后查询/筛选/限制、未授权不读、待核对/空/数据源不可用、B4 邮件页
写入同一 SQLite 后 Agent 查询最新事件。使用合成事件与测试替身，不访问真实邮箱/模型。
"""
from tests._test_env import TEST_TMP_ROOT
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.mail_tools import make_list_mail_events_tool
from career.agent_tools.models import ToolReason, ToolStatus
from career.agent_tools.session_state import ToolSessionStore
from career.mail import (
    JobMailEvent,
    MailEventService,
    MailEventStatus,
    MailEventType,
    MailMessage,
)
from career.mail.event_repository import SqliteMailEventRepository
from career.mail.events import MailEventDraft, MailEventExtraction
from career.mail.fake_provider import FakeMailProvider
from career.mail.models import MailboxKey
from career.mail.settings import mail_source_scope
from tests.test_mail_page import (
    FakeMailSettings,
    SequenceFakeModel,
    button,
    synthetic_message,
    visible_text,
)

BEIJING = timezone(timedelta(hours=8))
CLOCK = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
MAILBOX = MailboxKey(account_id="primary", mailbox="INBOX")


class SettingsStub:
    """最小可信配置替身：与 MailSettings 一样只暴露应用配置确定的范围/路径。"""

    def __init__(self, database_path: str | Path, *, account_id="primary", mailbox="INBOX"):
        self.database_path = str(database_path)
        self.mail_account_id = account_id
        self.mail_mailbox = mailbox


class TrackingRepository:
    """真实 SQLite 仓储的薄包装：记录 list_events 调用/mailbox 与 close 生命周期。"""

    def __init__(self, path: str):
        self._inner = SqliteMailEventRepository(path)
        self.closed = False
        self.list_calls = []

    def list_events(self, mailbox=None, *, source_message_id=None):
        self.list_calls.append({"mailbox": mailbox, "source_message_id": source_message_id})
        return self._inner.list_events(
            mailbox, source_message_id=source_message_id
        )

    def close(self):
        self.closed = True
        self._inner.close()


class TrackingFactory:
    def __init__(self):
        self.created = []

    def __call__(self, settings):
        repository = TrackingRepository(settings.database_path)
        self.created.append(repository)
        return repository


def make_message(message_id: str, *, uid: int = 1, mailbox: MailboxKey = MAILBOX) -> MailMessage:
    return MailMessage(
        mailbox=mailbox,
        message_id=message_id,
        uid=uid,
        uid_validity=1,
        subject="合成招聘邮件",
        sender="hr@qinghe-synthetic.example.invalid",
        received_at=datetime(2026, 12, 10, 9, 0, tzinfo=BEIJING),
        body_text="合成招聘邮件正文。",
        is_read=True,
    )


def make_event(
    *,
    event_id: str,
    source_message_id: str,
    event_type: MailEventType = MailEventType.INTERVIEW,
    status: MailEventStatus = MailEventStatus.EXTRACTED,
    company: str = "青禾合成科技有限公司",
    position: str = "后端开发实习生",
    event_time: datetime | None = None,
    deadline: datetime | None = None,
    warnings: list[str] | None = None,
    mailbox: MailboxKey = MAILBOX,
) -> JobMailEvent:
    return JobMailEvent(
        event_id=event_id,
        mailbox=mailbox,
        source_message_id=source_message_id,
        event_index=0,
        event_type=event_type,
        status=status,
        company=company,
        position=position,
        event_time=event_time,
        location="线上（腾讯会议）",
        deadline=deadline,
        evidence={"event_type": "面试邀请"},
        warnings=list(warnings or []),
        extracted_at=CLOCK,
    )


def seed_events(db_path: Path, events: list[JobMailEvent]) -> None:
    with SqliteMailEventRepository(db_path) as repository:
        for index, event in enumerate(events, start=1):
            message = make_message(event.source_message_id, uid=index, mailbox=event.mailbox)
            repository.save_extraction(message, [event])


def invoke_tool(tool, *, session_id: str, **arguments):
    runtime = SimpleNamespace(
        config={"configurable": {SESSION_CONFIG_KEY: session_id}}
    )
    return tool.func(runtime=runtime, **arguments)


class MailToolsTestBase(unittest.TestCase):
    def setUp(self):
        runtime = TEST_TMP_ROOT
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "mail.db"
        self.store = ToolSessionStore()
        self.addCleanup(self.store.clear)
        self.state = self.store.for_session("mail-agent-session")
        self.settings = SettingsStub(self.db_path)
        self.state.grant_mail_event_consent(mail_source_scope(self.settings))
        self.loader_calls = 0

    def loader(self) -> SettingsStub:
        self.loader_calls += 1
        return self.settings

    def switch_settings(self, settings: SettingsStub, *, authorize: bool = True) -> None:
        """切换邮箱来源配置；默认模拟用户重新确认后重新授权。"""
        self.settings = settings
        if authorize:
            self.state.grant_mail_event_consent(mail_source_scope(settings))

    def make_tool(self, *, repository_factory=None):
        return make_list_mail_events_tool(
            store=self.store,
            settings_loader=self.loader,
            repository_factory=repository_factory,
        )


class ListMailEventsToolTests(MailToolsTestBase):
    def test_authorized_query_and_filters_and_limit_return_minimal_fields(self):
        interview_time = datetime(2026, 12, 18, 14, 0, tzinfo=BEIJING)
        deadline_time = datetime(2026, 12, 20, 18, 0, tzinfo=BEIJING)
        events = [
            make_event(
                event_id="ev-interview",
                source_message_id="<m1@example.invalid>",
                event_type=MailEventType.INTERVIEW,
                status=MailEventStatus.EXTRACTED,
                event_time=interview_time,
            ),
            make_event(
                event_id="ev-deadline",
                source_message_id="<m2@example.invalid>",
                event_type=MailEventType.DEADLINE,
                status=MailEventStatus.NEEDS_REVIEW,
                event_time=None,
                deadline=deadline_time,
                warnings=["请核对截止时间"],
            ),
            make_event(
                event_id="ev-written",
                source_message_id="<m3@example.invalid>",
                event_type=MailEventType.WRITTEN_TEST,
                status=MailEventStatus.NEEDS_REVIEW,
                company="另一家合成公司",
                position="算法实习生",
                warnings=["缺少有效的活动时间，请人工核对"],
            ),
            make_event(
                event_id="ev-other-mailbox",
                source_message_id="<other@example.invalid>",
                event_type=MailEventType.INTERVIEW,
                status=MailEventStatus.EXTRACTED,
                mailbox=MailboxKey(account_id="other", mailbox="INBOX"),
            ),
        ]
        seed_events(self.db_path, events)
        factory = TrackingFactory()
        tool = self.make_tool(repository_factory=factory)

        # 不筛选：只包含可信配置范围的 primary/INBOX 事件，不包含 other 账户事件。
        all_result = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(all_result["status"], ToolStatus.OK.value)
        self.assertEqual(all_result["data"]["total_matched"], 3)
        self.assertEqual(all_result["data"]["returned_count"], 3)
        self.assertEqual(
            {item["event_id"] for item in all_result["data"]["events"]},
            {"ev-interview", "ev-deadline", "ev-written"},
        )
        self.assertNotIn("ev-other-mailbox", [item["event_id"] for item in all_result["data"]["events"]])
        self.assertEqual(all_result["data"]["filters"], {"event_type": None, "status": None})
        first_event = all_result["data"]["events"][0]
        self.assertEqual(
            set(first_event),
            {
                "event_id",
                "event_type",
                "company",
                "position",
                "event_time",
                "deadline",
                "status",
                "status_label",
                "needs_review",
                "warnings",
            },
        )
        self.assertEqual(self.loader_calls, 1)
        self.assertEqual(len(factory.created), 1)
        repo1 = factory.created[0]
        self.assertTrue(repo1.closed)
        self.assertEqual(repo1.list_calls[0]["mailbox"], MAILBOX)
        self.assertEqual(
            repo1.list_calls[0]["mailbox"],
            MailboxKey(account_id="primary", mailbox="INBOX"),
        )

        type_only = invoke_tool(
            tool, session_id="mail-agent-session", event_type="interview"
        )
        self.assertEqual(type_only["data"]["total_matched"], 1)
        self.assertEqual([x["event_id"] for x in type_only["data"]["events"]], ["ev-interview"])
        self.assertEqual(type_only["data"]["events"][0]["event_time"], interview_time.isoformat())
        self.assertFalse(type_only["data"]["events"][0]["needs_review"])

        review_only = invoke_tool(
            tool, session_id="mail-agent-session", status="needs_review"
        )
        self.assertEqual(review_only["data"]["total_matched"], 2)
        self.assertEqual(
            {x["event_id"] for x in review_only["data"]["events"]},
            {"ev-deadline", "ev-written"},
        )
        self.assertTrue(all(x["needs_review"] for x in review_only["data"]["events"]))
        self.assertTrue(
            all(x["status_label"] == "待人工核对" for x in review_only["data"]["events"])
        )
        self.assertIn("待人工核对", review_only["summary"])
        self.assertIn("不能当作已确认", review_only["summary"])

        combined = invoke_tool(
            tool,
            session_id="mail-agent-session",
            event_type="deadline",
            status="needs_review",
        )
        self.assertEqual([x["event_id"] for x in combined["data"]["events"]], ["ev-deadline"])
        self.assertEqual(combined["data"]["events"][0]["deadline"], deadline_time.isoformat())

        limited = invoke_tool(tool, session_id="mail-agent-session", limit=2)
        self.assertEqual(limited["data"]["total_matched"], 3)
        self.assertEqual(limited["data"]["returned_count"], 2)
        self.assertTrue(limited["data"]["truncated"])
        self.assertEqual(len(limited["data"]["events"]), 2)
        self.assertIn("truncated=true", limited["summary"])

        # 每次调用新建 Repository 并关闭，不复用已关闭实例。
        self.assertEqual(len(factory.created), 5)
        self.assertTrue(all(item.closed for item in factory.created))
        self.assertTrue(all(len(item.list_calls) == 1 for item in factory.created))
        self.assertTrue(
            all(item.list_calls[0]["mailbox"] == MAILBOX for item in factory.created)
        )

    def test_unauthorized_does_not_load_settings_or_read_events(self):
        seed_events(
            self.db_path,
            [
                make_event(
                    event_id="ev-secret",
                    source_message_id="<secret@example.invalid>",
                    company="不应读到的公司",
                    position="后端开发实习生",
                    event_time=datetime(2026, 12, 18, 14, 0, tzinfo=BEIJING),
                )
            ],
        )
        self.state.revoke_mail_event_consent()
        self.state.grant_schedule_consent()  # 其它授权不能替代邮件事件授权。
        factory = TrackingFactory()
        tool = self.make_tool(repository_factory=factory)
        result = invoke_tool(
            tool, session_id="mail-agent-session", event_type="interview"
        )
        self.assertEqual(result["status"], ToolStatus.DENIED.value)
        self.assertEqual(result["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})
        self.assertEqual(self.loader_calls, 0)
        self.assertEqual(factory.created, [])
        self.assertNotIn("events", result["data"])
        self.assertNotIn("不应读到的公司", str(result))

        # 授权后可读取；仅通过可信状态切换，不修改工具参数。
        self.state.grant_mail_event_consent(mail_source_scope(self.settings))
        allowed = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(allowed["status"], ToolStatus.OK.value)
        self.assertEqual([x["event_id"] for x in allowed["data"]["events"]], ["ev-secret"])
        self.assertEqual(allowed["data"]["events"][0]["company"], "不应读到的公司")

    def test_needs_review_empty_and_data_source_unavailable_are_distinct(self):
        # 1) 待核对事件：必须明确标记，字段最小化，不能当作已确认事实。
        review_event = make_event(
            event_id="ev-review",
            source_message_id="<review@example.invalid>",
            event_type=MailEventType.INTERVIEW,
            status=MailEventStatus.NEEDS_REVIEW,
            event_time=None,
            warnings=["缺少有效的活动时间，请人工核对"],
        )
        seed_events(self.db_path, [review_event])
        tool = self.make_tool()
        review = invoke_tool(
            tool, session_id="mail-agent-session", status="needs_review"
        )
        self.assertEqual(review["status"], ToolStatus.OK.value)
        item = review["data"]["events"][0]
        self.assertEqual(item["event_id"], "ev-review")
        self.assertEqual(item["status"], "needs_review")
        self.assertEqual(item["status_label"], "待人工核对")
        self.assertTrue(item["needs_review"])
        self.assertIn("缺少有效的活动时间，请人工核对", item["warnings"])
        self.assertIn("待人工核对", review["summary"])
        self.assertIn("不能当作已确认", review["summary"])
        for forbidden in ("evidence", "source_message_id", "mailbox", "location", "sender", "body_text"):
            self.assertNotIn(forbidden, item)

        # 2) 空结果：查询成功但没有匹配事件，不能伪装成不可用/未授权。
        empty_db = self.db_path.with_name("empty.db")
        self.switch_settings(SettingsStub(empty_db))
        empty = invoke_tool(tool, session_id="mail-agent-session", event_type="interview")
        self.assertEqual(empty["status"], ToolStatus.EMPTY.value)
        self.assertEqual(empty["data"]["events"], [])
        self.assertEqual(empty["data"]["returned_count"], 0)
        self.assertEqual(empty["data"]["total_matched"], 0)
        self.assertIn("empty", empty["summary"])
        self.assertNotIn("unavailable", empty["summary"])

        # 3) 数据源不可用：损坏的 SQLite 文件，返回 unavailable（不是 empty/denied）。
        corrupt = self.db_path.with_name("corrupt.db")
        corrupt.write_bytes(b"this is not a sqlite database")
        self.switch_settings(SettingsStub(corrupt))
        unavailable = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(unavailable["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(
            unavailable["data"]["reason"], ToolReason.MAIL_EVENT_STORE_UNAVAILABLE.value
        )
        self.assertNotIn("events", unavailable["data"])
        self.assertIn("unavailable", unavailable["summary"])
        self.assertIn("不代表没有招聘事件", unavailable["summary"])

    def test_same_message_id_across_accounts_and_scope_switch_requires_reauthorization(self):
        shared_message_id = "<shared-message-id@example.invalid>"
        primary_event = make_event(
            event_id="ev-primary-shared",
            source_message_id=shared_message_id,
            company="甲账户公司",
        )
        secondary_mailbox = MailboxKey(account_id="secondary", mailbox="INBOX")
        secondary_event = make_event(
            event_id="ev-secondary-shared",
            source_message_id=shared_message_id,
            company="乙账户公司",
            mailbox=secondary_mailbox,
        )
        seed_events(self.db_path, [primary_event, secondary_event])
        factory = TrackingFactory()
        tool = self.make_tool(repository_factory=factory)

        primary = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(primary["status"], ToolStatus.OK.value)
        self.assertEqual([item["event_id"] for item in primary["data"]["events"]], ["ev-primary-shared"])
        self.assertNotIn("乙账户公司", str(primary))

        # 切换账户但尚未重新授权：旧授权失效，不读取/不返回新账户数据。
        created_before_switch = len(factory.created)
        self.switch_settings(
            SettingsStub(self.db_path, account_id="secondary"),
            authorize=False,
        )
        denied = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(denied["status"], ToolStatus.DENIED.value)
        self.assertEqual(denied["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})
        self.assertEqual(created_before_switch, len(factory.created))
        self.assertNotIn("乙账户公司", str(denied))
        self.assertNotIn("甲账户公司", str(denied))

        # 按新账户重新授权后只看到新账户中同 message_id 的事件，不串用旧账户数据。
        self.state.grant_mail_event_consent(mail_source_scope(self.settings))
        secondary = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(secondary["status"], ToolStatus.OK.value)
        self.assertEqual([item["event_id"] for item in secondary["data"]["events"]], ["ev-secondary-shared"])
        self.assertNotIn("甲账户公司", str(secondary))

        # 同一账户切换文件夹同样令旧授权失效。
        self.switch_settings(
            SettingsStub(self.db_path, account_id="secondary", mailbox="Archive"),
            authorize=False,
        )
        denied_folder = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(denied_folder["status"], ToolStatus.DENIED.value)
        self.assertEqual(denied_folder["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})

    def test_scope_a_b_a_never_reuses_old_consent_and_password_digest_not_exposed(self):
        scope_a = mail_source_scope(self.settings)
        settings_b = SettingsStub(self.db_path, account_id="secondary")
        scope_b = mail_source_scope(settings_b)
        self.assertNotEqual(scope_a, scope_b)
        self.switch_settings(settings_b, authorize=False)
        settings_a_again = SettingsStub(self.db_path, account_id="primary")
        scope_a_again = mail_source_scope(settings_a_again)
        # A→B→A 后旧 A 作用域不能复用；未重新授权仍必须拒绝。
        self.assertNotEqual(scope_a, scope_a_again)
        self.switch_settings(settings_a_again, authorize=False)
        tool = self.make_tool()
        denied = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(denied["status"], ToolStatus.DENIED.value)
        self.assertEqual(denied["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})
        self.state.grant_mail_event_consent(scope_a_again)
        allowed = invoke_tool(tool, session_id="mail-agent-session")
        self.assertEqual(allowed["status"], ToolStatus.EMPTY.value)

        import hashlib

        secret_settings = SimpleNamespace(
            database_path=str(self.db_path),
            mail_account_id="primary",
            mail_mailbox="INBOX",
            mail_imap_host="imap.example.invalid",
            mail_imap_port=993,
            mail_username="synthetic@example.invalid",
            mail_password="guessable-secret-password",
        )
        exposed_scope = mail_source_scope(secret_settings)
        digest = hashlib.sha256(b"guessable-secret-password").hexdigest()
        self.assertNotIn("guessable-secret-password", exposed_scope)
        self.assertNotIn(digest[:16], exposed_scope)
        self.assertNotIn(digest, exposed_scope)
        changed_password = SimpleNamespace(**{**vars(secret_settings), "mail_password": "another-secret-password"})
        self.assertNotEqual(exposed_scope, mail_source_scope(changed_password))

    def test_mail_page_and_agent_query_same_sqlite_and_see_latest_event(self):
        # 预置一条较旧的待核对截止事件；页面识别的新事件应能立即被工具看到。
        old_message = make_message("<older@example.invalid>", uid=1)
        old_event = make_event(
            event_id="ev-old-deadline",
            source_message_id=old_message.message_id,
            event_type=MailEventType.DEADLINE,
            status=MailEventStatus.NEEDS_REVIEW,
            event_time=None,
            deadline=datetime(2026, 12, 31, 18, 0, tzinfo=BEIJING),
            warnings=["请核对截止时间"],
        )
        with SqliteMailEventRepository(self.db_path) as repository:
            repository.save_extraction(old_message, [old_event])

        settings = FakeMailSettings(self.db_path, configured=True)
        # 该测试使用与 SettingsStub 不同的完整邮箱配置替身，按该替身重新授权。
        self.state.grant_mail_event_consent(mail_source_scope(settings))
        factory = make_list_mail_events_tool(
            store=self.store,
            settings_loader=lambda: settings,
        )
        before = invoke_tool(factory, session_id="mail-agent-session", event_type="interview")
        self.assertEqual(before["status"], ToolStatus.EMPTY.value)
        before_all = invoke_tool(factory, session_id="mail-agent-session")
        self.assertEqual(before_all["status"], ToolStatus.OK.value)
        self.assertEqual([x["event_id"] for x in before_all["data"]["events"]], ["ev-old-deadline"])

        new_message = synthetic_message(
            2,
            "面试邀请 - 后端开发实习生",
            "青禾合成科技有限公司后端开发实习生面试邀请："
            "2026年12月18日 14:00（北京时间），地点：线上（腾讯会议）。",
        )
        provider = FakeMailProvider([new_message])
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
                )
            ]
        )
        real_service = MailEventService
        page_script = (
            "from career.pages.mail import render_mail_page\n"
            "render_mail_page()\n"
        )
        with patch("career.pages.mail.MailSettings", side_effect=lambda: settings), patch(
            "career.pages.mail.ImapMailProvider", side_effect=lambda *a, **k: provider
        ), patch(
            "career.pages.mail.MailEventService",
            side_effect=lambda *, event_repository: real_service(
                model=model, event_repository=event_repository
            ),
        ):
            at = AppTest.from_string(page_script, default_timeout=30).run()
            self.assertEqual(list(at.exception), [])
            self.assertEqual(list(at.error), [])
            self.assertEqual(model.calls, [])
            button(at, "立即同步邮箱（只读）").click().run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertEqual(len(provider.calls), 1)
            self.assertEqual(model.calls, [])
            # 单封邮件的识别授权仍在页面内显式确认。
            self.assertEqual(len(at.checkbox), 1)
            at.checkbox[0].check().run(timeout=30)
            self.assertEqual(model.calls, [])
            enabled = [x for x in at.button if x.label == "识别招聘事件" and not x.disabled]
            self.assertEqual(len(enabled), 1)
            enabled[0].click().run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertEqual(list(at.error), [])
            self.assertEqual(len(model.calls), 1)
            self.assertIn("面试邀请", visible_text(at))

        # 页面关闭其 Repository 后，Agent 仍从同一 SQLite 文件读到新事件。
        after = invoke_tool(factory, session_id="mail-agent-session", event_type="interview")
        self.assertEqual(after["status"], ToolStatus.OK.value)
        self.assertEqual(after["data"]["total_matched"], 1)
        new_event = after["data"]["events"][0]
        self.assertEqual(new_event["event_type"], "interview")
        self.assertEqual(new_event["company"], "青禾合成科技有限公司")
        self.assertEqual(new_event["position"], "后端开发实习生")
        self.assertEqual(new_event["event_time"], "2026-12-18T14:00:00+08:00")
        self.assertEqual(new_event["status"], "extracted")
        self.assertNotEqual(new_event["event_id"], "ev-old-deadline")
        self.assertNotIn("body_text", new_event)
        after_all = invoke_tool(factory, session_id="mail-agent-session")
        self.assertEqual(
            {x["event_id"] for x in after_all["data"]["events"]},
            {"ev-old-deadline", new_event["event_id"]},
        )


if __name__ == "__main__":
    unittest.main()
