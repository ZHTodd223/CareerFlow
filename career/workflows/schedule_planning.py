"""L5-B2 日程规划工作流的调用入口。

与 ``ApprovalWorkflow``（投递审批）是两条独立流程：图、状态、thread_id 与恢复方法
都不共用。应用层只跟这个门面打交道，不直接操作图的内部状态。

用户输入方法（按等待类型分开，参数不能混用）：

- ``decide_registration(task_id, plan_version=..., decision=...)`` —— 等待登记确认时用；
- ``choose_candidate(task_id, plan_version=..., candidate_id=...)`` —— 等待候选选择时用；
- ``decide_communication(task_id, plan_version=..., decision=...)`` —— 等待沟通确认时用。

招聘方模拟回复入口：

- ``submit_recruiter_reply(task_id, reply: RecruiterReply)`` —— 等待招聘方回复时用；
  回复必须绑定当前任务、方案版本与已确认的模拟沟通记录，否则拒绝且不推进。

收尾与恢复：

- ``inspect(task_id) -> PlanningRun`` 区分 interrupt 等待 / 执行中断 / 正常终态；
- ``resume_execution(task_id)`` 只恢复"已有当前方案有效批准、但执行节点未完成"的中断，
  执行节点仍会重新核对任务、版本、批准与当前日程，不能跳过人工确认。

**没有真实外部副作用**：不发送真实邮件、不调用模型。唯一写入是用户最终确认登记后，
由独立执行节点通过现有 ``ScheduleService`` 在注入的日程仓储中登记一条日程；
模拟沟通只是图状态里的 ``simulated=True / real_email_sent=False`` 记录。
"""
from langgraph.types import Command
from pydantic import ValidationError

from career.planning import ConflictDecisionService, DecisionOutcome, TargetSchedule
from career.schedule.repository import ScheduleRepository
from career.workflows.planning_errors import (
    PlanningCheckpointAnomalyError,
    PlanningNotResumableError,
    PlanningNotStartedError,
    PlanningRecruiterReplyRejectedError,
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
    PlanningRegistration,
    PlanningRun,
    PlanningStage,
    RecruiterReply,
    RecruiterReplyRequest,
    RegistrationConfirmationRequest,
    RegistrationSlot,
    SimulatedRescheduleCommunication,
    WaitingType,
)

THREAD_ID_PREFIX = "planning:"

_REQUEST_BY_KIND = {
    WaitingType.REGISTRATION_CONFIRMATION.value: RegistrationConfirmationRequest,
    WaitingType.CANDIDATE_SELECTION.value: CandidateSelectionRequest,
    WaitingType.COMMUNICATION_CONFIRMATION.value: CommunicationConfirmationRequest,
    WaitingType.RECRUITER_REPLY.value: RecruiterReplyRequest,
}


