"""L3-B1 日程只读 Agent 工具的离线关键场景测试。

全部使用合成日程与内存 ``ScheduleService``；不联网、不调用模型。
只覆盖：正常冲突查询、正常空档查询、未授权拒绝、服务不可用、非法时间参数。
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.models import ToolReason, ToolStatus
from career.agent_tools.registry import build_career_tools
from career.agent_tools.schedule_tools import (
    MAX_FREE_SLOT_LIMIT,
    make_check_schedule_conflicts_tool,
    make_find_free_slots_tool,
)
from career.agent_tools.session_state import ToolSessionStore
from career.schedule import ScheduleItem, TimeRange
from career.schedule.models import ScheduleFlexibility, ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

BEIJING = timezone(timedelta(hours=8))
SESSION_ID = "synthetic-schedule-session"
CREATED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING)
CHECKED_AT = datetime(2026, 12, 15, 9, 0, tzinfo=BEIJING)
DAY = 16


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def iso(day: int, hour: int, minute: int = 0) -> str:
    return at(day, hour, minute).isoformat()


def make_item(item_id: str, title: str, kind: ScheduleKind, start: datetime, end: datetime) -> ScheduleItem:
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=ScheduleFlexibility.FIXED,
        time_range=TimeRange(start=start, end=end),
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


def seeded_service() -> ScheduleService:
    """合成日程：09–10 课程、10:10–11:00 笔试（间隔 10 分钟，缓冲 15 分钟时不足）。"""
    repository = MemoryScheduleRepository()
    service = ScheduleService(repository, clock=lambda: CHECKED_AT)
    service.create(
        make_item(
            "synthetic-course-db", "数据库系统（必修课）", ScheduleKind.COURSE,
            at(DAY, 9), at(DAY, 10),
        )
    )
    service.create(
        make_item(
            "synthetic-exam-a", "A 公司线上笔试", ScheduleKind.EXAM,
            at(DAY, 10, 10), at(DAY, 11),
        )
    )
    return service


class ForbiddenScheduleService:
    """被调用就失败的替身，用来确认未授权/非法参数时完全没有读日程。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def check_conflicts(self, *args, **kwargs):
        self.calls.append("check_conflicts")
        raise AssertionError("未授权或参数非法时不应调用 ScheduleService")

    def find_free(self, *args, **kwargs):
        self.calls.append("find_free")
        raise AssertionError("未授权或参数非法时不应调用 ScheduleService")


class ScheduleToolTestBase(unittest.TestCase):
    def setUp(self):
        self.store = ToolSessionStore()
        self.state = self.store.for_session(SESSION_ID)
        self.state.grant_schedule_consent()
        self.addCleanup(self.store.clear)

    @staticmethod
    def runtime(session_id: str = SESSION_ID):
        return SimpleNamespace(
            config={"configurable": {SESSION_CONFIG_KEY: session_id}}
        )

    def invoke(self, tool, arguments: dict, *, session_id: str = SESSION_ID) -> dict:
        return tool.func(runtime=self.runtime(session_id), **arguments)


