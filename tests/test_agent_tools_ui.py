"""L3-A 聊天入口接线测试：画像与授权只由应用层写入工具上下文。

只验证关键一条链路：``app._sync_tool_context`` 把简历页面的已确认画像与侧边栏
的授权勾选写进当前对话的 ``ToolSessionState``，且取消后立即失效。
不测试 Streamlit 的渲染细节。
"""
import unittest

from streamlit.testing.v1 import AppTest

from career.agent_tools.session_state import ToolSessionStore
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

SCRIPT = (
    "import streamlit as st\n"
    "from app import _sync_tool_context\n"
    "from agent.react_agent import ReactAgent\n"
    "from career.agent_tools.session_state import ToolSessionStore\n"
    "store = ToolSessionStore()\n"
    "agent = object.__new__(ReactAgent)\n"
    "agent.session_store = store\n"
    "st.session_state.agent = agent\n"
    "_sync_tool_context(agent, 'synthetic-session')\n"
    "state = store.for_session('synthetic-session')\n"
    "st.session_state.synced_has_resume = state.confirmed_resume is not None\n"
    "st.session_state.synced_consent = state.consent_for_external_model\n"
)


def make_confirmed_resume() -> ConfirmedResume:
    from datetime import datetime, timezone

    return ConfirmedResume(
        profile=ResumeProfile(name=EvidenceFact(value="林知夏", evidence="林知夏")),
        preferences=JobPreferences(target_cities=["杭州"]),
        confirmed_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
    )


class SyncToolContextTests(unittest.TestCase):
    def test_confirmed_resume_and_consent_are_written_from_session_state(self):
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = type(
            "Record", (), {"confirmed": make_confirmed_resume()}
        )()
        at.session_state["chat_external_model_consent"] = True
        at.run()

        self.assertEqual(list(at.exception), [])
        self.assertTrue(at.session_state["synced_has_resume"])
        self.assertTrue(at.session_state["synced_consent"])

    def test_missing_confirmation_and_unchecked_consent_stay_false(self):
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = None
        at.session_state["chat_external_model_consent"] = False
        at.run()

        self.assertEqual(list(at.exception), [])
        self.assertFalse(at.session_state["synced_has_resume"])
        self.assertFalse(at.session_state["synced_consent"])

    def test_unchecking_consent_revokes_it_immediately(self):
        """取消勾选后重跑，工具上下文里的授权立刻变为 False。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = type(
            "Record", (), {"confirmed": make_confirmed_resume()}
        )()
        at.session_state["chat_external_model_consent"] = True
        at.run()
        self.assertTrue(at.session_state["synced_consent"])

        at.session_state["chat_external_model_consent"] = False
        at.run()
        self.assertFalse(at.session_state["synced_consent"])


if __name__ == "__main__":
    unittest.main()
