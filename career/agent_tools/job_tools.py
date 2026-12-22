"""求职业务的三个 Agent 工具：搜索、匹配、单岗位解释。

纪律（对应 ``docs/team/MODULE_CONTRACTS.md`` 契约六）：

1. 工具只做参数校验、可信对象读取、Service 调用、结果摘要与异常映射，
   **不重复实现业务逻辑**：搜索走 ``JobService``，硬条件判定走 ``MatchingService``，
   模型解释走 ``MatchExplanationService``。
2. 工具**不向模型抛异常**，一律用 ``ToolResult.status`` 表达。
3. 工具返回 ``ToolResult`` 的 dict 形式；``data`` 只放摘要，不放完整 JD、
   不放完整简历、不放任何模型可以改写后回灌的可信对象。
4. 涉及把画像发给外部模型（``explain_job_match``）时，授权只能来自应用层写入
   ``ToolSessionState.consent_for_external_model`` 的**用户实际操作**。
   模型自己编一个 ``consented=True`` 参数没有任何作用 —— 这些工具根本不接受
   这种参数。
"""
from typing import Callable

from langchain_core.tools import tool
from langchain.tools import ToolRuntime

from career.agent_tools.models import ToolReason, ToolResult, ToolStatus
from career.agent_tools.session_state import (
    DEFAULT_SESSION_STORE,
    ToolSessionState,
    ToolSessionStore,
    today,
)
from career.jobs.models import Job, JobQuery, JobSearchResult, JobSearchStatus, RecruitType
from career.jobs.service import SOURCE_LABELS, JobService
from career.matching.errors import MatchingConsentRequired, MatchingInputError
from career.matching.explanation_models import ExplanationStatus
from career.matching.explanation_service import MatchExplanationService
from career.matching.models import CriterionResult, JobMatch, MatchVerdict
from career.matching.service import MatchingService
from career.schemas import ConfirmedResume
from career.ui import valid_web_url

# 单次搜索每个来源的数量上限。JobQuery 允许到 100，但工具是给对话用的：
# 一次把 100 条岗位塞进上下文既烧 token，也会让模型无从取舍。
MAX_TOOL_LIMIT = 20
DEFAULT_TOOL_LIMIT = 10
# 摘要里每条岗位的字段长度上限，防止个别来源的异常长标题撑爆上下文。
MAX_TITLE_CHARS = 80
MAX_COMPANY_CHARS = 60
MAX_CRITERIA_ITEMS = 8
MAX_GAP_ITEMS = 8
MAX_PREFERENCE_ITEMS = 5

SEARCH_STATUS_LABELS = {
    JobSearchStatus.OK: "成功",
    JobSearchStatus.EMPTY: "无匹配岗位",
    JobSearchStatus.FAILED: "查询失败",
    JobSearchStatus.UNAVAILABLE: "当前不可用",
}

# 给模型与用户的中文展示标签；工具数据里的原始枚举（recruit_types / freshness / verdict）
# 保持不变，证据仍可逐字核对。
RECRUIT_TYPE_LABELS = {
    "intern": "实习",
    "campus": "校招",
    "social": "社招",
    "full_time": "全职",
    "part_time": "兼职",
    "other": "其他",
}
FRESHNESS_LABELS = {
    "recent": "近期仍在招聘",
    "stale": "招聘信息可能已过期",
    "not_seen": "最近一次采集未重现，可能已过期",
    "unknown": "时效未知",
}
JOB_STATUS_LABELS = {
    "listed": "来源仍登记",
    "closed": "来源已关闭",
    "expired": "来源已过期",
    "unknown": "来源未说明",
}

VERDICT_LABELS = {
    MatchVerdict.PASS: "通过",
    MatchVerdict.FAIL: "明确不符合",
    MatchVerdict.UNKNOWN: "信息不足，待核实",
}

EXPLANATION_STATUS_LABELS = {
    ExplanationStatus.OK: "分析完成",
    ExplanationStatus.NEEDS_REVIEW: "分析完成但有待核对项",
    ExplanationStatus.NOT_REQUESTED: "未进行分析",
    ExplanationStatus.FAILED: "分析失败",
}

# 应用层把会话 ID 写进 ``config.configurable`` 的这个键。它是运行上下文，
# 不是工具参数：模型没有机会改它，也就不能跨对话读取别人的岗位结果。
SESSION_CONFIG_KEY = "careerflow_session_id"


