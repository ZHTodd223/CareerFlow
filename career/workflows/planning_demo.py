r"""L5-B2 日程规划工作流演示入口：回复处理、动态重规划与受控登记。

**演示脚本，不是生产入口。** 全部为合成数据与模拟回复；不发送真实邮件、不调用
模型、不接入真实邮箱。日程登记只发生在内存 ``MemoryScheduleRepository`` 中，
由现有 ``ScheduleService`` 完成，进程退出即丢。

运行方式（在项目根目录）::

    .venvScriptspython.exe -m career.workflows.planning_demo

也可以只跑一个场景::

    .venvScriptspython.exe -m career.workflows.planning_demo free
    .venvScriptspython.exe -m career.workflows.planning_demo conflict
    .venvScriptspython.exe -m career.workflows.planning_demo replan
    .venvScriptspython.exe -m career.workflows.planning_demo manual
"""
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from langgraph.checkpoint.memory import InMemorySaver

from career.planning import PlanningPreference, PreferenceDirection, TargetSchedule
from career.schedule import ScheduleItem, TimeRange
from career.schedule.models import ScheduleFlexibility, ScheduleKind
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.workflows.planning_state import (
    CandidateSelectionRequest,
    CommunicationConfirmationRequest,
    ConfirmationDecision,
    PlanningOutcome,
    PlanningTask,
    RecruiterReply,
    RecruiterReplyRequest,
    RecruiterReplyType,
    RegistrationConfirmationRequest,
)
from career.workflows.planning_stores import MemoryPlanningTaskSource
from career.workflows.schedule_planning import SchedulePlanningWorkflow

BEIJING = ZoneInfo("Asia/Shanghai")
WEDNESDAY = 16
THURSDAY = 17
CREATED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING)
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=BEIJING)
BANNER = "=" * 76


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def span(day: int, start_hour: int, end_hour: int, start_minute: int = 0, end_minute: int = 0) -> TimeRange:
    return TimeRange(start=at(day, start_hour, start_minute), end=at(day, end_hour, end_minute))


def fmt(moment: datetime) -> str:
    return moment.strftime("%m-%d %H:%M")


