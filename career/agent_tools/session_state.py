"""会话内可信业务对象的保存点。

模型只能读到工具返回的**摘要**，不能拿到完整的 ``Job`` 或 ``ConfirmedResume``，
更不能把它们回灌成工具参数。因此真实对象必须由应用层保存在这里，工具按
``job_identity``（``source:source_job_id``）取用。

隔离与生命周期：

- 每个 ``ToolSessionState`` 只属于一个对话（``session_id``）。不同对话的岗位结果
  互不可见，不会出现"A 对话搜到的岗位在 B 对话被匹配"。
- 只保存在进程内存里，不落盘、不进数据库；进程重启即丢失，这是刻意的：
  岗位快照有时效性，旧快照重新上电后继续用于匹配会产生过时结论。
- 岗位数量有上限（``MAX_SESSION_JOBS``）。超出时丢弃最早写入的岗位，而不是
  静默截断新结果，并在 ``dropped`` 计数里留痕，便于工具如实报告。
- ``ConfirmedResume`` 由应用层在用户确认后写入；工具只读取，不写入。
"""

from collections import OrderedDict
from datetime import date

from career.jobs.models import Job
from career.schemas import ConfirmedResume

# 单对话保留的岗位上限。一个对话里的匹配/解释都只针对最近查到的岗位，
# 再多的岗位既用不上，也会让内存与摘要体积失控。
MAX_SESSION_JOBS = 50


class ToolSessionState:
    """一个对话的岗位结果与授权快照。

    ``consent_for_external_model`` 只能由应用层（Streamlit 聊天入口）在用户
    显式勾选后写入，工具与模型都无法修改它。
    """

    def __init__(self, session_id: str):
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("会话 ID 不能为空")
        self.session_id = session_id
        # 插入顺序即最近一次查询结果的顺序，超出上限时先丢最早的。
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self.dropped = 0
        self.confirmed_resume: ConfirmedResume | None = None
        self.consent_for_external_model = False

    # ---- 岗位 ----------------------------------------------------------

    def remember_jobs(self, jobs: list[Job]) -> list[Job]:
        """保存本次查询到的真实岗位，返回实际保存的那些。

        同一 ``identity`` 再次出现时用新结果覆盖旧快照并移到末尾：来源可能更新了
        岗位正文，旧快照继续参与匹配会得到过期结论。
        """
        saved: list[Job] = []
        for job in jobs:
            if not isinstance(job, Job):
                raise ValueError("只能保存统一岗位模型 Job")
            identity = job.identity
            if identity in self._jobs:
                del self._jobs[identity]
            self._jobs[identity] = job.model_copy(deep=True)
            saved.append(job)
        while len(self._jobs) > MAX_SESSION_JOBS:
            self._jobs.popitem(last=False)
            self.dropped += 1
        return saved

    def job(self, identity: str) -> Job | None:
        """按身份取岗位深拷贝；不存在返回 ``None``，不猜测、不模糊匹配。"""
        job = self._jobs.get(identity) if isinstance(identity, str) else None
        return job.model_copy(deep=True) if job is not None else None

    def jobs(self) -> list[Job]:
        """当前对话保存的全部岗位深拷贝，按保存顺序。"""
        return [job.model_copy(deep=True) for job in self._jobs.values()]

    @property
    def job_count(self) -> int:
        return len(self._jobs)

    def clear_jobs(self) -> None:
        self._jobs.clear()


class ToolSessionStore:
    """按对话 ID 分发 ``ToolSessionState``。

    进程内单例即可：本机单用户、单进程，没有并发写入需求；不引入数据库或缓存。
    """

    def __init__(self) -> None:
        self._states: dict[str, ToolSessionState] = {}

    def for_session(self, session_id: str) -> ToolSessionState:
        state = self._states.get(session_id)
        if state is None:
            state = ToolSessionState(session_id)
            self._states[session_id] = state
        return state

    def discard(self, session_id: str) -> None:
        """删除一个对话的状态；用于测试与"新建对话"清理。"""
        self._states.pop(session_id, None)

    def session_ids(self) -> list[str]:
        return list(self._states)

    def clear(self) -> None:
        self._states.clear()


# 进程级默认实例。工具工厂可以注入自己的 store（测试用），不强制走这个单例。
DEFAULT_SESSION_STORE = ToolSessionStore()


def today() -> date:
    """匹配与解释需要的参照日。

    单独抽成函数，测试可以替换它，避免跨日导致断言不稳定。
    """
    return date.today()
