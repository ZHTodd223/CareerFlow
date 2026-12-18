r"""L5-A 演示入口：确定性冲突决策与候选方案。

**演示脚本，不是生产入口。** 所有日程都是合成数据；方案只是建议，
不写日程、不发邮件、不调用模型、不访问任何外部服务。

运行方式（在项目根目录）::

    .venv\Scripts\python.exe -m career.planning.demo

也可以只跑一个场景::

    .venv\Scripts\python.exe -m career.planning.demo conflict
    .venv\Scripts\python.exe -m career.planning.demo free
    .venv\Scripts\python.exe -m career.planning.demo manual
    .venv\Scripts\python.exe -m career.planning.demo buffer
    .venv\Scripts\python.exe -m career.planning.demo reschedule

不带参数时依次跑完全部场景。
"""
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from career.planning import (
    ConflictDecisionService,
    DecisionOutcome,
    PlanningPreference,
    PlanningRequest,
    PreferenceDirection,
    TargetSchedule,
)
from career.schedule.models import (
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)

BEIJING = ZoneInfo("Asia/Shanghai")
# 2026-12-16 是周三，2026-12-17 是周四；日期写死是为了让演示可重复。
WEDNESDAY = 16
THURSDAY = 17
CREATED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING)
PLANNED_AT = datetime(2026, 12, 15, 9, 0, tzinfo=BEIJING)

BANNER = "=" * 68
OUTCOME_LABELS = {
    DecisionOutcome.NO_CONFLICT: "无冲突，可直接安排",
    DecisionOutcome.CANDIDATES_FOUND: "有冲突，已给出可行候选",
    DecisionOutcome.MANUAL_REQUIRED: "无可行方案，需要人工处理",
}


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def span(day: int, start_hour: int, end_hour: int, start_minute: int = 0, end_minute: int = 0) -> TimeRange:
    return TimeRange(
        start=at(day, start_hour, start_minute), end=at(day, end_hour, end_minute)
    )