class ScheduleConflictToolTests(ScheduleToolTestBase):
    def setUp(self):
        super().setUp()
        self.service = seeded_service()
        self.career = build_career_tools(
            session_store=self.store, schedule_service=self.service
        )
        self.assertIs(self.career.schedule_service, self.service)
        self.tool = next(
            tool for tool in self.career.tools if tool.name == "check_schedule_conflicts"
        )

    def test_check_schedule_conflicts_reports_structured_conflict_and_empty(self):
        result = self.invoke(
            self.tool,
            {
                "window_start": iso(DAY, 9),
                "window_end": iso(DAY, 11),
                "buffer_minutes": 15,
            },
        )
        self.assertEqual(result["status"], ToolStatus.OK.value)
        data = result["data"]
        self.assertTrue(data["has_conflict"])
        self.assertEqual(data["conflict_count"], 1)
        self.assertEqual(data["buffer_minutes"], 15)
        self.assertEqual(data["window"], {"start": iso(DAY, 9), "end": iso(DAY, 11)})
        self.assertEqual(data["checked_at"], CHECKED_AT.isoformat())
        conflict = data["conflicts"][0]
        self.assertEqual(conflict["kind"], "buffer_violation")
        self.assertEqual(conflict["first_item_id"], "synthetic-course-db")
        self.assertEqual(conflict["second_item_id"], "synthetic-exam-a")
        self.assertEqual(conflict["gap_seconds"], 600)
        self.assertEqual(conflict["required_buffer_seconds"], 900)
        self.assertEqual(conflict["buffer_shortfall_seconds"], 300)
        # 只返回最小事实，不返回标题/备注等完整日程内容。
        for forbidden in ("title", "note", "location"):
            self.assertNotIn(forbidden, conflict)
            self.assertNotIn(forbidden, data)

        empty = self.invoke(
            self.tool,
            {
                "window_start": iso(DAY, 12),
                "window_end": iso(DAY, 14),
                "buffer_minutes": 15,
            },
        )
        self.assertEqual(empty["status"], ToolStatus.EMPTY.value)
        self.assertFalse(empty["data"]["has_conflict"])
        self.assertEqual(empty["data"]["conflicts"], [])
        self.assertIn("未发现已有日程之间的冲突", empty["summary"])

    def test_tool_schema_has_no_consent_or_runtime_parameters(self):
        self.assertNotIn("consented", self.tool.args)
        self.assertNotIn("consent", str(self.tool.args))
        self.assertNotIn("runtime", self.tool.args)


class ScheduleFreeSlotsToolTests(ScheduleToolTestBase):
    def setUp(self):
        super().setUp()
        self.service = seeded_service()
        self.tool = make_find_free_slots_tool(self.service, store=self.store)

    def test_find_free_slots_returns_full_free_intervals_not_trimmed(self):
        expected = self.service.find_free(
            TimeRange(start=at(DAY, 8), end=at(DAY, 14)),
            min_minutes=45,
            buffer_minutes=15,
        )
        self.assertEqual(len(expected), 2)
        result = self.invoke(
            self.tool,
            {
                "window_start": iso(DAY, 8),
                "window_end": iso(DAY, 14),
                "duration_minutes": 45,
                "buffer_minutes": 15,
            },
        )
        self.assertEqual(result["status"], ToolStatus.OK.value)
        data = result["data"]
        self.assertEqual(data["slot_count"], 2)
        self.assertEqual(data["returned_count"], 2)
        self.assertFalse(data["truncated"])
        self.assertEqual(
            data["slots"],
            [
                {
                    "start": slot.start.isoformat(),
                    "end": slot.end.isoformat(),
                    "duration_seconds": slot.duration_seconds,
                }
                for slot in expected
            ],
        )
        # 第二个空档实际 165 分钟，远大于目标 45 分钟：工具按完整空闲区间返回，不做裁剪。
        self.assertEqual(data["slots"][1]["duration_seconds"], 165 * 60)
        self.assertGreater(data["slots"][1]["duration_seconds"], 45 * 60)

        limited = self.invoke(
            self.tool,
            {
                "window_start": iso(DAY, 8),
                "window_end": iso(DAY, 14),
                "duration_minutes": 45,
                "buffer_minutes": 15,
                "limit": 1,
            },
        )
        self.assertEqual(limited["status"], ToolStatus.OK.value)
        self.assertEqual(limited["data"]["slot_count"], 2)
        self.assertEqual(limited["data"]["returned_count"], 1)
        self.assertTrue(limited["data"]["truncated"])

        no_slot = self.invoke(
            self.tool,
            {
                "window_start": iso(DAY, 8),
                "window_end": iso(DAY, 11),
                "duration_minutes": 120,
                "buffer_minutes": 15,
            },
        )
        self.assertEqual(no_slot["status"], ToolStatus.EMPTY.value)
        self.assertEqual(no_slot["data"]["slot_count"], 0)
        self.assertEqual(no_slot["data"]["slots"], [])