def seeded_repository() -> MemoryScheduleRepository:
    repository = MemoryScheduleRepository()
    service = ScheduleService(repository)
    for item_id, title, kind, time_range in (
        ("synthetic-course-db", "数据库系统（必修课）", ScheduleKind.COURSE, span(WEDNESDAY, 14, 16)),
        ("synthetic-exam-a", "A 公司线上笔试", ScheduleKind.EXAM, span(WEDNESDAY, 16, 17)),
    ):
        service.create(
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
    return repository


def free_task() -> PlanningTask:
    return PlanningTask(
        task_id="synthetic-task-free",
        target=TargetSchedule(title="B 公司技术面试", time_range=span(THURSDAY, 10, 11)),
        candidate_windows=[span(THURSDAY, 9, 12)],
        buffer_minutes=15,
    )


def conflict_task() -> PlanningTask:
    return PlanningTask(
        task_id="synthetic-task-conflict",
        target=TargetSchedule(
            title="B 公司技术面试", time_range=span(WEDNESDAY, 14, 15, 30, 30)
        ),
        candidate_windows=[span(THURSDAY, 9, 12), span(THURSDAY, 14, 17)],
        buffer_minutes=15,
        preferences=PlanningPreference(direction=PreferenceDirection.EARLIER),
    )


def manual_task() -> PlanningTask:
    return PlanningTask(
        task_id="synthetic-task-manual",
        target=TargetSchedule(title="C 公司技术面试", time_range=span(WEDNESDAY, 14, 15, 30, 30)),
        candidate_windows=[span(WEDNESDAY, 16, 17)],
        buffer_minutes=15,
    )


def build(*tasks: PlanningTask):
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
    return workflow, repository


def print_run(run) -> None:
    stage = run.stage.value
    waiting = run.waiting_type.value if run.waiting_type else "-"
    outcome = run.outcome.value if run.outcome else "-"
    print(
        f"  [状态] stage={stage} waiting={waiting} outcome={outcome} "
        f"plan_version={run.plan_version} replans={run.replan_count}"
    )
    if run.request is not None:
        request = run.request
        if isinstance(request, RegistrationConfirmationRequest):
            print(
                f"    登记确认（source={request.source}）: 「{request.title}」 "
                f"{fmt(request.start)} – {fmt(request.end)}（{request.duration_minutes} 分钟）"
            )
        elif isinstance(request, CandidateSelectionRequest):
            conflict_text = "；".join(request.conflict_details)
            print(f"    冲突: {conflict_text}")
            for candidate in request.candidates:
                print(
                    f"      {candidate.candidate_id}  {fmt(candidate.start)} – "
                    f"{fmt(candidate.end)}（{candidate.duration_minutes} 分钟）"
                )
        elif isinstance(request, CommunicationConfirmationRequest):
            print(
                f"    模拟改期沟通确认: {request.candidate.candidate_id} "
                f"{fmt(request.candidate.start)} – {fmt(request.candidate.end)} "
                f"simulated={request.simulated} channel={request.channel}"
            )
        elif isinstance(request, RecruiterReplyRequest):
            print(
                f"    等待招聘方模拟回复: {request.candidate.candidate_id} "
                f"communication_id={request.communication_id}"
            )
        print(f"    说明: {request.message}")
    print(f"  说明: {run.note}")
    if run.registration_slot is not None:
        print(
            f"  登记槽位: {fmt(run.registration_slot.start)} – {fmt(run.registration_slot.end)}"
        )
    if run.simulated_communication is not None:
        communication = run.simulated_communication
        print(
            f"  模拟沟通记录: communication_id={communication.communication_id}, "
            f"simulated={communication.simulated}, channel={communication.channel}, "
            f"real_email_sent={communication.real_email_sent}"
        )
    if run.registered_item_id:
        print(f"  已登记日程: {run.registered_item_id}（schedule_written={run.schedule_written}）")
    if run.outcome is PlanningOutcome.MANUAL_REVIEW:
        for reason in run.manual_reasons:
            print(f"    - {reason}")


def scenario_free() -> None:
    print()
    print(BANNER)
    print("场景一：无冲突 → 等待确认登记 → 批准后由 ScheduleService 登记")
    print(BANNER)
    workflow, repository = build(free_task())
    print(f"  登记前日程数: {len(repository.list_all())}")
    run = workflow.start("synthetic-task-free")
    print_run(run)
    registered = workflow.decide_registration(
        "synthetic-task-free",
        plan_version=run.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    print("  [恢复] 用户确认登记后：")
    print_run(registered)
    print(f"  登记后日程数: {len(repository.list_all())}")
    repeated = workflow.decide_registration(
        "synthetic-task-free",
        plan_version=registered.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    print(f"  重复确认后日程数: {len(repository.list_all())}（{repeated.outcome.value}，不重复创建）")


def scenario_conflict() -> None:
    print()
    print(BANNER)
    print("场景二：有冲突 → 选候选 → 确认模拟沟通 → 招聘方接受 → 用户最终确认 → 登记")
    print(BANNER)
    workflow, repository = build(conflict_task())
    task_id = "synthetic-task-conflict"
    run = workflow.start(task_id)
    print_run(run)
    chosen = workflow.choose_candidate(
        task_id, plan_version=run.plan_version, candidate_id="candidate-1"
    )
    print("  [恢复] 用户选择 candidate-1 后：")
    print_run(chosen)
    confirmed = workflow.decide_communication(
        task_id,
        plan_version=chosen.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    print("  [恢复] 用户确认模拟改期沟通后：")
    print_run(confirmed)
    reply = RecruiterReply(
        task_id=task_id,
        plan_version=confirmed.plan_version,
        communication_id=confirmed.simulated_communication.communication_id,
        reply_type=RecruiterReplyType.ACCEPT,
    )
    accepted = workflow.submit_recruiter_reply(task_id, reply)
    print("  [恢复] 招聘方模拟回复 ACCEPT 后：")
    print_run(accepted)
    registered = workflow.decide_registration(
        task_id,
        plan_version=accepted.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    print("  [恢复] 用户最终确认登记后：")
    print_run(registered)
    print(f"  日程数: {len(repository.list_all())}")


def scenario_replan() -> None:
    print()
    print(BANNER)
    print("场景三：招聘方提议新时段 → 重规划（plan_version+1）→ 重新等待用户确认 → 登记")
    print(BANNER)
    workflow, repository = build(conflict_task())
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
    reply = RecruiterReply(
        task_id=task_id,
        plan_version=confirmed.plan_version,
        communication_id=confirmed.simulated_communication.communication_id,
        reply_type=RecruiterReplyType.PROPOSE_NEW_TIME,
        proposed_time=span(THURSDAY, 15, 16),
    )
    replanned = workflow.submit_recruiter_reply(task_id, reply)
    print("  [恢复] 招聘方模拟回复 PROPOSE_NEW_TIME(周四 15:00–16:00) 后：")
    print_run(replanned)
    registered = workflow.decide_registration(
        task_id,
        plan_version=replanned.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    print("  [恢复] 用户重新确认登记后：")
    print_run(registered)
    print(f"  日程数: {len(repository.list_all())}")


def scenario_manual() -> None:
    print()
    print(BANNER)
    print("场景四：无可行候选 → 转人工处理（不登记、不编造空档）")
    print(BANNER)
    workflow, repository = build(manual_task())
    run = workflow.start("synthetic-task-manual")
    print_run(run)
    print(f"  日程数: {len(repository.list_all())}（未变化）")


SCENARIOS = {
    "free": scenario_free,
    "conflict": scenario_conflict,
    "replan": scenario_replan,
    "manual": scenario_manual,
}


def main(argv: list[str]) -> int:
    names = argv[1:] or list(SCENARIOS)
    unknown = [name for name in names if name not in SCENARIOS]
    if unknown:
        unknown_text = ", ".join(unknown)
        available_text = ", ".join(SCENARIOS)
        print(f"未知场景：{unknown_text}")
        print(f"可用场景：{available_text}")
        return 2
    for name in names:
        SCENARIOS[name]()
    print()
    print("以上全部为合成数据与模拟回复：未发送真实邮件；日程只写入演示用的内存仓储。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
