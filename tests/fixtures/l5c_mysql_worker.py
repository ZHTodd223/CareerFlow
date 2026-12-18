"""L5-C 真实 MySQL 跨进程验收小工作进程（测试夹具，不是生产入口）。"""
import json
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from career.db.planning_repository import MySQLPlanningStore
from career.db.session import MySQLConfig, MySQLDatabase
from career.planning import TargetSchedule
from career.schedule.models import ScheduleFlexibility, ScheduleItem, ScheduleKind, TimeRange
from career.schedule.mysql_repository import MySQLScheduleRepository
from career.schedule.service import ScheduleService
from career.workflows.planning_service import PlanningWorkflowService
from career.workflows.planning_state import (
    ConfirmationDecision,
    PlanningOutcome,
    PlanningStage,
    PlanningTask,
    PlanningTaskLink,
    RecruiterReply,
    RecruiterReplyType,
    WaitingType,
)

BEIJING = ZoneInfo("Asia/Shanghai")


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def span(day: int, start_hour: int, end_hour: int) -> TimeRange:
    return TimeRange(start=at(day, start_hour), end=at(day, end_hour))


def build_service(checkpoint_path: str):
    config = MySQLConfig.from_env()
    database = MySQLDatabase(config)
    store = MySQLPlanningStore(database)
    repository = MySQLScheduleRepository(database)
    return store, repository, PlanningWorkflowService(
        store, repository, checkpoint_path=checkpoint_path
    )


def start_waiting_reply(checkpoint_path: str, task_id: str) -> dict:
    store, repository, service = build_service(checkpoint_path)
    if repository.get("l5c-existing-class") is None:
        ScheduleService(repository).create(
            ScheduleItem(
                item_id="l5c-existing-class",
                title="L5-C 合成既有课程",
                kind=ScheduleKind.COURSE,
                flexibility=ScheduleFlexibility.FIXED,
                time_range=TimeRange(start=at(18, 14, 30), end=at(18, 16, 0)),
                created_at=at(18, 8, 0),
                updated_at=at(18, 8, 0),
            )
        )
    link = PlanningTaskLink(
        account_id="primary",
        mailbox="INBOX",
        event_id="l5c-origin-event",
        source_message_id="<l5c-origin@example.invalid>",
        event_type="interview",
    )
    if store.get_task(task_id) is None:
        store.add_task(
            PlanningTask(
                task_id=task_id,
                target=TargetSchedule(
                    title="L5-C 合成面试",
                    kind=ScheduleKind.INTERVIEW,
                    time_range=TimeRange(start=at(18, 14), end=at(18, 15)),
                ),
                candidate_windows=[span(19, 9, 12), span(19, 14, 17)],
                buffer_minutes=0,
            ),
            link=link,
        )
    run = service.inspect(task_id)
    if run.stage is PlanningStage.NOT_STARTED:
        run = service.start(task_id)
    if run.waiting_type is WaitingType.CANDIDATE_SELECTION:
        chosen = run.candidates[0].candidate_id
        run = service.choose_candidate(
            task_id, plan_version=run.plan_version, candidate_id=chosen
        )
    if run.waiting_type is WaitingType.COMMUNICATION_CONFIRMATION:
        run = service.decide_communication(
            task_id,
            plan_version=run.plan_version,
            decision=ConfirmationDecision.APPROVED,
        )
    assert run.stage is PlanningStage.AWAITING_INPUT
    assert run.waiting_type is WaitingType.RECRUITER_REPLY
    return {
        "stage": run.stage.value,
        "waiting_type": run.waiting_type.value,
        "plan_version": run.plan_version,
        "communication_id": run.simulated_communication.communication_id,
        "task_persisted": store.get_task(task_id) is not None,
    }


def resume_and_register(checkpoint_path: str, task_id: str) -> dict:
    store, repository, service = build_service(checkpoint_path)
    waiting = service.inspect(task_id)
    assert waiting.stage is PlanningStage.AWAITING_INPUT
    assert waiting.waiting_type is WaitingType.RECRUITER_REPLY
    reply = RecruiterReply(
        task_id=task_id,
        plan_version=waiting.plan_version,
        communication_id=waiting.simulated_communication.communication_id,
        reply_type=RecruiterReplyType.ACCEPT,
    )
    accepted = service.submit_recruiter_reply(task_id, reply)
    assert accepted.waiting_type is WaitingType.REGISTRATION_CONFIRMATION
    registered = service.decide_registration(
        task_id,
        plan_version=accepted.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    assert registered.outcome is PlanningOutcome.REGISTERED
    assert registered.schedule_written
    assert store.get_registration(task_id) is not None
    return {
        "outcome": registered.outcome.value,
        "registered_item_id": registered.registered_item_id,
        "schedule_count": len(repository.list_all()),
        "registration_task_id": store.get_registration(task_id).task_id,
        "plan_version": registered.plan_version,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print("usage: l5c_mysql_worker.py <start_waiting_reply|resume_and_register> <checkpoint_path> <task_id>", file=sys.stderr)
        return 2
    action, checkpoint_path, task_id = argv[1:]
    if action == "start_waiting_reply":
        result = start_waiting_reply(checkpoint_path, task_id)
    elif action == "resume_and_register":
        result = resume_and_register(checkpoint_path, task_id)
    else:
        raise ValueError(f"unknown action: {action}")
    print("RESULT_JSON=" + json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