# --------------------------------------------------------------------------
# 摘要与参数处理：只做裁剪与转换，不涉及业务判定
# --------------------------------------------------------------------------


def _clip(text: object, limit: int) -> str:
    """把来源文本裁到固定长度，避免异常长字段撑爆上下文。"""
    value = "" if text is None else str(text)
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _runtime_session_id(runtime: ToolRuntime | None) -> str | None:
    """从运行时取应用层写入的会话 ID。"""
    config = getattr(runtime, "config", None) or {}
    configurable = config.get("configurable")
    if not isinstance(configurable, dict):
        return None
    session_id = configurable.get(SESSION_CONFIG_KEY)
    return session_id if isinstance(session_id, str) and session_id.strip() else None


def _require_session(
    runtime: ToolRuntime | None, store: ToolSessionStore, tool_name: str
) -> tuple[ToolSessionState | None, ToolResult | None]:
    """取当前对话的可信对象存储；缺失时给出明确的 unavailable。"""
    session_id = _runtime_session_id(runtime)
    if session_id is None:
        return None, ToolResult.unavailable(
            f"{tool_name} 无法确定当前对话，未执行任何操作。请在应用内重新发起本次请求。",
            reason=ToolReason.NO_SESSION_CONTEXT,
        )
    return store.for_session(session_id), None


def handoff_target_failure(state: ToolSessionState) -> ToolResult | None:
    """岗位探索交接的目标引用在执行前是否仍有效；失效时明确要求重新交接。"""
    target = state.handoff_target
    if target is None or state.handoff_target_is_current():
        return None
    return ToolResult.unavailable(
        "岗位探索交接的目标岗位快照已失效（岗位信息可能已更新）。未用旧快照执行本次分析，"
        "请回到岗位探索页重新搜索并重新交接该岗位后再试。",
        reason=ToolReason.HANDOFF_TARGET_INVALID,
        data={"job_identity": target.identity},
    )


def _confirmed_resume(
    state: ToolSessionState, tool_name: str
) -> tuple[ConfirmedResume | None, ToolResult | None]:
    """读取应用层保存的已确认画像。

    模型无法通过任何参数提供画像：``ConfirmedResume`` 只可能来自用户在本会话
    简历页面点击确认后写入的那一份。
    """
    resume = state.confirmed_resume
    if resume is None:
        return None, ToolResult.unavailable(
            f"{tool_name} 需要已确认的求职画像，但当前对话还没有。"
            "请先在简历管理页面完成结构化提取并确认画像，再重试。",
            reason=ToolReason.NO_CONFIRMED_RESUME,
        )
    if not isinstance(resume, ConfirmedResume):
        return None, ToolResult.unavailable(
            f"{tool_name} 读取到的画像类型不正确，已中止。请重新确认简历画像。",
            reason=ToolReason.NO_CONFIRMED_RESUME,
        )
    return resume, None


def _safe_url(url: str | None) -> str:
    """只返回通过现有校验的 HTTP(S) 链接，否则返回空字符串。

    复用 ``career.ui.valid_web_url``（页面展示用的是同一份判断），避免工具层
    另写一套 URL 规则。缺失、非法或非 HTTP(S) 一律留空，不猜测、不补全。
    """
    return url.strip() if valid_web_url(url) else ""


def _job_summary(job: Job) -> dict:
    """给模型看的岗位摘要：身份、名称、公司、城市、来源、状态与三类链接。

    不含 ``description`` / ``requirements``：完整 JD 不进模型上下文。
    需要正文时由用户在页面上查看，工具只提供身份与可核对的元数据。

    三种链接语义不同，**不互相顶替**：``source_url`` 是来源原始链接，
    ``detail_url`` 是平台详情页，``apply_url`` 只在来源明确给出投递入口时才有值。
    无法确认投递入口时留空字符串，不用详情页冒充。
    """
    return {
        "identity": job.identity,
        "title": _clip(job.title, MAX_TITLE_CHARS),
        "company": _clip(job.company, MAX_COMPANY_CHARS),
        "cities": list(job.cities),
        "source": job.source,
        "source_label": SOURCE_LABELS.get(job.source, job.source),
        "recruit_types": [item.value for item in job.recruit_types],
        "recruit_type_labels": [RECRUIT_TYPE_LABELS.get(item.value, item.value) for item in job.recruit_types],
        "status": job.status.value,
        "status_label": JOB_STATUS_LABELS.get(job.status.value, job.status.value),
        "freshness": job.freshness.value,
        "freshness_label": FRESHNESS_LABELS.get(job.freshness.value, job.freshness.value),
        "deadline": job.deadline.isoformat() if job.deadline else None,
        "degree_min": job.degree_min,
        "grad_year": job.grad_year,
        "source_url": _safe_url(job.source_url),
        "detail_url": _safe_url(job.detail_url),
        "apply_url": _safe_url(job.apply_url),
    }


