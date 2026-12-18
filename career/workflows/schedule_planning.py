"""L5-B1 日程规划工作流的调用入口。

与 ``ApprovalWorkflow``（投递审批）是两条独立流程：图、状态、恢复方法都不共用。
应用层只跟这个门面打交道，不直接操作图的内部状态。

三个明确分开的恢复方法：

- ``decide_registration(task_id, plan_version=..., decision=...)`` —— 等待登记确认时用；
- ``choose_candidate(task_id, plan_version=..., candidate_id=...)`` —— 等待候选选择时用；
- ``decide_communication(task_id, plan_version=..., decision=...)`` —— 等待沟通确认时用。

每个方法都要求传入当前 ``plan_version``；版本不对、候选不在当前方案里、或
恢复参数类型混用，都不会推进任务（前两类进入 ``invalid`` 终态，混用由门面直接拒绝）。

**本阶段没有任何写操作**：不写日程、不发邮件、不调用模型。确认登记只进入
``pending_registration``；确认模拟沟通只记录一条 simulated 记录并进入
``waiting_recruiter_reply``。两者都不是"已经写入/已经发送"。
"""
from langgraph.types import Command
from pydantic import ValidationError

from career.planning import ConflictDecisionService, DecisionOutcome, TargetSchedule
from career.schedule.repository import ScheduleRepository
from career.workflows.planning_errors import (
    PlanningNotStartedError,
    PlanningWaitingTypeMismatchError,
    PlanningWorkflowError,
)
from career.workflows.planning_graph import build_schedule_planning_graph
from career.workflows.planning_nodes import PlanningTaskSource, SchedulePlanningNodes
from career.workflows.planning_state import (
    CandidateOption,
    CandidateSelectionRequest,
    CommunicationConfirmationRequest,
    ConfirmationDecision,
    PlanningOutcome,
    PlanningRun,
    RegistrationConfirmationRequest,
    SimulatedRescheduleCommunication,
    WaitingType,
)

_REQUEST_BY_KIND = {
    WaitingType.REGISTRATION_CONFIRMATION.value: RegistrationConfirmationRequest,
    WaitingType.CANDIDATE_SELECTION.value: CandidateSelectionRequest,
    WaitingType.COMMUNICATION_CONFIRMATION.value: CommunicationConfirmationRequest,
}


def _request_from_payload(raw):
    """把 interrupt 载荷还原成有类型的请求对象；无法识别时返回 None。"""
    if isinstance(
        raw,
        (
            RegistrationConfirmationRequest,
            CandidateSelectionRequest,
            CommunicationConfirmationRequest,
        ),
    ):
        return raw
    if not isinstance(raw, dict):
        return None
    model = _REQUEST_BY_KIND.get(raw.get("kind"))
    if model is None:
        return None
    try:
        return model.model_validate(raw)
    except ValidationError:
        return None


def _note_for(
    outcome: PlanningOutcome | None,
    waiting_type: WaitingType | None,
    invalid_reason: str,
) -> str:
    """给人看的一句话，明确区分「已确认 / 待登记 / 未写入 / 模拟」。"""
    if outcome is PlanningOutcome.PENDING_REGISTRATION:
        return "用户已确认登记；任务处于待登记状态，日程尚未写入。"
    if outcome is PlanningOutcome.WAITING_RECRUITER_REPLY:
        return (
            "用户已确认模拟改期沟通（未发送真实邮件）；任务等待招聘方回复，"
            "原日程未改动。"
        )
    if outcome is PlanningOutcome.MANUAL_REVIEW:
        return "没有可行候选，已转人工处理；未生成候选，未改动任何日程。"
    if outcome is PlanningOutcome.REJECTED:
        return "用户已拒绝，任务结束；未执行任何操作。"
    if outcome is PlanningOutcome.INVALID:
        return invalid_reason or "恢复参数无效，任务结束；未执行任何操作。"
    if waiting_type is WaitingType.REGISTRATION_CONFIRMATION:
        return "等待用户确认登记；确认前不会写入日程。"
    if waiting_type is WaitingType.CANDIDATE_SELECTION:
        return "等待用户从当前方案版本的真实候选中选择一个时段。"
    if waiting_type is WaitingType.COMMUNICATION_CONFIRMATION:
        return "等待用户确认模拟改期沟通；不会发送真实邮件。"
    return ""


