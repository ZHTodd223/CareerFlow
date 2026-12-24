"""L5-B3 邮件事件与动态重规划工作流集成关键测试（合成数据，离线）。

覆盖：用户核对创建任务且重复不重复、冲突候选→模拟沟通→等待回复、等待期间新冲突
禁止登记旧方案并重规划、最终登记一次且日程页/已授权 Agent 读取同一最新仓储、
未确认/错误关联/旧版本回复不推进。使用现有工作流/测试替身，不调用真实模型/邮箱。
"""
from tests._test_env import TEST_TMP_ROOT
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from agent.react_agent import build_tools
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.models import ToolStatus
from career.agent_tools.session_state import ToolSessionStore
from career.mail import JobMailEvent, MailEventStatus, MailEventType, MailMessage
from career.mail.event_repository import SqliteMailEventRepository
from career.mail.models import MailboxKey
from career.mail.repository import SqliteMailRepository
from career.pages.planning import (
    PLANNING_REPLY_LINKS_KEY,
    PLANNING_RUNTIME_KEY,
    PLANNING_SELECTED_EVENT_KEY,
    PLANNING_TASK_LINKS_KEY,
    create_planning_task_from_event,
    get_planning_task_source,
    get_planning_workflow,
    planning_task_id_for_event,
    submit_recruiter_reply_from_event,
)
from career.schedule import ScheduleService
from career.schedule.models import ScheduleFlexibility, ScheduleItem, ScheduleKind, TimeRange
from career.schedule.repository import MemoryScheduleRepository
from career.pages.schedule import SCHEDULE_REPO_KEY
from career.workflows.planning_errors import PlanningRecruiterReplyRejectedError
from career.workflows.planning_state import (
    ConfirmationDecision,
    PlanningOutcome,
    PlanningStage,
    RecruiterReplyType,
    WaitingType,
)
from tests.test_mail_page import FakeMailSettings, button, field, synthetic_message, visible_text

BEIJING = timezone(timedelta(hours=8))
PLAN_PAGE_SCRIPT = (
    "import streamlit as st\n"
    "from career.pages.planning import render_planning_page\n"
    "render_planning_page()\n"
)


def dt(year, month, day, hour, minute=0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=BEIJING)


def make_event(
    *,
    event_id: str = "mail-event-interview-1",
    event_type: MailEventType = MailEventType.INTERVIEW,
    status: MailEventStatus = MailEventStatus.NEEDS_REVIEW,
    company: str = "青禾合成科技有限公司",
    position: str = "后端开发实习生",
    event_time: datetime | None = None,
    deadline: datetime | None = None,
    warnings: list[str] | None = None,
    mailbox: MailboxKey | None = None,
    source_message_id: str = "<synthetic-invite@example.invalid>",
) -> JobMailEvent:
    return JobMailEvent(
        event_id=event_id,
        mailbox=mailbox or MailboxKey(account_id="primary", mailbox="INBOX"),
        source_message_id=source_message_id,
        event_index=0,
        event_type=event_type,
        status=status,
        company=company,
        position=position,
        event_time=event_time,
        location="线上（腾讯会议）",
        deadline=deadline,
        evidence={
            "event_type": "面试邀请" if event_type is MailEventType.INTERVIEW else "笔试通知",
            "company": company,
            "position": position,
        },
        warnings=list(warnings if warnings is not None else ["缺少有效的活动时间，请人工核对"]),
        extracted_at=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
    )


def make_schedule(
    item_id: str,
    title: str,
    start: datetime,
    end: datetime,
    *,
    kind: ScheduleKind = ScheduleKind.OTHER,
    flexibility: ScheduleFlexibility = ScheduleFlexibility.FIXED,
) -> ScheduleItem:
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=flexibility,
        time_range=TimeRange(start=start, end=end),
        created_at=start,
        updated_at=start,
    )


def selectbox(at: AppTest, label: str):
    matches = [item for item in at.selectbox if item.label == label]
    if len(matches) != 1:
        raise AssertionError(
            f"未找到唯一下拉框 {label!r}；实际 {[x.label for x in at.selectbox]}"
        )
    return matches[0]


def checkbox_containing(at: AppTest, text: str):
    matches = [item for item in at.checkbox if text in item.label]
    if len(matches) != 1:
        raise AssertionError(
            f"未找到唯一复选框 {text!r}；实际 {[x.label for x in at.checkbox]}"
        )
    return matches[0]


def options_named(at: AppTest, label: str) -> list[str]:
    return list(selectbox(at, label).options)


class NoVectorsSettings:
    vectors_enabled = False


def invoke_tool(tool, *, session_id: str, **arguments):
    runtime = SimpleNamespace(
        config={"configurable": {SESSION_CONFIG_KEY: session_id}}
    )
    return tool.func(runtime=runtime, **arguments)


class MailPlanningIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.runtime_dir = TEST_TMP_ROOT
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=self.runtime_dir)
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "mail.db"

    def open_plan(self, event: JobMailEvent, repository=None) -> AppTest:
        at = AppTest.from_string(PLAN_PAGE_SCRIPT, default_timeout=30)
        if repository is not None:
            at.session_state[SCHEDULE_REPO_KEY] = repository
        at.session_state[PLANNING_SELECTED_EVENT_KEY] = event.model_dump(mode="json")
        at.run()
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        return at

    def fill_creation(self, at: AppTest, *, target_start: tuple[str, str], target_end: tuple[str, str], windows: list[tuple[tuple[str, str], tuple[str, str]]], title: str | None = None):
        if title is not None:
            field(at, "规划日程标题").set_value(title)
        field(at, "活动开始日期（YYYY-MM-DD）").set_value(target_start[0])
        field(at, "活动开始时间（HH:MM）").set_value(target_start[1])
        field(at, "活动结束日期（YYYY-MM-DD）").set_value(target_end[0])
        field(at, "活动结束时间（HH:MM）").set_value(target_end[1])
        count_input = [item for item in at.number_input if item.label == "候选窗口数量（1–3）"]
        self.assertEqual(len(count_input), 1)
        count_input[0].set_value(len(windows))
        at.run()
        for index, ((sd, stime), (ed, etime)) in enumerate(windows, start=1):
            field(at, f"候选窗口 {index} 开始日期（YYYY-MM-DD）").set_value(sd)
            field(at, f"候选窗口 {index} 开始时间（HH:MM）").set_value(stime)
            field(at, f"候选窗口 {index} 结束日期（YYYY-MM-DD）").set_value(ed)
            field(at, f"候选窗口 {index} 结束时间（HH:MM）").set_value(etime)

    def create_task_via_ui(self, event: JobMailEvent, *, repository=None, target_start=("2026-12-18", "14:00"), target_end=("2026-12-18", "15:00"), windows=None, title=None) -> AppTest:
        at = self.open_plan(event, repository=repository)
        if windows is None:
            windows = [(("2026-12-19", "09:00"), ("2026-12-19", "12:00"))]
        self.fill_creation(at, target_start=target_start, target_end=target_end, windows=windows, title=title)
        checkbox_containing(at, "我已逐条核对").check()
        button(at, "确认并创建规划任务").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        return at

    @staticmethod
    def runtime_and_run(at: AppTest, task_id: str):
        runtime = at.session_state[PLANNING_RUNTIME_KEY]
        workflow = runtime["workflow"]
        return runtime, workflow, workflow.inspect(task_id)

    def advance_conflict_task_to_waiting_reply(self, event: JobMailEvent):
        repository = MemoryScheduleRepository()
        ScheduleService(repository).create(
            make_schedule(
                "existing-class",
                "既有必修课程（不可移动）",
                dt(2026, 12, 18, 14, 30),
                dt(2026, 12, 18, 16, 0),
                kind=ScheduleKind.COURSE,
            )
        )
        at = self.create_task_via_ui(event, repository=repository)
        task_id = planning_task_id_for_event(event)
        _, workflow, run = self.runtime_and_run(at, task_id)
        self.assertIs(run.waiting_type, WaitingType.CANDIDATE_SELECTION)
        chosen = run.candidates[0]
        selectbox(at, "选择候选时段").set_value(chosen.candidate_id).run(timeout=30)
        button(at, "选择候选并进入模拟沟通确认").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        run = workflow.inspect(task_id)
        self.assertIs(run.waiting_type, WaitingType.COMMUNICATION_CONFIRMATION)
        button(at, "确认模拟沟通（不发送真实邮件）").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        run = workflow.inspect(task_id)
        self.assertIs(run.waiting_type, WaitingType.RECRUITER_REPLY)
        return at, repository, workflow, task_id, run

    def seed_reply_event(self, event: JobMailEvent) -> str:
        message = MailMessage(
            mailbox=event.mailbox,
            message_id=event.source_message_id,
            uid=7,
            uid_validity=1,
            subject="合成招聘方回复",
            sender="hr@qinghe-synthetic.example.invalid",
            received_at=event.extracted_at,
            body_text="合成招聘方回复正文。",
            is_read=True,
        )
        with SqliteMailEventRepository(self.db_path) as repository:
            repository.save_extraction(message, [event])
        return str(self.db_path)

    def test_0_mail_event_detail_entry_opens_planning_page(self):
        message = synthetic_message(
            1,
            "面试邀请 - 后端开发实习生",
            "青禾合成科技有限公司后端开发实习生面试邀请：2026年12月18日 14:00（北京时间）。",
        )
        event = make_event(event_time=dt(2026, 12, 18, 14, 0), source_message_id=message.message_id)
        with SqliteMailRepository(self.db_path) as repository:
            repository.commit_sync([message], None)
        with SqliteMailEventRepository(self.db_path) as repository:
            repository.save_extraction(message, [event])
        hash_script = (
            "import streamlit as st\n"
            "import app\n"
            "st.session_state.page_hashes = {p.title: p._script_hash for p in app.build_app_pages()}\n"
        )
        hashes_at = AppTest.from_string(hash_script, default_timeout=30).run()
        self.assertEqual(list(hashes_at.exception), [])
        hashes = hashes_at.session_state["page_hashes"]
        settings = FakeMailSettings(self.db_path, configured=False)
        app_path = str(Path(__file__).resolve().parents[1] / "app.py")
        with patch("career.pages.mail.MailSettings", side_effect=lambda: settings):
            at = AppTest.from_file(app_path, default_timeout=30)
            at._page_hash = hashes["邮件"]
            at.run()
            self.assertEqual(list(at.exception), [])
            self.assertEqual(list(at.error), [])
            entry = [b for b in at.button if b.label == "进入日程规划（核对并创建规划任务）"]
            self.assertEqual(len(entry), 1)
            self.assertFalse(entry[0].disabled)
            entry[0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])
        self.assertIn(PLANNING_SELECTED_EVENT_KEY, at.session_state)
        self.assertEqual(at.session_state[PLANNING_SELECTED_EVENT_KEY]["event_id"], event.event_id)
        self.assertEqual(at.session_state[PLANNING_SELECTED_EVENT_KEY]["mailbox"]["account_id"], "primary")
        planning_text = visible_text(at)
        self.assertIn("来源邮件事件核对", planning_text)
        self.assertIn("创建规划任务", planning_text)
        self.assertTrue(any("公司：青禾合成科技有限公司" in item.value for item in at.text))

    def test_1_user_confirmed_mail_event_creates_task_once(self):
        event = make_event(
            event_time=dt(2026, 12, 18, 14, 0),
            warnings=["岗位信息请人工核对"],
        )
        at = self.open_plan(event)
        text = visible_text(at)
        self.assertIn("青禾合成科技有限公司", text)
        self.assertIn("后端开发实习生", text)
        self.assertIn("面试邀请", text)
        self.assertIn("待人工核对", text)
        self.assertIn("岗位信息请人工核对", text)
        self.assertIn("原邮件证据", text)
        self.assertTrue(any("公司：青禾合成科技有限公司" in item.value for item in at.text))
        self.assertTrue(any("岗位：后端开发实习生" in item.value for item in at.text))
        create_button = button(at, "确认并创建规划任务")
        self.assertTrue(create_button.disabled)
        task_id = planning_task_id_for_event(event)
        initial_runtime = at.session_state[PLANNING_RUNTIME_KEY]
        self.assertIsNone(initial_runtime["source"].get_task(task_id))
        self.assertNotIn(PLANNING_TASK_LINKS_KEY, at.session_state)

        self.fill_creation(
            at,
            target_start=("2026-12-18", "14:00"),
            target_end=("2026-12-18", "15:00"),
            windows=[(("2026-12-19", "09:00"), ("2026-12-19", "12:00"))],
            title="合成后端面试规划",
        )
        self.assertTrue(button(at, "确认并创建规划任务").disabled)
        self.assertIsNone(at.session_state[PLANNING_RUNTIME_KEY]["source"].get_task(task_id))
        self.assertNotIn(PLANNING_TASK_LINKS_KEY, at.session_state)
        checkbox_containing(at, "我已逐条核对").check().run(timeout=30)
        self.assertFalse(button(at, "确认并创建规划任务").disabled)
        button(at, "确认并创建规划任务").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])

        runtime, workflow, run = self.runtime_and_run(at, task_id)
        source = runtime["source"]
        task = source.get_task(task_id)
        self.assertIsNotNone(task)
        self.assertEqual(task.target.title, "合成后端面试规划")
        self.assertEqual(task.target.time_range.start, dt(2026, 12, 18, 14, 0))
        self.assertEqual(task.target.time_range.end, dt(2026, 12, 18, 15, 0))
        self.assertEqual(task.candidate_windows[0].start, dt(2026, 12, 19, 9, 0))
        self.assertEqual(task.buffer_minutes, 0)
        links = at.session_state[PLANNING_TASK_LINKS_KEY]
        self.assertEqual(list(links), [task_id])
        self.assertEqual(links[task_id]["event_id"], event.event_id)
        self.assertEqual(links[task_id]["source_message_id"], event.source_message_id)
        self.assertEqual(links[task_id]["account_id"], "primary")
        self.assertEqual(links[task_id]["mailbox"], "INBOX")
        self.assertIs(run.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(run.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(run.plan_version, 1)
        self.assertEqual(run.replan_count, 0)

        # 普通 rerun：已有任务，表单不再次出现，任务/版本/关联均不重复。
        at.run()
        self.assertEqual(list(at.exception), [])
        create_buttons = [item for item in at.button if item.label == "确认并创建规划任务"]
        self.assertEqual(create_buttons, [])
        self.assertEqual(list(at.session_state[PLANNING_TASK_LINKS_KEY]), [task_id])
        runtime, workflow, again = self.runtime_and_run(at, task_id)
        self.assertEqual(again.plan_version, run.plan_version)
        self.assertEqual(again.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIsNotNone(runtime["source"].get_task(task_id))

    def test_2_conflict_generates_candidates_and_reaches_waiting_reply(self):
        event = make_event(event_time=dt(2026, 12, 18, 14, 0))
        at, repository, workflow, task_id, _ = self.advance_conflict_task_to_waiting_reply(event)
        runtime = at.session_state[PLANNING_RUNTIME_KEY]
        self.assertIs(runtime["repository"], repository)
        # 发生在冲突分析后的状态：候选选择 → 模拟沟通确认 → 等待招聘方回复。
        # 重新从头走一个任务只验证状态（此处 advance 返回 run 已是等待回复）。
        run = workflow.inspect(task_id)
        self.assertIs(run.decision_outcome.value, "candidates_found")
        self.assertGreaterEqual(run.replan_count, 0)
        self.assertIs(run.waiting_type, WaitingType.RECRUITER_REPLY)
        sim = run.simulated_communication
        self.assertIsNotNone(sim)
        self.assertTrue(sim.simulated)
        self.assertFalse(sim.real_email_sent)
        self.assertEqual(sim.communication_id, run.request.communication_id)
        self.assertIsNotNone(run.selected_candidate)
        self.assertEqual(sim.candidate.candidate_id, run.selected_candidate_id)
        self.assertEqual(len(repository.list_all()), 1)  # 只有既有课程，尚未登记目标日程

        # 展示当前冲突/保留日程/候选/模拟沟通文案。
        text = visible_text(at)
        self.assertIn("既有必修课程（不可移动）", text)
        self.assertIn("保留的既有日程", text)
        self.assertIn("模拟改期沟通", text)
        self.assertIn("未发送真实邮件", text)

    def test_3_new_conflict_during_wait_blocks_old_plan_and_replans(self):
        event = make_event(event_time=dt(2026, 12, 18, 14, 0))
        at, repository, workflow, task_id, waiting = self.advance_conflict_task_to_waiting_reply(event)
        candidate = waiting.simulated_communication.candidate

        # 等待期间新增与已选候选重叠的固定日程。
        ScheduleService(repository).create(
            make_schedule(
                "new-conflict-during-wait",
                "等待期间新增固定课程",
                candidate.start,
                candidate.end,
                kind=ScheduleKind.COURSE,
            )
        )
        self.assertEqual(len(repository.list_all()), 2)

        # 现有邮件事件：B2 类型为 reschedule，但人工核对后明确选择 ACCEPT；不按事件类型推断。
        reply_event = make_event(
            event_id="mail-event-reply-accept",
            event_type=MailEventType.RESCHEDULE,
            status=MailEventStatus.EXTRACTED,
            event_time=candidate.start,
            warnings=[],
            source_message_id="<synthetic-reply@example.invalid>",
        )
        self.seed_reply_event(reply_event)
        settings = FakeMailSettings(self.db_path, configured=True)
        with patch("career.pages.planning.MailSettings", side_effect=lambda: settings):
            at.run()  # 刷新等待类型，读取为招聘方回复事件选择器准备的本地事件
            self.assertEqual(list(at.exception), [])
            selectbox(at, "选择招聘方回复的邮件事件").set_value(reply_event.event_id).run(timeout=30)
            self.assertEqual(list(at.exception), [])
            # 未选择回复类型时不预填，不按 reschedule 类型自动推断。
            reply_type_box = selectbox(at, "人工确认的招聘方回复类型")
            self.assertIsNone(reply_type_box.value)
            reply_type_box.set_value(RecruiterReplyType.ACCEPT.value).run(timeout=30)
            checkbox_containing(at, "我已核对：所选邮件事件").check()
            button(at, "提交已核对的招聘方回复").click().run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertEqual(list(at.error), [])
        accepted = workflow.inspect(task_id)
        self.assertIs(accepted.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(accepted.plan_version, waiting.plan_version)
        self.assertEqual(accepted.registration_source, "recruiter_accepted")
        self.assertEqual(accepted.registration_slot.start, candidate.start)
        self.assertEqual(len(at.session_state[PLANNING_REPLY_LINKS_KEY]), 1)
        reply_link = at.session_state[PLANNING_REPLY_LINKS_KEY][0]
        self.assertEqual(reply_link["event_id"], reply_event.event_id)
        self.assertEqual(reply_link["event_type"], "reschedule")
        self.assertEqual(reply_link["reply_type"], "accept")
        self.assertEqual(reply_link["communication_id"], waiting.simulated_communication.communication_id)
        self.assertIn("simulated", accepted.simulated_communication.model_dump())
        self.assertFalse(accepted.simulated_communication.real_email_sent)
        # 回复接受后只是等待最终登记确认，旧方案尚未写入日程。
        self.assertIsNot(accepted.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(len(repository.list_all()), 2)
        self.assertIsNone(repository.get(f"planning-schedule:{task_id}"))

        # 最终确认时重新检查当前日程 → 新冲突禁止登记 → 自动重规划。
        button(at, "最终确认登记").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        replanned = workflow.inspect(task_id)
        self.assertEqual(replanned.replan_count, waiting.replan_count + 1)
        self.assertEqual(replanned.plan_version, waiting.plan_version + 1)
        self.assertIs(replanned.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertIsNot(replanned.outcome, PlanningOutcome.REGISTERED)
        self.assertFalse(replanned.schedule_written)
        self.assertIsNone(repository.get(f"planning-schedule:{task_id}"))
        self.assertEqual(len(repository.list_all()), 2)
        self.assertIn("重规划", visible_text(at))

    def test_4_final_registration_is_once_and_pages_and_agent_see_same_repository(self):
        event = make_event(event_time=dt(2026, 12, 18, 14, 0))
        repository = MemoryScheduleRepository()
        at = self.create_task_via_ui(event, repository=repository, title="合成面试最终登记")
        task_id = planning_task_id_for_event(event)
        _, workflow, run = self.runtime_and_run(at, task_id)
        self.assertIs(run.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(len(repository.list_all()), 0)
        button(at, "最终确认登记").click().run(timeout=30)
        self.assertEqual(list(at.exception), [])

        registered = workflow.inspect(task_id)
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(registered.schedule_written)
        self.assertEqual(registered.registered_item_id, f"planning-schedule:{task_id}")
        self.assertEqual(len(repository.list_all()), 1)
        item = repository.get(registered.registered_item_id)
        self.assertIsNotNone(item)
        self.assertEqual(item.title, "合成面试最终登记")
        self.assertEqual(item.time_range.start, dt(2026, 12, 18, 14, 0))
        self.assertEqual(item.time_range.end, dt(2026, 12, 18, 15, 0))
        # 同一终态再次确认不会重复登记。
        again = workflow.decide_registration(
            task_id,
            plan_version=registered.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(again.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(len(repository.list_all()), 1)

        # 日程页面读取同一共享仓储实例并展示刚登记的日程。
        schedule_at = AppTest.from_string(
            "from career.pages.schedule import render_schedule_page\n"
            "render_schedule_page()\n",
            default_timeout=30,
        )
        schedule_at.session_state[SCHEDULE_REPO_KEY] = repository
        schedule_at.run()
        self.assertEqual(list(schedule_at.exception), [])
        self.assertEqual(list(schedule_at.error), [])
        schedule_text = visible_text(schedule_at)
        self.assertIn("合成面试最终登记", schedule_text)
        self.assertIn("2026-12-18 14:00 +0800", schedule_text)

        # 已授权 Agent 日程工具用同一共享仓储看到最新占用：14–16 窗口只剩 15–16 空档。
        store = ToolSessionStore()
        state = store.for_session("l5b3-agent")
        state.grant_schedule_consent()
        with patch("agent.react_agent.settings", NoVectorsSettings()):
            tools = build_tools(
                object(), "local", session_store=store,
                schedule_service=ScheduleService(repository),
            )
        find_free = next(tool for tool in tools if tool.name == "find_free_slots")
        result = invoke_tool(
            find_free,
            session_id="l5b3-agent",
            window_start="2026-12-18T14:00:00+08:00",
            window_end="2026-12-18T16:00:00+08:00",
            duration_minutes=60,
            buffer_minutes=0,
        )
        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(len(result["data"]["slots"]), 1)
        self.assertEqual(result["data"]["slots"][0]["start"], "2026-12-18T15:00:00+08:00")
        self.assertEqual(result["data"]["slots"][0]["end"], "2026-12-18T16:00:00+08:00")
        self.assertEqual(len(repository.list_all()), 1)

    def test_5_unconfirmed_wrong_association_and_stale_reply_do_not_advance(self):
        event = make_event(event_time=dt(2026, 12, 18, 14, 0))
        repository = MemoryScheduleRepository()
        ScheduleService(repository).create(
            make_schedule(
                "existing-class", "既有必修课程（不可移动）",
                dt(2026, 12, 18, 14, 30), dt(2026, 12, 18, 16, 0),
                kind=ScheduleKind.COURSE,
            )
        )
        conflict_reply_event = make_event(
            event_id="mail-event-reply-valid-1",
            event_type=MailEventType.RESCHEDULE,
            status=MailEventStatus.EXTRACTED,
            event_time=dt(2026, 12, 19, 9, 0),
            warnings=[],
            source_message_id="<synthetic-reply-valid@example.invalid>",
        )
        wrong_mailbox_event = conflict_reply_event.model_copy(
            update={
                "event_id": "mail-event-reply-other-mailbox",
                "mailbox": MailboxKey(account_id="other", mailbox="INBOX"),
            }
        )
        runner = (
            "import streamlit as st\n"
            "from datetime import datetime, timedelta, timezone\n"
            "from career.mail import JobMailEvent\n"
            "from career.mail.models import MailboxKey\n"
            "from career.pages.planning import (\n"
            "    create_planning_task_from_event, get_planning_task_source, get_planning_workflow,\n"
            "    planning_task_id_for_event, submit_recruiter_reply_from_event, PLANNING_REPLY_LINKS_KEY,\n"
            ")\n"
            "from career.schedule.models import TimeRange\n"
            "from career.workflows.planning_state import ConfirmationDecision, RecruiterReplyType\n"
            "Beijing = timezone(timedelta(hours=8))\n"
            "event = JobMailEvent.model_validate(st.session_state['test_event'])\n"
            "reply_event = JobMailEvent.model_validate(st.session_state['test_reply_event'])\n"
            "wrong_event = JobMailEvent.model_validate(st.session_state['test_wrong_event'])\n"
            "errors = []\n"
            "def capture(label, call):\n"
            "    try:\n"
            "        call()\n"
            "    except Exception as exc:\n"
            "        errors.append((label, type(exc).__name__, str(exc)))\n"
            "    else:\n"
            "        errors.append((label, 'NO_ERROR', ''))\n"
            "kwargs = dict(title='校验任务', target_start=datetime(2026,12,18,14,0,tzinfo=Beijing), target_end=datetime(2026,12,18,15,0,tzinfo=Beijing), candidate_windows=[TimeRange(start=datetime(2026,12,19,9,0,tzinfo=Beijing), end=datetime(2026,12,19,12,0,tzinfo=Beijing))])\n"
            "capture('unconfirmed_create', lambda: create_planning_task_from_event(event, confirmed=False, **kwargs))\n"
            "self_source = get_planning_task_source()\n"
            "before_ids = [t for t in [planning_task_id_for_event(event)] if self_source.get_task(t) is not None]\n"
            "capture('unconfirmed_state', lambda: (_ for _ in ()).throw(AssertionError('no task')) if before_ids else None)\n"
            "task_id = create_planning_task_from_event(event, confirmed=True, **kwargs)\n"
            "workflow = get_planning_workflow()\n"
            "run = workflow.inspect(task_id)\n"
            "chosen = run.candidates[0].candidate_id\n"
            "run = workflow.choose_candidate(task_id, plan_version=run.plan_version, candidate_id=chosen)\n"
            "run = workflow.decide_communication(task_id, plan_version=run.plan_version, decision=ConfirmationDecision.APPROVED)\n"
            "comm = run.simulated_communication.communication_id\n"
            "capture('unconfirmed_reply', lambda: submit_recruiter_reply_from_event(reply_event, task_id=task_id, plan_version=run.plan_version, communication_id=comm, reply_type=RecruiterReplyType.ACCEPT, confirmed=False))\n"
            "capture('wrong_mailbox', lambda: submit_recruiter_reply_from_event(wrong_event, task_id=task_id, plan_version=run.plan_version, communication_id=comm, reply_type=RecruiterReplyType.ACCEPT, confirmed=True))\n"
            "capture('origin_event', lambda: submit_recruiter_reply_from_event(event, task_id=task_id, plan_version=run.plan_version, communication_id=comm, reply_type=RecruiterReplyType.ACCEPT, confirmed=True))\n"
            "capture('old_plan_version', lambda: submit_recruiter_reply_from_event(reply_event, task_id=task_id, plan_version=run.plan_version - 1, communication_id=comm, reply_type=RecruiterReplyType.ACCEPT, confirmed=True))\n"
            "capture('old_communication', lambda: submit_recruiter_reply_from_event(reply_event, task_id=task_id, plan_version=run.plan_version, communication_id=comm + '-old', reply_type=RecruiterReplyType.ACCEPT, confirmed=True))\n"
            "after = workflow.inspect(task_id)\n"
            "st.session_state['test_errors'] = errors\n"
            "st.session_state['test_after'] = after\n"
            "st.session_state['test_task_id'] = task_id\n"
            "st.session_state['test_reply_links'] = len(st.session_state.get(PLANNING_REPLY_LINKS_KEY, []))\n"
        )
        at = AppTest.from_string(runner, default_timeout=30)
        at.session_state[SCHEDULE_REPO_KEY] = repository
        at.session_state["test_event"] = event.model_dump(mode="json")
        at.session_state["test_reply_event"] = conflict_reply_event.model_dump(mode="json")
        at.session_state["test_wrong_event"] = wrong_mailbox_event.model_dump(mode="json")
        at.run()
        self.assertEqual(list(at.exception), [], str([x.value for x in at.exception]))
        errors = at.session_state["test_errors"]
        error_types = {label: (kind, message) for label, kind, message in errors}
        self.assertEqual(error_types["unconfirmed_create"][0], "ValueError")
        self.assertEqual(error_types["unconfirmed_state"][0], "NO_ERROR")
        self.assertEqual(error_types["unconfirmed_reply"][0], "ValueError")
        self.assertEqual(error_types["wrong_mailbox"][0], "PlanningRecruiterReplyRejectedError")
        self.assertEqual(error_types["origin_event"][0], "PlanningRecruiterReplyRejectedError")
        self.assertEqual(error_types["old_plan_version"][0], "PlanningRecruiterReplyRejectedError")
        self.assertEqual(error_types["old_communication"][0], "PlanningRecruiterReplyRejectedError")
        after = at.session_state["test_after"]
        self.assertIs(after.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(after.waiting_type, WaitingType.RECRUITER_REPLY)
        self.assertEqual(after.plan_version, 1)
        self.assertIsNotNone(after.simulated_communication)
        self.assertEqual(at.session_state["test_reply_links"], 0)
        task_id = at.session_state["test_task_id"]
        self.assertIsNone(repository.get(f"planning-schedule:{task_id}"))
        self.assertEqual(len(repository.list_all()), 1)

    def test_6_consumed_reply_event_cannot_be_reused_for_next_round(self):
        event = make_event(event_time=dt(2026, 12, 18, 14, 0))
        repository = MemoryScheduleRepository()
        ScheduleService(repository).create(
            make_schedule(
                "existing-class", "既有必修课程（不可移动）",
                dt(2026, 12, 18, 14, 30), dt(2026, 12, 18, 16, 0),
                kind=ScheduleKind.COURSE,
            )
        )
        reply_event = make_event(
            event_id="mail-event-reply-consumed",
            event_type=MailEventType.RESCHEDULE,
            status=MailEventStatus.EXTRACTED,
            event_time=dt(2026, 12, 19, 9, 0),
            warnings=[],
            source_message_id="<synthetic-reply-consumed@example.invalid>",
        )
        self.seed_reply_event(reply_event)
        settings = FakeMailSettings(self.db_path, configured=True)
        runner = (
            "import streamlit as st\n"
            "from datetime import datetime, timedelta, timezone\n"
            "from career.mail import JobMailEvent\n"
            "from career.pages.planning import (\n"
            "    create_planning_task_from_event, get_planning_workflow, planning_task_id_for_event,\n"
            "    submit_recruiter_reply_from_event, reply_confirmation_fingerprint, _load_reply_events, _task_link,\n"
            ")\n"
            "from career.schedule.models import TimeRange\n"
            "from career.workflows.planning_state import ConfirmationDecision, RecruiterReplyType\n"
            "from career.workflows.planning_errors import PlanningRecruiterReplyRejectedError\n"
            "Beijing = timezone(timedelta(hours=8))\n"
            "event = JobMailEvent.model_validate(st.session_state['test_event'])\n"
            "reply = JobMailEvent.model_validate(st.session_state['test_reply_event'])\n"
            "kwargs = dict(title='消费回归任务', target_start=datetime(2026,12,18,14,0,tzinfo=Beijing), target_end=datetime(2026,12,18,15,0,tzinfo=Beijing), candidate_windows=[TimeRange(start=datetime(2026,12,19,9,0,tzinfo=Beijing), end=datetime(2026,12,19,12,0,tzinfo=Beijing)), TimeRange(start=datetime(2026,12,20,9,0,tzinfo=Beijing), end=datetime(2026,12,20,12,0,tzinfo=Beijing))])\n"
            "task_id = create_planning_task_from_event(event, confirmed=True, **kwargs)\n"
            "workflow = get_planning_workflow()\n"
            "run = workflow.inspect(task_id)\n"
            "first_candidate = run.candidates[0].candidate_id\n"
            "run = workflow.choose_candidate(task_id, plan_version=run.plan_version, candidate_id=first_candidate)\n"
            "run = workflow.decide_communication(task_id, plan_version=run.plan_version, decision=ConfirmationDecision.APPROVED)\n"
            "sim = run.simulated_communication\n"
            "token = reply_confirmation_fingerprint(task_id=task_id, plan_version=run.plan_version, communication_id=sim.communication_id, event=reply, reply_type=RecruiterReplyType.REJECT, proposed_time=None)\n"
            "after_first = submit_recruiter_reply_from_event(reply, task_id=task_id, plan_version=run.plan_version, communication_id=sim.communication_id, reply_type=RecruiterReplyType.REJECT, confirmed=True, confirmation_token=token)\n"
            "st.session_state['test_after_first_stage'] = after_first.stage.value\n"
            "st.session_state['test_after_first_plan_version'] = after_first.plan_version\n"
            "st.session_state['test_reply_link_count_after_first'] = len(st.session_state.get('l5b3_planning_reply_links', []))\n"
            "next_run = workflow.inspect(task_id)\n"
            "second_candidate = next_run.candidates[0].candidate_id\n"
            "next_run = workflow.choose_candidate(task_id, plan_version=next_run.plan_version, candidate_id=second_candidate)\n"
            "next_run = workflow.decide_communication(task_id, plan_version=next_run.plan_version, decision=ConfirmationDecision.APPROVED)\n"
            "comm2 = next_run.simulated_communication.communication_id\n"
            "st.session_state['test_comm2'] = comm2\n"
            "loaded, load_error = _load_reply_events(_task_link(task_id))\n"
            "st.session_state['test_loaded_ids'] = [e.event_id for e in loaded]\n"
            "st.session_state['test_load_error'] = load_error\n"
            "token2 = reply_confirmation_fingerprint(task_id=task_id, plan_version=next_run.plan_version, communication_id=comm2, event=reply, reply_type=RecruiterReplyType.ACCEPT, proposed_time=None)\n"
            "errors = []\n"
            "try:\n"
            "    submit_recruiter_reply_from_event(reply, task_id=task_id, plan_version=next_run.plan_version, communication_id=comm2, reply_type=RecruiterReplyType.ACCEPT, confirmed=True, confirmation_token=token2)\n"
            "except PlanningRecruiterReplyRejectedError as exc:\n"
            "    errors.append((type(exc).__name__, str(exc)))\n"
            "else:\n"
            "    errors.append(('NO_ERROR', ''))\n"
            "st.session_state['test_errors_consumed'] = errors\n"
            "st.session_state['test_after_consumed_attempt'] = workflow.inspect(task_id)\n"
            "st.session_state['test_reply_link_count_after_second'] = len(st.session_state.get('l5b3_planning_reply_links', []))\n"
        )
        at = AppTest.from_string(runner, default_timeout=30)
        at.session_state[SCHEDULE_REPO_KEY] = repository
        at.session_state["test_event"] = event.model_dump(mode="json")
        at.session_state["test_reply_event"] = reply_event.model_dump(mode="json")
        with patch("career.pages.planning.MailSettings", side_effect=lambda: settings):
            at.run()
        self.assertEqual(list(at.exception), [], str([x.value for x in at.exception]))
        self.assertEqual(at.session_state["test_after_first_stage"], "awaiting_input")
        self.assertEqual(at.session_state["test_after_first_plan_version"], 2)
        self.assertEqual(at.session_state["test_reply_link_count_after_first"], 1)
        self.assertEqual(at.session_state["test_loaded_ids"], [])  # 页面过滤已消费旧回复事件
        self.assertIsNone(at.session_state["test_load_error"])
        errors = at.session_state["test_errors_consumed"]
        self.assertEqual([item[0] for item in errors], ["PlanningRecruiterReplyRejectedError"])
        self.assertIn("已消费", errors[0][1])
        after = at.session_state["test_after_consumed_attempt"]
        self.assertEqual(after.stage.value, "awaiting_input")
        self.assertEqual(after.waiting_type.value, "recruiter_reply")
        self.assertEqual(after.plan_version, 2)
        self.assertEqual(after.simulated_communication.communication_id, at.session_state["test_comm2"])
        self.assertEqual(at.session_state["test_reply_link_count_after_second"], 1)
        self.assertIsNone(repository.get(f"planning-schedule:{planning_task_id_for_event(event)}"))
        self.assertEqual(len(repository.list_all()), 1)

    def test_7_reply_confirmation_invalidated_when_content_changes(self):
        event = make_event(event_time=dt(2026, 12, 18, 14, 0))
        at, repository, workflow, task_id, waiting = self.advance_conflict_task_to_waiting_reply(event)
        reply_a = make_event(
            event_id="mail-event-reply-a",
            event_type=MailEventType.RESCHEDULE,
            status=MailEventStatus.EXTRACTED,
            event_time=dt(2026, 12, 19, 9, 0),
            warnings=[],
            source_message_id="<synthetic-reply-a@example.invalid>",
        )
        reply_b = make_event(
            event_id="mail-event-reply-b",
            event_type=MailEventType.CANCELLATION,
            status=MailEventStatus.EXTRACTED,
            event_time=dt(2026, 12, 20, 9, 0),
            warnings=[],
            source_message_id="<synthetic-reply-b@example.invalid>",
        )
        self.seed_reply_event(reply_a)
        self.seed_reply_event(reply_b)
        settings = FakeMailSettings(self.db_path, configured=True)
        confirm_text = "我已核对：所选邮件事件"
        submit_label = "提交已核对的招聘方回复"
        with patch("career.pages.planning.MailSettings", side_effect=lambda: settings):
            at.run()
            selectbox(at, "选择招聘方回复的邮件事件").set_value(reply_a.event_id).run(timeout=30)
            selectbox(at, "人工确认的招聘方回复类型").set_value("accept").run(timeout=30)
            checkbox_containing(at, confirm_text).check().run(timeout=30)
            self.assertTrue(checkbox_containing(at, confirm_text).value)
            self.assertFalse(button(at, submit_label).disabled)

            # 修改回复类型 → 旧确认失效、提交禁用
            selectbox(at, "人工确认的招聘方回复类型").set_value("reject").run(timeout=30)
            self.assertFalse(checkbox_containing(at, confirm_text).value)
            self.assertTrue(button(at, submit_label).disabled)

            # 重新确认后修改所选邮件事件 → 旧确认再次失效
            selectbox(at, "人工确认的招聘方回复类型").set_value("accept").run(timeout=30)
            checkbox_containing(at, confirm_text).check().run(timeout=30)
            self.assertFalse(button(at, submit_label).disabled)
            selectbox(at, "选择招聘方回复的邮件事件").set_value(reply_b.event_id).run(timeout=30)
            self.assertFalse(checkbox_containing(at, confirm_text).value)
            self.assertTrue(button(at, submit_label).disabled)

            # 重新确认提议新时段后修改新开始时间 → 旧确认再次失效
            selectbox(at, "人工确认的招聘方回复类型").set_value("propose_new_time").run(timeout=30)
            field(at, "提议新时段开始日期（YYYY-MM-DD）").set_value("2026-12-21")
            field(at, "提议新时段开始时间（HH:MM）").set_value("09:00")
            field(at, "提议新时段结束日期（YYYY-MM-DD）").set_value("2026-12-21")
            field(at, "提议新时段结束时间（HH:MM）").set_value("10:00")
            at.run(timeout=30)
            checkbox_containing(at, confirm_text).check().run(timeout=30)
            self.assertTrue(checkbox_containing(at, confirm_text).value)
            self.assertFalse(button(at, submit_label).disabled)
            field(at, "提议新时段开始时间（HH:MM）").set_value("10:30")
            at.run(timeout=30)
            self.assertFalse(checkbox_containing(at, confirm_text).value)
            self.assertTrue(button(at, submit_label).disabled)

        current = workflow.inspect(task_id)
        self.assertEqual(current.stage.value, "awaiting_input")
        self.assertEqual(current.waiting_type.value, "recruiter_reply")
        self.assertEqual(current.plan_version, waiting.plan_version)
        self.assertEqual(current.simulated_communication.communication_id, waiting.simulated_communication.communication_id)
        self.assertEqual(
            at.session_state.filtered_state.get(PLANNING_REPLY_LINKS_KEY, []), []
        )
        self.assertIsNone(repository.get(f"planning-schedule:{task_id}"))

        # 内容指纹对任务/版本/沟通记录/事件/回复类型/新时段都不同。
        from career.pages.planning import reply_confirmation_fingerprint
        base = dict(
            task_id=task_id, plan_version=waiting.plan_version,
            communication_id=waiting.simulated_communication.communication_id,
        )
        token_accept_a = reply_confirmation_fingerprint(event=reply_a, reply_type="accept", **base)
        token_reject_a = reply_confirmation_fingerprint(event=reply_a, reply_type="reject", **base)
        token_accept_b = reply_confirmation_fingerprint(event=reply_b, reply_type="accept", **base)
        self.assertNotEqual(token_accept_a, token_reject_a)
        self.assertNotEqual(token_accept_a, token_accept_b)
        self.assertNotEqual(
            reply_confirmation_fingerprint(event=reply_a, reply_type="accept", proposed_time=None, **base),
            reply_confirmation_fingerprint(
                event=reply_a,
                reply_type="accept",
                proposed_time=TimeRange(start=dt(2026, 12, 21, 9, 0), end=dt(2026, 12, 21, 10, 0)),
                **base,
            ),
        )


if __name__ == "__main__":
    unittest.main()
