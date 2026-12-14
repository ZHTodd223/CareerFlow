"""只记录执行信息，避免将用户正文、工具参数和返回值写入日志。"""
import logging
from time import monotonic

from langchain.agents.middleware import before_model, wrap_tool_call

log = logging.getLogger("careerflow")


@before_model
def log_before_model(state, runtime):
    log.info("模型输入消息数=%d", len(state["messages"]))


@wrap_tool_call
def monitor_tool(request, handler):
    start = monotonic()
    status = "error"
    try:
        result = handler(request)
        status = getattr(result, "status", "success")
        return result
    finally:
        log.info("工具=%s 状态=%s 耗时=%.2fs", request.tool_call["name"],
                 status, monotonic() - start)