class ScheduleToolAuthorizationTests(ScheduleToolTestBase):
    def setUp(self):
        super().setUp()
        self.state.revoke_schedule_consent()
        self.forbidden = ForbiddenScheduleService()
        self.check_tool = make_check_schedule_conflicts_tool(
            self.forbidden, store=self.store
        )
        self.free_tool = make_find_free_slots_tool(self.forbidden, store=self.store)

    def _check_args(self) -> dict:
        return {"window_start": iso(DAY, 9), "window_end": iso(DAY, 11), "buffer_minutes": 15}

    def _free_args(self) -> dict:
        return {"window_start": iso(DAY, 8), "window_end": iso(DAY, 14), "duration_minutes": 45}

    def test_unauthorized_denies_both_tools_without_reading_schedule(self):
        # 即使简历画像授权为真，也不能代替独立的日程数据授权。
        self.state.confirmed_resume = ConfirmedResume(
            profile=ResumeProfile(name=EvidenceFact(value="合成用户", evidence="合成用户")),
            preferences=JobPreferences(),
            confirmed_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
        )
        self.state.grant_consent()
        self.assertTrue(self.state.consent_for_external_model)
        self.assertFalse(self.state.schedule_consent_for_external_model)

        for tool, arguments in (
            (self.check_tool, self._check_args()),
            (self.free_tool, self._free_args()),
        ):
            with self.subTest(tool=tool.name):
                result = self.invoke(tool, arguments)
                self.assertEqual(result["status"], ToolStatus.DENIED.value)
                self.assertEqual(result["data"]["reason"], ToolReason.CONSENT_REQUIRED.value)
                self.assertEqual(result["data"], {"reason": ToolReason.CONSENT_REQUIRED.value})
        self.assertEqual(self.forbidden.calls, [])

        # 两个授权互相独立：撤销简历授权不改变日程授权。
        self.state.grant_schedule_consent()
        self.state.revoke_consent()
        self.assertFalse(self.state.consent_for_external_model)
        self.assertTrue(self.state.schedule_consent_for_external_model)

    def test_missing_schedule_service_is_unavailable_not_an_empty_calendar(self):
        self.state.grant_schedule_consent()
        career = build_career_tools(session_store=self.store)
        self.assertIsNone(career.schedule_service)
        tools = {tool.name: tool for tool in career.tools}
        self.assertIn("search_jobs", tools)
        self.assertIn("match_jobs", tools)
        self.assertIn("explain_job_match", tools)

        for name, arguments in (
            ("check_schedule_conflicts", self._check_args()),
            ("find_free_slots", self._free_args()),
        ):
            with self.subTest(tool=name):
                result = self.invoke(tools[name], arguments)
                self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
                self.assertEqual(
                    result["data"]["reason"],
                    ToolReason.SCHEDULE_SERVICE_UNAVAILABLE.value,
                )
                self.assertNotIn("has_conflict", result["data"])
                self.assertNotIn("conflicts", result["data"])
                self.assertNotIn("slots", result["data"])

    def test_invalid_time_and_numeric_parameters_fail_before_service_call(self):
        self.state.grant_schedule_consent()
        self.forbidden.calls.clear()
        check_cases = [
            {"window_start": "2026-12-16T09:00:00", "window_end": iso(DAY, 11)},
            {"window_start": "not-a-time", "window_end": iso(DAY, 11)},
            {"window_start": iso(DAY, 11), "window_end": iso(DAY, 9)},
            {
                "window_start": "2026-12-16T09:00:00.500000+08:00",
                "window_end": iso(DAY, 11),
            },
            {"window_start": iso(DAY, 9), "window_end": iso(DAY, 11), "buffer_minutes": -1},
            {"window_start": iso(DAY, 9), "window_end": iso(DAY, 11), "buffer_minutes": True},
        ]
        for arguments in check_cases:
            with self.subTest(case=arguments):
                result = self.invoke(self.check_tool, arguments)
                self.assertEqual(result["status"], ToolStatus.FAILED.value)
                self.assertEqual(result["data"]["reason"], ToolReason.INVALID_ARGUMENT.value)
                self.assertNotIn("conflicts", result["data"])

        free_cases = [
            {"window_start": iso(DAY, 8), "window_end": iso(DAY, 9), "duration_minutes": 0},
            {"window_start": iso(DAY, 8), "window_end": iso(DAY, 9), "duration_minutes": 30, "buffer_minutes": -5},
            {
                "window_start": iso(DAY, 8),
                "window_end": iso(DAY, 9),
                "duration_minutes": 30,
                "limit": MAX_FREE_SLOT_LIMIT + 1,
            },
            {"window_start": "2026-12-16", "window_end": iso(DAY, 9), "duration_minutes": 30},
        ]
        for arguments in free_cases:
            with self.subTest(case=arguments):
                result = self.invoke(self.free_tool, arguments)
                self.assertEqual(result["status"], ToolStatus.FAILED.value)
                self.assertEqual(result["data"]["reason"], ToolReason.INVALID_ARGUMENT.value)
                self.assertNotIn("slots", result["data"])
        self.assertEqual(self.forbidden.calls, [])


