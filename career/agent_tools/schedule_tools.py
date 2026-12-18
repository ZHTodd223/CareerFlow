"""B3 日程服务的两个只读 Agent 工具：冲突检查与空闲查询。

边界（沿用 L3-A 纪律）：

1. 工具只做参数解析/校验、日程数据授权检查、``ScheduleService`` 调用与结果摘要；
   不重新实现时间计算、冲突检测或空闲区间算法。
2. 只有显式注入的真实 ``ScheduleService`` 才会被使用；没有注入时返回
   ``unavailable``，绝不在工具内部创建空仓储把"没有日程数据"冒充用户日程。
3. 工具不接受任何日程对象、仓储或 ``consented`` 参数：日程数据授权只看
   ``ToolSessionState.schedule_consent_for_external_model``（应用层写入），
   且与简历画像授权相互独立。未授权时不调用服务、不返回任何日程信息。
4. 不向模型抛异常，统一返回 ``ToolResult.as_dict()``；输出只保留完成当前
   查询所需的最小事实（时间、类型、ID、秒数），不返回标题/备注等完整日程。

**两个工具语义不同，不能互相替代**：

- ``check_schedule_conflicts``：检查指定窗口相关的**已有日程之间**是否存在重叠或缓冲冲突；
  "未发现冲突"只表示已有日程之间没有这类冲突，**不代表该窗口空闲或可以安排面试**。
- ``find_free_slots``：扣除全部日程及缓冲后返回**实际可用的空闲区间**；判断某个时段
  能否安排面试、寻找可用空档必须依据它返回的结果。
"""
from datetime import datetime, timezone

from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.models import ToolReason, ToolResult
from career.agent_tools.session_state import DEFAULT_SESSION_STORE, ToolSessionStore
from career.schedule.models import ConflictKind, ConflictResult, FreeSlot, ScheduleValidationError, TimeRange
from career.schedule.service import ScheduleService

DEFAULT_SLOT_DURATION_MINUTES = 30
DEFAULT_FREE_SLOT_LIMIT = 10
MAX_FREE_SLOT_LIMIT = 20
MAX_CONFLICT_RESULTS = 20


# --------------------------------------------------------------------------
# 参数与授权辅助：只做转换和检查，不做时间业务计算
# --------------------------------------------------------------------------


def _runtime_session_id(runtime: ToolRuntime | None) -> str | None:
    """从框架运行上下文取应用层写入的会话 ID（不是模型参数）。"""
    config = getattr(runtime, "config", None) or {}
    configurable = config.get("configurable")
    if not isinstance(configurable, dict):
        return None
    session_id = configurable.get(SESSION_CONFIG_KEY)
    return session_id if isinstance(session_id, str) and session_id.strip() else None


def _require_session(runtime, store: ToolSessionStore, tool_name: str):
    """取当前对话的可信状态；缺少会话上下文时返回 unavailable。"""
    session_id = _runtime_session_id(runtime)
    if session_id is None:
        return None, ToolResult.unavailable(
            f"{tool_name} 无法确定当前对话，未执行任何查询。请在应用内重新发起本次请求。",
            reason=ToolReason.NO_SESSION_CONTEXT,
        )
    return store.for_session(session_id), None


