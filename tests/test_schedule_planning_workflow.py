"""L5-B1 日程规划工作流的关键路径测试。

全部为合成数据、离线、InMemorySaver。只测本层工作流的分支、等待与状态转换，
不重复 B3 的时间算术与 L5-A 的冲突/候选规则（它们由各自测试覆盖）。
"""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from langgraph.checkpoint.memory import InMemorySaver

from career.planning import (
    DecisionOutcome,
    PlanningPreference,
    PreferenceDirection,
    TargetSchedule,
)
from career.schedule import ScheduleItem, TimeRange
from career.schedule.models import ScheduleFlexibility, ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.workflows.planning_errors import (
    PlanningNotStartedError,
    PlanningWaitingTypeMismatchError,
    PlanningWorkflowError,
)
from career.workflows.planning_state import (
    CandidateSelectionRequest,
    CommunicationConfirmationRequest,
    ConfirmationDecision,
    PlanningOutcome,
    PlanningTask,
    RegistrationConfirmationRequest,
    WaitingType,
)
from career.workflows.planning_stores import MemoryPlanningTaskSource
from career.workflows.schedule_planning import SchedulePlanningWorkflow

BEIJING = ZoneInfo("Asia/Shanghai")
WEDNESDAY = 16
THURSDAY = 17
CREATED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING)
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=BEIJING)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def span(day: int, start_hour: int, end_hour: int, start_minute: int = 0, end_minute: int = 0) -> TimeRange:
    return TimeRange(
        start=at(day, start_hour, start_minute),
        end=at(day, end_hour, end_minute),
    )


def make_item(item_id: str, title: str, kind: ScheduleKind, time_range: TimeRange) -> ScheduleItem:
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=ScheduleFlexibility.FIXED,
        time_range=time_range,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


def seeded_repository() -> MemoryScheduleRepository:
    """合成的日程仓储：周三 14–16 必修课、16–17 笔试，均为 FIXED。"""
    repository = MemoryScheduleRepository()
    service = ScheduleService(repository)
    service.create(
        make_item(
            "synthetic-course-db",
            "数据库系统（必修课）",
            ScheduleKind.COURSE,
            span(WEDNESDAY, 14, 16),
        )
    )
    service.create(
        make_item(
            "synthetic-exam-a",
            "A 公司线上笔试",
            ScheduleKind.EXAM,
            span(WEDNESDAY, 16, 17),
        )
    )
    return repository


def free_task(task_id: str = "synthetic-task-free") -> PlanningTask:
    """无冲突任务：周四 10:00–11:00 面试，不与两条固定日程冲突。"""
    return PlanningTask(
        task_id=task_id,
        target=TargetSchedule(
            title="B 公司技术面试", time_range=span(THURSDAY, 10, 11)
        ),
        candidate_windows=[span(THURSDAY, 9, 12)],
        buffer_minutes=15,
    )


def conflict_task(
    task_id: str = "synthetic-task-conflict",
    *,
    candidate_windows: list[TimeRange] | None = None,
) -> PlanningTask:
    """有冲突任务：周三 14:30–15:30 面试邀请与必修课重叠；周四可协商。"""
    return PlanningTask(
        task_id=task_id,
        target=TargetSchedule(
            title="B 公司技术面试",
            time_range=span(WEDNESDAY, 14, 15, 30, 30),
        ),
        candidate_windows=candidate_windows
        if candidate_windows is not None
        else [span(THURSDAY, 9, 12), span(THURSDAY, 14, 17)],
        buffer_minutes=15,
        preferences=PlanningPreference(direction=PreferenceDirection.EARLIER),
    )


def build_workflow(*tasks: PlanningTask):
    repository = seeded_repository()
    source = MemoryPlanningTaskSource()
    for task in tasks:
        source.add(task)
    workflow = SchedulePlanningWorkflow(
        source,
        repository,
        checkpointer=InMemorySaver(),
        clock=lambda: NOW,
    )
    return workflow, source, repository


