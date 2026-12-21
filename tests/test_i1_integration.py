"""I1 应用层集成关键链路测试：页面导航、共享日程仓储、授权边界与邮件草稿。

使用合成数据、Fake Model/Provider 与 Streamlit AppTest；不重复 B1–B4 的底层算法测试。
"""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from agent.react_agent import build_tools
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.models import ToolReason, ToolStatus
from career.agent_tools.session_state import ToolSessionStore
from career.mail import MailEventService, MailEventType
from career.mail.events import MailEventDraft, MailEventExtraction
from career.mail.fake_provider import FakeMailProvider
from career.mail_page import SCHEDULE_DRAFT_KEY
from career.schedule.models import ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.schedule_page import SCHEDULE_REPO_KEY
from tests.test_mail_page import (
    FakeMailSettings,
    SequenceFakeModel,
    button,
    field,
    synthetic_message,
    visible_text,
)

BEIJING = timezone(timedelta(hours=8))

NAV_SCRIPT = (
    "import streamlit as st\n"
    "import app\n"
    "pages = app.build_app_pages()\n"
    "st.session_state.i1_titles = [page.title for page in pages]\n"
    "st.session_state.i1_page_hashes = {page.title: page._script_hash for page in pages}\n"
    "first = app.get_schedule_repository()\n"
    "second = app.get_schedule_repository()\n"
    "st.session_state.i1_repo_same = (\n"
    "    first is second and first is st.session_state['b4_schedule_repository']\n"
    ")\n"
)
SCHEDULE_SCRIPT = (
    "import streamlit as st\n"
    "from career.schedule_page import get_schedule_repository, render_schedule_page\n"
    "st.session_state.i1_helper_repo = get_schedule_repository()\n"
    "render_schedule_page()\n"
)


class NoVectorsSettings:
    vectors_enabled = False


class CountingScheduleService(ScheduleService):
    """真实 ScheduleService 的薄观察替身：记录是否发生过读取。"""

    def __init__(self, repository):
        super().__init__(repository)
        self.reads = []

    def check_conflicts(self, window, *, buffer_minutes=0):
        self.reads.append("check_conflicts")
        return super().check_conflicts(window, buffer_minutes=buffer_minutes)

    def find_free(self, window, *, min_minutes=30, buffer_minutes=0):
        self.reads.append("find_free")
        return super().find_free(
            window, min_minutes=min_minutes, buffer_minutes=buffer_minutes
        )


def build_agent_tools(repository, store: ToolSessionStore):
    """走 ReactAgent 使用的 ``build_tools`` 组装路径，注入共享仓储的 ScheduleService。"""
    with patch("agent.react_agent.settings", NoVectorsSettings()):
        tools = build_tools(
            object(),
            "local",
            session_store=store,
            schedule_service=ScheduleService(repository),
        )
    return {tool.name: tool for tool in tools}


def invoke_tool(tool, *, session_id: str, **arguments):
    runtime = SimpleNamespace(
        config={"configurable": {SESSION_CONFIG_KEY: session_id}}
    )
    return tool.func(runtime=runtime, **arguments)