def _source_summary(result: JobSearchResult) -> dict:
    """单个来源的查询状态。**每个来源都保留**，绝不把部分失败说成全部成功。"""
    return {
        "source": result.source,
        "source_label": SOURCE_LABELS.get(result.source, result.source),
        "status": result.status.value,
        "status_label": SEARCH_STATUS_LABELS[result.status],
        "job_count": len(result.jobs),
        "message": result.message,
    }


def _criteria_summary(criteria: list[CriterionResult]) -> list[dict]:
    return [
        {
            "kind": item.kind.value,
            "verdict": item.verdict.value,
            "verdict_label": VERDICT_LABELS[item.verdict],
            "requirement": item.requirement,
            "reason": item.reason,
        }
        for item in criteria[:MAX_CRITERIA_ITEMS]
    ]


def _match_summary(match: JobMatch) -> dict:
    """单个岗位的确定性判定摘要：硬条件、偏好差异、待核实信息。

    ``hard_pass=True`` 的含义是"未发现明确不符合的硬条件"，不是"完全匹配"。
    """
    return {
        "identity": match.job.identity,
        "title": _clip(match.job.title, MAX_TITLE_CHARS),
        "company": _clip(match.job.company, MAX_COMPANY_CHARS),
        "hard_pass": match.hard_pass,
        "hard_pass_note": (
            "未发现明确不符合的硬条件，不代表已确认满足全部招聘要求"
            if match.hard_pass
            else "存在明确不符合的硬条件"
        ),
        "criteria": _criteria_summary(match.criteria),
        "preference_mismatches": [
            {
                "kind": item.kind.value,
                "preference": item.preference,
                "actual": item.actual,
            }
            for item in match.preference_mismatches[:MAX_PREFERENCE_ITEMS]
        ],
        "gaps": list(match.gaps[:MAX_GAP_ITEMS]),
    }


def _explanation_summary(explanation) -> dict:
    """``JobMatchExplanation`` 的摘要。

    ``analysis`` 是**已经过证据校验的模型输出**，只在授权成立、状态为
    ok/needs_review 时才会存在；其余状态一律不带分析内容。
    """
    summary: dict = {
        "status": explanation.status.value,
        "status_label": EXPLANATION_STATUS_LABELS[explanation.status],
        "message": explanation.message,
        "issues": list(explanation.issues),
        "job_identity": explanation.job_identity,
        "as_of": explanation.as_of.isoformat(),
        "match": _match_summary(explanation.match),
    }
    analysis = explanation.analysis
    if analysis is not None:
        summary["analysis"] = {
            "summary": analysis.summary,
            "match_points": [
                {"kind": item.kind.value, "subject": item.subject, "claim": item.claim}
                for item in analysis.match_points
            ],
            "gaps": [
                {"kind": item.kind.value, "skill": item.skill, "note": item.note}
                for item in analysis.gaps
            ],
            "advice": [
                {"action": item.action, "rationale": item.rationale}
                for item in analysis.advice
            ],
        }
    return summary


def _parse_recruit_types(values: list[str] | None) -> list[RecruitType]:
    """把模型给的类型字符串转成枚举；无法识别的值直接报错，不静默丢弃。"""
    if values is None:
        return []
    if isinstance(values, str) or not isinstance(values, (list, tuple)):
        raise ValueError("recruit_types 必须是字符串列表")
    parsed: list[RecruitType] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("recruit_types 必须是字符串列表")
        try:
            parsed.append(RecruitType(value.strip()))
        except ValueError:
            allowed = "、".join(item.value for item in RecruitType)
            raise ValueError(f"无法识别的招聘类型「{value}」，可选值：{allowed}") from None
    return list(dict.fromkeys(parsed))


