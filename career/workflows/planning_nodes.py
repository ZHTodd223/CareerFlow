"""L5-B2 日程规划图的节点。

在图上的职责分工：

- ``analyze``：读任务与当前日程快照，调用 L5-A ``ConflictDecisionService``；
  过滤招聘方已拒绝的候选、识别原样重复方案，按结局进入相应等待、执行或人工处理。
- ``await_registration_confirmation``：等待用户最终确认登记；批准后进入执行节点。
- ``await_candidate_selection``：等待用户选择当前方案版本的真实候选。
- ``await_communication_confirmation``：等待用户确认模拟改期沟通；批准后等待招聘方回复。
- ``await_recruiter_reply``：等待招聘方模拟回复（接受 / 拒绝 / 提议新时段）。
- ``replan``：检查重规划次数上限，清除上一轮选择与确认，再交给 ``analyze`` 重算。
- ``register_schedule``：唯一的日程写入节点：核对任务/版本/批准、重读日程、用 B3 检查
  新冲突，再通过现有 ``ScheduleService`` 登记；稳定日程 ID 保证重复恢复不重复创建。

所有 interrupt 节点只读状态与构造载荷，不写外部系统；模型不参与任何决定。
"""
import json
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
from career.schedule.conflict import detect_conflicts
from career.schedule.models import (
    ConflictKind,
    ScheduleConflictError,
    ScheduleError,
    ScheduleFlexibility,
    ScheduleItem,
    TimeRange,
)
from career.schedule.repository import ScheduleRepository
from career.schedule.service import ScheduleService
from career.workflows.planning_state import (
    CandidateOption,
    CandidateSelectionRequest,
    CommunicationConfirmationRequest,
    ConfirmationDecision,
    PlanningOutcome,
    PlanningTask,
    PlanningRegistration,
    RecruiterReply,
    RecruiterReplyRequest,
    RecruiterReplyType,
    RegistrationConfirmationRequest,
    RegistrationSlot,
    SimulatedRescheduleCommunication,
    WaitingType,
)

SCHEDULE_ITEM_ID_PREFIX = "planning-schedule:"


class PlanningTaskSource(Protocol):
    """日程规划任务来源。本阶段用内存替身，后续可换 Repository 实现。"""

    def get_task(self, task_id: str) -> PlanningTask | None: ...


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def schedule_item_id_for(task_id: str) -> str:
    """同一任务使用稳定日程记录 ID，重复确认/恢复不会创建第二条记录。"""
    return f"{SCHEDULE_ITEM_ID_PREFIX}{task_id}"


def communication_id_for(task_id: str, plan_version: int, candidate_id: str) -> str:
    """已确认模拟沟通的稳定标识；招聘方回复必须绑定它。"""
    return f"{task_id}:v{plan_version}:{candidate_id}"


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


