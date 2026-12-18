"""最小定时轮询外壳：按间隔重复调用 sync_once，不保存第二套进度状态。"""
from collections.abc import Callable
import time

from career.mail.models import MailFetchStatus, MailSyncResult


def _is_auth_failure(result: MailSyncResult) -> bool:
    return (
        result.status is MailFetchStatus.FAILED
        and "授权码无效" in result.message
    )


def run_poll_loop(
    sync_once: Callable[[], MailSyncResult],
    interval_seconds: int,
    *,
    max_cycles: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_result: Callable[[MailSyncResult], None] | None = None,
) -> int:
    """立即同步一次，之后等待 interval_seconds 再同步，返回执行轮数。

    认证失败立即停止后续轮询，避免反复失败尝试；网络/入库失败只体现在该轮
    MailSyncResult，下一轮重新从已提交游标继续。进程重启后重新运行入口即可。
    """
    if (
        isinstance(interval_seconds, bool)
        or not isinstance(interval_seconds, int)
        or interval_seconds < 1
    ):
        raise ValueError("interval_seconds 必须是正整数")
    if max_cycles is not None and (
        isinstance(max_cycles, bool)
        or not isinstance(max_cycles, int)
        or max_cycles < 1
    ):
        raise ValueError("max_cycles 必须是正整数或 None")

    completed = 0
    while max_cycles is None or completed < max_cycles:
        result = sync_once()
        completed += 1
        if on_result is not None:
            on_result(result)
        if _is_auth_failure(result):
            break
        if max_cycles is not None and completed >= max_cycles:
            break
        sleep(interval_seconds)
    return completed