def _parse_cities(values: list[str] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str) or not isinstance(values, (list, tuple)):
        raise ValueError("cities 必须是字符串列表")
    cities: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("cities 必须是字符串列表")
        city = value.strip()
        if not city:
            raise ValueError("cities 不能包含空字符串；不限城市请省略该参数")
        if city not in cities:
            cities.append(city)
    return cities


def _parse_limit(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit 必须是整数")
    if value < 1:
        raise ValueError("limit 至少为 1")
    if value > MAX_TOOL_LIMIT:
        raise ValueError(f"limit 最多为 {MAX_TOOL_LIMIT}")
    return value


def _aggregate_status(results: dict[str, JobSearchResult]) -> ToolStatus:
    """把各来源状态合成工具状态，**保留部分失败**。

    - 至少一个来源 ok：``ok``（摘要里逐源列出其余来源的失败）
    - 全部 empty：``empty``
    - 全部 failed：``failed``
    - 其余（含全部 unavailable、或失败与不可用混合）：``unavailable``
    """
    statuses = {result.status for result in results.values()}
    if JobSearchStatus.OK in statuses:
        return ToolStatus.OK
    if statuses == {JobSearchStatus.EMPTY}:
        return ToolStatus.EMPTY
    if statuses == {JobSearchStatus.FAILED}:
        return ToolStatus.FAILED
    return ToolStatus.UNAVAILABLE


def _search_message(results: dict[str, JobSearchResult]) -> str:
    """拼出"哪些来源失败/不可用"的可读说明，绝不写成"全部成功"或"没有岗位"。"""
    problems = []
    for source, result in results.items():
        if result.status in (JobSearchStatus.FAILED, JobSearchStatus.UNAVAILABLE):
            label = SOURCE_LABELS.get(source, source)
            detail = result.message or SEARCH_STATUS_LABELS[result.status]
            problems.append(f"{label} {SEARCH_STATUS_LABELS[result.status]}：{detail}")
    return "；".join(problems)


def _source_failure_reason(results: dict[str, JobSearchResult]) -> ToolReason:
    statuses = {result.status for result in results.values()}
    if statuses == {JobSearchStatus.FAILED}:
        return ToolReason.ALL_SOURCES_FAILED
    return ToolReason.ALL_SOURCES_UNAVAILABLE


# --------------------------------------------------------------------------
# 工具工厂
# --------------------------------------------------------------------------


def make_search_jobs_tool(
    service: JobService,
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
):
    """绑定 ``JobService`` 的 ``search_jobs`` 工具。

    ``service`` 与 ``store`` 由工厂注入：工具内不 new 服务、不读配置，测试可以
    换成假服务与独立存储。
    """

    @tool
    def search_jobs(
        keyword: str | None = None,
        cities: list[str] | None = None,
        recruit_types: list[str] | None = None,
        limit: int = DEFAULT_TOOL_LIMIT,
        runtime: ToolRuntime = None,
    ) -> dict:
        """按关键词、城市与招聘类型查询岗位，默认同时查询两个数据源。

        只返回岗位身份、名称、公司、城市、来源与状态摘要，不返回完整 JD。
        每个数据源的查询状态都会单独列出：某个来源失败不代表其他来源没有岗位，
        也不代表整体没有岗位。查询到的岗位会被记住，之后可以用返回的 identity
        调用 match_jobs 或 explain_job_match。
        """
        state, failure = _require_session(runtime, store, "岗位搜索")
        if failure is not None:
            return failure.as_dict()

        try:
            parsed_limit = _parse_limit(limit)
            parsed_cities = _parse_cities(cities)
            parsed_types = _parse_recruit_types(recruit_types)
            parsed_keyword = None
            if keyword is not None:
                if not isinstance(keyword, str):
                    raise ValueError("keyword 必须是字符串")
                parsed_keyword = keyword.strip() or None
            query = JobQuery(
                keyword=parsed_keyword,
                cities=parsed_cities,
                recruit_types=parsed_types,
                limit=parsed_limit,
            )
        except ValueError as exc:
            return ToolResult.failed(
                f"岗位查询参数不合法：{exc}。本次没有调用任何数据源。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()

        try:
            response = service.search(query)
        except Exception as exc:
            return ToolResult.failed(
                f"岗位查询未能发起（{type(exc).__name__}）。本次没有得到任何岗位结果。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        results = response.results
        status = _aggregate_status(results)
        sources = [_source_summary(results[source]) for source in response.sources]
        # 只有成功来源的岗位才进入会话存储；失败来源没有任何岗位可存。
        preserved_before = state.handoff_snapshot_preserved
        remembered = state.remember_jobs(response.jobs) if response.jobs else []
        preserved_count = state.handoff_snapshot_preserved - preserved_before
        data = {
            "query": {
                "keyword": query.keyword,
                "cities": query.cities,
                "recruit_types": [item.value for item in query.recruit_types],
                "limit": query.limit,
                "sources": list(response.sources),
            },
            "sources": sources,
            "jobs": [_job_summary(job) for job in remembered],
            "job_count": len(remembered),
            "session_job_count": state.job_count,
            "dropped_job_count": state.dropped,
            "handoff_snapshot_preserved_count": preserved_count,
            "is_partial": any(
                item["status"] in (JobSearchStatus.FAILED.value, JobSearchStatus.UNAVAILABLE.value)
                for item in sources
            ),
        }
        problems = _search_message(results)

        if status is ToolStatus.OK:
            summary = (
                f"共查询 {len(sources)} 个来源，取得 {len(remembered)} 条岗位；"
                "岗位 identity 可直接用于 match_jobs 或 explain_job_match。"
            )
            if preserved_count:
                summary += (
                    " 已交接的目标岗位继续使用交接时的服务端可信快照，本次搜索没有覆盖它；"
                    "如需更新快照，请让用户回到岗位探索页重新交接。"
                )
            if data["is_partial"]:
                return ToolResult(
                    status=ToolStatus.OK,
                    summary="部分来源未返回结果。" + summary,
                    data={**data, "reason": ToolReason.PARTIAL_SOURCE_FAILURE.value},
                    message=problems,
                ).as_dict()
            return ToolResult.ok(summary, data).as_dict()

        if status is ToolStatus.EMPTY:
            return ToolResult.empty(
                f"共查询 {len(sources)} 个来源，均未返回匹配岗位；"
                "这是查询成功但没有结果，不是来源故障。",
                data={**data, "reason": ToolReason.NO_MATCHING_JOBS.value},
            ).as_dict()

        return ToolResult(
            status=status,
            summary=f"没有取得任何岗位：{problems}",
            data={**data, "reason": _source_failure_reason(results).value},
            message=problems,
        ).as_dict()

    return search_jobs


def make_match_jobs_tool(
    matching: MatchingService,
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
    as_of: Callable[[], "date"] = today,
):
    """绑定 ``MatchingService`` 的 ``match_jobs`` 工具。

    岗位身份只能来自程序维护的当前会话岗位结果：模型传的是 identity 字符串，
    工具自己从会话存储里取出真实 ``Job``。模型无法构造岗位对象，也无法指定
    使用哪份简历 —— 简历只来自应用层保存的已确认画像。

    **虽然本工具不调用模型，仍然要求授权。** 理由：它的返回会作为 ToolMessage
    进入下一轮模型上下文，而其中的 ``preference_mismatches`` 含有用户的意向城市
    与目标岗位。也就是说"确定性计算"与"个人数据外发"是两件事，后者需要授权。
    """

    @tool
    def match_jobs(job_identities: list[str] | None = None, runtime: ToolRuntime = None) -> dict:
        """对当前对话已查询到的岗位做硬条件筛选与偏好判定。

        参数是 search_jobs 返回的 identity 列表（形如 ``job_radar:12345``），
        不是岗位对象。如果本会话已从岗位探索页交接了目标岗位，可以省略
        job_identities，工具会直接使用服务端绑定的目标岗位及其可信快照（无需重新搜索）。
        只做确定性判定，不调用大模型，不返回完整 JD。
        hard_pass=True 只表示"未发现明确不符合的硬条件"，不代表完全匹配。
        需要用户已在界面上授权使用简历画像，否则返回 denied。
        """
        state, failure = _require_session(runtime, store, "岗位匹配")
        if failure is not None:
            return failure.as_dict()

        # 顺序：参数校验 → 有无画像 → 授权 → 目标有效性 → 读取并使用画像。
        # 前三步都不读画像内容，所以不会把画像信息带进未授权的返回值。
        target = state.handoff_target
        if job_identities is None:
            # 岗位探索交接：目标身份来自服务端可信上下文，不依赖模型理解提示词。
            if target is None:
                return ToolResult.failed(
                    "当前会话没有岗位探索交接的目标岗位；请传入 search_jobs 返回的岗位 identity 列表。",
                    reason=ToolReason.INVALID_ARGUMENT,
                ).as_dict()
            job_identities = [target.identity]
        if not isinstance(job_identities, (list, tuple)) or isinstance(job_identities, str):
            return ToolResult.failed(
                "job_identities 必须是岗位 identity 字符串列表。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()
        identities: list[str] = []
        for value in job_identities:
            if not isinstance(value, str) or not value.strip():
                return ToolResult.failed(
                    "job_identities 只能包含非空字符串。",
                    reason=ToolReason.INVALID_ARGUMENT,
                ).as_dict()
            identity = value.strip()
            if identity not in identities:
                identities.append(identity)
        if not identities:
            return ToolResult.failed(
                "job_identities 不能为空；请先调用 search_jobs 取得岗位 identity。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()

        resume, failure = _confirmed_resume(state, "岗位匹配")
        if failure is not None:
            return failure.as_dict()

        # 虽然本工具不调用模型，它的返回仍会进入下一轮模型上下文，
        # 其中 preference_mismatches 含用户意向城市与目标岗位，因此同样需要授权。
        if state.consent_for_external_model is not True:
            return ToolResult.denied(
                "尚未获得使用简历画像的授权，未执行岗位匹配，也未返回任何画像信息。"
                "请在对话页勾选授权后再试。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()

        if target is not None and target.identity in identities:
            target_failure = handoff_target_failure(state)
            if target_failure is not None:
                return target_failure.as_dict()

        # 逐个按身份取真实岗位。任何不存在的身份都明确报告，不做模糊匹配、
        # 不用同名岗位顶替，也不静默跳过。
        jobs: list[Job] = []
        missing: list[str] = []
        for identity in identities:
            job = state.job(identity)
            if job is None:
                missing.append(identity)
            else:
                jobs.append(job)

        if not jobs:
            return ToolResult.unavailable(
                "这些岗位 identity 不在当前对话的查询结果里，未做任何匹配。"
                "请先调用 search_jobs 取得真实岗位，再使用它返回的 identity。",
                reason=ToolReason.JOB_NOT_FOUND,
                data={"missing_identities": missing},
            ).as_dict()

        reference_day = as_of()
        try:
            batch = matching.match(resume, jobs, as_of=reference_day)
        except Exception as exc:
            return ToolResult.failed(
                f"岗位匹配未能完成（{type(exc).__name__}）。未产生任何匹配结论。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        matches = [_match_summary(match) for match in batch.matches]
        failed_count = sum(1 for item in matches if not item["hard_pass"])
        passed_count = len(matches) - failed_count
        data = {
            "resume_confirmed_at": batch.resume_confirmed_at.isoformat(),
            "as_of": reference_day.isoformat(),
            "matches": matches,
            "matched_count": len(matches),
            "hard_pass_count": passed_count,
            "hard_fail_count": failed_count,
            "missing_identities": missing,
            "requested_count": len(identities),
        }

        summary = (
            f"已对 {len(matches)} 个岗位完成确定性匹配："
            f"{passed_count} 个未发现明确不符合的硬条件，"
            f"{failed_count} 个存在明确不符合的硬条件。"
            "该结论不含模型判断，也不代表完全匹配。"
        )
        message = ""
        if missing:
            summary = f"有 {len(missing)} 个岗位 identity 不在当前对话结果中，已跳过。" + summary
            message = "未找到的 identity：" + "、".join(missing)
            data["reason"] = ToolReason.JOB_NOT_FOUND.value
        return ToolResult(
            status=ToolStatus.OK, summary=summary, data=data, message=message
        ).as_dict()

    return match_jobs


def make_explain_job_match_tool(
    explanation: MatchExplanationService,
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
    as_of: Callable[[], "date"] = today,
):
    """绑定 ``MatchExplanationService`` 的 ``explain_job_match`` 工具。

    授权门有两层：``MatchExplanationService`` 自己会在 ``get_chat_model()`` 之前
    检查 ``consented``；工具这里做的是"把应用层的用户授权翻译成服务参数"——
    **模型无法提供 consented 参数**，这个工具没有这样的入参。
    """

    @tool
    def explain_job_match(job_identity: str | None = None, runtime: ToolRuntime = None) -> dict:
        """对当前对话中的一个岗位做 AI 匹配解释与技能差距分析。

        参数是 search_jobs 返回的单个 identity。如果本会话已从岗位探索页交接了
        目标岗位，可以省略 job_identity，工具会直接使用服务端绑定的目标岗位
        及其可信快照（无需重新搜索）。会把简历画像与岗位内容发送给外部模型，
        因此必须先由用户在界面上明确授权；未授权时返回 denied 且不调用模型、
        不返回画像信息。存在明确不符合的硬条件时默认不分析。
        """
        state, failure = _require_session(runtime, store, "AI 匹配解释")
        if failure is not None:
            return failure.as_dict()

        # 顺序：参数校验 → 有无画像 → 授权 → 目标有效性 → 读取并使用画像。
        # 前三步都不读画像内容，因此未授权时返回值里没有任何画像信息。
        if job_identity is None:
            target = state.handoff_target
            if target is None:
                return ToolResult.failed(
                    "job_identity 必须是非空字符串，来自 search_jobs 的返回结果。",
                    reason=ToolReason.INVALID_ARGUMENT,
                ).as_dict()
            identity = target.identity
        else:
            if not isinstance(job_identity, str) or not job_identity.strip():
                return ToolResult.failed(
                    "job_identity 必须是非空字符串，来自 search_jobs 的返回结果。",
                    reason=ToolReason.INVALID_ARGUMENT,
                ).as_dict()
            identity = job_identity.strip()

        resume, failure = _confirmed_resume(state, "AI 匹配解释")
        if failure is not None:
            return failure.as_dict()

        # 授权只认应用层写入的状态。模型给的任何"同意"都不算数 ——
        # 这个工具根本没有 consented 参数。
        if state.consent_for_external_model is not True:
            return ToolResult.denied(
                "尚未获得把简历画像与岗位数据发送给外部模型的授权，未调用模型，"
                "也未返回任何画像信息。请在对话页勾选授权后再试。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()

        if state.handoff_target is not None and identity == state.handoff_target.identity:
            target_failure = handoff_target_failure(state)
            if target_failure is not None:
                return target_failure.as_dict()

        job = state.job(identity)
        if job is None:
            return ToolResult.unavailable(
                f"岗位 {identity} 不在当前对话的查询结果里，未调用任何模型。"
                "请先调用 search_jobs 取得真实岗位。",
                reason=ToolReason.JOB_NOT_FOUND,
                data={"job_identity": identity},
            ).as_dict()

        try:
            result = explanation.explain(resume, job, as_of=as_of(), consented=True)
        except MatchingConsentRequired:
            # 服务层自己又拦了一次：说明两层之间授权不一致，如实报告。
            return ToolResult.denied(
                "服务层未确认授权，未调用模型。请在对话页重新确认授权。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()
        except MatchingInputError as exc:
            return ToolResult.unavailable(
                f"AI 匹配解释的输入不满足要求，未调用模型：{exc}",
                reason=ToolReason.NO_CONFIRMED_RESUME,
            ).as_dict()
        except Exception as exc:
            return ToolResult.failed(
                f"AI 匹配解释未能完成（{type(exc).__name__}）。确定性匹配结果未受影响。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        data = _explanation_summary(result)
        status_label = EXPLANATION_STATUS_LABELS[result.status]

        if result.status is ExplanationStatus.FAILED:
            detail = "；".join(result.issues[:3]) if result.issues else result.message
            return ToolResult.failed(
                f"AI 匹配解释未展示结论：{detail}。"
                "这是事实依据校验的正常拦截，未伪造解释；确定性规则匹配结果未改变。",
                reason=ToolReason.EXPLANATION_FAILED,
                data=data,
            ).as_dict()
        if result.status is ExplanationStatus.NOT_REQUESTED:
            return ToolResult.empty(
                f"该岗位未进行 AI 分析：{result.message}",
                data={**data, "reason": ToolReason.EXPLANATION_NOT_REQUESTED.value},
                message=result.message,
            ).as_dict()

        return ToolResult(
            status=ToolStatus.OK,
            summary=(
                f"已完成该岗位的 AI 匹配解释（{status_label}）。"
                "解释不改变硬条件判定，也不代表完全匹配，请核对证据与待核实项。"
            ),
            data=data,
            message=result.message,
        ).as_dict()

    return explain_job_match


__all__ = [
    "DEFAULT_TOOL_LIMIT",
    "MAX_TOOL_LIMIT",
    "SESSION_CONFIG_KEY",
    "make_explain_job_match_tool",
    "make_match_jobs_tool",
    "make_search_jobs_tool",
]
