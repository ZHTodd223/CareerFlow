"""SQLite 检查点跨进程验证的小型合成场景工作进程（测试夹具，不是生产入口）。

检查点只保存图状态与中断载荷；任务来源与日程仓储是内存实现，因此在每个进程中
用相同的合成数据重建。这正体现了"检查点持久化"与"业务数据持久化"是两件事。
"""
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from career.planning import PlanningPreference, PreferenceDirection, TargetSchedule
from career.schedule import ScheduleItem, TimeRange
from career.schedule.models import ScheduleFlexibility, ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.workflows.checkpoint import sqlite_checkpointer
from career.workflows.planning_state import (
    ConfirmationDecision,
    PlanningOutcome,
    PlanningStage,
    PlanningTask,
    RecruiterReply,
    RecruiterReplyType,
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
    return TimeRange(start=at(day, start_hour, start_minute), end=at(day, end_hour, end_minute))


def build_environment(task_id: str):
    repository = MemoryScheduleRepository()
    schedule_service = ScheduleService(repository)
    for item_id, title, kind, time_range in (
        ("synthetic-course-db", "数据库系统（必修课）", ScheduleKind.COURSE, span(WEDNESDAY, 14, 16)),
        ("synthetic-exam-a", "A 公司线上笔试", ScheduleKind.EXAM, span(WEDNESDAY, 16, 17)),
    ):
        schedule_service.create(
            ScheduleItem(
                item_id=item_id,
                title=title,
                kind=kind,
                flexibility=ScheduleFlexibility.FIXED,
                time_range=time_range,
                created_at=CREATED_AT,
                updated_at=CREATED_AT,
            )
        )
    tasks = MemoryPlanningTaskSource()
    tasks.add(
        PlanningTask(
            task_id=task_id,
            target=TargetSchedule(
                title="B 公司技术面试", time_range=span(WEDNESDAY, 14, 15, 30, 30)
            ),
            candidate_windows=[span(THURSDAY, 9, 12), span(THURSDAY, 14, 17)],
            buffer_minutes=15,
            preferences=PlanningPreference(direction=PreferenceDirection.EARLIER),
        )
    )
    return tasks, repository


def run_worker(action: str, checkpoint_path: str, task_id: str) -> dict:
    tasks, repository = build_environment(task_id)
    with sqlite_checkpointer(checkpoint_path) as saver:
        workflow = SchedulePlanningWorkflow(
            tasks, repository, checkpointer=saver, clock=lambda: NOW
        )
        if action == "start":
            run = workflow.start(task_id)
            assert run.stage is PlanningStage.AWAITING_INPUT
            assert run.waiting_type is WaitingType.CANDIDATE_SELECTION
            assert run.request is not None and run.request.kind == "candidate_selection"
            return {
                "stage": run.stage.value,
                "waiting_type": run.waiting_type.value,
                "plan_version": run.plan_version,
                "candidate_ids": [c.candidate_id for c in run.request.candidates],
                "request_kind": run.request.kind,
            }

        if action == "resume":
            waiting = workflow.inspect(task_id)
            assert waiting.stage is PlanningStage.AWAITING_INPUT
            assert waiting.waiting_type is WaitingType.CANDIDATE_SELECTION
            assert waiting.plan_version == 1
            assert waiting.request is not None
            before = {
                "stage": waiting.stage.value,
                "waiting_type": waiting.waiting_type.value,
                "plan_version": waiting.plan_version,
                "candidate_ids": [c.candidate_id for c in waiting.request.candidates],
                "request_kind": waiting.request.kind,
            }
            chosen = workflow.choose_candidate(
                task_id, plan_version=waiting.plan_version, candidate_id="candidate-2"
            )
            assert chosen.waiting_type is WaitingType.COMMUNICATION_CONFIRMATION
            confirmed = workflow.decide_communication(
                task_id,
                plan_version=chosen.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
            assert confirmed.waiting_type is WaitingType.RECRUITER_REPLY
            reply = RecruiterReply(
                task_id=task_id,
                plan_version=confirmed.plan_version,
                communication_id=confirmed.simulated_communication.communication_id,
                reply_type=RecruiterReplyType.ACCEPT,
            )
            accepted = workflow.submit_recruiter_reply(task_id, reply)
            assert accepted.waiting_type is WaitingType.REGISTRATION_CONFIRMATION
            registered = workflow.decide_registration(
                task_id,
                plan_version=accepted.plan_version,
                decision=ConfirmationDecision.APPROVED,
            )
            assert registered.outcome is PlanningOutcome.REGISTERED
            assert registered.schedule_written
            item = repository.get(registered.registered_item_id)
            assert item is not None
            return {
                "inspected_before": before,
                "outcome": registered.outcome.value,
                "registered_item_id": registered.registered_item_id,
                "registered_start": item.time_range.start.isoformat(),
                "registered_end": item.time_range.end.isoformat(),
                "repository_count": len(repository.list_all()),
            }
    raise ValueError(f"unknown action: {action}")


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print("usage: planning_sqlite_worker.py <start|resume> <checkpoint_path> <task_id>", file=sys.stderr)
        return 2
    result = run_worker(argv[1], argv[2], argv[3])
    print("RESULT_JSON=" + json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
