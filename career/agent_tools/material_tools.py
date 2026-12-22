"""A1 材料服务的 Agent 工具：只生成材料草稿，不确认、不发送、不投递。

边界（沿用 L3-A 纪律）：

1. 工具只做参数校验、可信对象与授权检查、``MaterialService.generate`` 调用与
   结果摘要；不重新实现材料生成、事实校验、修改或确认逻辑。
2. 简历只来自当前对话的 ``ToolSessionState.confirmed_resume``；岗位只来自同一
   状态的 ``state.job(identity)``。模型不能提交完整简历、岗位对象、事实依据、
   授权状态或会话 ID。
3. 材料生成使用独立授权 ``material_consent_for_external_model``（由应用层写入，
   绑定当前对话与简历版本）；不读取/复用匹配解释授权，也不接受模型 consented 参数。
4. 只调用 ``generate(..., consented=True)``（授权来自可信状态后才传 True），
   绝不调用 ``confirm``；返回内容如实包含草稿、facts、placeholder_hints 与全部
   ``unsupported_claims``，不隐藏、不改写 A1 的事实校验结果。
"""
from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from career.agent_tools.job_tools import SESSION_CONFIG_KEY, handoff_target_failure
from career.agent_tools.models import ToolReason, ToolResult
from career.agent_tools.session_state import DEFAULT_SESSION_STORE, ToolSessionStore
from career.materials import (
    MaterialConsentRequired,
    MaterialError,
    MaterialGenerationError,
    MaterialInputError,
    MaterialRecord,
    MaterialService,
    MaterialType,
)
from career.schemas import ConfirmedResume

MATERIAL_TYPE_LABELS = {
    MaterialType.RESUME_SUGGESTION: "简历优化建议",
    MaterialType.COVER_LETTER: "求职信",
    MaterialType.GREETING: "打招呼话术",
    MaterialType.APPLICATION_EMAIL: "投递邮件",
    MaterialType.SELF_INTRO: "自我介绍",
    MaterialType.INTERVIEW_PREP: "面试准备建议",
}


def _runtime_session_id(runtime: ToolRuntime | None) -> str | None:
    config = getattr(runtime, "config", None) or {}
    configurable = config.get("configurable")
    if not isinstance(configurable, dict):
        return None
    session_id = configurable.get(SESSION_CONFIG_KEY)
    return session_id if isinstance(session_id, str) and session_id.strip() else None


def _require_session(runtime, store: ToolSessionStore, tool_name: str):
    session_id = _runtime_session_id(runtime)
    if session_id is None:
        return None, ToolResult.unavailable(
            f"{tool_name} 无法确定当前对话，未生成任何材料。请在应用内重新发起本次请求。",
            reason=ToolReason.NO_SESSION_CONTEXT,
        )
    return store.for_session(session_id), None


def _parse_material_type(value: object) -> MaterialType:
    if isinstance(value, MaterialType):
        return value
    if not isinstance(value, str) or not value.strip():
        allowed = "、".join(item.value for item in MaterialType)
        raise ValueError(f"material_type 必须是以下之一：{allowed}")
    try:
        return MaterialType(value.strip())
    except ValueError:
        allowed = "、".join(item.value for item in MaterialType)
        raise ValueError(f"未知的材料类型「{value}」；可选值：{allowed}") from None


def _fact_payload(fact) -> dict:
    return fact.model_dump(mode="json")


