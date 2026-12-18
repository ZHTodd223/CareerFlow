"""L3-A 聊天入口接线测试：画像与授权只由应用层写入工具上下文。

只验证关键链路：``app._sync_tool_context`` 把简历页面的已确认画像与侧边栏的
授权勾选写进**当前对话**的 ``ToolSessionState``，且：

- 授权绑定"当前对话 + 当前已确认简历版本"；
- 新建对话默认未授权；
- 切换对话不继承其他会话的授权；
- 重新确认简历后旧授权失效；
- 取消勾选后立即失效。

不测试 Streamlit 的渲染细节。
"""
import unittest
from datetime import datetime, timezone

from streamlit.testing.v1 import AppTest

from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

SCRIPT = (
    "import streamlit as st\n"
    "from app import CONSENT_KEY_PREFIX, _consent_key, _mail_event_consent_key, _material_consent_key, _schedule_consent_key, _sync_tool_context\n"
    "from agent.react_agent import ReactAgent\n"
    "from career.agent_tools.session_state import ToolSessionStore\n"
    "store = ToolSessionStore()\n"
    "agent = object.__new__(ReactAgent)\n"
    "agent.session_store = store\n"
    "st.session_state.agent = agent\n"
    "session = st.session_state.get('target_session', 'synthetic-session')\n"
    "_sync_tool_context(agent, session)\n"
    "state = store.for_session(session)\n"
    "st.session_state.synced_has_resume = state.confirmed_resume is not None\n"
    "st.session_state.synced_consent = state.consent_for_external_model\n"
    "st.session_state.synced_schedule_consent = state.schedule_consent_for_external_model\n"
    "st.session_state.current_schedule_key = _schedule_consent_key(session)\n"
    "st.session_state.synced_mail_event_consent = state.mail_event_consent_for_external_model\n"
    "st.session_state.current_mail_event_key = _mail_event_consent_key(session)\n"
    "st.session_state.synced_material_consent = state.material_consent_for_external_model\n"
    "record = st.session_state.get('resume_record')\n"
    "confirmed = getattr(record, 'confirmed', None)\n"
    "st.session_state.current_consent_key = (\n"
    "    _consent_key(session, confirmed.confirmed_at) if confirmed else ''\n"
    ")\n"
    "st.session_state.current_material_key = (\n"
    "    _material_consent_key(session, confirmed.confirmed_at) if confirmed else ''\n"
    ")\n"
)


def make_confirmed_resume(
    confirmed_at: datetime = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(name=EvidenceFact(value="林知夏", evidence="林知夏")),
        preferences=JobPreferences(target_cities=["杭州"]),
        confirmed_at=confirmed_at,
    )


def make_record(confirmed: ConfirmedResume | None):
    return type("Record", (), {"confirmed": confirmed})()


