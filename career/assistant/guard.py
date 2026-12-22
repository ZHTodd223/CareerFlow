"""单次 Agent 运行的中止与授权变化守卫。

Agent 的同步工具循环跑在独立线程里；ContextVar 让现有 middleware 在每次模型/工具
边界检查同一个运行守卫。守卫只负责“不再开始下一步”，不能撤回已经发送给模型的数据，
也不能撤销已经完成的业务操作。"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Event
from typing import Callable, Iterator


class AssistantRunStopped(Exception):
    """本次生成在模型或工具边界被主动停止。"""

    def __init__(self, reason: str = "cancelled"):
        super().__init__(reason)
        self.reason = reason


@dataclass
class RunGuard:
    """运行中的线程安全停止标记与可选授权快照检查。"""

    cancel_event: Event
    authorization_changed: Callable[[], bool] | None = None

    def check(self) -> None:
        if self.cancel_event.is_set():
            raise AssistantRunStopped("cancelled")
        if self.authorization_changed is not None and self.authorization_changed():
            raise AssistantRunStopped("authorization_changed")


_CURRENT_GUARD: ContextVar[RunGuard | None] = ContextVar("careerflow_assistant_guard", default=None)


@contextmanager
def use_run_guard(guard: RunGuard) -> Iterator[None]:
    token = _CURRENT_GUARD.set(guard)
    try:
        yield
    finally:
        _CURRENT_GUARD.reset(token)


def check_current_guard() -> None:
    """供现有 middleware 调用；不在助手运行中时是空操作。"""
    guard = _CURRENT_GUARD.get()
    if guard is not None:
        guard.check()


__all__ = [
    "AssistantRunStopped",
    "RunGuard",
    "check_current_guard",
    "use_run_guard",
]