def make_generate_material_tool(
    service: MaterialService,
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
):
    """绑定注入的 ``MaterialService``（或测试替身），生成草稿工具。

    工具只调用 ``service.generate(...)``，不调用 ``confirm``，也不把草稿写入
    A2 持久化或 A4 页面；服务必须由工厂注入，不在工具内部新建模型客户端。
    """

    @tool
    def generate_material(
        material_type: str,
        identity: str | None = None,
        runtime: ToolRuntime = None,
    ) -> dict:
        """根据当前对话已确认的简历与可信岗位生成一份求职材料草稿（不确认）。

        identity 必须是 search_jobs 返回并已保存在当前对话结果中的岗位身份；
        如果本会话已从岗位探索页交接了目标岗位，可以省略 identity，直接使用
        服务端绑定的目标岗位及其可信快照（无需重新搜索）。
        material_type 只能是 resume_suggestion / cover_letter / greeting /
        application_email / self_intro / interview_prep 之一。需要用户明确提出
        生成材料的需求并已在应用内独立授权材料生成；未授权时返回 denied，
        不调用材料服务，也不发送简历或岗位内容。本工具只生成草稿：不调用确认，
        不发送邮件、不投递岗位。返回会如实包含全部 unsupported_claims、占位提示、
        已核验事实与版本信息，请向用户完整说明，不能隐藏或改写事实校验结果。
        """
        state, failure = _require_session(runtime, store, "材料生成")
        if failure is not None:
            return failure.as_dict()

        try:
            if identity is None:
                target = state.handoff_target
                if target is None:
                    raise ValueError("identity 必须是非空字符串，来自 search_jobs 的返回结果")
                job_identity = target.identity
            else:
                if not isinstance(identity, str) or not identity.strip():
                    raise ValueError("identity 必须是非空字符串，来自 search_jobs 的返回结果")
                job_identity = identity.strip()
            parsed_type = _parse_material_type(material_type)
        except ValueError as exc:
            return ToolResult.failed(
                f"材料生成参数不合法：{exc}。未调用材料服务，也未读取任何简历或岗位内容。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()

        resume = state.confirmed_resume
        if not isinstance(resume, ConfirmedResume):
            return ToolResult.unavailable(
                "材料生成需要已确认的求职画像，但当前对话还没有。请先在简历管理页面完成"
                "确认后再试。",
                reason=ToolReason.NO_CONFIRMED_RESUME,
            ).as_dict()

        if state.material_consent_for_external_model is not True:
            if (
                state.material_consent_resume_confirmed_at is not None
                and not state.material_consent_matches_resume()
            ):
                message = (
                    "简历已重新确认，旧的材料生成授权已失效；未调用材料服务，也未发送任何"
                    "简历或岗位内容。请在应用内重新授权材料生成后再试。"
                )
            else:
                message = (
                    "尚未获得生成求职材料草稿的授权，未调用材料服务，也未发送任何简历或岗位"
                    "内容。请在应用内勾选材料生成授权后再试。"
                )
            return ToolResult.denied(
                message, reason=ToolReason.CONSENT_REQUIRED
            ).as_dict()

        if state.handoff_target is not None and job_identity == state.handoff_target.identity:
            target_failure = handoff_target_failure(state)
            if target_failure is not None:
                return target_failure.as_dict()

        job = state.job(job_identity)
        if job is None:
            return ToolResult.unavailable(
                f"岗位 {job_identity} 不在当前对话的查询结果里，未生成材料。"
                "请先调用 search_jobs 取得真实岗位，再使用它返回的 identity。",
                reason=ToolReason.JOB_NOT_FOUND,
                data={"job_identity": job_identity},
            ).as_dict()

        try:
            record = service.generate(
                resume, job, parsed_type, consented=True
            )
        except MaterialConsentRequired:
            return ToolResult.denied(
                "材料服务未确认授权，未调用模型生成材料。请在应用内重新确认材料生成授权。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()
        except MaterialInputError as exc:
            return ToolResult.unavailable(
                f"材料生成输入不满足要求，未生成材料：{exc}",
                reason=ToolReason.MATERIAL_INPUT_INVALID,
            ).as_dict()
        except MaterialGenerationError as exc:
            return ToolResult.failed(
                f"材料生成失败：{exc}",
                reason=ToolReason.MATERIAL_GENERATION_FAILED,
            ).as_dict()
        except MaterialError as exc:
            return ToolResult.failed(
                f"材料生成未能完成：{exc}",
                reason=ToolReason.MATERIAL_GENERATION_FAILED,
            ).as_dict()
        except Exception as exc:
            return ToolResult.failed(
                f"材料生成服务未能完成（{type(exc).__name__}）。未取得任何材料草稿。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        if not isinstance(record, MaterialRecord) or record.draft is None:
            return ToolResult.failed(
                "材料服务没有返回可用的草稿，未生成材料。",
                reason=ToolReason.MATERIAL_GENERATION_FAILED,
            ).as_dict()
        draft = record.draft
        label = MATERIAL_TYPE_LABELS.get(record.material_type, record.material_type.value)
        unsupported = [_fact_payload(claim) for claim in draft.unsupported_claims]
        facts = [_fact_payload(fact) for fact in draft.facts if not fact.is_placeholder]
        placeholders = [fact.statement for fact in draft.facts if fact.is_placeholder]
        is_draft = record.confirmed is None
        data = {
            "job_identity": record.job_identity,
            "material_type": record.material_type.value,
            "material_type_label": label,
            "stage": "draft" if is_draft else "has_confirmed",
            "is_draft": is_draft,
            "draft": {
                "content": draft.content,
                "material_type": draft.material_type.value,
                "revision": draft.revision,
                "resume_confirmed_at": draft.resume_confirmed_at.isoformat(),
            },
            "record_revision": record.revision,
            "resume_confirmed_at": draft.resume_confirmed_at.isoformat(),
            "facts": facts,
            "placeholder_hints": placeholders,
            "unsupported_claims": unsupported,
            "unsupported_statements": list(record.unsupported_statements),
            "unsupported_claim_count": len(unsupported),
            "has_unsupported_claims": bool(unsupported),
            "confirmed_material": None,
            "confirmed_at": None if record.confirmed is None else record.confirmed.confirmed_at.isoformat(),
        }

        summary = f"已生成「{label}」草稿（{len(draft.content)} 字），未自动确认，也不会发送邮件或投递岗位。"
        if unsupported:
            summary += (
                f" 仍有 {len(unsupported)} 条无依据的事实断言（unsupported_claims）需要用户修改或删除，"
                "当前不能确认，请逐条核对。"
            )
        else:
            summary += " 未发现无依据断言；仍需用户核对草稿内容与事实依据后才能确认。"
        if placeholders:
            summary += f" 草稿包含 {len(placeholders)} 处占位提示，请用户补全。"
        return ToolResult.ok(summary, data).as_dict()

    return generate_material


__all__ = [
    "MATERIAL_TYPE_LABELS",
    "make_generate_material_tool",
]