class SchedulePlanningWorkflowTests(unittest.TestCase):
    """无冲突登记、有冲突两段等待、拒绝、非法/旧版本、转人工与任务隔离。"""

    def test_no_conflict_pauses_for_registration_then_approval_is_pending_not_written(self):
        workflow, source, repository = build_workflow(free_task())
        before = repository.list_all()

        run = workflow.start("synthetic-task-free")
        self.assertIsNone(run.outcome)
        self.assertIs(run.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIsInstance(run.request, RegistrationConfirmationRequest)
        self.assertIs(run.decision_outcome, DecisionOutcome.NO_CONFLICT)
        self.assertEqual(run.plan_version, 1)
        self.assertEqual(run.request.start, at(THURSDAY, 10))
        self.assertEqual(run.request.end, at(THURSDAY, 11))
        self.assertEqual(run.request.duration_minutes, 60)
        self.assertIs(run.request.schedule_kind, ScheduleKind.INTERVIEW)
        self.assertFalse(run.schedule_written)
        self.assertEqual(repository.list_all(), before)

        approved = workflow.decide_registration(
            "synthetic-task-free",
            plan_version=run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(approved.outcome, PlanningOutcome.PENDING_REGISTRATION)
        self.assertIsNone(approved.waiting_type)
        self.assertIsNone(approved.request)
        self.assertFalse(approved.schedule_written)
        self.assertIn("尚未写入", approved.note)
        self.assertEqual(repository.list_all(), before)

        # 已终态再调用同一方法：原样返回，不重新批准、不产生写入。
        again = workflow.decide_registration(
            "synthetic-task-free",
            plan_version=1,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertEqual(again.model_dump(), approved.model_dump())
        self.assertEqual(repository.list_all(), before)

    def test_registration_rejection_ends_without_any_action(self):
        workflow, source, repository = build_workflow(free_task())
        before = repository.list_all()
        run = workflow.start("synthetic-task-free")
        rejected = workflow.decide_registration(
            "synthetic-task-free",
            plan_version=run.plan_version,
            decision=ConfirmationDecision.REJECTED,
        )
        self.assertIs(rejected.outcome, PlanningOutcome.REJECTED)
        self.assertIsNone(rejected.waiting_type)
        self.assertIsNone(rejected.simulated_communication)
        self.assertIn("未执行任何操作", rejected.note)
        self.assertEqual(repository.list_all(), before)

    def test_conflict_pauses_for_candidate_then_communication_then_waits_recruiter(self):
        workflow, source, repository = build_workflow(conflict_task())
        before = repository.list_all()

        run = workflow.start("synthetic-task-conflict")
        self.assertIsNone(run.outcome)
        self.assertIs(run.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertIsInstance(run.request, CandidateSelectionRequest)
        self.assertIs(run.decision_outcome, DecisionOutcome.CANDIDATES_FOUND)
        self.assertEqual(run.plan_version, 1)
        self.assertEqual(
            [candidate.candidate_id for candidate in run.request.candidates],
            ["candidate-1", "candidate-2"],
        )
        self.assertEqual(
            [
                (candidate.start, candidate.end)
                for candidate in run.request.candidates
            ],
            [(at(THURSDAY, 9), at(THURSDAY, 10)), (at(THURSDAY, 14), at(THURSDAY, 15))],
        )
        self.assertTrue(any("必修课" in detail for detail in run.conflict_details))
        self.assertEqual(repository.list_all(), before)

        chosen = workflow.choose_candidate(
            "synthetic-task-conflict",
            plan_version=run.plan_version,
            candidate_id="candidate-2",
        )
        self.assertIsNone(chosen.outcome)
        self.assertIs(chosen.waiting_type, WaitingType.COMMUNICATION_CONFIRMATION)
        self.assertIsInstance(chosen.request, CommunicationConfirmationRequest)
        self.assertEqual(chosen.selected_candidate_id, "candidate-2")
        self.assertEqual(chosen.request.candidate.start, at(THURSDAY, 14))
        self.assertEqual(chosen.request.candidate.end, at(THURSDAY, 15))
        self.assertTrue(chosen.request.simulated)
        self.assertEqual(chosen.request.channel, "simulated")
        self.assertIn("模拟", chosen.request.message)
        self.assertIn("不发送真实邮件", chosen.request.message)
        self.assertEqual(repository.list_all(), before)

        approved = workflow.decide_communication(
            "synthetic-task-conflict",
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(approved.outcome, PlanningOutcome.WAITING_RECRUITER_REPLY)
        self.assertIs(approved.waiting_type, WaitingType.RECRUITER_REPLY)
        self.assertIsNone(approved.request)
        self.assertEqual(approved.selected_candidate_id, "candidate-2")
        self.assertFalse(approved.schedule_written)
        communication = approved.simulated_communication
        self.assertIsNotNone(communication)
        self.assertTrue(communication.simulated)
        self.assertEqual(communication.channel, "simulated")
        self.assertFalse(communication.real_email_sent)
        self.assertEqual(communication.candidate.candidate_id, "candidate-2")
        self.assertEqual(communication.recorded_at, NOW)
        self.assertIn("未发送真实邮件", communication.content)
        self.assertEqual(repository.list_all(), before)

        # 已停在等待招聘方回复：重复确认返回同一结果，不再推进/不再记录。
        repeated = workflow.decide_communication(
            "synthetic-task-conflict",
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertEqual(repeated.model_dump(), approved.model_dump())
        self.assertEqual(len(workflow.inspect("synthetic-task-conflict").candidates), 2)

    def test_communication_rejection_ends_without_waiting_recruiter_reply(self):
        workflow, source, repository = build_workflow(conflict_task())
        before = repository.list_all()
        run = workflow.start("synthetic-task-conflict")
        workflow.choose_candidate(
            "synthetic-task-conflict",
            plan_version=run.plan_version,
            candidate_id="candidate-1",
        )
        rejected = workflow.decide_communication(
            "synthetic-task-conflict",
            plan_version=run.plan_version,
            decision=ConfirmationDecision.REJECTED,
        )
        self.assertIs(rejected.outcome, PlanningOutcome.REJECTED)
        self.assertIsNone(rejected.waiting_type)
        self.assertIsNone(rejected.simulated_communication)
        self.assertEqual(repository.list_all(), before)

    def test_invalid_candidate_is_terminal_invalid_and_does_not_advance(self):
        workflow, source, repository = build_workflow(conflict_task())
        before = repository.list_all()
        run = workflow.start("synthetic-task-conflict")
        invalid = workflow.choose_candidate(
            "synthetic-task-conflict",
            plan_version=run.plan_version,
            candidate_id="candidate-999",
        )
        self.assertIs(invalid.outcome, PlanningOutcome.INVALID)
        self.assertIsNone(invalid.waiting_type)
        self.assertIsNone(invalid.request)
        self.assertIsNone(invalid.selected_candidate_id)
        self.assertIn("候选", invalid.invalid_reason)
        # 已经是 invalid 终态：之后任何恢复调用都不会把它推进到沟通确认。
        after = workflow.decide_communication(
            "synthetic-task-conflict",
            plan_version=run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(after.outcome, PlanningOutcome.INVALID)
        self.assertIsNone(after.simulated_communication)
        self.assertEqual(repository.list_all(), before)

    def test_stale_plan_version_is_rejected_at_each_waiting_point(self):
        workflow, source, repository = build_workflow(
            free_task("synthetic-stale-registration"),
            conflict_task("synthetic-stale-candidate"),
            conflict_task("synthetic-stale-communication"),
        )
        before = repository.list_all()

        registration = workflow.start("synthetic-stale-registration")
        stale_registration = workflow.decide_registration(
            "synthetic-stale-registration",
            plan_version=registration.plan_version + 1,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(stale_registration.outcome, PlanningOutcome.INVALID)
        self.assertIn("版本", stale_registration.invalid_reason)
        self.assertIsNone(stale_registration.waiting_type)

        selection = workflow.start("synthetic-stale-candidate")
        stale_selection = workflow.choose_candidate(
            "synthetic-stale-candidate",
            plan_version=selection.plan_version + 1,
            candidate_id="candidate-1",
        )
        self.assertIs(stale_selection.outcome, PlanningOutcome.INVALID)
        self.assertIn("版本", stale_selection.invalid_reason)
        self.assertIsNone(stale_selection.selected_candidate_id)

        communication = workflow.start("synthetic-stale-communication")
        chosen = workflow.choose_candidate(
            "synthetic-stale-communication",
            plan_version=communication.plan_version,
            candidate_id="candidate-1",
        )
        self.assertIs(chosen.waiting_type, WaitingType.COMMUNICATION_CONFIRMATION)
        stale_communication = workflow.decide_communication(
            "synthetic-stale-communication",
            plan_version=chosen.plan_version + 1,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(stale_communication.outcome, PlanningOutcome.INVALID)
        self.assertIn("版本", stale_communication.invalid_reason)
        self.assertIsNone(stale_communication.simulated_communication)
        self.assertEqual(repository.list_all(), before)

    def test_mixing_resume_methods_or_invalid_parameter_types_is_refused(self):
        workflow, source, repository = build_workflow(
            free_task("synthetic-mix-free"),
            conflict_task("synthetic-mix-conflict"),
        )
        before = repository.list_all()
        free = workflow.start("synthetic-mix-free")
        with self.assertRaises(PlanningWaitingTypeMismatchError):
            workflow.choose_candidate(
                "synthetic-mix-free",
                plan_version=free.plan_version,
                candidate_id="candidate-1",
            )
        with self.assertRaises(PlanningWaitingTypeMismatchError):
            workflow.decide_communication(
                "synthetic-mix-free",
                plan_version=free.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
        # 直接传裸字符串或布尔不是用户决定，门面在进入图之前就拒绝。
        with self.assertRaises(PlanningWorkflowError):
            workflow.decide_registration(
                "synthetic-mix-free",
                plan_version=free.plan_version,
                decision="approved",
            )
        with self.assertRaises(PlanningWorkflowError):
            workflow.decide_registration(
                "synthetic-mix-free",
                plan_version=free.plan_version,
                decision=True,
            )
        # 仍停在原来的等待点，未被错误参数推进。
        still_free = workflow.inspect("synthetic-mix-free")
        self.assertIs(still_free.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIsNone(still_free.outcome)

        conflict = workflow.start("synthetic-mix-conflict")
        with self.assertRaises(PlanningWaitingTypeMismatchError):
            workflow.decide_registration(
                "synthetic-mix-conflict",
                plan_version=conflict.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
        with self.assertRaises(PlanningWaitingTypeMismatchError):
            workflow.decide_communication(
                "synthetic-mix-conflict",
                plan_version=conflict.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
        still_conflict = workflow.inspect("synthetic-mix-conflict")
        self.assertIs(still_conflict.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertIsNone(still_conflict.outcome)
        self.assertEqual(repository.list_all(), before)

    def test_not_started_calls_raise_and_missing_task_is_invalid(self):
        workflow, source, repository = build_workflow(free_task())
        empty = workflow.inspect("synthetic-not-started")
        self.assertIsNone(empty.outcome)
        self.assertIsNone(empty.request)
        self.assertEqual(empty.plan_version, 0)
        with self.assertRaises(PlanningNotStartedError):
            workflow.decide_registration(
                "synthetic-not-started",
                plan_version=1,
                decision=ConfirmationDecision.APPROVED,
            )
        with self.assertRaises(PlanningNotStartedError):
            workflow.choose_candidate(
                "synthetic-not-started", plan_version=1, candidate_id="candidate-1"
            )
        with self.assertRaises(PlanningNotStartedError):
            workflow.decide_communication(
                "synthetic-not-started",
                plan_version=1,
                decision=ConfirmationDecision.APPROVED,
            )

        missing = workflow.start("synthetic-missing")
        self.assertIs(missing.outcome, PlanningOutcome.INVALID)
        self.assertIsNone(missing.request)
        self.assertIn("不存在", missing.invalid_reason)
        self.assertIsNone(missing.waiting_type)

    def test_no_feasible_slot_goes_to_manual_review_without_candidates(self):
        workflow, source, repository = build_workflow(
            conflict_task(candidate_windows=[span(WEDNESDAY, 16, 17)])
        )
        before = repository.list_all()
        run = workflow.start("synthetic-task-conflict")
        self.assertIs(run.outcome, PlanningOutcome.MANUAL_REVIEW)
        self.assertIsNone(run.waiting_type)
        self.assertIsNone(run.request)
        self.assertEqual(run.candidates, [])
        self.assertTrue(run.manual_reasons)
        self.assertIs(run.decision_outcome, DecisionOutcome.MANUAL_REQUIRED)
        self.assertFalse(run.schedule_written)
        self.assertIn("转人工", run.note)
        self.assertEqual(repository.list_all(), before)

    def test_different_tasks_are_isolated_by_thread_id(self):
        workflow, source, repository = build_workflow(
            free_task("synthetic-task-a"),
            conflict_task("synthetic-task-b"),
        )
        before = repository.list_all()
        run_a = workflow.start("synthetic-task-a")
        run_b = workflow.start("synthetic-task-b")
        self.assertIs(run_a.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIs(run_b.waiting_type, WaitingType.CANDIDATE_SELECTION)
        b_snapshot = run_b.model_dump()

        approved_a = workflow.decide_registration(
            "synthetic-task-a",
            plan_version=run_a.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(approved_a.outcome, PlanningOutcome.PENDING_REGISTRATION)
        # 任务 A 推进后，任务 B 仍停在原来的候选选择等待点，状态完全未变。
        self.assertEqual(workflow.inspect("synthetic-task-b").model_dump(), b_snapshot)

        chosen_b = workflow.choose_candidate(
            "synthetic-task-b",
            plan_version=run_b.plan_version,
            candidate_id="candidate-1",
        )
        self.assertIs(chosen_b.waiting_type, WaitingType.COMMUNICATION_CONFIRMATION)
        self.assertIs(
            workflow.inspect("synthetic-task-a").outcome,
            PlanningOutcome.PENDING_REGISTRATION,
        )
        finished_b = workflow.decide_communication(
            "synthetic-task-b",
            plan_version=chosen_b.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(finished_b.outcome, PlanningOutcome.WAITING_RECRUITER_REPLY)
        self.assertIs(
            workflow.inspect("synthetic-task-a").outcome,
            PlanningOutcome.PENDING_REGISTRATION,
        )
        # 重复 start 已终态的任务只返回现有进度，不重开流程。
        self.assertEqual(
            workflow.start("synthetic-task-a").model_dump(), approved_a.model_dump()
        )
        self.assertEqual(repository.list_all(), before)


if __name__ == "__main__":
    unittest.main()