def item(
    item_id: str,
    title: str,
    kind: ScheduleKind,
    flexibility: ScheduleFlexibility,
    time_range: TimeRange,
) -> ScheduleItem:
    """构造一条合成日程；元数据固定，保证演示输出可重复。"""
    return ScheduleItem(
        item_id=item_id,
        title=title,
        kind=kind,
        flexibility=flexibility,
        time_range=time_range,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


def base_snapshot() -> list[ScheduleItem]:
    """周三 14:00–16:00 必修课 + 16:00–17:00 笔试，两条都是不可移动。"""
    return [
        item(
            "synthetic-course-db",
            "数据库系统（必修课）",
            ScheduleKind.COURSE,
            ScheduleFlexibility.FIXED,
            span(WEDNESDAY, 14, 16),
        ),
        item(
            "synthetic-exam-a",
            "A 公司线上笔试",
            ScheduleKind.EXAM,
            ScheduleFlexibility.FIXED,
            span(WEDNESDAY, 16, 17),
        ),
    ]


def service() -> ConflictDecisionService:
    """注入固定时钟：planned_at 只是观测时间，不参与判定。"""
    return ConflictDecisionService(clock=lambda: PLANNED_AT)


def _fmt(moment: datetime) -> str:
    return moment.strftime("%m-%d %H:%M")


def report(title: str, decision) -> None:
    print()
    print(BANNER)
    print(title)
    print(BANNER)
    print(f"  目标      : {decision.target.title}（{decision.duration_minutes} 分钟）")
    print(f"  对方时段  : {_fmt(decision.target.time_range.start)} – {_fmt(decision.target.time_range.end)}")
    print(f"  缓冲要求  : {decision.buffer_minutes} 分钟")
    print(f"  结论      : {OUTCOME_LABELS[decision.outcome]}")

    if decision.conflicts:
        print("  冲突      :")
        for related in decision.conflicts:
            conflict = related.conflict
            if conflict.overlap_seconds:
                print(f"    - 与「{related.counterpart_title}」重叠 {conflict.overlap_seconds} 秒")
            else:
                print(
                    f"    - 与「{related.counterpart_title}」间隔 {conflict.gap_seconds} 秒，"
                    f"缓冲还差 {conflict.buffer_shortfall_seconds} 秒"
                )

    if decision.preserved:
        print("  保留日程  :")
        for preserved in decision.preserved:
            print(
                f"    - {preserved.title} {_fmt(preserved.time_range.start)} – "
                f"{_fmt(preserved.time_range.end)}（{preserved.flexibility.value}）"
            )
            for reason in preserved.reasons:
                print(f"        · {reason.detail}")

    if decision.candidates:
        print("  候选方案  :")
        for candidate in decision.candidates:
            print(f"    {candidate.rank}. {_fmt(candidate.start)} – {_fmt(candidate.end)}")
    else:
        print("  候选方案  : 无")

    if decision.manual_reasons:
        print("  人工处理  :")
        for reason in decision.manual_reasons:
            print(f"    - {reason.detail}")

    if decision.notes:
        print("  说明      :")
        for note in decision.notes:
            print(f"    - {note.detail}")

    print(f"  口径      : {decision.disclaimer}")


def scenario_conflict() -> None:
    """验收剧本：周三 14:00–16:00 必修课、16:00–17:00 笔试，收到 14:30–15:30 面试邀请。"""
    request = PlanningRequest(
        target=TargetSchedule(
            title="B 公司技术面试",
            kind=ScheduleKind.INTERVIEW,
            time_range=span(WEDNESDAY, 14, 15, start_minute=30, end_minute=30),
        ),
        snapshot=base_snapshot(),
        candidate_windows=[span(THURSDAY, 9, 12), span(THURSDAY, 14, 17)],
        buffer_minutes=15,
    )
    report("场景一：周三 14:30–15:30 面试与必修课冲突，改看周四", service().plan(request))


def scenario_free() -> None:
    """无冲突：直接给出可以安排的建议。"""
    request = PlanningRequest(
        target=TargetSchedule(
            title="B 公司技术面试",
            time_range=span(THURSDAY, 10, 11),
        ),
        snapshot=base_snapshot(),
        candidate_windows=[span(THURSDAY, 9, 12)],
        buffer_minutes=15,
    )
    report("场景二：周四 10:00–11:00 面试，无冲突", service().plan(request))


def scenario_manual() -> None:
    """没有可行空档：转人工，不编造空档。"""
    request = PlanningRequest(
        target=TargetSchedule(
            title="B 公司技术面试",
            time_range=span(WEDNESDAY, 14, 15, start_minute=30, end_minute=30),
        ),
        snapshot=base_snapshot(),
        # 唯一允许协商的窗口与笔试完全重叠，前后再加缓冲后没有任何空档。
        candidate_windows=[span(WEDNESDAY, 16, 17)],
        buffer_minutes=15,
    )
    report("场景三：唯一候选窗口已被占满，转人工", service().plan(request))


def scenario_buffer() -> None:
    """缓冲不足：候选必须满足缓冲，差一分钟也不行。"""
    request = PlanningRequest(
        target=TargetSchedule(
            title="C 公司技术面试",
            time_range=span(THURSDAY, 16, 17),
        ),
        snapshot=[*base_snapshot(), item(
            "synthetic-personal",
            "社团例会",
            ScheduleKind.PERSONAL,
            ScheduleFlexibility.NEGOTIABLE,
            span(THURSDAY, 17, 18),
        )],
        candidate_windows=[span(THURSDAY, 16, 18)],
        buffer_minutes=15,
    )
    report("场景四：与社团例会间隔 0 分钟，缓冲不足", service().plan(request))


def scenario_reschedule() -> None:
    """改期：只排除被改期日程的自身原区间，其余日程一条都不能少。"""
    request = PlanningRequest(
        target=TargetSchedule(
            title="C 公司技术面试（改期）",
            time_range=span(WEDNESDAY, 14, 15, start_minute=30, end_minute=30),
        ),
        snapshot=[*base_snapshot(), item(
            "synthetic-interview-c",
            "C 公司技术面试",
            ScheduleKind.INTERVIEW,
            ScheduleFlexibility.NEGOTIABLE,
            span(WEDNESDAY, 14, 15, start_minute=30, end_minute=30),
        )],
        candidate_windows=[span(THURSDAY, 9, 12)],
        buffer_minutes=15,
        preferences=PlanningPreference(
            direction=PreferenceDirection.EARLIER, note="希望尽早结束"
        ),
        reschedule_item_id="synthetic-interview-c",
    )
    report("场景五：为已存在的面试找新时间（仍与必修课冲突）", service().plan(request))


SCENARIOS = {
    "conflict": scenario_conflict,
    "free": scenario_free,
    "manual": scenario_manual,
    "buffer": scenario_buffer,
    "reschedule": scenario_reschedule,
}


def main(argv: list[str]) -> int:
    names = argv[1:] or list(SCENARIOS)
    unknown = [name for name in names if name not in SCENARIOS]
    if unknown:
        print(f"未知场景：{', '.join(unknown)}")
        print(f"可用场景：{', '.join(SCENARIOS)}")
        return 2
    for name in names:
        SCENARIOS[name]()
    print()
    print("以上全部是建议方案：没有写入任何日程，也没有发送任何邮件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
