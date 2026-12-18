"""L5-B2 日程规划工作流测试：回复处理、动态重规划与受控登记。

全部为合成数据、离线、InMemorySaver。只测本层工作流的关键业务路径与状态转换，
不重复 B3 时间算术与 L5-A 冲突/候选规则（它们由各自测试覆盖）。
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
from career.schedule.repository import MemoryScheduleRepository, ScheduleRepository
from career.schedule.service import ScheduleService
from career.workflows.planning_errors import (
    PlanningNotResumableError,
    PlanningNotStartedError,
    PlanningRecruiterReplyRejectedError,
    PlanningWaitingTypeMismatchError,
    PlanningWorkflowError,
)
from career.workflows.planning_state import (
    CandidateSelectionRequest,
    CommunicationConfirmationRequest,
    ConfirmationDecision,
    PlanningOutcome,
    PlanningStage,
    PlanningTask,
    RecruiterReply,
    RecruiterReplyRequest,
    RecruiterReplyType,
    RegistrationConfirmationRequest,
    WaitingType,
)
from career.workflows.planning_nodes import SchedulePlanningNodes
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


def make_item(
    item_id: str,
    title: str,
    kind: ScheduleKind,
    time_range: TimeRange,
    *,
    flexibility: ScheduleFlexibility = ScheduleFlexibility.FIXED,
) -> ScheduleItem:
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=flexibility,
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


def build_workflow(
    *tasks: PlanningTask,
    max_replans: int = 3,
    repository: ScheduleRepository | None = None,
):
    schedules = repository if repository is not None else seeded_repository()
    source = MemoryPlanningTaskSource()
    for task in tasks:
        source.add(task)
    workflow = SchedulePlanningWorkflow(
        source,
        schedules,
        checkpointer=InMemorySaver(),
        clock=lambda: NOW,
        max_replans=max_replans,
    )
    return workflow, schedules


def reserve_accepted_candidate(workflow, task_id: str, candidate_id: str = "candidate-1") -> RecruiterReply:
    """驱动冲突任务到"已确认模拟沟通、等待招聘方回复"，返回可用的 ACCEPT 回复。"""
    run = workflow.start(task_id)
    run = workflow.choose_candidate(
        task_id, plan_version=run.plan_version, candidate_id=candidate_id
    )
    run = workflow.decide_communication(
        task_id, plan_version=run.plan_version, decision=ConfirmationDecision.APPROVED
    )
    return RecruiterReply(
        task_id=task_id,
        plan_version=run.plan_version,
        communication_id=run.simulated_communication.communication_id,
        reply_type=RecruiterReplyType.ACCEPT,
    )


class FlakyScheduleRepository(ScheduleRepository):
    """首次 create 抛异常，用于模拟"批准后、执行节点完成前"的进程中断。"""

    def __init__(self, inner: MemoryScheduleRepository) -> None:
        self._inner = inner
        self.fail_once = True

    def create(self, item: ScheduleItem) -> ScheduleItem:
        if self.fail_once:
            self.fail_once = False
            raise RuntimeError("synthetic crash before schedule creation")
        return self._inner.create(item)

    def update(self, item: ScheduleItem) -> ScheduleItem:
        return self._inner.update(item)

    def delete(self, item_id: str) -> bool:
        return self._inner.delete(item_id)

    def get(self, item_id: str):
        return self._inner.get(item_id)

    def list_all(self) -> list[ScheduleItem]:
        return self._inner.list_all()


class SchedulePlanningWorkflowTests(unittest.TestCase):
    """受控登记、回复处理、动态重规划与状态隔离的关键路径。"""

    def test_no_conflict_confirmation_registers_once_and_repeat_does_not_duplicate(self):
        workflow, repository = build_workflow(free_task("synthetic-task-free"))
        before = repository.list_all()

        run = workflow.start("synthetic-task-free")
        self.assertIs(run.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(run.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIsInstance(run.request, RegistrationConfirmationRequest)
        self.assertEqual(run.request.source, "no_conflict")
        self.assertEqual(
            (run.request.start, run.request.end),
            (at(THURSDAY, 10), at(THURSDAY, 11)),
        )
        self.assertEqual(run.plan_version, 1)
        self.assertIs(run.decision_outcome, DecisionOutcome.NO_CONFLICT)
        self.assertFalse(run.schedule_written)
        self.assertEqual(repository.list_all(), before)

        registered = workflow.decide_registration(
            "synthetic-task-free",
            plan_version=run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(registered.stage, PlanningStage.FINISHED)
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(registered.schedule_written)
        self.assertEqual(
            registered.registered_item_id, "planning-schedule:synthetic-task-free"
        )
        self.assertEqual(registered.registered_at, NOW)
        self.assertIn("已完成登记", registered.note)

        items = repository.list_all()
        self.assertEqual(len(items), 3)
        created = repository.get("planning-schedule:synthetic-task-free")
        self.assertEqual(created.title, "B 公司技术面试")
        self.assertIs(created.kind, ScheduleKind.INTERVIEW)
        self.assertIs(created.flexibility, ScheduleFlexibility.FIXED)
        self.assertEqual(created.time_range, span(THURSDAY, 10, 11))
        self.assertEqual(created.created_at, NOW)
        self.assertEqual(created.updated_at, NOW)
        for original in before:
            self.assertEqual(repository.get(original.item_id), original)

        # 重复确认 / 重复 start 都返回同一结果，不新增第二条日程。
        again = workflow.decide_registration(
            "synthetic-task-free",
            plan_version=registered.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertEqual(again.model_dump(), registered.model_dump())
        self.assertEqual(
            workflow.start("synthetic-task-free").model_dump(), registered.model_dump()
        )
        self.assertEqual(len(repository.list_all()), 3)

    def test_recruiter_accepts_candidate_then_final_confirmation_registers_correct_slot(self):
        workflow, repository = build_workflow(conflict_task())
        before = repository.list_all()

        run = workflow.start("synthetic-task-conflict")
        self.assertIs(run.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertEqual(
            [candidate.candidate_id for candidate in run.candidates],
            ["candidate-1", "candidate-2"],
        )
        chosen = workflow.choose_candidate(
            "synthetic-task-conflict",
            plan_version=run.plan_version,
            candidate_id="candidate-2",
        )
        self.assertIs(chosen.waiting_type, WaitingType.COMMUNICATION_CONFIRMATION)
        self.assertIsInstance(chosen.request, CommunicationConfirmationRequest)
        confirmed = workflow.decide_communication(
            "synthetic-task-conflict",
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(confirmed.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(confirmed.waiting_type, WaitingType.RECRUITER_REPLY)
        self.assertIsInstance(confirmed.request, RecruiterReplyRequest)
        communication = confirmed.simulated_communication
        self.assertIsNotNone(communication)
        self.assertEqual(
            communication.communication_id,
            "synthetic-task-conflict:v1:candidate-2",
        )
        self.assertEqual(communication.candidate.candidate_id, "candidate-2")
        self.assertTrue(communication.simulated)
        self.assertEqual(communication.channel, "simulated")
        self.assertFalse(communication.real_email_sent)
        self.assertEqual(repository.list_all(), before)

        reply = RecruiterReply(
            task_id="synthetic-task-conflict",
            plan_version=confirmed.plan_version,
            communication_id=communication.communication_id,
            reply_type=RecruiterReplyType.ACCEPT,
        )
        accepted = workflow.submit_recruiter_reply("synthetic-task-conflict", reply)
        self.assertIs(accepted.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(accepted.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIsInstance(accepted.request, RegistrationConfirmationRequest)
        self.assertEqual(accepted.request.source, "recruiter_accepted")
        self.assertEqual(
            (accepted.request.start, accepted.request.end),
            (at(THURSDAY, 14), at(THURSDAY, 15)),
        )
        self.assertIsNone(accepted.outcome)
        self.assertFalse(accepted.schedule_written)
        self.assertEqual(repository.list_all(), before)

        registered = workflow.decide_registration(
            "synthetic-task-conflict",
            plan_version=accepted.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(registered.stage, PlanningStage.FINISHED)
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(registered.schedule_written)
        self.assertEqual(len(repository.list_all()), 3)
        created = repository.get("planning-schedule:synthetic-task-conflict")
        self.assertEqual(created.time_range, span(THURSDAY, 14, 15))
        self.assertEqual(registered.registration_slot.start, at(THURSDAY, 14))
        self.assertEqual(registered.registration_slot.end, at(THURSDAY, 15))
        for original in before:
            self.assertEqual(repository.get(original.item_id), original)

        # 已完成后重复同一招聘方回复：原样返回既有结果，不新增日程。
        duplicate = workflow.submit_recruiter_reply("synthetic-task-conflict", reply)
        self.assertEqual(duplicate.model_dump(), registered.model_dump())
        self.assertEqual(len(repository.list_all()), 3)

    def test_registration_or_communication_rejection_does_not_register(self):
        workflow, repository = build_workflow(
            free_task("synthetic-reg-reject"),
            conflict_task("synthetic-comm-reject"),
        )
        before = repository.list_all()

        run = workflow.start("synthetic-reg-reject")
        rejected_registration = workflow.decide_registration(
            "synthetic-reg-reject",
            plan_version=run.plan_version,
            decision=ConfirmationDecision.REJECTED,
        )
        self.assertIs(rejected_registration.outcome, PlanningOutcome.REJECTED)
        self.assertIsNone(rejected_registration.request)
        self.assertFalse(rejected_registration.schedule_written)

        run = workflow.start("synthetic-comm-reject")
        run = workflow.choose_candidate(
            "synthetic-comm-reject",
            plan_version=run.plan_version,
            candidate_id="candidate-1",
        )
        rejected_communication = workflow.decide_communication(
            "synthetic-comm-reject",
            plan_version=run.plan_version,
            decision=ConfirmationDecision.REJECTED,
        )
        self.assertIs(rejected_communication.outcome, PlanningOutcome.REJECTED)
        self.assertIsNone(rejected_communication.simulated_communication)
        self.assertFalse(rejected_communication.schedule_written)
        self.assertEqual(repository.list_all(), before)

    def test_invalid_candidate_is_terminal_invalid_without_registration(self):
        workflow, repository = build_workflow(conflict_task())
        before = repository.list_all()
        run = workflow.start("synthetic-task-conflict")
        invalid = workflow.choose_candidate(
            "synthetic-task-conflict",
            plan_version=run.plan_version,
            candidate_id="candidate-999",
        )
        self.assertIs(invalid.stage, PlanningStage.FINISHED)
        self.assertIs(invalid.outcome, PlanningOutcome.INVALID)
        self.assertIsNone(invalid.waiting_type)
        self.assertIsNone(invalid.request)
        self.assertIsNone(invalid.selected_candidate_id)
        self.assertFalse(invalid.schedule_written)
        self.assertIn("候选", invalid.invalid_reason)
        self.assertEqual(repository.list_all(), before)

    def test_stale_plan_version_at_user_waiting_points_is_invalid_without_registration(self):
        workflow, repository = build_workflow(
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
        self.assertFalse(stale_registration.schedule_written)

        selection = workflow.start("synthetic-stale-candidate")
        stale_selection = workflow.choose_candidate(
            "synthetic-stale-candidate",
            plan_version=selection.plan_version + 1,
            candidate_id="candidate-1",
        )
        self.assertIs(stale_selection.outcome, PlanningOutcome.INVALID)
        self.assertIsNone(stale_selection.selected_candidate_id)

        communication = workflow.start("synthetic-stale-communication")
        chosen = workflow.choose_candidate(
            "synthetic-stale-communication",
            plan_version=communication.plan_version,
            candidate_id="candidate-1",
        )
        stale_communication = workflow.decide_communication(
            "synthetic-stale-communication",
            plan_version=chosen.plan_version + 1,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(stale_communication.outcome, PlanningOutcome.INVALID)
        self.assertIsNone(stale_communication.simulated_communication)
        self.assertEqual(repository.list_all(), before)

    def test_recruiter_reply_binding_mismatch_and_duplicate_do_not_advance(self):
        workflow, repository = build_workflow(conflict_task())
        before = repository.list_all()
        valid_reply = reserve_accepted_candidate(workflow, "synthetic-task-conflict")
        waiting = workflow.inspect("synthetic-task-conflict")
        self.assertIs(waiting.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(waiting.waiting_type, WaitingType.RECRUITER_REPLY)
        communication = waiting.simulated_communication
        self.assertIsNotNone(communication)

        wrong_task = valid_reply.model_copy(update={"task_id": "synthetic-other-task"})
        with self.assertRaises(PlanningRecruiterReplyRejectedError):
            workflow.submit_recruiter_reply("synthetic-task-conflict", wrong_task)
        stale_reply = valid_reply.model_copy(
            update={"plan_version": waiting.plan_version + 1}
        )
        with self.assertRaises(PlanningRecruiterReplyRejectedError):
            workflow.submit_recruiter_reply("synthetic-task-conflict", stale_reply)
        wrong_communication = valid_reply.model_copy(
            update={"communication_id": "another-communication"}
        )
        with self.assertRaises(PlanningRecruiterReplyRejectedError):
            workflow.submit_recruiter_reply("synthetic-task-conflict", wrong_communication)
        self.assertEqual(
            workflow.inspect("synthetic-task-conflict").model_dump(),
            waiting.model_dump(),
        )

        accepted = workflow.submit_recruiter_reply("synthetic-task-conflict", valid_reply)
        self.assertIs(accepted.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(repository.list_all(), before)
        # 已从"等待招聘方回复"推进到"等待登记确认"：重复回复不得再次推进。
        with self.assertRaises(PlanningWaitingTypeMismatchError):
            workflow.submit_recruiter_reply("synthetic-task-conflict", valid_reply)
        self.assertEqual(
            workflow.inspect("synthetic-task-conflict").model_dump(),
            accepted.model_dump(),
        )
        registered = workflow.decide_registration(
            "synthetic-task-conflict",
            plan_version=accepted.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertEqual(len(repository.list_all()), 3)
        duplicate = workflow.submit_recruiter_reply("synthetic-task-conflict", valid_reply)
        self.assertEqual(duplicate.model_dump(), registered.model_dump())
        self.assertEqual(len(repository.list_all()), 3)

    def test_recruiter_rejects_candidate_triggers_replan_without_reoffering_it(self):
        workflow, repository = build_workflow(conflict_task())
        before = repository.list_all()
        valid_reply = reserve_accepted_candidate(
            workflow, "synthetic-task-conflict", candidate_id="candidate-1"
        )
        reject_reply = valid_reply.model_copy(
            update={"reply_type": RecruiterReplyType.REJECT}
        )
        replanned = workflow.submit_recruiter_reply(
            "synthetic-task-conflict", reject_reply
        )
        self.assertIs(replanned.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(replanned.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertEqual(replanned.plan_version, 2)
        self.assertEqual(replanned.replan_count, 1)
        self.assertIsNone(replanned.selected_candidate_id)
        self.assertIsNone(replanned.simulated_communication)
        self.assertIsNone(replanned.registration_slot)
        self.assertIsInstance(replanned.request, CandidateSelectionRequest)
        offered = [(c.start, c.end) for c in replanned.request.candidates]
        self.assertNotIn((at(THURSDAY, 9), at(THURSDAY, 10)), offered)
        self.assertEqual(offered, [(at(THURSDAY, 14), at(THURSDAY, 15))])
        self.assertFalse(replanned.schedule_written)
        self.assertEqual(repository.list_all(), before)

    def test_recruiter_proposes_new_time_replans_and_waits_for_human_confirmation(self):
        workflow, repository = build_workflow(conflict_task())
        before = repository.list_all()
        valid_reply = reserve_accepted_candidate(workflow, "synthetic-task-conflict")
        new_time = span(THURSDAY, 15, 16)
        propose_reply = valid_reply.model_copy(
            update={
                "reply_type": RecruiterReplyType.PROPOSE_NEW_TIME,
                "proposed_time": new_time,
            }
        )
        planned = workflow.submit_recruiter_reply(
            "synthetic-task-conflict", propose_reply
        )
        self.assertIs(planned.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(planned.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIsInstance(planned.request, RegistrationConfirmationRequest)
        self.assertEqual(planned.plan_version, 2)
        self.assertEqual(planned.replan_count, 1)
        self.assertIs(planned.decision_outcome, DecisionOutcome.NO_CONFLICT)
        self.assertEqual(planned.request.source, "no_conflict")
        self.assertEqual(
            (planned.request.start, planned.request.end),
            (at(THURSDAY, 15), at(THURSDAY, 16)),
        )
        self.assertEqual(planned.target.time_range, new_time)
        self.assertIsNone(planned.selected_candidate_id)
        self.assertIsNone(planned.simulated_communication)
        self.assertFalse(planned.schedule_written)
        self.assertEqual(repository.list_all(), before)

        # 新方案必须等用户再次确认；批准当前新版本后才登记新时段。
        registered = workflow.decide_registration(
            "synthetic-task-conflict",
            plan_version=planned.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(registered.schedule_written)
        self.assertEqual(
            repository.get("planning-schedule:synthetic-task-conflict").time_range,
            new_time,
        )
        self.assertEqual(len(repository.list_all()), 3)

    def test_new_conflict_during_wait_blocks_old_registration_and_replans(self):
        workflow, repository = build_workflow(free_task("synthetic-race"))
        before = repository.list_all()
        waiting = workflow.start("synthetic-race")
        self.assertIs(waiting.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)

        # 等待期间新增一条与目标时段冲突的固定日程。
        ScheduleService(repository).create(
            make_item(
                "synthetic-new-course",
                "临时调课",
                ScheduleKind.COURSE,
                span(THURSDAY, 10, 11, 30, 30),
            )
        )
        repository_after_add = repository.list_all()
        replanned = workflow.decide_registration(
            "synthetic-race",
            plan_version=waiting.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(replanned.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(replanned.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertEqual(replanned.plan_version, 2)
        self.assertEqual(replanned.replan_count, 1)
        self.assertFalse(replanned.schedule_written)
        self.assertIsNone(replanned.registered_item_id)
        self.assertIsNone(repository.get("planning-schedule:synthetic-race"))
        self.assertEqual(repository.list_all(), repository_after_add)
        self.assertIsInstance(replanned.request, CandidateSelectionRequest)
        for candidate in replanned.request.candidates:
            self.assertFalse(
                candidate.start < at(THURSDAY, 11, 30)
                and candidate.end > at(THURSDAY, 10, 30),
            )
        self.assertEqual(replanned.request.candidates[0].start, at(THURSDAY, 9))
        self.assertIsNone(replanned.simulated_communication)
        self.assertIsNone(replanned.registration_slot)

    def test_replan_limit_default_three_goes_to_manual_without_registration(self):
        workflow, repository = build_workflow(conflict_task())
        before = repository.list_all()
        task_id = "synthetic-task-conflict"
        run = workflow.start(task_id)
        slots = [
            span(WEDNESDAY, 14, 15),
            span(WEDNESDAY, 15, 16),
            span(WEDNESDAY, 14, 15, 30, 30),
        ]
        current = run
        for index, slot in enumerate(slots, start=1):
            chosen = workflow.choose_candidate(
                task_id, plan_version=current.plan_version, candidate_id="candidate-1"
            )
            confirmed = workflow.decide_communication(
                task_id,
                plan_version=chosen.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
            reply = RecruiterReply(
                task_id=task_id,
                plan_version=confirmed.plan_version,
                communication_id=confirmed.simulated_communication.communication_id,
                reply_type=RecruiterReplyType.PROPOSE_NEW_TIME,
                proposed_time=slot,
            )
            current = workflow.submit_recruiter_reply(task_id, reply)
            self.assertIs(current.stage, PlanningStage.AWAITING_INPUT)
            self.assertIs(current.waiting_type, WaitingType.CANDIDATE_SELECTION)
            self.assertEqual(current.plan_version, 1 + index)
            self.assertEqual(current.replan_count, index)

        chosen = workflow.choose_candidate(
            task_id, plan_version=current.plan_version, candidate_id="candidate-1"
        )
        confirmed = workflow.decide_communication(
            task_id,
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        over_limit_reply = RecruiterReply(
            task_id=task_id,
            plan_version=confirmed.plan_version,
            communication_id=confirmed.simulated_communication.communication_id,
            reply_type=RecruiterReplyType.PROPOSE_NEW_TIME,
            proposed_time=span(WEDNESDAY, 13, 14),
        )
        manual = workflow.submit_recruiter_reply(task_id, over_limit_reply)
        self.assertIs(manual.stage, PlanningStage.FINISHED)
        self.assertIs(manual.outcome, PlanningOutcome.MANUAL_REVIEW)
        self.assertIsNone(manual.request)
        self.assertEqual(manual.replan_count, 3)
        self.assertEqual(manual.plan_version, 4)
        self.assertFalse(manual.schedule_written)
        self.assertTrue(
            any("最大重规划次数（3）" in reason for reason in manual.manual_reasons)
        )
        self.assertEqual(repository.list_all(), before)

    def test_repeated_identical_plan_goes_to_manual_review_without_registration(self):
        workflow, repository = build_workflow(conflict_task())
        before = repository.list_all()
        task_id = "synthetic-task-conflict"
        run = workflow.start(task_id)
        chosen = workflow.choose_candidate(
            task_id, plan_version=run.plan_version, candidate_id="candidate-1"
        )
        confirmed = workflow.decide_communication(
            task_id,
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        same_slot = span(WEDNESDAY, 14, 15)
        first = workflow.submit_recruiter_reply(
            task_id,
            RecruiterReply(
                task_id=task_id,
                plan_version=confirmed.plan_version,
                communication_id=confirmed.simulated_communication.communication_id,
                reply_type=RecruiterReplyType.PROPOSE_NEW_TIME,
                proposed_time=same_slot,
            ),
        )
        self.assertEqual(first.plan_version, 2)
        self.assertIs(first.waiting_type, WaitingType.CANDIDATE_SELECTION)
        # 下一轮对同一个目标时段再次提议，重规划得到完全相同的方案。
        chosen = workflow.choose_candidate(
            task_id, plan_version=first.plan_version, candidate_id="candidate-1"
        )
        confirmed = workflow.decide_communication(
            task_id,
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        manual = workflow.submit_recruiter_reply(
            task_id,
            RecruiterReply(
                task_id=task_id,
                plan_version=confirmed.plan_version,
                communication_id=confirmed.simulated_communication.communication_id,
                reply_type=RecruiterReplyType.PROPOSE_NEW_TIME,
                proposed_time=same_slot,
            ),
        )
        self.assertIs(manual.stage, PlanningStage.FINISHED)
        self.assertIs(manual.outcome, PlanningOutcome.MANUAL_REVIEW)
        self.assertEqual(manual.replan_count, 2)
        self.assertTrue(
            any("完全相同" in reason for reason in manual.manual_reasons)
        )
        self.assertFalse(manual.schedule_written)
        self.assertEqual(repository.list_all(), before)

    def test_mixing_resume_methods_or_invalid_parameter_types_is_refused(self):
        workflow, repository = build_workflow(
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
        with self.assertRaises(PlanningWaitingTypeMismatchError):
            workflow.submit_recruiter_reply(
                "synthetic-mix-free",
                RecruiterReply(
                    task_id="synthetic-mix-free",
                    plan_version=free.plan_version,
                    communication_id="anything",
                    reply_type=RecruiterReplyType.ACCEPT,
                ),
            )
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
        with self.assertRaises(PlanningWorkflowError):
            workflow.submit_recruiter_reply("synthetic-mix-free", {"task_id": "x"})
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
        workflow, repository = build_workflow(free_task())
        empty = workflow.inspect("synthetic-not-started")
        self.assertIs(empty.stage, PlanningStage.NOT_STARTED)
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
        with self.assertRaises(PlanningNotStartedError):
            workflow.resume_execution("synthetic-not-started")

        missing = workflow.start("synthetic-missing")
        self.assertIs(missing.stage, PlanningStage.FINISHED)
        self.assertIs(missing.outcome, PlanningOutcome.INVALID)
        self.assertIsNone(missing.request)
        self.assertIn("不存在", missing.invalid_reason)
        self.assertFalse(missing.schedule_written)

    def test_no_feasible_slot_goes_to_manual_review_without_candidates_or_registration(self):
        workflow, repository = build_workflow(
            conflict_task(candidate_windows=[span(WEDNESDAY, 16, 17)])
        )
        before = repository.list_all()
        run = workflow.start("synthetic-task-conflict")
        self.assertIs(run.stage, PlanningStage.FINISHED)
        self.assertIs(run.outcome, PlanningOutcome.MANUAL_REVIEW)
        self.assertIsNone(run.waiting_type)
        self.assertIsNone(run.request)
        self.assertEqual(run.candidates, [])
        self.assertTrue(run.manual_reasons)
        self.assertIs(run.decision_outcome, DecisionOutcome.MANUAL_REQUIRED)
        self.assertFalse(run.schedule_written)
        self.assertIn("转人工", run.note)
        self.assertEqual(repository.list_all(), before)

    def test_different_tasks_are_isolated_by_planning_thread_id(self):
        workflow, repository = build_workflow(
            free_task("synthetic-task-a"),
            conflict_task("synthetic-task-b"),
        )
        self.assertEqual(
            SchedulePlanningWorkflow.thread_config("synthetic-task-a"),
            {"configurable": {"thread_id": "planning:synthetic-task-a"}},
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
        self.assertIs(approved_a.outcome, PlanningOutcome.REGISTERED)
        # 任务 A 登记后，任务 B 的检查点状态保持原样，仍停在候选选择。
        self.assertEqual(workflow.inspect("synthetic-task-b").model_dump(), b_snapshot)

        chosen_b = workflow.choose_candidate(
            "synthetic-task-b",
            plan_version=run_b.plan_version,
            candidate_id="candidate-2",
        )
        self.assertIs(chosen_b.waiting_type, WaitingType.COMMUNICATION_CONFIRMATION)
        self.assertIs(
            workflow.inspect("synthetic-task-a").outcome,
            PlanningOutcome.REGISTERED,
        )
        confirmed_b = workflow.decide_communication(
            "synthetic-task-b",
            plan_version=chosen_b.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(confirmed_b.waiting_type, WaitingType.RECRUITER_REPLY)
        self.assertIs(
            workflow.inspect("synthetic-task-a").outcome,
            PlanningOutcome.REGISTERED,
        )
        # 只有任务 A 的日程被登记；B 仍在等待回复，尚未写入。
        self.assertEqual(len(repository.list_all()), len(before) + 1)
        self.assertIsNone(repository.get("planning-schedule:synthetic-task-b"))
        self.assertIsNotNone(repository.get("planning-schedule:synthetic-task-a"))

    def test_execution_interruption_is_distinguishable_and_resume_does_not_skip_approval(self):
        flaky = FlakyScheduleRepository(seeded_repository())
        workflow, repository = build_workflow(
            free_task("synthetic-interrupted"), repository=flaky
        )
        waiting = workflow.start("synthetic-interrupted")
        self.assertIs(waiting.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        with self.assertRaises(RuntimeError):
            workflow.decide_registration(
                "synthetic-interrupted",
                plan_version=waiting.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )

        interrupted = workflow.inspect("synthetic-interrupted")
        self.assertIs(interrupted.stage, PlanningStage.INTERRUPTED)
        self.assertIsNone(interrupted.outcome)
        self.assertIsNone(interrupted.request)
        self.assertIn("register_schedule", interrupted.pending_nodes)
        self.assertIn("执行中断", interrupted.note)
        self.assertFalse(interrupted.schedule_written)
        self.assertIsNone(repository.get("planning-schedule:synthetic-interrupted"))

        # 中断状态下不能伪装成等待用户输入，也不能跳过已有批准重新确认。
        with self.assertRaises(PlanningWaitingTypeMismatchError):
            workflow.decide_registration(
                "synthetic-interrupted",
                plan_version=waiting.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
        resumed = workflow.resume_execution("synthetic-interrupted")
        self.assertIs(resumed.stage, PlanningStage.FINISHED)
        self.assertIs(resumed.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(resumed.schedule_written)
        self.assertEqual(len(repository.list_all()), 3)
        with self.assertRaises(PlanningNotResumableError):
            workflow.resume_execution("synthetic-interrupted")

    def test_existing_stable_schedule_id_with_different_content_is_not_overwritten(self):
        repository = seeded_repository()
        stable_id = "planning-schedule:synthetic-task-free"
        existing = make_item(
            stable_id,
            "已有的其他日程",
            ScheduleKind.PERSONAL,
            span(THURSDAY, 16, 17),
        )
        ScheduleService(repository).create(existing)
        before = repository.list_all()
        workflow, _ = build_workflow(
            free_task("synthetic-task-free"), repository=repository
        )
        waiting = workflow.start("synthetic-task-free")
        self.assertIs(waiting.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        blocked = workflow.decide_registration(
            "synthetic-task-free",
            plan_version=waiting.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(blocked.stage, PlanningStage.FINISHED)
        self.assertIs(blocked.outcome, PlanningOutcome.MANUAL_REVIEW)
        self.assertFalse(blocked.schedule_written)
        self.assertTrue(any("拒绝覆盖" in reason for reason in blocked.manual_reasons))
        self.assertEqual(repository.get(stable_id), existing)
        self.assertEqual(repository.list_all(), before)

    def test_accepted_candidate_conflict_replans_instead_of_registering_freed_invitation(self):
        workflow, repository = build_workflow(conflict_task())
        task_id = "synthetic-task-conflict"
        original_invitation = span(WEDNESDAY, 14, 15, 30, 30)

        run = workflow.start(task_id)
        chosen = workflow.choose_candidate(
            task_id, plan_version=run.plan_version, candidate_id="candidate-2"
        )
        confirmed = workflow.decide_communication(
            task_id,
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        accepted = workflow.submit_recruiter_reply(
            task_id,
            RecruiterReply(
                task_id=task_id,
                plan_version=confirmed.plan_version,
                communication_id=confirmed.simulated_communication.communication_id,
                reply_type=RecruiterReplyType.ACCEPT,
            ),
        )
        self.assertIs(accepted.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertEqual(accepted.registration_source, "recruiter_accepted")
        self.assertEqual(accepted.target.time_range, span(THURSDAY, 14, 15))
        self.assertIsNotNone(accepted.recruiter_accepted_slot)
        self.assertEqual(accepted.recruiter_accepted_slot.start, at(THURSDAY, 14))

        schedule_service = ScheduleService(repository)
        course = repository.get("synthetic-course-db")
        schedule_service.update(
            course.model_copy(
                update={"time_range": span(18, 14, 16), "updated_at": NOW}
            )
        )
        # 原始邀请时段现在确实空闲。
        self.assertFalse(
            schedule_service.check_conflicts(
                original_invitation, buffer_minutes=15
            ).has_conflict
        )
        # 但招聘方已接受的候选时段出现了新冲突。
        schedule_service.create(
            make_item(
                "synthetic-new-conflict",
                "临时新增日程",
                ScheduleKind.PERSONAL,
                span(THURSDAY, 14, 15, 30, 30),
            )
        )
        self.assertEqual(
            schedule_service.find_free(
                span(THURSDAY, 14, 15), min_minutes=60, buffer_minutes=0
            ),
            [],
        )

        replanned = workflow.decide_registration(
            task_id,
            plan_version=accepted.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(replanned.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(replanned.waiting_type, WaitingType.CANDIDATE_SELECTION)
        self.assertEqual(replanned.plan_version, 2)
        self.assertEqual(replanned.replan_count, 1)
        self.assertIs(replanned.decision_outcome, DecisionOutcome.CANDIDATES_FOUND)
        self.assertIsNone(replanned.outcome)
        # 当前规划目标仍是招聘方已接受的候选时段；原始邀请时间不会因空闲而被登记。
        self.assertEqual(replanned.target.time_range, span(THURSDAY, 14, 15))
        self.assertIsNone(replanned.recruiter_accepted_slot)
        self.assertIsNone(replanned.registration_slot)
        self.assertIsNone(replanned.selected_candidate_id)
        self.assertIsNone(replanned.simulated_communication)
        self.assertFalse(replanned.schedule_written)
        self.assertIsNone(repository.get(f"planning-schedule:{task_id}"))
        for candidate in replanned.request.candidates:
            self.assertNotEqual(
                (candidate.start, candidate.end),
                (original_invitation.start, original_invitation.end),
            )
        self.assertTrue(all(candidate.start.date() == at(THURSDAY, 0).date() for candidate in replanned.request.candidates))

    def test_rejected_slot_is_blocked_on_no_conflict_unless_recruiter_reproposes_it(self):
        task = free_task("synthetic-rejected-no-conflict")
        repository = seeded_repository()
        source = MemoryPlanningTaskSource()
        source.add(task)
        rejected_slot = {
            "start": at(THURSDAY, 10).isoformat(),
            "end": at(THURSDAY, 11).isoformat(),
        }
        nodes = SchedulePlanningNodes(source, repository, clock=lambda: NOW)
        blocked = nodes.analyze(
            {
                "task_id": task.task_id,
                "plan_version": 1,
                "target": task.target.model_dump(mode="json"),
                "rejected_slots": [rejected_slot],
            }
        )
        self.assertEqual(blocked["outcome"], PlanningOutcome.MANUAL_REVIEW.value)
        self.assertEqual(blocked["waiting_type"], "")
        self.assertEqual(blocked["registration_slot"], {})
        self.assertEqual(blocked["registration_source"], "")
        self.assertTrue(any("已拒绝" in reason for reason in blocked["manual_reasons"]))

        # 明确重新提出时，才解除旧拒绝；仍需用户确认并走受控登记。
        workflow, repository = build_workflow(conflict_task())
        task_id = "synthetic-task-conflict"
        run = workflow.start(task_id)
        chosen = workflow.choose_candidate(
            task_id, plan_version=run.plan_version, candidate_id="candidate-1"
        )
        confirmed = workflow.decide_communication(
            task_id,
            plan_version=chosen.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        rejected = workflow.submit_recruiter_reply(
            task_id,
            RecruiterReply(
                task_id=task_id,
                plan_version=confirmed.plan_version,
                communication_id=confirmed.simulated_communication.communication_id,
                reply_type=RecruiterReplyType.REJECT,
            ),
        )
        self.assertEqual(rejected.plan_version, 2)
        self.assertEqual(rejected.replan_count, 1)
        self.assertNotIn(
            (at(THURSDAY, 9), at(THURSDAY, 10)),
            [(c.start, c.end) for c in rejected.request.candidates],
        )

        # 第二轮选择剩余候选、确认沟通，再由招聘方明确重新提出此前被拒绝的时段。
        second_choice = workflow.choose_candidate(
            task_id, plan_version=rejected.plan_version, candidate_id="candidate-2"
        )
        second_confirmed = workflow.decide_communication(
            task_id,
            plan_version=second_choice.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        reproposed = workflow.submit_recruiter_reply(
            task_id,
            RecruiterReply(
                task_id=task_id,
                plan_version=second_confirmed.plan_version,
                communication_id=second_confirmed.simulated_communication.communication_id,
                reply_type=RecruiterReplyType.PROPOSE_NEW_TIME,
                proposed_time=span(THURSDAY, 9, 10),
            ),
        )
        self.assertIs(reproposed.stage, PlanningStage.AWAITING_INPUT)
        self.assertIs(reproposed.waiting_type, WaitingType.REGISTRATION_CONFIRMATION)
        self.assertIs(reproposed.decision_outcome, DecisionOutcome.NO_CONFLICT)
        self.assertEqual(reproposed.plan_version, 3)
        self.assertEqual(reproposed.replan_count, 2)
        self.assertEqual(reproposed.target.time_range, span(THURSDAY, 9, 10))
        self.assertIsInstance(reproposed.request, RegistrationConfirmationRequest)
        self.assertFalse(reproposed.schedule_written)

        registered = workflow.decide_registration(
            task_id,
            plan_version=reproposed.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
        self.assertIs(registered.outcome, PlanningOutcome.REGISTERED)
        self.assertTrue(registered.schedule_written)
        self.assertEqual(
            repository.get(f"planning-schedule:{task_id}").time_range,
            span(THURSDAY, 9, 10),
        )


if __name__ == "__main__":
    unittest.main()