class SchedulePlanningWorkflow:
    """日程规划工作流门面。

    ``checkpointer`` 省略时使用新的 ``InMemorySaver``（单测与单进程演示）；
    需要跨进程恢复时由调用方传入 LangGraph 的持久化 checkpointer，图与状态不变。
    """

    def __init__(
        self,
        tasks: PlanningTaskSource,
        schedules: ScheduleRepository,
        *,
        decision_service: ConflictDecisionService | None = None,
        checkpointer=None,
        clock=None,
    ) -> None:
        self._nodes = SchedulePlanningNodes(
            tasks,
            schedules,
            decision_service=decision_service,
            clock=clock,
        )
        self._graph = build_schedule_planning_graph(
            self._nodes, checkpointer=checkpointer
        )

    @staticmethod
    def thread_config(task_id: str) -> dict:
        """一个任务一个稳定 thread_id；不复用聊天会话 ID。"""
        return {"configurable": {"thread_id": task_id}}

    # ---- 启动 ----------------------------------------------------------

    def start(self, task_id: str) -> PlanningRun:
        """启动任务，走到第一个 interrupt 或直接终态。

        已经启动过的任务直接返回当前进度，不重新分析、不重新暂停。
        """
        self._require_task_id(task_id)
        existing = self.inspect(task_id)
        if existing.request is not None or existing.outcome is not None:
            return existing
        self._graph.invoke({"task_id": task_id}, config=self.thread_config(task_id))
        return self.inspect(task_id)

    # ---- 三类恢复方法（参数不能混用） -----------------------------------

    def decide_registration(
        self,
        task_id: str,
        *,
        plan_version: int,
        decision: ConfirmationDecision,
    ) -> PlanningRun:
        """无冲突时确认或拒绝登记；批准后只进入待登记状态。"""
        self._require_decision(decision)
        self._require_plan_version(plan_version)
        payload = {
            "kind": WaitingType.REGISTRATION_CONFIRMATION.value,
            "plan_version": plan_version,
            "decision": decision.value,
        }
        return self._resume(task_id, WaitingType.REGISTRATION_CONFIRMATION, payload)

    def choose_candidate(
        self,
        task_id: str,
        *,
        plan_version: int,
        candidate_id: str,
    ) -> PlanningRun:
        """有冲突时选择一个真实候选；只会在当前方案版本中查找。"""
        self._require_plan_version(plan_version)
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise PlanningWorkflowError("candidate_id 必须是非空字符串")
        payload = {
            "kind": WaitingType.CANDIDATE_SELECTION.value,
            "plan_version": plan_version,
            "candidate_id": candidate_id,
        }
        return self._resume(task_id, WaitingType.CANDIDATE_SELECTION, payload)

    def decide_communication(
        self,
        task_id: str,
        *,
        plan_version: int,
        decision: ConfirmationDecision,
    ) -> PlanningRun:
        """确认或拒绝模拟改期沟通；批准后只进入等待招聘方回复状态。"""
        self._require_decision(decision)
        self._require_plan_version(plan_version)
        payload = {
            "kind": WaitingType.COMMUNICATION_CONFIRMATION.value,
            "plan_version": plan_version,
            "decision": decision.value,
        }
        return self._resume(task_id, WaitingType.COMMUNICATION_CONFIRMATION, payload)

    # ---- 只读 ----------------------------------------------------------

    def inspect(self, task_id: str) -> PlanningRun:
        """读取当前进度，不推进图。"""
        snapshot = self._graph.get_state(self.thread_config(task_id))
        values = snapshot.values or {}
        if not values:
            return PlanningRun(task_id=task_id)

        request = None
        waiting_type: WaitingType | None = None
        if snapshot.interrupts:
            raw = snapshot.interrupts[0].value
            request = _request_from_payload(raw)
            if request is not None:
                waiting_type = WaitingType(request.kind)
            elif isinstance(raw, dict) and raw.get("kind") in _REQUEST_BY_KIND:
                waiting_type = WaitingType(raw["kind"])
        elif values.get("waiting_type"):
            waiting_type = WaitingType(values["waiting_type"])

        raw_outcome = values.get("outcome", "")
        outcome = PlanningOutcome(raw_outcome) if raw_outcome else None
        invalid_reason = values.get("invalid_reason", "")
        if outcome is None and request is None:
            outcome = PlanningOutcome.INVALID
            invalid_reason = invalid_reason or "任务状态不完整：既没有等待点也没有终态。"

        raw_decision_outcome = values.get("decision_outcome", "")
        raw_target = values.get("target")
        raw_simulated = values.get("simulated_communication")
        return PlanningRun(
            task_id=task_id,
            plan_version=int(values.get("plan_version", 0)),
            decision_outcome=(
                DecisionOutcome(raw_decision_outcome) if raw_decision_outcome else None
            ),
            target=TargetSchedule.model_validate(raw_target) if raw_target else None,
            waiting_type=waiting_type,
            outcome=outcome,
            request=request,
            candidates=[
                CandidateOption.model_validate(raw)
                for raw in values.get("candidates", [])
            ],
            conflict_details=list(values.get("conflict_details", [])),
            manual_reasons=list(values.get("manual_reasons", [])),
            selected_candidate_id=values.get("selected_candidate_id") or None,
            simulated_communication=(
                SimulatedRescheduleCommunication.model_validate(raw_simulated)
                if raw_simulated
                else None
            ),
            invalid_reason=invalid_reason,
            note=_note_for(outcome, waiting_type, invalid_reason),
            schedule_written=False,
        )

    # ---- 内部 ----------------------------------------------------------

    def _resume(self, task_id: str, expected: WaitingType, payload: dict) -> PlanningRun:
        self._require_task_id(task_id)
        run = self.inspect(task_id)
        if run.request is None and run.outcome is None:
            raise PlanningNotStartedError(
                f"任务 {task_id} 尚未启动，没有可恢复的等待点。请先调用 start()。"
            )
        if run.request is None:
            # 已经是终态：原样返回既有结果，不推进、不重复确认。
            return run
        if run.waiting_type is not expected:
            current = run.waiting_type.value if run.waiting_type else "unknown"
            raise PlanningWaitingTypeMismatchError(
                f"任务 {task_id} 当前等待 {current}，不能使用 {expected.value} 的恢复参数。"
            )
        self._graph.invoke(Command(resume=payload), config=self.thread_config(task_id))
        return self.inspect(task_id)

    @staticmethod
    def _require_task_id(task_id: str) -> None:
        if not isinstance(task_id, str) or not task_id.strip():
            raise PlanningWorkflowError("task_id 必须是非空字符串")

    @staticmethod
    def _require_decision(decision) -> None:
        if not isinstance(decision, ConfirmationDecision):
            raise PlanningWorkflowError(
                "decision 必须是 ConfirmationDecision 枚举成员"
                "（APPROVED 或 REJECTED）。"
            )

    @staticmethod
    def _require_plan_version(plan_version) -> None:
        if type(plan_version) is not int or plan_version < 1:
            raise PlanningWorkflowError("plan_version 必须是正整数")

