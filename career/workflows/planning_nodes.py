"""L5-B1 日程规划图的节点。

四个节点，每个 interrupt 节点只读状态、不产生外部副作用：

- ``analyze``：读任务与当前日程快照，调用 L5-A 的 ``ConflictDecisionService``
  得到真实决策结果，按结局决定进入哪个等待或直接转人工。
- ``await_registration_confirmation``：无冲突时暂停，等用户确认登记。
- ``await_candidate_selection``：有冲突时暂停，等用户从当前方案版本的真实候选中选择。
- ``await_communication_confirmation``：选完候选后再次暂停，等用户确认模拟改期沟通。

**恢复参数严格区分**：每种等待只接受带对应 ``kind``、当前 ``plan_version`` 的参数；
非法候选、旧版本方案或混用的恢复参数都会得到 ``invalid`` 终态而不是继续推进。
**不写日程、不发真实邮件**：唯一被写入的模拟沟通也只是图状态里的标记记录。
"""
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Protocol

from langgraph.types import interrupt
from pydantic import ValidationError

from career.planning import (
    ConflictDecisionService,
    DecisionOutcome,
    PlanningError,
    TargetSchedule,
)
from career.schedule.models import ConflictKind
from career.schedule.repository import ScheduleRepository
from career.workflows.planning_state import (
    CandidateOption,
    CandidateSelectionRequest,
    CommunicationConfirmationRequest,
    ConfirmationDecision,
    PlanningOutcome,
    PlanningTask,
    RegistrationConfirmationRequest,
    SimulatedRescheduleCommunication,
    WaitingType,
)


class PlanningTaskSource(Protocol):
    """日程规划任务来源。本阶段用内存替身，后续可换 Repository 实现。"""

    def get_task(self, task_id: str) -> PlanningTask | None: ...


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def candidate_to_state(candidate: CandidateOption) -> dict:
    """候选转成 JSON 友好 dict（datetime 用 ISO 字符串）。"""
    return {
        "candidate_id": candidate.candidate_id,
        "rank": candidate.rank,
        "start": candidate.start.isoformat(),
        "end": candidate.end.isoformat(),
        "duration_minutes": candidate.duration_minutes,
    }


def candidates_from_state(state: dict) -> list[CandidateOption]:
    return [CandidateOption.model_validate(raw) for raw in state.get("candidates", [])]


def _conflict_detail(related) -> str:
    """把 L5-A 返回的客观冲突事实写成面向用户的说明；不添加推断。"""
    conflict = related.conflict
    if conflict.kind is ConflictKind.OVERLAP:
        return f"与「{related.counterpart_title}」实际重叠 {conflict.overlap_seconds} 秒。"
    return (
        f"与「{related.counterpart_title}」之间只有 {conflict.gap_seconds} 秒间隔，"
        f"少于要求的 {conflict.required_buffer_seconds} 秒缓冲，"
        f"还差 {conflict.buffer_shortfall_seconds} 秒。"
    )


def _invalid_resume(reason: str) -> dict:
    """恢复参数不合法：写入 invalid 终态，不推进任何业务状态。"""
    return {
        "waiting_type": "",
        "outcome": PlanningOutcome.INVALID.value,
        "invalid_reason": reason,
    }


def _check_resume_envelope(
    raw, *, expected_kind: str, expected_version: int
) -> tuple[dict | None, str]:
    """先检查恢复参数的外层协议：类型必须正确，方案版本必须是当前版本。"""
    if not isinstance(raw, dict):
        return None, "恢复参数必须是对象；已拒绝本次恢复。"
    kind = raw.get("kind")
    if kind != expected_kind:
        return None, f"恢复参数类型不匹配：当前等待 {expected_kind}，收到 {kind!r}。"
    version = raw.get("plan_version")
    if type(version) is not int or version != expected_version:
        return (
            None,
            f"方案版本已过期或无效：当前版本 {expected_version}，收到 {version!r}；未继续推进。",
        )
    return raw, ""


def _parse_confirmation(raw: dict) -> ConfirmationDecision | None:
    """只接受与枚举值完全一致的字符串；不把 True、dict 或其他值当成批准。"""
    value = raw.get("decision")
    if isinstance(value, str) and value in (
        ConfirmationDecision.APPROVED.value,
        ConfirmationDecision.REJECTED.value,
    ):
        return ConfirmationDecision(value)
    return None


