r"""L5-B1 日程规划工作流演示入口：多个 interrupt 的暂停与恢复。

**演示脚本，不是生产入口。** 所有日程、面试邀请与任务都是合成数据；使用
LangGraph 的 InMemorySaver，进程退出即丢。本阶段不写日程、不发真实邮件、
不调用模型、不接入真实邮箱。

运行方式（在项目根目录）::

    .venv\Scripts\python.exe -m career.workflows.planning_demo

也可以只跑一个场景::

    .venv\Scripts\python.exe -m career.workflows.planning_demo free
    .venv\Scripts\python.exe -m career.workflows.planning_demo conflict
    .venv\Scripts\python.exe -m career.workflows.planning_demo manual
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
    RegistrationConfirmationRequest,
)
from career.workflows.planning_stores import MemoryPlanningTaskSource
from career.workflows.schedule_planning import SchedulePlanningWorkflow

BEIJING = ZoneInfo("Asia/Shanghai")
WEDNESDAY = 16
THURSDAY = 17
CREATED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING)
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=BEIJING)
BANNER = "=" * 72


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def span(day: int, start_hour: int, end_hour: int, start_minute: int = 0, end_minute: int = 0) -> TimeRange:
    return TimeRange(start=at(day, start_hour, start_minute), end=at(day, end_hour, end_minute))


def fmt(moment: datetime) -> str:
    return moment.strftime("%m-%d %H:%M")


def seed_repository() -> MemoryScheduleRepository:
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


def seed_tasks() -> MemoryPlanningTaskSource:
    source = MemoryPlanningTaskSource()
    source.add(
        PlanningTask(
            task_id="synthetic-task-free",
            target=TargetSchedule(
                title="B 公司技术面试", time_range=span(THURSDAY, 10, 11)
            ),
            candidate_windows=[span(THURSDAY, 9, 12)],
            buffer_minutes=15,
        )
    )
    source.add(
        PlanningTask(
            task_id="synthetic-task-conflict",
            target=TargetSchedule(
                title="B 公司技术面试", time_range=span(WEDNESDAY, 14, 15, 30, 30)
            ),
            candidate_windows=[span(THURSDAY, 9, 12), span(THURSDAY, 14, 17)],
            buffer_minutes=15,
            preferences=PlanningPreference(direction=PreferenceDirection.EARLIER),
        )
    )
    source.add(
        PlanningTask(
            task_id="synthetic-task-manual",
            target=TargetSchedule(
                title="C 公司技术面试", time_range=span(WEDNESDAY, 14, 15, 30, 30)
            ),
            candidate_windows=[span(WEDNESDAY, 16, 17)],
            buffer_minutes=15,
        )
    )
    return source


def print_run(run) -> None:
    if run.request is not None:
        print(f"  [暂停] 等待类型: {run.waiting_type.value}（方案版本 {run.plan_version}）")
        if isinstance(run.request, RegistrationConfirmationRequest):
            print(
                f"    登记确认: 「{run.request.title}」 "
                f"{fmt(run.request.start)} – {fmt(run.request.end)}"
            )
            print(f"    说明: {run.request.message}")
        elif isinstance(run.request, CandidateSelectionRequest):
            conflict_text = "；".join(run.request.conflict_details)
            print(f"    冲突: {conflict_text}")
            print("    当前版本的真实候选:")
            for candidate in run.request.candidates:
                print(
                    f"      {candidate.candidate_id}  "
                    f"{fmt(candidate.start)} – {fmt(candidate.end)}"
                    f"（{candidate.duration_minutes} 分钟）"
                )
            print(f"    说明: {run.request.message}")
        elif isinstance(run.request, CommunicationConfirmationRequest):
            print(
                f"    拟改到: {run.request.candidate.candidate_id} "
                f"{fmt(run.request.candidate.start)} – {fmt(run.request.candidate.end)}"
            )
            print(
                f"    模拟标记: simulated={run.request.simulated}, "
                f"channel={run.request.channel}"
            )
            print(f"    说明: {run.request.message}")
        return

    outcome = run.outcome.value if run.outcome else None
    print(f"  [状态] outcome: {outcome}")
    print(f"  说明: {run.note}")
    print(f"  schedule_written={run.schedule_written}（本阶段不写日程）")
    if run.outcome is PlanningOutcome.MANUAL_REVIEW:
        for reason in run.manual_reasons:
            print(f"    - {reason}")
    if run.simulated_communication is not None:
        communication = run.simulated_communication
        print(
            f"  模拟沟通: simulated={communication.simulated}, "
            f"channel={communication.channel}, real_email_sent={communication.real_email_sent}"
        )
        print(f"  内容: {communication.content}")


def show_repository(repository, before) -> None:
    unchanged = repository.list_all() == before
    print(f"  日程仓储: {len(repository.list_all())} 条，未变化={unchanged}")


def scenario_free(repository, workflow) -> None:
    print()
    print(BANNER)
    print("场景一：无冲突 → 暂停等待确认登记 → 批准后进入待登记状态（不写日程）")
    print(BANNER)
    before = repository.list_all()
    run = workflow.start("synthetic-task-free")
    print_run(run)
    approved = workflow.decide_registration(
        "synthetic-task-free",
        plan_version=run.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    print("  [恢复] 用户确认登记后：")
    print_run(approved)
    show_repository(repository, before)


def scenario_conflict(repository, workflow) -> None:
    print()
    print(BANNER)
    print("场景二：有冲突 → 选真实候选（暂停 1）→ 确认模拟改期沟通（暂停 2）→ 等待招聘方回复")
    print(BANNER)
    before = repository.list_all()
    run = workflow.start("synthetic-task-conflict")
    print_run(run)
    chosen = workflow.choose_candidate(
        "synthetic-task-conflict",
        plan_version=run.plan_version,
        candidate_id="candidate-1",
    )
    print("  [恢复] 用户选择 candidate-1 后，再次暂停：")
    print_run(chosen)
    approved = workflow.decide_communication(
        "synthetic-task-conflict",
        plan_version=chosen.plan_version,
        decision=ConfirmationDecision.APPROVED,
    )
    print("  [恢复] 用户确认模拟改期沟通后：")
    print_run(approved)
    show_repository(repository, before)


def scenario_manual(repository, workflow) -> None:
    print()
    print(BANNER)
    print("场景三：无可行候选 → 转人工处理（不暂停、不编造空档）")
    print(BANNER)
    before = repository.list_all()
    run = workflow.start("synthetic-task-manual")
    print_run(run)
    show_repository(repository, before)


SCENARIOS = {
    "free": scenario_free,
    "conflict": scenario_conflict,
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
    repository = seed_repository()
    tasks = seed_tasks()
    workflow = SchedulePlanningWorkflow(
        tasks,
        repository,
        checkpointer=InMemorySaver(),
        clock=lambda: NOW,
    )
    for name in names:
        SCENARIOS[name](repository, workflow)
    print()
    print("以上全部是工作流状态演示：未写入任何日程，也未发送任何真实邮件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