class I1IntegrationTests(unittest.TestCase):
    def _schedule_page(self) -> AppTest:
        at = AppTest.from_string(SCHEDULE_SCRIPT, default_timeout=30).run()
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        return at

    def _add_schedule(
        self,
        at: AppTest,
        *,
        title: str,
        date: str,
        start: str,
        end_date: str,
        end: str,
    ) -> None:
        field(at, "日程标题").set_value(title)
        field(at, "开始日期（YYYY-MM-DD）").set_value(date)
        field(at, "开始时间（HH:MM）").set_value(start)
        field(at, "结束日期（YYYY-MM-DD）").set_value(end_date)
        field(at, "结束时间（HH:MM）").set_value(end)
        button(at, "添加日程").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])

    def _free_tool_for_shared_repository(self, repository):
        store = ToolSessionStore()
        state = store.for_session("i1-agent-session")
        state.grant_schedule_consent()
        tools = build_agent_tools(repository, store)
        return tools["find_free_slots"], tools["check_schedule_conflicts"]

    def test_app_navigation_registers_existing_and_mail_schedule_pages_with_shared_repo(self):
        at = AppTest.from_string(NAV_SCRIPT, default_timeout=30).run()
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertEqual(
            at.session_state["i1_titles"],
            [
                "对话",
                "岗位搜索",
                "导入岗位",
                "简历管理",
                "求职材料",
                "投递记录",
                "求职复盘",
                "邮件",
                "日程",
                "日程规划",
            ],
        )
        self.assertTrue(at.session_state["i1_repo_same"])
        repository = at.session_state[SCHEDULE_REPO_KEY]
        self.assertIsInstance(repository, MemoryScheduleRepository)

        hashes = at.session_state["i1_page_hashes"]
        app_path = str(Path(__file__).resolve().parents[1] / "app.py")
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        mail_settings = FakeMailSettings(Path(folder.name) / "mail.db", configured=False)

        # 从应用入口通过真实导航页哈希打开「邮件」页（只读、未配置模型，不连邮箱）。
        with patch("career.mail_page.MailSettings", side_effect=lambda: mail_settings):
            mail_at = AppTest.from_file(app_path, default_timeout=30)
            mail_at._page_hash = hashes["邮件"]
            mail_at.run()
        self.assertEqual(list(mail_at.exception), [])
        self.assertEqual(list(mail_at.error), [])
        self.assertIn("邮箱配置状态：未配置", visible_text(mail_at))

        # 从应用入口打开「日程」页，并复用同一会话仓储 key。
        schedule_at = AppTest.from_file(app_path, default_timeout=30)
        schedule_at._page_hash = hashes["日程"]
        schedule_at.run()
        self.assertEqual(list(schedule_at.exception), [])
        self.assertEqual(list(schedule_at.error), [])
        self.assertIn("添加日程", visible_text(schedule_at))
        self.assertIsInstance(
            schedule_at.session_state[SCHEDULE_REPO_KEY], MemoryScheduleRepository
        )

        # 普通 Streamlit 重跑不会重置共享仓储实例。
        stored_repository = at.session_state[SCHEDULE_REPO_KEY]
        at.run()
        self.assertIs(at.session_state[SCHEDULE_REPO_KEY], stored_repository)

    def test_schedule_page_add_is_visible_to_authorized_agent_free_slots(self):
        at = self._schedule_page()
        repository = at.session_state[SCHEDULE_REPO_KEY]
        self.assertIs(at.session_state["i1_helper_repo"], repository)
        self.assertEqual(repository.list_all(), [])
        find_free_tool, _ = self._free_tool_for_shared_repository(repository)
        arguments = {
            "window_start": "2026-12-18T09:00:00+08:00",
            "window_end": "2026-12-18T11:00:00+08:00",
            "duration_minutes": 60,
            "buffer_minutes": 0,
        }
        before = invoke_tool(find_free_tool, session_id="i1-agent-session", **arguments)
        self.assertEqual(before["status"], ToolStatus.OK.value)
        self.assertEqual(before["data"]["returned_count"], 1)
        self.assertEqual(
            before["data"]["slots"][0]["duration_seconds"], 2 * 60 * 60
        )

        self._add_schedule(
            at,
            title="合成课程（日程页新增）",
            date="2026-12-18",
            start="09:00",
            end_date="2026-12-18",
            end="10:00",
        )
        self.assertEqual(len(repository.list_all()), 1)
        after = invoke_tool(find_free_tool, session_id="i1-agent-session", **arguments)
        self.assertEqual(after["status"], ToolStatus.OK.value)
        self.assertEqual(after["data"]["slot_count"], 1)
        self.assertEqual(after["data"]["slots"][0]["start"], "2026-12-18T10:00:00+08:00")
        self.assertEqual(after["data"]["slots"][0]["end"], "2026-12-18T11:00:00+08:00")
        self.assertEqual(after["data"]["slots"][0]["duration_seconds"], 60 * 60)
        self.assertNotEqual(before["data"]["slots"], after["data"]["slots"])

    def test_schedule_page_edit_and_delete_are_seen_immediately_by_same_agent_tool(self):
        at = self._schedule_page()
        repository = at.session_state[SCHEDULE_REPO_KEY]
        find_free_tool, _ = self._free_tool_for_shared_repository(repository)
        arguments = {
            "window_start": "2026-12-18T09:00:00+08:00",
            "window_end": "2026-12-18T13:00:00+08:00",
            "duration_minutes": 60,
            "buffer_minutes": 0,
        }
        self._add_schedule(
            at,
            title="合成课程（可改删）",
            date="2026-12-18",
            start="09:00",
            end_date="2026-12-18",
            end="10:00",
        )
        before = invoke_tool(find_free_tool, session_id="i1-agent-session", **arguments)
        self.assertEqual(
            [slot["start"] for slot in before["data"]["slots"]],
            ["2026-12-18T10:00:00+08:00"],
        )

        # 使用同一页面修改日程时间：09:00–10:00 → 11:00–12:00。
        field(at, "修改开始日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "修改开始时间（HH:MM）").set_value("11:00")
        field(at, "修改结束日期（YYYY-MM-DD）").set_value("2026-12-18")
        field(at, "修改结束时间（HH:MM）").set_value("12:00")
        button(at, "保存修改").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertIn("已保存日程修改。", visible_text(at))
        self.assertIs(at.session_state[SCHEDULE_REPO_KEY], repository)
        edited = repository.list_all()[0]
        self.assertEqual(edited.time_range.start, datetime(2026, 12, 18, 11, 0, tzinfo=BEIJING))
        self.assertEqual(edited.time_range.end, datetime(2026, 12, 18, 12, 0, tzinfo=BEIJING))

        after_edit = invoke_tool(find_free_tool, session_id="i1-agent-session", **arguments)
        self.assertEqual(
            [slot["start"] for slot in after_edit["data"]["slots"]],
            ["2026-12-18T09:00:00+08:00", "2026-12-18T12:00:00+08:00"],
        )
        self.assertNotEqual(after_edit["data"]["slots"], before["data"]["slots"])

        button(at, "删除日程").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertIn("已删除日程。", visible_text(at))
        self.assertEqual(repository.list_all(), [])
        after_delete = invoke_tool(find_free_tool, session_id="i1-agent-session", **arguments)
        self.assertEqual(
            [slot["start"] for slot in after_delete["data"]["slots"]],
            ["2026-12-18T09:00:00+08:00"],
        )
        self.assertEqual(after_delete["data"]["slots"][0]["duration_seconds"], 4 * 60 * 60)

    def test_unauthorized_agent_does_not_read_shared_schedule_data(self):
        at = self._schedule_page()
        repository = at.session_state[SCHEDULE_REPO_KEY]
        self._add_schedule(
            at,
            title="合成课程（未授权不可读）",
            date="2026-12-18",
            start="09:00",
            end_date="2026-12-18",
            end="10:00",
        )
        spy = CountingScheduleService(repository)
        store = ToolSessionStore()
        state = store.for_session("i1-unauthorized")
        # 仅开启其他授权，不开启独立日程授权。
        state.schedule_consent_for_external_model = False
        with patch("agent.react_agent.settings", NoVectorsSettings()):
            tools = build_tools(
                object(),
                "local",
                session_store=store,
                schedule_service=spy,
            )
        by_name = {tool.name: tool for tool in tools}
        free = invoke_tool(
            by_name["find_free_slots"],
            session_id="i1-unauthorized",
            window_start="2026-12-18T09:00:00+08:00",
            window_end="2026-12-18T11:00:00+08:00",
            duration_minutes=60,
            buffer_minutes=0,
        )
        check = invoke_tool(
            by_name["check_schedule_conflicts"],
            session_id="i1-unauthorized",
            window_start="2026-12-18T09:00:00+08:00",
            window_end="2026-12-18T11:00:00+08:00",
            buffer_minutes=0,
        )
        self.assertEqual(free["status"], ToolStatus.DENIED.value)
        self.assertEqual(free["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})
        self.assertEqual(check["status"], ToolStatus.DENIED.value)
        self.assertEqual(check["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})
        self.assertEqual(spy.reads, [])
        self.assertEqual(len(repository.list_all()), 1)

        state.grant_schedule_consent()
        allowed = invoke_tool(
            by_name["find_free_slots"],
            session_id="i1-unauthorized",
            window_start="2026-12-18T09:00:00+08:00",
            window_end="2026-12-18T11:00:00+08:00",
            duration_minutes=60,
            buffer_minutes=0,
        )
        self.assertEqual(allowed["status"], ToolStatus.OK.value)
        self.assertEqual(spy.reads, ["find_free"])

    def test_mail_event_draft_writes_nothing_until_user_confirms_into_shared_repo(self):
        runtime = Path(__file__).resolve().parent.parent / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        db_path = Path(folder.name) / "mail.db"
        settings = FakeMailSettings(db_path, configured=True)
        message = synthetic_message(
            1,
            "面试邀请 - 后端开发实习生",
            "青禾合成科技有限公司后端开发实习生面试邀请：2026年12月18日 14:00（北京时间），地点：线上（腾讯会议）。",
        )
        provider = FakeMailProvider([message])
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
        real_event_service = MailEventService
        script = (
            "import streamlit as st\n"
            "from career.mail_page import render_mail_page\n"
            "from career.schedule_page import get_schedule_repository, render_schedule_page\n"
            "st.session_state.i1_repo = get_schedule_repository()\n"
            "render_mail_page()\n"
            "st.divider()\n"
            "render_schedule_page()\n"
        )
        with patch("career.mail_page.MailSettings", side_effect=lambda: settings), patch(
            "career.mail_page.ImapMailProvider", side_effect=lambda *a, **k: provider
        ), patch(
            "career.mail_page.MailEventService",
            side_effect=lambda *, event_repository: real_event_service(
                model=model, event_repository=event_repository
            ),
        ):
            at = AppTest.from_string(script, default_timeout=30).run()
            self.assertEqual(list(at.exception), [])
            self.assertEqual(list(at.error), [])
            repository = at.session_state[SCHEDULE_REPO_KEY]
            self.assertIs(repository, at.session_state["i1_repo"])
            self.assertEqual(repository.list_all(), [])
            self.assertEqual(model.calls, [])

            button(at, "立即同步邮箱（只读）").click().run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertEqual(len(provider.calls), 1)
            self.assertEqual(model.calls, [])
            self.assertEqual(len(at.checkbox), 1)
            self.assertTrue(
                all(x.disabled for x in at.button if x.label == "识别招聘事件")
            )

            at.checkbox[0].check().run(timeout=30)
            self.assertEqual(model.calls, [])
            enabled = [
                x for x in at.button if x.label == "识别招聘事件" and not x.disabled
            ]
            self.assertEqual(len(enabled), 1)
            enabled[0].click().run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertEqual(len(model.calls), 1)
            self.assertIn("面试邀请", visible_text(at))
            self.assertEqual(repository.list_all(), [])

            draft_buttons = [x for x in at.button if x.label.startswith("填入日程草稿")]
            self.assertEqual(len(draft_buttons), 1)
            draft_buttons[0].click().run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertIn(SCHEDULE_DRAFT_KEY, at.session_state)
            draft = at.session_state[SCHEDULE_DRAFT_KEY]
            self.assertEqual(repository.list_all(), [])
            self.assertIn("已从邮件事件预填日程草稿", visible_text(at))

            field(at, "结束日期（YYYY-MM-DD）").set_value("2026-12-18")
            field(at, "结束时间（HH:MM）").set_value("15:00")
            button(at, "添加日程").click().run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertEqual(list(at.error), [])
            self.assertIn("已添加日程。", visible_text(at))
            stored = repository.list_all()
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0].title, draft["title"])
            self.assertIs(stored[0].kind, ScheduleKind.INTERVIEW)
            self.assertEqual(
                stored[0].time_range.start,
                datetime(2026, 12, 18, 14, 0, tzinfo=BEIJING),
            )
            self.assertEqual(
                stored[0].time_range.end,
                datetime(2026, 12, 18, 15, 0, tzinfo=BEIJING),
            )
            self.assertEqual(len(model.calls), 1)


if __name__ == "__main__":
    unittest.main()