class SchedulePlanningNodes:
    """日程规划图的节点。注入任务来源、日程仓储、L5-A 决策服务与时钟。"""

    def __init__(
        self,
        tasks: PlanningTaskSource,
        schedules: ScheduleRepository,
        *,
        decision_service: ConflictDecisionService | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._tasks = tasks
        self._schedules = schedules
        self._decision_service = decision_service or ConflictDecisionService(clock=clock)
        self._clock = clock or _utc_now

    # ---- 1. 分析：调用 L5-A，决定进入哪个等待或转人工 -------------------------

    def analyze(self, state: dict) -> dict:
        task_id = state["task_id"]
        task = self._tasks.get_task(task_id)
        if task is None:
            return self._invalid_analysis(f"任务 {task_id} 不存在或已被删除，无法进入日程规划。")

        try:
            snapshot = self._schedules.list_all()
            request = task.to_request(snapshot)
            decision = self._decision_service.plan(request)
        except (PlanningError, ValidationError) as error:
            return self._invalid_analysis(f"无法完成确定性规划：{error}")

        plan_version = int(state.get("plan_version", 0)) + 1
        target = request.target
        options = [
            CandidateOption(
                candidate_id=f"candidate-{proposal.rank}",
                rank=proposal.rank,
                start=proposal.start,
                end=proposal.end,
                duration_minutes=proposal.duration_minutes,
            )
            for proposal in decision.candidates
        ]
        conflict_details = [_conflict_detail(related) for related in decision.conflicts]

        if decision.outcome is DecisionOutcome.NO_CONFLICT:
            waiting_type = WaitingType.REGISTRATION_CONFIRMATION.value
            outcome = ""
        elif decision.outcome is DecisionOutcome.CANDIDATES_FOUND:
            waiting_type = WaitingType.CANDIDATE_SELECTION.value
            outcome = ""
        else:
            waiting_type = ""
            outcome = PlanningOutcome.MANUAL_REVIEW.value

        return {
            "plan_version": plan_version,
            "decision_outcome": decision.outcome.value,
            "target": target.model_dump(mode="json"),
            "waiting_type": waiting_type,
            "candidates": [candidate_to_state(option) for option in options],
            "conflict_details": conflict_details,
            "manual_reasons": [reason.detail for reason in decision.manual_reasons],
            "selected_candidate_id": "",
            "registration_decision": "",
            "communication_decision": "",
            "simulated_communication": {},
            "outcome": outcome,
            "invalid_reason": "",
        }

    @staticmethod
    def _invalid_analysis(reason: str) -> dict:
        """分析阶段就失败：清除候选与等待，直接 invalid，不挂在一个不该来的确认上。"""
        return {
            "waiting_type": "",
            "candidates": [],
            "conflict_details": [],
            "manual_reasons": [],
            "selected_candidate_id": "",
            "outcome": PlanningOutcome.INVALID.value,
            "invalid_reason": reason,
        }

    # ---- 2. 无冲突：等待用户确认登记 --------------------------------------------

    def await_registration_confirmation(self, state: dict) -> dict:
        """``interrupt()`` 暂停，等用户确认识别出的无冲突时段可以登记。

        本节点可能在恢复时整体重跑，因此只读状态、构造载荷、调用 ``interrupt``；
        不写日程。批准后也只进入 ``pending_registration``，不是已写入。
        """
        target = TargetSchedule.model_validate(state["target"])
        request = RegistrationConfirmationRequest(
            task_id=state["task_id"],
            plan_version=state["plan_version"],
            title=target.title,
            schedule_kind=target.kind,
            start=target.time_range.start,
            end=target.time_range.end,
            duration_minutes=target.duration_minutes,
            message=(
                "目标时段与当前全部日程都不冲突（已含缓冲）。是否确认登记？"
                "确认后只进入待登记状态，尚未写入日程。"
            ),
        )
        raw = interrupt(request.model_dump(mode="json"))
        payload, error = _check_resume_envelope(
            raw,
            expected_kind=WaitingType.REGISTRATION_CONFIRMATION.value,
            expected_version=state["plan_version"],
        )
        if payload is None:
            return _invalid_resume(error)
        decision = _parse_confirmation(payload)
        if decision is None:
            return _invalid_resume("登记确认只接受 approved 或 rejected 决定。")
        if decision is ConfirmationDecision.REJECTED:
            return {
                "registration_decision": decision.value,
                "waiting_type": "",
                "outcome": PlanningOutcome.REJECTED.value,
            }
        return {
            "registration_decision": decision.value,
            "waiting_type": "",
            "outcome": PlanningOutcome.PENDING_REGISTRATION.value,
        }

    # ---- 3. 有冲突：等待用户选择当前版本的真实候选 -------------------------------

    def await_candidate_selection(self, state: dict) -> dict:
        """``interrupt()`` 暂停，等用户用 ``candidate_id`` 选择真实候选。"""
        candidates = candidates_from_state(state)
        request = CandidateSelectionRequest(
            task_id=state["task_id"],
            plan_version=state["plan_version"],
            candidates=candidates,
            conflict_details=list(state.get("conflict_details", [])),
            message=(
                "目标时段与现有日程存在冲突，请从当前方案版本的候选中选择一个真实时段。"
                "选择后还需再次确认模拟改期沟通。"
            ),
        )
        raw = interrupt(request.model_dump(mode="json"))
        payload, error = _check_resume_envelope(
            raw,
            expected_kind=WaitingType.CANDIDATE_SELECTION.value,
            expected_version=state["plan_version"],
        )
        if payload is None:
            return _invalid_resume(error)
        candidate_id = payload.get("candidate_id")
        valid_ids = {candidate.candidate_id for candidate in candidates}
        if not isinstance(candidate_id, str) or candidate_id not in valid_ids:
            return _invalid_resume("所选候选不在当前方案版本的真实候选中，未继续推进。")
        # 校验通过：记下候选标识，进入下一处等待（模拟改期沟通确认）。
        return {
            "selected_candidate_id": candidate_id,
            "waiting_type": WaitingType.COMMUNICATION_CONFIRMATION.value,
        }

    # ---- 4. 模拟改期沟通确认 ----------------------------------------------------

    def await_communication_confirmation(self, state: dict) -> dict:
        """``interrupt()`` 暂停，等用户确认是否进行模拟改期沟通。

        批准后只生成一条 ``simulated=True / channel=simulated / real_email_sent=False`` 的
        本地记录并进入等待招聘方回复状态；不发送任何真实邮件。
        """
        target = TargetSchedule.model_validate(state["target"])
        selected_id = state.get("selected_candidate_id", "")
        selected = next(
            (
                candidate
                for candidate in candidates_from_state(state)
                if candidate.candidate_id == selected_id
            ),
            None,
        )
        if selected is None:
            return _invalid_resume("当前方案版本中没有已选候选，无法进入沟通确认。")
        request = CommunicationConfirmationRequest(
            task_id=state["task_id"],
            plan_version=state["plan_version"],
            title=target.title,
            candidate=selected,
            message=(
                "请确认是否进行模拟改期沟通（simulated，不发送真实邮件）。"
                "确认后只记录一条模拟沟通并进入等待招聘方回复状态，不会改动任何已有日程。"
            ),
        )
        raw = interrupt(request.model_dump(mode="json"))
        payload, error = _check_resume_envelope(
            raw,
            expected_kind=WaitingType.COMMUNICATION_CONFIRMATION.value,
            expected_version=state["plan_version"],
        )
        if payload is None:
            return _invalid_resume(error)
        decision = _parse_confirmation(payload)
        if decision is None:
            return _invalid_resume("沟通确认只接受 approved 或 rejected 决定。")
        if decision is ConfirmationDecision.REJECTED:
            return {
                "communication_decision": decision.value,
                "waiting_type": "",
                "outcome": PlanningOutcome.REJECTED.value,
            }
        communication = SimulatedRescheduleCommunication(
            task_id=state["task_id"],
            plan_version=state["plan_version"],
            title=target.title,
            candidate=selected,
            content=(
                f"【模拟改期沟通，未发送真实邮件】申请将「{target.title}」调整至 "
                f"{selected.start.isoformat()} 至 {selected.end.isoformat()}，"
                "等待招聘方回复。"
            ),
            recorded_at=self._clock(),
        )
        return {
            "communication_decision": decision.value,
            "waiting_type": WaitingType.RECRUITER_REPLY.value,
            "outcome": PlanningOutcome.WAITING_RECRUITER_REPLY.value,
            "simulated_communication": communication.model_dump(mode="json"),
        }