class ScheduleSemanticsRegressionTests(ScheduleToolTestBase):
    def test_fully_occupied_window_has_no_pairwise_conflict_but_no_free_slot(self):
        """一条日程铺满窗口：已有日程之间无冲突，但实际可用空档为零。"""
        repository = MemoryScheduleRepository()
        service = ScheduleService(repository, clock=lambda: CHECKED_AT)
        service.create(
            make_item(
                "synthetic-blocker",
                "完整占用窗口的日程",
                ScheduleKind.PERSONAL,
                at(DAY, 9),
                at(DAY, 11),
            )
        )
        window = TimeRange(start=at(DAY, 9), end=at(DAY, 11))
        # B3 事实：只有一条日程时不存在“已有日程之间”的冲突；但窗口被完全占用，无空闲。
        self.assertFalse(service.check_conflicts(window, buffer_minutes=0).has_conflict)
        self.assertEqual(service.find_free(window, min_minutes=60, buffer_minutes=0), [])

        check_result = self.invoke(
            make_check_schedule_conflicts_tool(service, store=self.store),
            {
                "window_start": iso(DAY, 9),
                "window_end": iso(DAY, 11),
                "buffer_minutes": 0,
            },
        )
        free_result = self.invoke(
            make_find_free_slots_tool(service, store=self.store),
            {
                "window_start": iso(DAY, 9),
                "window_end": iso(DAY, 11),
                "duration_minutes": 60,
                "buffer_minutes": 0,
            },
        )

        # 冲突检查：无冲突，但摘要明确说明这不代表窗口空闲或可以安排面试。
        self.assertEqual(check_result["status"], ToolStatus.EMPTY.value)
        self.assertFalse(check_result["data"]["has_conflict"])
        self.assertEqual(check_result["data"]["conflict_count"], 0)
        self.assertEqual(check_result["data"]["conflicts"], [])
        self.assertIn("未发现已有日程之间的冲突", check_result["summary"])
        self.assertIn("不代表该窗口空闲", check_result["summary"])
        self.assertIn("find_free_slots", check_result["summary"])

        # 空闲查询：没有实际可用时段；摘要与冲突检查不同，并指向真实可用性。
        self.assertEqual(free_result["status"], ToolStatus.EMPTY.value)
        self.assertEqual(free_result["data"]["slot_count"], 0)
        self.assertEqual(free_result["data"]["slots"], [])
        self.assertIn("扣除全部日程与缓冲后没有", free_result["summary"])
        self.assertIn("实际可用空闲时段", free_result["summary"])
        self.assertNotEqual(check_result["summary"], free_result["summary"])


if __name__ == "__main__":
    unittest.main()
