"""只记录执行信息，避免将用户正文、工具参数和返回值写入日志。"""
import logging
from time import monotonic

from langchain.agents.middleware import before_model, wrap_tool_call

log = logging.getLogger("careerflow")


@before_model
def log_before_model(state, runtime):
    """每次请求模型前记录消息数，包括工具循环中的再次请求。

    state 保存当前图状态，runtime 提供运行上下文。这里没有修改状态，
    因而隐式返回 None，让框架继续正常执行。
    """
    log.info("模型输入消息数=%d", len(state["messages"]))


@wrap_tool_call
def monitor_tool(request, handler):
    """围绕一次工具执行记录耗时，并原样返回结果或传播异常。

    request 包含工具名和参数，handler 是框架提供的实际执行函数。
    monotonic 不受系统时间校准影响，适合计算耗时。
    """
    start = monotonic()
    status = "error"
    try:
        result = handler(request)
        status = getattr(result, "status", "success")
        return result
    finally:
        # 成功或抛异常都会走到这里，便于定位失败发生在哪个工具。
        log.info("工具=%s 状态=%s 耗时=%.2fs", request.tool_call["name"],
                 status, monotonic() - start)