class SyncToolContextTests(unittest.TestCase):
    def test_confirmed_resume_and_consent_are_written_from_session_state(self):
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = make_record(make_confirmed_resume())
        at.run()
        # 勾选框键名由"对话 + 简历确认时间"决定，先把键算出来再勾选。
        key = at.session_state["current_consent_key"]
        at.session_state[key] = True
        at.run()

        self.assertEqual(list(at.exception), [])
        self.assertTrue(at.session_state["synced_has_resume"])
        self.assertTrue(at.session_state["synced_consent"])

    def test_missing_confirmation_and_unchecked_consent_stay_false(self):
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = None
        at.run()

        self.assertEqual(list(at.exception), [])
        self.assertFalse(at.session_state["synced_has_resume"])
        self.assertFalse(at.session_state["synced_consent"])

    def test_unchecking_consent_revokes_it_immediately(self):
        """取消勾选后重跑，工具上下文里的授权立刻变为 False。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = make_record(make_confirmed_resume())
        at.run()
        key = at.session_state["current_consent_key"]
        at.session_state[key] = True
        at.run()
        self.assertTrue(at.session_state["synced_consent"])

        at.session_state[key] = False
        at.run()
        self.assertFalse(at.session_state["synced_consent"])

    def test_new_session_is_unauthorized_by_default(self):
        """新建对话默认未授权：另一个对话的勾选不会带过来。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = make_record(make_confirmed_resume())
        at.run()
        key_a = at.session_state["current_consent_key"]
        at.session_state[key_a] = True
        at.run()
        self.assertTrue(at.session_state["synced_consent"])

        # 切到另一个对话：它自己的勾选框没有勾选过。
        at.session_state["target_session"] = "another-session"
        at.run()
        self.assertFalse(at.session_state["synced_consent"])
        # 键名随对话变化，说明授权状态确实是按对话隔离的。
        self.assertNotEqual(at.session_state["current_consent_key"], key_a)

    def test_reconfirming_resume_invalidates_old_consent(self):
        """重新确认简历后，旧授权失效，需要重新授权。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = make_record(make_confirmed_resume())
        at.run()
        old_key = at.session_state["current_consent_key"]
        at.session_state[old_key] = True
        at.run()
        self.assertTrue(at.session_state["synced_consent"])

        # 用户重新确认简历：confirmed_at 变化。
        at.session_state["resume_record"] = make_record(
            make_confirmed_resume(
                datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
            )
        )
        at.run()

        self.assertFalse(at.session_state["synced_consent"])
        self.assertNotEqual(at.session_state["current_consent_key"], old_key)

    def test_switching_back_to_old_session_does_not_revive_old_consent(self):
        """回到已授权的旧对话时，只要它的画像版本没变，授权仍然有效（未被误撤销）。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = make_record(make_confirmed_resume())
        at.run()
        key_a = at.session_state["current_consent_key"]
        at.session_state[key_a] = True
        at.run()
        self.assertTrue(at.session_state["synced_consent"])

        at.session_state["target_session"] = "another-session"
        at.run()
        self.assertFalse(at.session_state["synced_consent"])

        at.session_state["target_session"] = "synthetic-session"
        at.run()
        self.assertTrue(at.session_state["synced_consent"])

    def test_schedule_consent_is_independent_and_isolated_per_session(self):
        """日程授权独立于简历授权；没有简历也能授权，换对话不继承。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = None
        at.run()
        self.assertFalse(at.session_state["synced_has_resume"])
        self.assertFalse(at.session_state["synced_consent"])
        key = at.session_state["current_schedule_key"]
        at.session_state[key] = True
        at.run()
        self.assertEqual(list(at.exception), [])
        self.assertTrue(at.session_state["synced_schedule_consent"])
        self.assertFalse(at.session_state["synced_consent"])

        at.session_state["target_session"] = "another-session"
        at.run()
        self.assertFalse(at.session_state["synced_schedule_consent"])
        self.assertNotEqual(at.session_state["current_schedule_key"], key)

    def test_mail_event_consent_is_independent_and_isolated_per_session(self):
        """邮件事件授权独立于简历/日程授权；没有简历也可授权，换对话不继承。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = None
        at.run()
        self.assertFalse(at.session_state["synced_mail_event_consent"])
        key = at.session_state["current_mail_event_key"]
        at.session_state[key] = True
        at.run()
        self.assertEqual(list(at.exception), [])
        self.assertTrue(at.session_state["synced_mail_event_consent"])
        self.assertFalse(at.session_state["synced_schedule_consent"])
        self.assertFalse(at.session_state["synced_material_consent"])
        self.assertFalse(at.session_state["synced_consent"])

        at.session_state["target_session"] = "another-session"
        at.run()
        self.assertFalse(at.session_state["synced_mail_event_consent"])
        self.assertNotEqual(at.session_state["current_mail_event_key"], key)

    def test_material_consent_is_independent_and_invalidated_by_resume_reconfirm(self):
        """材料生成授权独立于匹配授权，并绑定当前已确认画像版本。"""
        at = AppTest.from_string(SCRIPT, default_timeout=30)
        at.session_state["resume_record"] = make_record(make_confirmed_resume())
        at.run()
        material_key = at.session_state["current_material_key"]
        at.session_state[material_key] = True
        at.run()
        self.assertEqual(list(at.exception), [])
        self.assertTrue(at.session_state["synced_material_consent"])
        self.assertFalse(at.session_state["synced_consent"])

        # 重新确认简历：旧材料授权自动失效，键不再沿用旧版本。
        at.session_state["resume_record"] = make_record(
            make_confirmed_resume(
                datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
            )
        )
        at.run()
        self.assertFalse(at.session_state["synced_material_consent"])
        self.assertNotEqual(at.session_state["current_material_key"], material_key)


if __name__ == "__main__":
    unittest.main()
