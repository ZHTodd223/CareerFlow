"""L3-B4 投递记录只读 Agent 工具的关键离线测试。

仅覆盖关键链路：授权后查询真实共享服务/筛选分页/最小字段、未授权不调用服务、
未注入/参数非法/存储不可用、投递页面新增并推进后 Agent 读到同一份最新数据、
聊天侧边栏独立授权同步与对话隔离。使用内存仓储、合成数据与 Fake 模型，不联网。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from streamlit.testing.v1 import AppTest

from agent.react_agent import ReactAgent
from career.agent_tools.application_tools import (
    APPLICATION_STATUS_LABELS,
    DEFAULT_APPLICATION_LIMIT,
    MAX_APPLICATION_LIMIT,
    make_list_applications_tool,
)
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.models import ToolReason, ToolStatus
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
from career.business_state import BUSINESS_SERVICES_KEY
from career.db import (
    MemoryApplicationRepository,
    MemoryDatabase,
    RepositoryError,
    RepositoryUnavailableError,
)
from career.db.models import ApplicationStatus
from career.db.service import ApplicationService
from career.jobs.models import Job, RecruitType
from tests._test_env import mark_submitted_for_test
from tests.test_materials_page import (
    button,
    make_job as make_page_job,
    make_resume,
    make_resume_record,
    make_search_state,
    visible_text,
)

NOW = datetime(2026, 12, 18, 4, 0, 0, tzinfo=timezone.utc)
SESSION_ID = "app-tool-session"


class Clock:
    def __init__(self) -> None:
        self.current = NOW

    def __call__(self) -> datetime:
        value = self.current
        self.current = value + timedelta(minutes=1)
        return value


def make_job(
    source_job_id: str,
    *,
    title: str = "后端开发实习生",
    company: str = "青禾合成科技有限公司",
) -> Job:
    return Job(
        source="job_radar",
        source_job_id=source_job_id,
        title=title,
        company=company,
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="合成 JD 正文，不应出现在投递工具摘要中。",
        requirements="合成任职要求，不应出现在摘要中。",
    )


def runtime_for(session_id: str = SESSION_ID):
    return SimpleNamespace(
        config={"configurable": {SESSION_CONFIG_KEY: session_id}}
    )


def invoke_tool(tool, *, session_id: str = SESSION_ID, **arguments):
    return tool.func(runtime=runtime_for(session_id), **arguments)


class RecordingApplicationService(ApplicationService):
    """记录 list_by_user 调用参数的薄包装，验证固定 local 范围与分页透传。"""

    def __init__(self, repository, *, clock=None):
        super().__init__(repository, clock=clock)
        self.list_calls: list[dict] = []

    def list_by_user(self, **kwargs):
        self.list_calls.append(dict(kwargs))
        return super().list_by_user(**kwargs)


class FailingApplicationService:
    def __init__(self, error: Exception):
        self.error = error
        self.calls = 0

    def list_by_user(self, **kwargs):
        self.calls += 1
        raise self.error


class ApplicationToolTests(TestCase):
    def setUp(self) -> None:
        self.store = ToolSessionStore()
        self.addCleanup(self.store.clear)
        self.state = self.store.for_session(SESSION_ID)
        self.state.grant_application_consent()
        self.database = MemoryDatabase()
        self.service = RecordingApplicationService(
            MemoryApplicationRepository(self.database), clock=Clock()
        )

    def test_authorized_query_filters_pagination_and_minimal_fields(self):
        job_a = make_job("app-tool-a", title="合成岗位甲", company="青禾合成甲公司")
        job_b = make_job("app-tool-b", title="合成岗位乙", company="青禾合成乙公司")
        job_c = make_job("app-tool-c", title="合成岗位丙", company="青禾合成丙公司")
        applied_a = self.service.create(
            job_a, note="私密备注-不应返回", resume_confirmed_at=NOW
        )
        mark_submitted_for_test(
            self.service,
            applied_a.application_id,
            reason="本地模拟提交",
            occurred_at=NOW + timedelta(seconds=30),
        )
        applied_b = self.service.create(job_b, note="备注乙")
        mark_submitted_for_test(
            self.service,
            applied_b.application_id,
            occurred_at=NOW + timedelta(minutes=1, seconds=30),
        )
        applied_b = self.service.transition(
            applied_b.application_id, ApplicationStatus.INTERVIEWING
        )
        applied_c = self.service.create(job_c, note="备注丙")

        career = build_career_tools(
            session_store=self.store, application_service=self.service
        )
        self.assertIs(career.application_service, self.service)
        tool = next(item for item in career.tools if item.name == "list_applications")

        result = invoke_tool(tool)
        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(
            [item["application_id"] for item in result["data"]["applications"]],
            [
                applied_c.application_id,
                applied_b.application_id,
                applied_a.application_id,
            ],
        )
        self.assertEqual(result["data"]["returned_count"], 3)
        self.assertEqual(result["data"]["limit"], DEFAULT_APPLICATION_LIMIT)
        self.assertEqual(result["data"]["offset"], 0)
        self.assertEqual(result["data"]["record_scope"], "local_simulated")
        self.assertEqual(self.service.list_calls[-1], {
            "user_id": "local",
            "status": None,
            "limit": DEFAULT_APPLICATION_LIMIT,
            "offset": 0,
        })

        first = result["data"]["applications"][0]
        self.assertEqual(
            set(first),
            {
                "application_id",
                "job_identity",
                "job_title",
                "company",
                "cities",
                "status",
                "status_label",
                "created_at",
                "updated_at",
            },
        )
        self.assertEqual(first["application_id"], applied_c.application_id)
        self.assertEqual(first["job_identity"], "job_radar:app-tool-c")
        self.assertEqual(first["job_title"], "合成岗位丙")
        self.assertEqual(first["company"], "青禾合成丙公司")
        self.assertEqual(first["cities"], ["杭州"])
        self.assertEqual(first["status"], "draft")
        self.assertEqual(first["status_label"], APPLICATION_STATUS_LABELS[ApplicationStatus.DRAFT])
        self.assertEqual(first["created_at"], applied_c.created_at.isoformat())
        self.assertEqual(first["updated_at"], applied_c.updated_at.isoformat())
        self.assertNotIn("私密备注-不应返回", str(result))
        self.assertNotIn("合成 JD 正文", str(result))
        self.assertNotIn("合成任职要求", str(result))
        for forbidden in (
            "note",
            "resume_confirmed_at",
            "user_id",
            "source",
            "source_url",
            "draft",
            "confirmed",
            "description",
            "requirements",
        ):
            self.assertNotIn(forbidden, first)
        self.assertIn("本地业务记录", result["summary"])
        self.assertIn("不代表系统已向招聘平台真实投递", result["summary"])

        submitted = invoke_tool(tool, status="submitted")
        self.assertEqual(submitted["status"], ToolStatus.OK.value)
        self.assertEqual(
            [item["application_id"] for item in submitted["data"]["applications"]],
            [applied_a.application_id],
        )
        self.assertEqual(submitted["data"]["applications"][0]["status"], "submitted")
        self.assertEqual(
            submitted["data"]["applications"][0]["status_label"],
            "已提交（本地模拟）",
        )
        self.assertIs(self.service.list_calls[-1]["status"], ApplicationStatus.SUBMITTED)

        page = invoke_tool(tool, limit=1, offset=1)
        self.assertEqual(page["status"], ToolStatus.OK.value)
        self.assertEqual(
            [item["application_id"] for item in page["data"]["applications"]],
            [applied_b.application_id],
        )
        self.assertEqual(page["data"]["limit"], 1)
        self.assertEqual(page["data"]["offset"], 1)
        self.assertEqual(
            self.service.list_calls[-1],
            {
                "user_id": "local",
                "status": None,
                "limit": 1,
                "offset": 1,
            },
        )

        empty = invoke_tool(tool, offset=10)
        self.assertEqual(empty["status"], ToolStatus.EMPTY.value)
        self.assertEqual(empty["data"]["applications"], [])
        self.assertEqual(empty["data"]["returned_count"], 0)
        self.assertIn("empty", empty["summary"])

    def test_unauthorized_does_not_call_service_or_leak_data(self):
        applied = self.service.create(
            make_job(
                "app-tool-secret",
                title="不应泄露的合成岗位",
                company="不应泄露的合成公司",
            ),
            note="不应泄露的私密备注",
        )
        self.state.revoke_application_consent()
        # 其它授权不能替代投递记录授权。
        self.state.grant_schedule_consent()
        self.state.grant_mail_event_consent()
        self.state.confirmed_resume = make_resume()
        self.state.grant_consent()
        self.state.grant_material_consent()
        self.assertFalse(self.state.application_consent_for_external_model)
        tool = make_list_applications_tool(self.service, store=self.store)

        denied = invoke_tool(tool)
        self.assertEqual(denied["status"], ToolStatus.DENIED.value)
        self.assertEqual(denied["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})
        self.assertEqual(self.service.list_calls, [])
        self.assertNotIn("applications", denied["data"])
        for secret in ("不应泄露的合成岗位", "不应泄露的合成公司", "不应泄露的私密备注", applied.application_id):
            self.assertNotIn(secret, str(denied))

        # 另一个对话同样默认未授权；不能继承 SESSION_ID 的授权。
        other = invoke_tool(tool, session_id="other-chat")
        self.assertEqual(other["status"], ToolStatus.DENIED.value)
        self.assertEqual(self.service.list_calls, [])

        # 只通过可信状态授权后即可查询；撤销后立即拒绝且不再调用服务。
        self.state.grant_application_consent()
        allowed = invoke_tool(tool)
        self.assertEqual(allowed["status"], ToolStatus.OK.value)
        self.assertEqual(len(self.service.list_calls), 1)
        self.assertEqual(len(allowed["data"]["applications"]), 1)
        self.state.revoke_application_consent()
        again_denied = invoke_tool(tool)
        self.assertEqual(again_denied["status"], ToolStatus.DENIED.value)
        self.assertEqual(len(self.service.list_calls), 1)

    def test_not_injected_invalid_arguments_and_storage_unavailable_are_distinct(self):
        tool_none = make_list_applications_tool(None, store=self.store)
        missing_service = invoke_tool(tool_none)
        self.assertEqual(missing_service["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(
            missing_service["data"]["reason"],
            ToolReason.APPLICATION_SERVICE_UNAVAILABLE.value,
        )
        self.assertNotIn("applications", missing_service["data"])

        tool = make_list_applications_tool(self.service, store=self.store)
        no_context = tool.func()
        self.assertEqual(no_context["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(
            no_context["data"]["reason"], ToolReason.NO_SESSION_CONTEXT.value
        )
        self.assertEqual(self.service.list_calls, [])

        invalid_calls = [
            {"status": "not-a-status"},
            {"status": 123},
            {"limit": 0},
            {"limit": MAX_APPLICATION_LIMIT + 1},
            {"limit": True},
            {"limit": "20"},
            {"offset": -1},
            {"offset": True},
            {"offset": "0"},
        ]
        for arguments in invalid_calls:
            with self.subTest(arguments=arguments):
                result = invoke_tool(tool, **arguments)
                self.assertEqual(result["status"], ToolStatus.FAILED.value)
                self.assertEqual(
                    result["data"]["reason"], ToolReason.INVALID_ARGUMENT.value
                )
                self.assertNotIn("applications", result["data"])
        self.assertEqual(self.service.list_calls, [])

        failing = FailingApplicationService(
            RepositoryUnavailableError("无法连接 MySQL；请检查配置")
        )
        failing_tool = make_list_applications_tool(failing, store=self.store)
        unavailable = invoke_tool(failing_tool)
        self.assertEqual(unavailable["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(
            unavailable["data"]["reason"],
            ToolReason.APPLICATION_STORE_UNAVAILABLE.value,
        )
        self.assertEqual(failing.calls, 1)
        self.assertNotIn("applications", unavailable["data"])
        self.assertIn("不代表没有投递记录", unavailable["message"])

        # 其它通用服务异常仍映射为 failed + service_error。
        broken_tool = make_list_applications_tool(
            FailingApplicationService(RuntimeError("合成服务错误")), store=self.store
        )
        broken = invoke_tool(broken_tool)
        self.assertEqual(broken["status"], ToolStatus.FAILED.value)
        self.assertEqual(broken["data"]["reason"], ToolReason.SERVICE_ERROR.value)

    def test_application_page_new_record_is_seen_by_agent_and_consent_is_per_chat(self):
        page_script = (
            "import streamlit as st\n"
            "from tests.test_materials_page import make_job, make_resume, make_resume_record, make_search_state\n"
            "from career.business_state import BUSINESS_SERVICES_KEY, get_business_services\n"
            "if not st.session_state.get('_l3b4_scene'):\n"
            "    st.session_state['resume_record'] = make_resume_record(make_resume())\n"
            "    st.session_state['job_search_state'] = make_search_state([make_job('app-tool-page-job')])\n"
            "    st.session_state['_l3b4_scene'] = True\n"
            "services = get_business_services()\n"
            "st.session_state['_l3b4_services'] = services\n"
            "from career.application_page import render_application_page\n"
            "render_application_page()\n"
        )
        at = AppTest.from_string(page_script, default_timeout=30).run()
        self.assertEqual(list(at.exception), [])
        self.assertIn("没有符合条件的投递记录", visible_text(at))
        services = at.session_state[BUSINESS_SERVICES_KEY]
        self.assertIs(at.session_state["_l3b4_services"], services)

        button(at, "创建投递记录（本地模拟）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        records = services.applications.list_by_user()
        self.assertEqual(len(records), 1)
        created = records[0]
        self.assertEqual(created.job.identity, "job_radar:app-tool-page-job")
        self.assertEqual(created.status, ApplicationStatus.DRAFT)

        tool = make_list_applications_tool(services.applications, store=self.store)
        chat_a = self.store.for_session("chat-a")
        chat_a.grant_application_consent()
        first = invoke_tool(tool, session_id="chat-a")
        self.assertEqual(first["status"], ToolStatus.OK.value)
        self.assertEqual(
            [item["application_id"] for item in first["data"]["applications"]],
            [created.application_id],
        )

        # 投递页推进仍允许的直接状态（draft → cancelled）后，Agent 读取同一份最新状态。
        # draft → submitted 已由 L4-C 正式审批替代，不能从普通按钮直接推进。
        self.assertFalse(any(item.label == "推进到已提交（本地模拟）" for item in at.button))
        button(at, "推进到已取消").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertEqual(
            services.applications.get(created.application_id).status,
            ApplicationStatus.CANCELLED,
        )
        latest = invoke_tool(tool, session_id="chat-a")
        self.assertEqual(latest["status"], ToolStatus.OK.value)
        self.assertEqual(latest["data"]["applications"][0]["status"], "cancelled")
        self.assertEqual(
            latest["data"]["applications"][0]["status_label"], "已取消"
        )

        # 另一个对话没有该授权：即使服务存在且有一条记录也拒绝，不返回投递数据。
        other = invoke_tool(tool, session_id="chat-b")
        self.assertEqual(other["status"], ToolStatus.DENIED.value)
        self.assertNotIn(created.application_id, str(other))
        self.assertNotIn("applications", other["data"])
        still_allowed = invoke_tool(tool, session_id="chat-a")
        self.assertEqual(still_allowed["status"], ToolStatus.OK.value)

    def test_app_sidebar_consent_sync_is_independent_and_chat_page_wires_shared_service(self):
        sync_script = (
            "import streamlit as st\n"
            "from app import _application_consent_key, _render_tool_sidebar, _sync_tool_context\n"
            "from agent.react_agent import ReactAgent\n"
            "from career.agent_tools.session_state import ToolSessionStore\n"
            "store = ToolSessionStore()\n"
            "agent = object.__new__(ReactAgent)\n"
            "agent.session_store = store\n"
            "session = st.session_state.get('target_session', 'chat-a')\n"
            "_render_tool_sidebar(agent, session)\n"
            "state = store.for_session(session)\n"
            "st.session_state.current_application_key = _application_consent_key(session)\n"
            "_sync_tool_context(agent, session)\n"
            "st.session_state.synced_application_consent = state.application_consent_for_external_model\n"
            "st.session_state.synced_resume_consent = state.consent_for_external_model\n"
            "st.session_state.synced_material_consent = state.material_consent_for_external_model\n"
            "st.session_state.synced_schedule_consent = state.schedule_consent_for_external_model\n"
            "st.session_state.synced_mail_event_consent = state.mail_event_consent_for_external_model\n"
        )
        at = AppTest.from_string(sync_script, default_timeout=30).run()
        self.assertEqual(list(at.exception), [])
        labels = [item.label for item in at.checkbox]
        application_labels = {label for label in labels if "投递记录" in label}
        self.assertEqual(len(application_labels), 1, labels)
        self.assertFalse(at.session_state["synced_application_consent"])
        key_a = at.session_state["current_application_key"]
        at.session_state[key_a] = True
        at.run()
        self.assertEqual(list(at.exception), [])
        self.assertTrue(at.session_state["synced_application_consent"])
        self.assertFalse(at.session_state["synced_resume_consent"])
        self.assertFalse(at.session_state["synced_material_consent"])
        self.assertFalse(at.session_state["synced_schedule_consent"])
        self.assertFalse(at.session_state["synced_mail_event_consent"])

        at.session_state["target_session"] = "chat-b"
        at.run()
        self.assertEqual(list(at.exception), [])
        self.assertFalse(at.session_state["synced_application_consent"])
        key_b = at.session_state["current_application_key"]
        self.assertNotEqual(key_a, key_b)

        # app.py 聊天页从 I2 的共享业务服务取 ApplicationService（不是为 Agent 新建库）。
        script = Path("app.py").read_text(encoding="utf-8")
        self.assertIn("from career.business_state import get_business_services", script)
        self.assertIn("application_service=business_services.applications", script)


if __name__ == "__main__":
    unittest.main()