def _parse_datetime(value: object, name: str) -> datetime:
    """解析带时区的 ISO 8601 字符串；不猜测本地时区，不截断精度。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 必须是非空 ISO 8601 时间字符串")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(
            f"{name} 不是合法的 ISO 8601 时间；请使用带时区偏移的格式，例如 2026-12-16T14:00:00+08:00"
        ) from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} 必须包含时区偏移（例如 +08:00 或 Z），不做本地时区猜测")
    if parsed.microsecond != 0:
        raise ValueError(f"{name} 只支持整秒精度，不接受微秒")
    if not 1900 <= parsed.year <= 2200:
        raise ValueError(f"{name} 必须在 1900–2200 年范围内")
    return parsed


def _parse_window(window_start: object, window_end: object) -> TimeRange:
    """解析并校验时间范围 [start, end)，时区语义与 B3 一致。"""
    start = _parse_datetime(window_start, "window_start")
    end = _parse_datetime(window_end, "window_end")
    if start.astimezone(timezone.utc) >= end.astimezone(timezone.utc):
        raise ValueError("window_start 必须早于 window_end（按真实时刻比较）")
    return TimeRange(start=start, end=end)


def _require_int(name: str, value: object, *, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数")
    if value < minimum:
        raise ValueError(f"{name} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} 最多为 {maximum}")
    return value


def _window_summary(window: TimeRange) -> dict:
    return {"start": window.start.isoformat(), "end": window.end.isoformat()}


def _conflict_summary(conflict: ConflictResult) -> dict:
    """只输出当前冲突的最小事实，不附带标题/备注等完整日程内容。"""
    result: dict = {
        "kind": conflict.kind.value,
        "first_item_id": conflict.first_item_id,
        "second_item_id": conflict.second_item_id,
    }
    if conflict.kind is ConflictKind.OVERLAP:
        result.update(
            {
                "overlap_start": conflict.overlap_start.isoformat() if conflict.overlap_start else None,
                "overlap_end": conflict.overlap_end.isoformat() if conflict.overlap_end else None,
                "overlap_seconds": conflict.overlap_seconds,
            }
        )
    else:
        result.update(
            {
                "gap_start": conflict.gap_start.isoformat() if conflict.gap_start else None,
                "gap_end": conflict.gap_end.isoformat() if conflict.gap_end else None,
                "gap_seconds": conflict.gap_seconds,
                "required_buffer_seconds": conflict.required_buffer_seconds,
                "buffer_shortfall_seconds": conflict.buffer_shortfall_seconds,
            }
        )
    return result


def _slot_summary(slot: FreeSlot) -> dict:
    return {
        "start": slot.start.isoformat(),
        "end": slot.end.isoformat(),
        "duration_seconds": slot.duration_seconds,
    }


# --------------------------------------------------------------------------
# 工具工厂
# --------------------------------------------------------------------------


def make_check_schedule_conflicts_tool(
    service: ScheduleService | None = None,
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
):
    """绑定注入的 ``ScheduleService``，生成只读冲突检查工具。

    ``service=None`` 时工具仍可组装，但调用返回 ``unavailable``：当前对话
    尚未接入真实日程数据源，而不是"用户日程为空"。
    """

    @tool
    def check_schedule_conflicts(
        window_start: str,
        window_end: str,
        buffer_minutes: int = 0,
        runtime: ToolRuntime = None,
    ) -> dict:
        """只读检查指定时间窗口相关的已有日程之间是否存在重叠或缓冲冲突。

        本工具只回答"已有日程之间有没有冲突"：未发现冲突只表示已有日程之间没有
        这类冲突，不代表该窗口空闲，也不代表可以安排面试或新日程。需要判断某时段
        能否安排面试、寻找可用时间时，请使用 find_free_slots 并依据它返回的实际
        空闲区间判断，不要凭本工具的无冲突结果下结论。

        window_start / window_end 必须是带时区偏移的 ISO 8601 时间字符串
        （如 2026-12-16T09:00:00+08:00），区间左闭右开；buffer_minutes 是要求
        日程前后预留的缓冲分钟数（非负整数）。需要用户已在应用内授权使用日程数据，
        否则返回 denied 且不读取日程。仅返回冲突类型、相关记录 ID、时间与秒级事实，
        不返回标题、备注等完整日程内容，也不创建或修改任何日程。
        """
        state, failure = _require_session(runtime, store, "日程冲突检查")
        if failure is not None:
            return failure.as_dict()
        try:
            window = _parse_window(window_start, window_end)
            buffer = _require_int("buffer_minutes", buffer_minutes, minimum=0)
        except ValueError as exc:
            return ToolResult.failed(
                f"日程冲突检查参数不合法：{exc}。未读取任何日程。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()
        if service is None:
            return ToolResult.unavailable(
                "日程冲突检查不可用：当前对话尚未接入日程数据源，未读取任何日程。",
                reason=ToolReason.SCHEDULE_SERVICE_UNAVAILABLE,
            ).as_dict()
        if state.schedule_consent_for_external_model is not True:
            return ToolResult.denied(
                "尚未获得使用日程数据的授权，未读取日程，也未执行冲突检查。"
                "请在应用内开启日程数据授权后再试。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()

        try:
            result = service.check_conflicts(window, buffer_minutes=buffer)
        except ScheduleValidationError as exc:
            return ToolResult.failed(
                f"日程冲突检查参数不符合日程时间规则：{exc}。未返回任何日程结果。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()
        except Exception as exc:
            return ToolResult.failed(
                f"日程冲突检查未能完成（{type(exc).__name__}）。未取得任何日程结果。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        conflicts = list(result.conflicts)
        returned = [_conflict_summary(item) for item in conflicts[:MAX_CONFLICT_RESULTS]]
        data = {
            "window": _window_summary(window),
            "buffer_minutes": buffer,
            "has_conflict": result.has_conflict,
            "conflict_count": len(conflicts),
            "returned_conflict_count": len(returned),
            "truncated": len(conflicts) > len(returned),
            "conflicts": returned,
            "checked_at": result.checked_at.isoformat(),
        }
        if not result.has_conflict:
            return ToolResult.empty(
                f"检查 {window.start.isoformat()} 至 {window.end.isoformat()}"
                f"（缓冲 {buffer} 分钟）：未发现已有日程之间的冲突。"
                "这不代表该窗口空闲或可以安排面试；如需判断可用时间，请使用 find_free_slots。",
                data=data,
            ).as_dict()

        overlap_count = sum(1 for item in conflicts if item.kind is ConflictKind.OVERLAP)
        buffer_count = len(conflicts) - overlap_count
        summary = (
            f"检查 {window.start.isoformat()} 至 {window.end.isoformat()}"
            f"（缓冲 {buffer} 分钟）：发现 {len(conflicts)} 处已有日程之间的冲突"
            f"（{overlap_count} 处重叠，{buffer_count} 处缓冲不足）。"
        )
        return ToolResult.ok(summary, data).as_dict()

    return check_schedule_conflicts


def make_find_free_slots_tool(
    service: ScheduleService | None = None,
    *,
    store: ToolSessionStore = DEFAULT_SESSION_STORE,
):
    """绑定注入的 ``ScheduleService``，生成只读空闲时段查询工具。

    ``service=None`` 时工具仍可组装，但调用返回 ``unavailable``；不在工具里
    创建空仓储冒充用户真实日程。
    """

    @tool
    def find_free_slots(
        window_start: str,
        window_end: str,
        duration_minutes: int = DEFAULT_SLOT_DURATION_MINUTES,
        buffer_minutes: int = 0,
        limit: int = DEFAULT_FREE_SLOT_LIMIT,
        runtime: ToolRuntime = None,
    ) -> dict:
        """只读查询指定时间窗口内实际可用的空闲时段（已扣除全部日程与缓冲）。

        判断"某段时间能不能安排面试/我什么时候有空"应使用本工具，并依据返回的
        slots 实际区间判断：只有完整空闲区间覆盖所需时长时该时段才可安排；slots
        为空表示没有实际可用时段。不要仅凭 check_schedule_conflicts 的无冲突结果
        推断可以安排。

        window_start / window_end 必须是带时区偏移的 ISO 8601 时间字符串，区间
        左闭右开；duration_minutes 是目标时长（整数分钟，至少 1）；buffer_minutes
        是要求每条日程前后预留的缓冲分钟数（非负整数）；limit 是最多返回的条数
        （1–20，默认 10）。需要用户已在应用内授权使用日程数据，否则返回 denied
        且不读取日程。返回的是完整空闲区间及其实际秒数，不按目标时长裁剪，也不
        创建、移动或删除任何日程。
        """
        state, failure = _require_session(runtime, store, "空闲时段查询")
        if failure is not None:
            return failure.as_dict()
        try:
            window = _parse_window(window_start, window_end)
            duration = _require_int("duration_minutes", duration_minutes, minimum=1)
            buffer = _require_int("buffer_minutes", buffer_minutes, minimum=0)
            parsed_limit = _require_int(
                "limit", limit, minimum=1, maximum=MAX_FREE_SLOT_LIMIT
            )
        except ValueError as exc:
            return ToolResult.failed(
                f"空闲时段查询参数不合法：{exc}。未读取任何日程。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()
        if service is None:
            return ToolResult.unavailable(
                "空闲时段查询不可用：当前对话尚未接入日程数据源，未读取任何日程。",
                reason=ToolReason.SCHEDULE_SERVICE_UNAVAILABLE,
            ).as_dict()
        if state.schedule_consent_for_external_model is not True:
            return ToolResult.denied(
                "尚未获得使用日程数据的授权，未读取日程，也未执行空闲查询。"
                "请在应用内开启日程数据授权后再试。",
                reason=ToolReason.CONSENT_REQUIRED,
            ).as_dict()

        try:
            slots = service.find_free(
                window, min_minutes=duration, buffer_minutes=buffer
            )
        except ScheduleValidationError as exc:
            return ToolResult.failed(
                f"空闲时段查询参数不符合日程时间规则：{exc}。未返回任何日程结果。",
                reason=ToolReason.INVALID_ARGUMENT,
            ).as_dict()
        except Exception as exc:
            return ToolResult.failed(
                f"空闲时段查询未能完成（{type(exc).__name__}）。未取得任何日程结果。",
                reason=ToolReason.SERVICE_ERROR,
            ).as_dict()

        total = len(slots)
        shown = list(slots[:parsed_limit])
        data = {
            "window": _window_summary(window),
            "duration_minutes": duration,
            "buffer_minutes": buffer,
            "limit": parsed_limit,
            "slot_count": total,
            "returned_count": len(shown),
            "truncated": total > len(shown),
            "slots": [_slot_summary(slot) for slot in shown],
        }
        if total == 0:
            return ToolResult.empty(
                f"在 {window.start.isoformat()} 至 {window.end.isoformat()} 内，"
                f"扣除全部日程与缓冲后没有满足至少 {duration} 分钟且缓冲 {buffer} 分钟的"
                "实际可用空闲时段。",
                data=data,
            ).as_dict()

        summary = (
            f"在 {window.start.isoformat()} 至 {window.end.isoformat()} 内"
            f"找到 {total} 个实际可用的空闲时段（至少 {duration} 分钟、缓冲 {buffer} 分钟），"
            f"返回前 {len(shown)} 个；duration_seconds 是完整空闲区间的实际秒数，未按目标时长裁剪。"
        )
        return ToolResult.ok(summary, data).as_dict()

    return find_free_slots


__all__ = [
    "DEFAULT_FREE_SLOT_LIMIT",
    "DEFAULT_SLOT_DURATION_MINUTES",
    "MAX_CONFLICT_RESULTS",
    "MAX_FREE_SLOT_LIMIT",
    "make_check_schedule_conflicts_tool",
    "make_find_free_slots_tool",
]
