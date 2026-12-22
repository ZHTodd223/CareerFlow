"""只记录执行信息，避免将用户正文、工具参数和返回值写入日志。"""
import json
import logging
from time import monotonic

from langchain.agents.middleware import before_model, wrap_tool_call

from career.assistant.guard import check_current_guard

log = logging.getLogger("careerflow")


@before_model
def log_before_model(state, runtime):
    """每次请求模型前记录消息数，包括工具循环中的再次请求。

    state 保存当前图状态，runtime 提供运行上下文。这里没有修改状态，
    因而返回 None，让框架继续正常执行。
    """
    messages = state["messages"]
    message_count = len(messages)
    # FastAPI 助手在单次运行上下文里设置守卫；不在该上下文时为空操作。
    check_current_guard()
    log.info("模型输入消息数=%d", message_count)
    return None


@wrap_tool_call
def monitor_tool(request, handler):
    """围绕一次工具执行记录耗时，并原样返回结果或传播异常。

    request 包含工具名和参数，handler 是框架提供的实际执行函数。
    monotonic 不受系统时间校准影响，适合计算耗时。
    """
    start = monotonic()
    status = "error"
    try:
        # 停止/撤销请求在真正开始下一次工具调用前生效，而不是只在界面隐藏结果。
        check_current_guard()
        result = handler(request)
        check_current_guard()
        # 框架的结果对象可能带有业务状态；没有时按成功处理。
        status = getattr(result, "status", "success")
        content = getattr(result, "content", None)
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict) and isinstance(parsed.get("status"), str):
                    status = parsed["status"]
            except Exception:
                pass
        return result
    finally:
        # 成功或抛异常都会走到这里，便于定位失败发生在哪个工具。
        tool_call = request.tool_call
        tool_name = tool_call["name"]
        elapsed_seconds = monotonic() - start
        log.info("工具=%s 状态=%s 耗时=%.2fs", tool_name, status, elapsed_seconds)