def _request_from_payload(raw):
    """把 interrupt 载荷还原成有类型的请求对象；无法识别时返回 None。"""
    if isinstance(
        raw,
        (
            RegistrationConfirmationRequest,
            CandidateSelectionRequest,
            CommunicationConfirmationRequest,
            RecruiterReplyRequest,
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


def _has_valid_registration_approval(values: dict) -> bool:
    """执行中断可恢复的唯一依据：当前方案版本的有效登记批准 + 已确定的登记槽位。"""
    return (
        values.get("registration_decision") == ConfirmationDecision.APPROVED.value
        and values.get("approved_plan_version") == values.get("plan_version")
        and bool(values.get("registration_slot"))
        and not values.get("outcome")
        and not values.get("waiting_type")
    )


def _note_for(
    stage: PlanningStage,
    outcome: PlanningOutcome | None,
    waiting_type: WaitingType | None,
    invalid_reason: str,
    *,
    schedule_written: bool = False,
    registration_source: str = "",
    registration_recorded: bool = False,
) -> str:
    """给人看的一句话，不把待确认、模拟沟通或检查点记录说成已写入。"""
    if stage is PlanningStage.NOT_STARTED:
        return ""
    if stage is PlanningStage.INTERRUPTED:
        return (
            "执行中断：已保存当前方案版本的有效登记批准，但执行节点尚未完成；"
            "可调用 resume_execution() 继续，执行前会重新校验，不会跳过人工确认。"
        )
    if stage is PlanningStage.AWAITING_INPUT:
        if waiting_type is WaitingType.REGISTRATION_CONFIRMATION:
            if registration_source == "recruiter_accepted":
                return "招聘方已接受候选，等待用户最终确认登记；确认前不会写入日程。"
            return "等待用户确认登记；确认前不会写入日程。"
        if waiting_type is WaitingType.CANDIDATE_SELECTION:
            return "等待用户从当前方案版本的真实候选中选择一个时段。"
        if waiting_type is WaitingType.COMMUNICATION_CONFIRMATION:
            return "等待用户确认模拟改期沟通；不会发送真实邮件。"
        if waiting_type is WaitingType.RECRUITER_REPLY:
            return (
                "等待招聘方模拟回复；回复必须绑定当前任务、方案版本与已确认的沟通记录。"
            )
        return ""
    if outcome is PlanningOutcome.REGISTERED:
        if schedule_written:
            return "已完成登记：目标时段通过最终校验并写入日程。"
        if registration_recorded:
            return (
                "已存在规划登记记录，但当前日程仓储中未找到该日程（可能已被用户主动修改或删除）；"
                "不会因旧检查点重新创建或覆盖。"
            )
        return (
            "检查点记录为已登记，但当前日程仓储中未找到该日程；"
            "检查点持久化不等于业务数据持久化。"
        )
    if outcome is PlanningOutcome.MANUAL_REVIEW:
        return "已转人工处理；未登记新日程。"
    if outcome is PlanningOutcome.REJECTED:
        return "用户或招聘方已拒绝，任务结束；未登记新日程。"
    if outcome is PlanningOutcome.INVALID:
        return invalid_reason or "恢复参数无效，任务结束；未登记新日程。"
    return invalid_reason


class SchedulePlanningWorkflow:
    """日程规划工作流门面。

    ``checkpointer`` 省略时使用新的 ``InMemorySaver``（单测与单进程演示）；
    需要跨进程恢复时由调用方传入 LangGraph 的持久化 checkpointer（如
    ``career.workflows.checkpoint.sqlite_checkpointer()``），图与状态不变。
    检查点只保存流程进度，不保存日程仓储等业务数据。
    """

    def __init__(
        self,
        tasks: PlanningTaskSource,
        schedules: ScheduleRepository,
        *,
        decision_service: ConflictDecisionService | None = None,
        checkpointer=None,
        clock=None,
        max_replans: int = 3,
        registrations=None,
    ) -> None:
        self._schedules = schedules
        self._registrations = registrations
        self._nodes = SchedulePlanningNodes(
            tasks,
            schedules,
            decision_service=decision_service,
            clock=clock,
            max_replans=max_replans,
            registrations=registrations,
        )
        self._graph = build_schedule_planning_graph(
            self._nodes, checkpointer=checkpointer
        )

    @staticmethod
    def thread_config(task_id: str) -> dict:
        """独立线程命名空间：``planning:{task_id}``，不与投递审批流程冲突。"""
        return {"configurable": {"thread_id": f"{THREAD_ID_PREFIX}{task_id}"}}

    # ---- 启动 ----------------------------------------------------------

    def start(self, task_id: str) -> PlanningRun:
        """启动任务，走到第一个 interrupt 或直接终态。

        已经启动过的任务（含等待、执行中断、终态）直接返回当前进度，
        不重新分析、不重新暂停。
        """
        self._require_task_id(task_id)
        existing = self.inspect(task_id)
        if existing.stage is not PlanningStage.NOT_STARTED:
            return existing
        self._graph.invoke({"task_id": task_id}, config=self.thread_config(task_id))
        return self.inspect(task_id)

    # ---- 用户输入方法（参数不能混用） -------------------------------------

    def decide_registration(
        self,
        task_id: str,
        *,
        plan_version: int,
        decision: ConfirmationDecision,
    ) -> PlanningRun:
        """确认或拒绝最终登记；批准后由执行节点校验并登记。"""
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
        """确认或拒绝模拟改期沟通；批准后等待招聘方回复。"""
        self._require_decision(decision)
        self._require_plan_version(plan_version)
        payload = {
            "kind": WaitingType.COMMUNICATION_CONFIRMATION.value,
            "plan_version": plan_version,
            "decision": decision.value,
        }
        return self._resume(task_id, WaitingType.COMMUNICATION_CONFIRMATION, payload)

    # ---- 招聘方模拟回复入口 -------------------------------------------------

    def submit_recruiter_reply(self, task_id: str, reply: RecruiterReply) -> PlanningRun:
        """提交一条招聘方模拟回复（接受 / 拒绝 / 提议新时段）。

        回复必须绑定当前任务、方案版本与已确认的模拟沟通记录：task_id 不匹配、
        旧版本或旧沟通记录会被直接拒绝，任务状态不变。任务已终态时原样返回既有结果，
        重复回复不会造成重复推进。
        """
        self._require_task_id(task_id)
        if not isinstance(reply, RecruiterReply):
            raise PlanningWorkflowError("reply 必须是 RecruiterReply 模型实例")
        if reply.task_id != task_id:
            raise PlanningRecruiterReplyRejectedError(
                f"回复绑定的 task_id {reply.task_id!r} 与当前任务 {task_id!r} 不一致，已拒绝。"
            )
        run = self.inspect(task_id)
        if run.stage is PlanningStage.NOT_STARTED:
            raise PlanningNotStartedError(
                f"任务 {task_id} 尚未启动，没有可恢复的等待点。请先调用 start()。"
            )
        if run.stage is PlanningStage.FINISHED:
            # 已终态：晚到/重复回复原样返回既有结果，不再推进。
            return run
        if run.stage is PlanningStage.INTERRUPTED:
            raise PlanningWaitingTypeMismatchError(
                f"任务 {task_id} 处于执行中断，不等待招聘方回复；请先调用 resume_execution()。"
            )
        if run.waiting_type is not WaitingType.RECRUITER_REPLY:
            current = run.waiting_type.value if run.waiting_type else "unknown"
            raise PlanningWaitingTypeMismatchError(
                f"任务 {task_id} 当前等待 {current}，不能提交招聘方回复。"
            )
        communication = run.simulated_communication
        if (
            communication is None
            or reply.plan_version != run.plan_version
            or reply.communication_id != communication.communication_id
        ):
            raise PlanningRecruiterReplyRejectedError(
                "回复未绑定当前任务的有效方案版本与已确认的模拟沟通记录，已拒绝且任务状态不变。"
            )
        self._graph.invoke(
            Command(resume=reply.model_dump(mode="json")),
            config=self.thread_config(task_id),
        )
        return self.inspect(task_id)

    # ---- 执行中断的受控恢复 ------------------------------------------------

    def resume_execution(self, task_id: str) -> PlanningRun:
        """只恢复"已有有效批准、执行节点未完成"的中断；不跳过人工确认。

        执行节点会重新核对任务、方案版本、有效批准与当前日程；若新冲突则禁止登记
        并转入重新规划。
        """
        self._require_task_id(task_id)
        run = self.inspect(task_id)
        if run.checkpoint_error:
            raise PlanningCheckpointAnomalyError(run.checkpoint_error)
        if run.stage is PlanningStage.NOT_STARTED:
            raise PlanningNotStartedError(
                f"任务 {task_id} 尚未启动，没有可恢复的执行中断。"
            )
        if run.stage is not PlanningStage.INTERRUPTED:
            raise PlanningNotResumableError(
                f"任务 {task_id} 当前阶段为 {run.stage.value}，没有可恢复的执行中断。"
            )
        self._graph.invoke(None, config=self.thread_config(task_id))
        return self.inspect(task_id)

    # ---- 只读 ----------------------------------------------------------

    def inspect(self, task_id: str) -> PlanningRun:
        """读取当前进度，不推进图；区分 interrupt 等待、执行中断与终态。"""
        snapshot = self._graph.get_state(self.thread_config(task_id))
        values = snapshot.values or {}
        pending = tuple(snapshot.next or ())
        registration = (
            self._registrations.get_registration(task_id)
            if self._registrations is not None
            else None
        )
        if registration is not None:
            checkpoint_error = _registration_checkpoint_error(
                values, pending, snapshot.interrupts, registration
            )
            schedule_written = self._schedules.get(registration.schedule_item_id) is not None
            raw_decision_outcome = values.get("decision_outcome", "")
            raw_target = values.get("target")
            raw_accepted = values.get("recruiter_accepted_slot")
            raw_simulated = values.get("simulated_communication")
            return PlanningRun(
                task_id=task_id,
                stage=PlanningStage.FINISHED,
                plan_version=registration.plan_version,
                replan_count=int(values.get("replan_count", 0)),
                decision_outcome=(
                    DecisionOutcome(raw_decision_outcome) if raw_decision_outcome else None
                ),
                target=TargetSchedule.model_validate(raw_target) if raw_target else None,
                waiting_type=None,
                outcome=PlanningOutcome.REGISTERED,
                request=None,
                candidates=[CandidateOption.model_validate(raw) for raw in values.get("candidates", [])],
                conflict_details=list(values.get("conflict_details", [])),
                manual_reasons=list(values.get("manual_reasons", [])),
                selected_candidate_id=values.get("selected_candidate_id") or None,
                recruiter_accepted_slot=(
                    RegistrationSlot.model_validate(raw_accepted) if raw_accepted else None
                ),
                registration_slot=registration.slot,
                registration_source=registration.registration_source,
                simulated_communication=(
                    SimulatedRescheduleCommunication.model_validate(raw_simulated)
                    if raw_simulated
                    else None
                ),
                registered_item_id=registration.schedule_item_id,
                registered_at=registration.registered_at,
                pending_nodes=pending,
                invalid_reason="",
                note=_note_for(
                    PlanningStage.FINISHED,
                    PlanningOutcome.REGISTERED,
                    None,
                    "",
                    schedule_written=schedule_written,
                    registration_source=registration.registration_source,
                    registration_recorded=True,
                ),
                schedule_written=schedule_written,
                registration_recorded=True,
                checkpoint_error=checkpoint_error,
            )
        if not values:
            return PlanningRun(task_id=task_id, stage=PlanningStage.NOT_STARTED)

        request = None
        if snapshot.interrupts:
            request = _request_from_payload(snapshot.interrupts[0].value)
        waiting_type = WaitingType(request.kind) if request is not None else None

        raw_outcome = values.get("outcome", "")
        outcome = PlanningOutcome(raw_outcome) if raw_outcome else None
        invalid_reason = values.get("invalid_reason", "")
        if snapshot.interrupts and request is not None:
            stage = PlanningStage.AWAITING_INPUT
            outcome = None
        elif outcome is not None:
            stage = PlanningStage.FINISHED
        elif pending and _has_valid_registration_approval(values):
            stage = PlanningStage.INTERRUPTED
            outcome = None
        else:
            stage = PlanningStage.FINISHED
            outcome = PlanningOutcome.INVALID
            if not invalid_reason:
                invalid_reason = (
                    "任务存在待执行节点但没有有效批准，不能恢复；不会跳过人工确认。"
                    if pending
                    else "任务状态不完整：既没有等待点也没有终态。"
                )

        raw_decision_outcome = values.get("decision_outcome", "")
        raw_target = values.get("target")
        raw_accepted = values.get("recruiter_accepted_slot")
        raw_slot = values.get("registration_slot")
        raw_simulated = values.get("simulated_communication")
        registered_item_id = values.get("registered_item_id") or None
        raw_registered_at = values.get("registered_at") or None
        schedule_written = bool(
            registered_item_id and self._schedules.get(registered_item_id) is not None
        )
        registration_source = values.get("registration_source", "")
        return PlanningRun(
            task_id=task_id,
            stage=stage,
            plan_version=int(values.get("plan_version", 0)),
            replan_count=int(values.get("replan_count", 0)),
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
            recruiter_accepted_slot=(
                RegistrationSlot.model_validate(raw_accepted) if raw_accepted else None
            ),
            registration_slot=(
                RegistrationSlot.model_validate(raw_slot) if raw_slot else None
            ),
            registration_source=registration_source,
            simulated_communication=(
                SimulatedRescheduleCommunication.model_validate(raw_simulated)
                if raw_simulated
                else None
            ),
            registered_item_id=registered_item_id,
            registered_at=raw_registered_at,
            pending_nodes=pending,
            invalid_reason=invalid_reason,
            note=_note_for(
                stage,
                outcome,
                waiting_type,
                invalid_reason,
                schedule_written=schedule_written,
                registration_source=registration_source,
            ),
            schedule_written=schedule_written,
            registration_recorded=False,
        )

    # ---- 内部 ----------------------------------------------------------

    def _resume(self, task_id: str, expected: WaitingType, payload: dict) -> PlanningRun:
        self._require_task_id(task_id)
        run = self.inspect(task_id)
        if run.stage is PlanningStage.NOT_STARTED:
            raise PlanningNotStartedError(
                f"任务 {task_id} 尚未启动，没有可恢复的等待点。请先调用 start()。"
            )
        if run.stage is PlanningStage.FINISHED:
            # 已终态：原样返回既有结果，不推进、不重复确认。
            return run
        if run.stage is PlanningStage.INTERRUPTED:
            raise PlanningWaitingTypeMismatchError(
                f"任务 {task_id} 处于执行中断，不等待用户输入；请调用 resume_execution() 继续。"
            )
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


def _registration_checkpoint_error(values: dict, pending: tuple[str, ...], interrupts, registration: PlanningRegistration) -> str:
    """登记记录已存在时判断 SQLite 检查点能否正常同步；无异常返回空串。"""
    if not values:
        return (
            "SQLite 检查点缺失：未找到该任务的 LangGraph 状态。"
            "规划登记记录已存在，以业务登记记录为准；检查点无法同步。"
        )
    if interrupts or pending or values.get("waiting_type"):
        return (
            "SQLite 检查点仍停留在旧等待/待执行状态。"
            "规划登记记录已存在，以业务登记记录为准；不会重新开启审批或重复写入日程。"
        )
    if (
        values.get("outcome") != PlanningOutcome.REGISTERED.value
        or values.get("registered_item_id") != registration.schedule_item_id
    ):
        return (
            "SQLite 检查点未反映已登记记录（缺少一致的 registered 结果）。"
            "规划登记记录已存在，以业务登记记录为准；检查点异常，无法同步。"
        )
    return ""