def _slot_key(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    return (start.astimezone(timezone.utc), end.astimezone(timezone.utc))


def _raw_slot_key(raw: dict) -> tuple[datetime, datetime]:
    return _slot_key(
        datetime.fromisoformat(raw["start"]), datetime.fromisoformat(raw["end"])
    )


def _rejected_slot_keys(state: dict) -> set[tuple[datetime, datetime]]:
    return {_raw_slot_key(raw) for raw in state.get("rejected_slots", [])}


def _without_rejected_slot(
    state: dict, start: datetime, end: datetime
) -> list[dict]:
    """招聘方明确重新提出/认可某时段的，解除该时段的旧拒绝记录。"""
    rejected_key = _slot_key(start, end)
    return [
        raw
        for raw in state.get("rejected_slots", [])
        if _raw_slot_key(raw) != rejected_key
    ]


def _candidate_slot_key(candidate: CandidateOption) -> tuple[datetime, datetime]:
    return _slot_key(candidate.start, candidate.end)


def _slot_from_candidate(candidate: CandidateOption) -> dict:
    return {
        "start": candidate.start.isoformat(),
        "end": candidate.end.isoformat(),
        "duration_minutes": candidate.duration_minutes,
    }


def _slot_from_target(target: TargetSchedule) -> dict:
    return {
        "start": target.time_range.start.isoformat(),
        "end": target.time_range.end.isoformat(),
        "duration_minutes": target.duration_minutes,
    }


def _plan_signature(
    outcome: str, target: TargetSchedule, options: list[CandidateOption]
) -> str:
    """简单方案摘要：同一目标、同一结局、同一候选时段集合视为原样重复方案。"""
    payload = {
        "outcome": outcome,
        "target": [
            target.time_range.start.astimezone(timezone.utc).isoformat(),
            target.time_range.end.astimezone(timezone.utc).isoformat(),
        ],
        "candidates": [
            [
                option.start.astimezone(timezone.utc).isoformat(),
                option.end.astimezone(timezone.utc).isoformat(),
            ]
            for option in options
        ],
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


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


def _same_schedule_content(existing: ScheduleItem, desired: ScheduleItem) -> bool:
    """比较登记内容，忽略时间戳：决定是幂等复用还是拒绝覆盖。"""
    return (
        existing.title == desired.title
        and existing.kind == desired.kind
        and existing.flexibility == desired.flexibility
        and existing.time_range == desired.time_range
        and existing.location == desired.location
        and existing.note == desired.note
        and existing.linked_application_id == desired.linked_application_id
    )


class SchedulePlanningNodes:
    """日程规划图的节点。注入任务来源、日程仓储、L5-A 决策服务与时钟。"""

    def __init__(
        self,
        tasks: PlanningTaskSource,
        schedules: ScheduleRepository,
        *,
        decision_service: ConflictDecisionService | None = None,
        clock: Callable[[], datetime] | None = None,
        max_replans: int = 3,
        registrations=None,
    ) -> None:
        if type(max_replans) is not int or max_replans < 0:
            raise ValueError("max_replans 必须是非负整数")
        self._tasks = tasks
        self._schedules = schedules
        self._schedule_service = ScheduleService(schedules, clock=clock)
        self._decision_service = decision_service or ConflictDecisionService(clock=clock)
        self._clock = clock or _utc_now
        self._max_replans = max_replans
        self._registrations = registrations

    # ---- 1. 分析：调用 L5-A，决定进入哪个等待或转人工 -------------------------

    def analyze(self, state: dict) -> dict:
        task_id = state["task_id"]
        task = self._tasks.get_task(task_id)
        if task is None:
            return self._invalid_analysis(f"任务 {task_id} 不存在或已被删除，无法进入日程规划。")

        try:
            target = (
                TargetSchedule.model_validate(state["target"])
                if state.get("target")
                else task.target
            )
            snapshot = self._schedules.list_all()
            request = task.to_request(snapshot, target=target)
            decision = self._decision_service.plan(request)
        except (PlanningError, ValidationError) as error:
            return self._invalid_analysis(f"无法完成确定性规划：{error}")

        plan_version = int(state.get("plan_version", 0)) + 1
        all_options = [
            CandidateOption(
                candidate_id=f"candidate-{proposal.rank}",
                rank=proposal.rank,
                start=proposal.start,
                end=proposal.end,
                duration_minutes=proposal.duration_minutes,
            )
            for proposal in decision.candidates
        ]
        rejected = _rejected_slot_keys(state)
        if decision.outcome is DecisionOutcome.CANDIDATES_FOUND:
            options = [
                option
                for option in all_options
                if _candidate_slot_key(option) not in rejected
            ]
        else:
            options = all_options
        # NO_CONFLICT 不代表目标时段可以登记：目标若是招聘方已拒绝的候选,
        # 且没有新的明确提出/认可（后者已在 reply 处理里解除拒绝记录），不得绕过过滤规则。
        target_is_rejected = (
            _slot_key(target.time_range.start, target.time_range.end) in rejected
        )
        blocked_no_conflict = (
            decision.outcome is DecisionOutcome.NO_CONFLICT and target_is_rejected
        )
        if blocked_no_conflict:
            options = []
        conflict_details = [_conflict_detail(related) for related in decision.conflicts]
        signature = _plan_signature(decision.outcome.value, target, options)
        previous_signature = state.get("plan_signature", "")

        waiting_type = ""
        outcome = ""
        manual_reasons = [reason.detail for reason in decision.manual_reasons]
        registration_slot: dict = {}
        registration_source = ""

        if blocked_no_conflict:
            outcome = PlanningOutcome.MANUAL_REVIEW.value
            manual_reasons = [
                *manual_reasons,
                "当前规划目标是招聘方已拒绝的候选时段，且没有新的明确认可，"
                "不能按无冲突路径直接登记，转人工处理。",
            ]
        elif previous_signature and signature == previous_signature:
            outcome = PlanningOutcome.MANUAL_REVIEW.value
            trigger = state.get("replan_reason") or "重规划被触发。"
            manual_reasons = [
                trigger,
                "重规划结果与上一版完全相同，无法推进，转人工处理。",
            ]
        elif decision.outcome is DecisionOutcome.NO_CONFLICT:
            waiting_type = WaitingType.REGISTRATION_CONFIRMATION.value
            registration_slot = _slot_from_target(target)
            registration_source = "no_conflict"
        elif decision.outcome is DecisionOutcome.CANDIDATES_FOUND:
            if options:
                waiting_type = WaitingType.CANDIDATE_SELECTION.value
            else:
                outcome = PlanningOutcome.MANUAL_REVIEW.value
                manual_reasons = [
                    "招聘方已拒绝的候选被排除后，当前方案没有剩余可行候选，转人工处理。"
                ]
        else:
            outcome = PlanningOutcome.MANUAL_REVIEW.value

        return {
            "plan_version": plan_version,
            "decision_outcome": decision.outcome.value,
            "target": target.model_dump(mode="json"),
            "waiting_type": waiting_type,
            "candidates": [candidate_to_state(option) for option in options],
            "conflict_details": conflict_details,
            "manual_reasons": manual_reasons,
            "selected_candidate_id": "",
            "registration_decision": "",
            "approved_plan_version": 0,
            "recruiter_accepted_slot": {},
            "registration_slot": registration_slot,
            "registration_source": registration_source,
            "communication_decision": "",
            "simulated_communication": {},
            "plan_signature": signature,
            "needs_replan": False,
            "replan_reason": "",
            "registered_item_id": "",
            "registered_at": "",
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
            "registration_decision": "",
            "approved_plan_version": 0,
            "recruiter_accepted_slot": {},
            "registration_slot": {},
            "registration_source": "",
            "communication_decision": "",
            "simulated_communication": {},
            "needs_replan": False,
            "replan_reason": "",
            "outcome": PlanningOutcome.INVALID.value,
            "invalid_reason": reason,
        }

    # ---- 2. 重规划：限次、清除上一轮选择与确认，再回到 analyze ---------------

    def replan(self, state: dict) -> dict:
        """执行一次重规划前的清理与计数；达到上限则直接转人工。"""
        cleared = {
            "waiting_type": "",
            "selected_candidate_id": "",
            "registration_decision": "",
            "approved_plan_version": 0,
            "recruiter_accepted_slot": {},
            "registration_slot": {},
            "registration_source": "",
            "communication_decision": "",
            "simulated_communication": {},
            "needs_replan": False,
        }
        count = int(state.get("replan_count", 0))
        if count >= self._max_replans:
            trigger = state.get("replan_reason") or "需要重新规划。"
            return {
                **cleared,
                "outcome": PlanningOutcome.MANUAL_REVIEW.value,
                "manual_reasons": [
                    trigger,
                    f"已达到最大重规划次数（{self._max_replans}），转人工处理。",
                ],
            }
        return {
            **cleared,
            "replan_count": count + 1,
            "outcome": "",
            "invalid_reason": "",
        }

    # ---- 3. 登记前等待用户最终确认 ---------------------------------------------

    def await_registration_confirmation(self, state: dict) -> dict:
        """``interrupt()`` 暂停，等用户最终确认登记；批准后由执行节点登记。

        本节点可能在恢复时整体重跑，因此只读状态、构造载荷、调用 ``interrupt``；
        不写日程。批准只写入 ``registration_decision`` 与 ``approved_plan_version``，
        真正的写入在 ``register_schedule`` 中且会重新校验。
        """
        target = TargetSchedule.model_validate(state["target"])
        slot = RegistrationSlot.model_validate(state["registration_slot"])
        source = state.get("registration_source") or "no_conflict"
        if source == "recruiter_accepted":
            message = (
                "招聘方已接受候选时段。请最终确认登记；确认后将重新核对当前日程，"
                "通过校验后由日程服务写入日程。"
            )
        else:
            message = (
                "目标时段与当前全部日程都不冲突（已含缓冲）。是否确认登记？"
                "确认后将重新核对当前日程，通过校验后由日程服务写入日程。"
            )
        request = RegistrationConfirmationRequest(
            task_id=state["task_id"],
            plan_version=state["plan_version"],
            title=target.title,
            schedule_kind=target.kind,
            start=slot.start,
            end=slot.end,
            duration_minutes=slot.duration_minutes,
            source=source,
            message=message,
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
                "approved_plan_version": 0,
                "waiting_type": "",
                "outcome": PlanningOutcome.REJECTED.value,
            }
        return {
            "registration_decision": decision.value,
            "approved_plan_version": state["plan_version"],
            "waiting_type": "",
            "outcome": "",
        }

    # ---- 4. 有冲突：等待用户选择当前版本的真实候选 -------------------------------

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
        return {
            "selected_candidate_id": candidate_id,
            "waiting_type": WaitingType.COMMUNICATION_CONFIRMATION.value,
        }

    # ---- 5. 模拟改期沟通确认 ----------------------------------------------------

    def await_communication_confirmation(self, state: dict) -> dict:
        """``interrupt()`` 暂停，等用户确认是否进行模拟改期沟通。

        批准后只生成一条 ``simulated=True / channel=simulated / real_email_sent=False`` 的
        本地记录并进入等待招聘方回复的 interrupt；不发送任何真实邮件。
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
                "确认后只记录一条模拟沟通并等待招聘方回复，不会改动任何已有日程。"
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
            communication_id=communication_id_for(
                state["task_id"], state["plan_version"], selected.candidate_id
            ),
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
            "outcome": "",
            "simulated_communication": communication.model_dump(mode="json"),
        }

    # ---- 6. 等待招聘方模拟回复 --------------------------------------------------

    def await_recruiter_reply(self, state: dict) -> dict:
        """``interrupt()`` 暂停，等招聘方的模拟回复（接受 / 拒绝 / 提议新时段）。

        回复必须绑定当前任务、当前方案版本与已确认的模拟沟通记录；不满足则 invalid，
        不继续推进。接受后等待用户最终确认登记；拒绝或提议新时间后进入重规划。
        """
        communication = SimulatedRescheduleCommunication.model_validate(
            state["simulated_communication"]
        )
        request = RecruiterReplyRequest(
            task_id=state["task_id"],
            plan_version=state["plan_version"],
            communication_id=communication.communication_id,
            candidate=communication.candidate,
            message=(
                "等待招聘方模拟回复：accept / reject / propose_new_time。"
                "回复必须绑定当前任务、当前方案版本与已确认的模拟沟通记录。"
            ),
        )
        raw = interrupt(request.model_dump(mode="json"))
        payload, error = _check_resume_envelope(
            raw,
            expected_kind=WaitingType.RECRUITER_REPLY.value,
            expected_version=state["plan_version"],
        )
        if payload is None:
            return _invalid_resume(error)
        try:
            reply = RecruiterReply.model_validate(payload)
        except ValidationError as error:
            return _invalid_resume(f"招聘方回复格式不合法：{error}")
        if reply.task_id != state["task_id"]:
            return _invalid_resume("回复绑定的 task_id 与当前任务不一致，未继续推进。")
        if reply.plan_version != state["plan_version"]:
            return _invalid_resume("回复绑定的方案版本与当前方案不一致，未继续推进。")
        if reply.communication_id != communication.communication_id:
            return _invalid_resume("回复未绑定当前已确认的模拟沟通记录，未继续推进。")

        if reply.reply_type is RecruiterReplyType.ACCEPT:
            accepted = communication.candidate
            accepted_slot = _slot_from_candidate(accepted)
            target = TargetSchedule.model_validate(state["target"])
            # 接受候选 = 招聘方明确认可该时段，它同时是后续重规划的当前目标；
            # 原始邀请时间仍保留在 PlanningTask.target，不再作为本计划的规划依据。
            updated_target = target.model_copy(
                update={
                    "time_range": TimeRange(start=accepted.start, end=accepted.end)
                }
            )
            return {
                "target": updated_target.model_dump(mode="json"),
                "recruiter_accepted_slot": accepted_slot,
                "selected_candidate_id": accepted.candidate_id,
                "waiting_type": WaitingType.REGISTRATION_CONFIRMATION.value,
                "registration_slot": accepted_slot,
                "registration_source": "recruiter_accepted",
                "registration_decision": "",
                "approved_plan_version": 0,
                "outcome": "",
                "rejected_slots": _without_rejected_slot(
                    state, accepted.start, accepted.end
                ),
            }

        if reply.reply_type is RecruiterReplyType.REJECT:
            slot = {
                "start": communication.candidate.start.isoformat(),
                "end": communication.candidate.end.isoformat(),
            }
            rejected_slots = list(state.get("rejected_slots", []))
            if _slot_key(communication.candidate.start, communication.candidate.end) not in _rejected_slot_keys(state):
                rejected_slots.append(slot)
            return {
                "rejected_slots": rejected_slots,
                "recruiter_accepted_slot": {},
                "needs_replan": True,
                "waiting_type": "",
                "outcome": "",
                "replan_reason": "招聘方拒绝了当前候选时段，需要重新规划。",
            }

        # 剩余类型只有 propose_new_time；模型校验保证 proposed_time 非空且时长为整分钟。
        assert reply.proposed_time is not None
        target = TargetSchedule.model_validate(state["target"])
        updated_target = target.model_copy(
            update={"time_range": reply.proposed_time.model_copy(deep=True)}
        )
        return {
            "target": updated_target.model_dump(mode="json"),
            "recruiter_accepted_slot": {},
            # 招聘方明确重新提出某时段，解除该时段此前的拒绝记录。
            "rejected_slots": _without_rejected_slot(
                state, reply.proposed_time.start, reply.proposed_time.end
            ),
            "needs_replan": True,
            "waiting_type": "",
            "outcome": "",
            "replan_reason": "招聘方提议了新的时段，需要重新规划。",
        }

    # ---- 7. 受控日程登记（唯一写入节点） ----------------------------------------

    def register_schedule(self, state: dict) -> dict:
        """执行前核对任务/方案版本/批准，重新检查冲突后通过 ScheduleService 登记。

        稳定日程 ID + 内容比较保证重复恢复不重复创建；已有 ID 但内容不同时绝不覆盖。
        发现新冲突时禁止登记并标记 ``needs_replan``，由上层重新规划或转人工。
        """
        task_id = state["task_id"]
        # 业务登记记录优先：已登记后即使用户修改/删除日程或检查点落后，也不再写日程。
        if self._registrations is not None:
            registration = self._registrations.get_registration(task_id)
            if registration is not None:
                return self._registered_from_registration(registration)
        if (
            state.get("registration_decision") != ConfirmationDecision.APPROVED.value
            or state.get("approved_plan_version") != state.get("plan_version")
        ):
            return {
                "waiting_type": "",
                "outcome": PlanningOutcome.INVALID.value,
                "needs_replan": False,
                "invalid_reason": "缺少当前方案版本的有效登记批准，禁止登记。",
            }

        task = self._tasks.get_task(task_id)
        if task is None:
            return {
                "waiting_type": "",
                "outcome": PlanningOutcome.INVALID.value,
                "needs_replan": False,
                "invalid_reason": f"任务 {task_id} 在执行前不存在，禁止登记。",
            }
        target = TargetSchedule.model_validate(state["target"])
        if target.title != task.target.title or target.kind is not task.target.kind:
            return {
                "waiting_type": "",
                "outcome": PlanningOutcome.INVALID.value,
                "needs_replan": False,
                "invalid_reason": "当前目标与任务不一致，禁止登记。",
            }
        slot = RegistrationSlot.model_validate(state["registration_slot"])
        slot_key = _slot_key(slot.start, slot.end)
        target_key = _slot_key(target.time_range.start, target.time_range.end)
        source = state.get("registration_source", "")
        if source == "no_conflict":
            if slot_key != target_key:
                return {
                    "waiting_type": "",
                    "outcome": PlanningOutcome.INVALID.value,
                    "needs_replan": False,
                    "invalid_reason": "登记槽位与当前规划目标不一致，禁止登记。",
                }
        elif source == "recruiter_accepted":
            raw_accepted = state.get("recruiter_accepted_slot")
            if not raw_accepted:
                return {
                    "waiting_type": "",
                    "outcome": PlanningOutcome.INVALID.value,
                    "needs_replan": False,
                    "invalid_reason": "缺少招聘方当前认可的时段，禁止登记。",
                }
            accepted = RegistrationSlot.model_validate(raw_accepted)
            if _slot_key(accepted.start, accepted.end) != slot_key or target_key != slot_key:
                return {
                    "waiting_type": "",
                    "outcome": PlanningOutcome.INVALID.value,
                    "needs_replan": False,
                    "invalid_reason": "登记槽位、当前规划目标与招聘方认可时段不一致，禁止登记。",
                }
        else:
            return {
                "waiting_type": "",
                "outcome": PlanningOutcome.INVALID.value,
                "needs_replan": False,
                "invalid_reason": "登记来源无效，禁止登记。",
            }
        if slot_key in _rejected_slot_keys(state):
            return self._manual_registration(
                "待登记时段是招聘方已拒绝的候选且没有新的明确认可，禁止登记，转人工处理。"
            )
        item_id = schedule_item_id_for(task_id)
        now = self._clock()
        desired = ScheduleItem(
            item_id=item_id,
            title=target.title,
            kind=target.kind,
            flexibility=ScheduleFlexibility.FIXED,
            time_range=TimeRange(start=slot.start, end=slot.end),
            note="由日程规划工作流登记",
            created_at=now,
            updated_at=now,
        )

        atomic = getattr(self._schedules, "register_planned_schedule", None)
        if callable(atomic) and self._registrations is not None:
            try:
                status, saved, reason = atomic(
                    task_id=task_id,
                    plan_version=state["plan_version"],
                    registration_source=source,
                    slot=slot.model_dump(mode="json"),
                    desired=desired,
                    buffer_minutes=task.buffer_minutes,
                )
            except ScheduleError as error:
                return self._manual_registration(f"日程登记校验失败：{error}")
            if status in ("registered", "registered_existing"):
                if saved is not None:
                    return self._registered(saved)
                registration = self._registrations.get_registration(task_id)
                if registration is not None:
                    return self._registered_from_registration(registration)
                return self._manual_registration("已登记记录缺少对应日程，转人工处理。")
            if status == "conflict":
                return {
                    "waiting_type": "",
                    "outcome": "",
                    "needs_replan": True,
                    "registration_decision": "",
                    "approved_plan_version": 0,
                    "replan_reason": "登记前重新检查发现新冲突，禁止按旧方案登记，需要重新规划。",
                    "manual_reasons": [],
                }
            return self._manual_registration(reason or "最终登记未能完成，转人工处理。")

        existing = self._schedules.get(item_id)
        if existing is not None:
            if _same_schedule_content(existing, desired):
                self._record_registration(task_id, state["plan_version"], source, slot, existing)
                return self._registered(existing)
            return self._manual_registration(
                f"稳定日程 ID {item_id} 已存在且内容不一致，拒绝覆盖，转人工处理。"
            )

        try:
            snapshot = self._schedules.list_all()
            conflicts = detect_conflicts(
                [*snapshot, desired], buffer_minutes=task.buffer_minutes
            )
        except ScheduleError as error:
            return self._manual_registration(f"登记前无法完成冲突检查：{error}")
        if any(item_id in (item.first_item_id, item.second_item_id) for item in conflicts):
            return {
                "waiting_type": "",
                "outcome": "",
                "needs_replan": True,
                "registration_decision": "",
                "approved_plan_version": 0,
                "replan_reason": "登记前重新检查发现新冲突，禁止按旧方案登记，需要重新规划。",
                "manual_reasons": [],
            }

        try:
            saved = self._schedule_service.create(desired)
        except ScheduleConflictError:
            existing = self._schedules.get(item_id)
            if existing is not None and _same_schedule_content(existing, desired):
                return self._registered(existing)
            return self._manual_registration(
                f"日程 ID {item_id} 已存在且内容不一致，拒绝覆盖，转人工处理。"
            )
        except ScheduleError as error:
            return self._manual_registration(f"日程登记校验失败：{error}")
        self._record_registration(task_id, state["plan_version"], source, slot, saved)
        return self._registered(saved)

    def _record_registration(self, task_id: str, plan_version: int, source: str, slot: RegistrationSlot, item: ScheduleItem) -> None:
        if self._registrations is None:
            return
        registration = PlanningRegistration(
            task_id=task_id,
            schedule_item_id=item.item_id,
            plan_version=plan_version,
            registration_source=source,
            slot=slot,
            registered_at=item.created_at,
            created_at=item.created_at,
        )
        self._registrations.record_registration(registration)

    @staticmethod
    def _registered(item: ScheduleItem) -> dict:
        return {
            "waiting_type": "",
            "outcome": PlanningOutcome.REGISTERED.value,
            "needs_replan": False,
            "registered_item_id": item.item_id,
            "registered_at": item.created_at.isoformat(),
            "invalid_reason": "",
            "manual_reasons": [],
        }

    @staticmethod
    def _registered_from_registration(registration: PlanningRegistration) -> dict:
        return {
            "waiting_type": "",
            "outcome": PlanningOutcome.REGISTERED.value,
            "needs_replan": False,
            "registered_item_id": registration.schedule_item_id,
            "registered_at": registration.registered_at.isoformat(),
            "invalid_reason": "",
            "manual_reasons": [],
        }

    @staticmethod
    def _manual_registration(reason: str) -> dict:
        return {
            "waiting_type": "",
            "outcome": PlanningOutcome.MANUAL_REVIEW.value,
            "needs_replan": False,
            "registration_decision": "",
            "approved_plan_version": 0,
            "manual_reasons": [reason],
        }
