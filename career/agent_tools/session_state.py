"""会话内可信业务对象的保存点。

模型只能读到工具返回的**摘要**，不能拿到完整的 ``Job`` 或 ``ConfirmedResume``，
更不能把它们回灌成工具参数。因此真实对象必须由应用层保存在这里，工具按
``job_identity``（``source:source_job_id``）取用。

隔离与生命周期：

- 每个 ``ToolSessionState`` 只属于一个对话（``session_id``）。不同对话的岗位结果
  与授权互不可见，不会出现"A 对话搜到的岗位在 B 对话被匹配"或"A 对话的授权
  在 B 对话生效"。
- 只保存在进程内存里，不落盘、不进数据库；进程重启即丢失，这是刻意的：
  岗位快照有时效性，旧快照重新上电后继续用于匹配会产生过时结论。
- 岗位数量有上限（``MAX_SESSION_JOBS``）。超出时丢弃最早写入的岗位，而不是
  静默截断新结果，并在 ``dropped`` 计数里留痕，便于工具如实报告。
- ``ConfirmedResume`` 由应用层在用户确认后写入；工具只读取，不写入。

**授权绑定当前对话与当前简历版本**：授权记录的是"哪一份已确认画像被允许使用"
（``confirmed_at``），不是一个独立的布尔开关。用户重新确认简历后 ``confirmed_at``
变化，旧授权自动失效；新建对话是新的 ``ToolSessionState``，默认未授权。

**日程数据授权是独立的**：``schedule_consent_for_external_model`` 是一个独立的
会话级开关，只允许调用日程只读工具（冲突检查、空闲查询）；它不绑定简历版本，
也不读取或复用 ``consent_for_external_model``。新建对话默认未授权，撤销简历授权
不会改变它，反之亦然。同样只由应用层显式写入，工具与模型无法修改。

**材料生成授权独立且绑定简历版本**：``material_consent_for_external_model`` 只允许
调用 ``generate_material``，记录的是当前已确认画像的 ``confirmed_at``；复用现有
``consent_for_external_model`` 的绑定思路但不共享其授权字段。用户重新确认简历后
旧材料授权自动失效；新建对话默认未授权。只由应用层显式写入，工具与模型无法修改。

**邮件事件数据授权独立**：``mail_event_consent_for_external_model`` 是当前对话的
独立开关，只允许 ``list_mail_events`` 查询本地已识别招聘邮件事件摘要；它不复用
B4 邮件页对单封邮件的识别授权，也不与简历/材料/日程授权互相替代。新建对话默认
未授权；只由应用层在用户显式勾选后写入，工具与模型无法修改。

**投递记录数据授权独立**：``application_consent_for_external_model`` 是当前对话的
独立开关，只允许 ``list_applications`` 查询本地模拟投递记录摘要；它不复用简历、
材料、日程或邮件事件授权。新建对话默认未授权；只由应用层在用户显式勾选后写入，
工具与模型无法修改。
"""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable
from uuid import uuid4

from career.jobs.exploration_models import job_snapshot_hash
from career.jobs.models import Job
from career.schemas import ConfirmedResume

# 单对话保留的岗位上限。一个对话里的匹配/解释都只针对最近查到的岗位，
# 再多的岗位既用不上，也会让内存与摘要体积失控。
MAX_SESSION_JOBS = 50


@dataclass(frozen=True)
class HandoffTarget:
    """从岗位探索页交接的目标岗位；快照摘要是服务端绑定的引用键，不接受模型提供。"""

    identity: str
    snapshot_hash: str


class ToolSessionState:
    """一个对话的岗位结果与授权快照。

    授权只能由应用层（Streamlit 聊天入口）在用户显式勾选后写入，工具与模型
    都无法修改它。
    """

    def __init__(self, session_id: str):
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("会话 ID 不能为空")
        self.session_id = session_id
        # 插入顺序即最近一次查询结果的顺序，超出上限时先丢最早的。
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self.dropped = 0
        # 岗位探索页的精确交接目标。绑定的岗位快照不容普通搜索覆盖。
        self._handoff_target: HandoffTarget | None = None
        self._handoff_target_validator: Callable[[str, str], bool] | None = None
        self.handoff_snapshot_preserved = 0
        self._confirmed_resume: ConfirmedResume | None = None
        # 授权上下文标记由实例 UUID + 递增代次组成：实例 UUID 防止跨进程/重建后
        # 标记复用，代次防止同一实例内 A→B→A 恢复原状态后旧轮次重新进入模型上下文。
        self._authorization_instance_id = uuid4().hex
        self._authorization_generation = 0
        # 授权针对的简历版本（ConfirmedResume.confirmed_at）；None 表示未授权。
        self._consent_resume_confirmed_at: datetime | None = None
        # 日程数据授权独立于简历画像授权；默认未授权，由应用层显式开启。
        self._schedule_consent_for_external_model: bool = False
        # 材料生成授权：记录被允许生成材料的已确认画像版本（confirmed_at）。
        self._material_consent_resume_confirmed_at: datetime | None = None
        # 邮件事件数据授权独立于单封邮件识别授权与上述画像/日程授权。
        # 授权绑定邮箱来源作用域（账户 + 文件夹 + 配置来源版本），切换后自动失效。
        self._mail_event_consent_for_external_model: bool = False
        self._mail_event_consent_scope: str | None = None
        # 投递记录数据授权独立于简历/材料/日程/邮件事件授权。
        self._application_consent_for_external_model: bool = False

    def _bump_authorization_generation(self) -> None:
        self._authorization_generation += 1

    @property
    def confirmed_resume(self) -> ConfirmedResume | None:
        return self._confirmed_resume

    @confirmed_resume.setter
    def confirmed_resume(self, value: ConfirmedResume | None) -> None:
        if value != self._confirmed_resume:
            self._confirmed_resume = value
            self._bump_authorization_generation()

    # ---- 岗位 ----------------------------------------------------------

    def remember_jobs(self, jobs: list[Job]) -> list[Job]:
        """保存本次查询到的真实岗位，返回实际保存的那些。

        同一 ``identity`` 再次出现时用新结果覆盖旧快照并移到末尾：来源可能更新了
        岗位正文，旧快照继续参与匹配会得到过期结论。

        例外：岗位探索页交接的目标岗位已在服务端绑定精确快照。后续搜索即使返回
        同一 identity 的更新摘要，也不能覆盖该快照（否则模型会静默拿新快照做分析）；
        返回的是仍然生效的交接快照。需要更新时由用户回岗位探索页重新交接。
        """
        saved: list[Job] = []
        for job in jobs:
            if not isinstance(job, Job):
                raise ValueError("只能保存统一岗位模型 Job")
            identity = job.identity
            pinned = self._pinned_job(identity)
            if pinned is not None:
                if pinned != job:
                    self.handoff_snapshot_preserved += 1
                saved.append(pinned)
                continue
            if identity in self._jobs:
                del self._jobs[identity]
            self._jobs[identity] = job.model_copy(deep=True)
            saved.append(job)
        while len(self._jobs) > MAX_SESSION_JOBS:
            self._jobs.popitem(last=False)
            self.dropped += 1
        return saved

    def _pinned_job(self, identity: str) -> Job | None:
        """交接目标岗位的固定快照；其他岗位返回 None。"""
        target = self._handoff_target
        if target is None or identity != target.identity:
            return None
        return self._jobs.get(identity)

    @property
    def handoff_target(self) -> HandoffTarget | None:
        """当前会话从岗位探索页交接的目标岗位引用。"""
        return self._handoff_target

    def bind_handoff_target(
        self,
        identity: str,
        snapshot_hash: str,
        *,
        validator: Callable[[str, str], bool] | None = None,
    ) -> None:
        """绑定岗位探索交接目标；岗位和摘要必须已由应用层写入这个会话。

        validator 由应用层注入（查询服务端可信登记表），在工具执行前用于确认
        目标引用仍然有效。模型既不能设置也不能修改这个绑定。
        """
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("交接目标岗位 identity 不能为空")
        if not isinstance(snapshot_hash, str) or not snapshot_hash.strip():
            raise ValueError("交接目标快照摘要不能为空")
        job = self._jobs.get(identity)
        if job is None:
            raise ValueError("交接目标岗位必须先写入当前会话的可信岗位存储")
        if job_snapshot_hash(job) != snapshot_hash:
            raise ValueError("交接目标快照摘要与当前会话岗位不一致")
        new_target = HandoffTarget(identity=identity, snapshot_hash=snapshot_hash)
        if new_target != self._handoff_target:
            self._handoff_target = new_target
            self._bump_authorization_generation()
        self._handoff_target_validator = validator

    def handoff_target_is_current(self) -> bool:
        """目标引用是否仍指向服务端当前有效的同一快照。

        没有交接目标时返回 True（普通对话不受影响）；有目标但没有校验器或
        校验器异常时按无效处理，绝不假定仍然有效。
        """
        target = self._handoff_target
        if target is None:
            return True
        if self._handoff_target_validator is None:
            return False
        try:
            return bool(self._handoff_target_validator(target.identity, target.snapshot_hash))
        except Exception:
            return False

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

    # ---- 授权 ----------------------------------------------------------

    def grant_consent(self) -> bool:
        """为当前已确认画像授权。没有画像时不授权，返回 ``False``。

        记录的是画像版本而不是单纯的 True：换一份简历后旧授权不该继续生效。
        """
        resume = self.confirmed_resume
        target = resume.confirmed_at if isinstance(resume, ConfirmedResume) else None
        if target != self._consent_resume_confirmed_at:
            self._consent_resume_confirmed_at = target
            self._bump_authorization_generation()
        return target is not None

    def revoke_consent(self) -> None:
        """撤销授权。只阻止后续工具访问画像，并递增历史授权代次。"""
        if self._consent_resume_confirmed_at is not None:
            self._consent_resume_confirmed_at = None
            self._bump_authorization_generation()

    def consent_matches_resume(self) -> bool:
        """授权记录是否仍对应当前画像版本。

        没有授权记录时返回 ``True``（没有需要失效的东西）；有记录但画像已变化
        或已消失时返回 ``False``，应用层据此撤销并把界面勾选框复位。
        """
        if self._consent_resume_confirmed_at is None:
            return True
        resume = self.confirmed_resume
        return (
            isinstance(resume, ConfirmedResume)
            and resume.confirmed_at == self._consent_resume_confirmed_at
        )

    @property
    def consent_resume_confirmed_at(self) -> datetime | None:
        """授权针对的简历确认时间；未授权为 ``None``。"""
        return self._consent_resume_confirmed_at

    @property
    def consent_for_external_model(self) -> bool:
        """当前是否允许工具使用画像（含岗位匹配与 AI 匹配解释）。

        只有"授权版本 == 当前画像版本"才算有效，因此重新确认简历后自动变回
        ``False``，不需要调用方额外清理。
        """
        resume = self.confirmed_resume
        return (
            self._consent_resume_confirmed_at is not None
            and isinstance(resume, ConfirmedResume)
            and self._consent_resume_confirmed_at == resume.confirmed_at
        )

    @consent_for_external_model.setter
    def consent_for_external_model(self, value: bool) -> None:
        """布尔写入口，便于测试与调用方表达"同意/撤销"。"""
        if value is True:
            self.grant_consent()
        else:
            self.revoke_consent()

    # ---- 材料生成授权（独立于匹配/解释授权，绑定简历版本） -----------------

    def grant_material_consent(self) -> bool:
        """为当前已确认画像授权生成材料草稿；没有画像时不授权并返回 False。"""
        resume = self.confirmed_resume
        target = resume.confirmed_at if isinstance(resume, ConfirmedResume) else None
        if target != self._material_consent_resume_confirmed_at:
            self._material_consent_resume_confirmed_at = target
            self._bump_authorization_generation()
        return target is not None

    def revoke_material_consent(self) -> None:
        """撤销材料生成授权；不影响匹配/解释或日程授权，并递增历史授权代次。"""
        if self._material_consent_resume_confirmed_at is not None:
            self._material_consent_resume_confirmed_at = None
            self._bump_authorization_generation()

    def material_consent_matches_resume(self) -> bool:
        """材料授权记录是否仍对应当前画像版本；无记录时返回 True。"""
        if self._material_consent_resume_confirmed_at is None:
            return True
        resume = self.confirmed_resume
        return (
            isinstance(resume, ConfirmedResume)
            and self._material_consent_resume_confirmed_at == resume.confirmed_at
        )

    @property
    def material_consent_resume_confirmed_at(self) -> datetime | None:
        """材料生成授权绑定的简历确认时间；未授权为 None。"""
        return self._material_consent_resume_confirmed_at

    @property
    def material_consent_for_external_model(self) -> bool:
        """当前对话是否已授权对当前这份已确认画像生成材料草稿。

        简历重新确认后 ``confirmed_at`` 变化，这里自动变回 False。
        """
        resume = self.confirmed_resume
        return (
            self._material_consent_resume_confirmed_at is not None
            and isinstance(resume, ConfirmedResume)
            and self._material_consent_resume_confirmed_at == resume.confirmed_at
        )

    @material_consent_for_external_model.setter
    def material_consent_for_external_model(self, value: bool) -> None:
        if value is True:
            self.grant_material_consent()
        else:
            self.revoke_material_consent()

    # ---- 邮件事件数据授权（独立于单封邮件识别授权） ------------------------

    def grant_mail_event_consent(self, scope: str = "") -> None:
        """允许当前对话的邮件事件只读工具使用本地已识别事件摘要。

        只由应用层在用户显式授权后调用；工具与模型无法修改该状态。
        授权绑定 ``scope``（账户 + 文件夹 + 来源版本）：切换邮箱配置后旧作用域
        不再匹配，工具会拒绝访问并要求重新授权。
        """
        normalized_scope = scope.strip() if isinstance(scope, str) else ""
        if (
            not self._mail_event_consent_for_external_model
            or self._mail_event_consent_scope != normalized_scope
        ):
            self._mail_event_consent_for_external_model = True
            self._mail_event_consent_scope = normalized_scope
            self._bump_authorization_generation()

    def revoke_mail_event_consent(self) -> None:
        """撤销邮件事件数据授权；不影响其它授权，并递增历史授权代次。"""
        if (
            self._mail_event_consent_for_external_model
            or self._mail_event_consent_scope is not None
        ):
            self._mail_event_consent_for_external_model = False
            self._mail_event_consent_scope = None
            self._bump_authorization_generation()

    @property
    def mail_event_consent_scope(self) -> str | None:
        """授权绑定的邮箱来源作用域；未授权或无绑定时为 None。"""
        if not self._mail_event_consent_for_external_model:
            return None
        return self._mail_event_consent_scope

    def mail_event_consent_matches(self, scope: str) -> bool:
        """授权是否仍对应当前邮箱来源作用域（未授权或作用域不匹配均为 False）。"""
        return (
            self._mail_event_consent_for_external_model is True
            and isinstance(scope, str)
            and bool(scope.strip())
            and self._mail_event_consent_scope == scope.strip()
        )

    @property
    def mail_event_consent_for_external_model(self) -> bool:
        """当前对话是否已明确授权 list_mail_events 使用邮件事件数据。"""
        return self._mail_event_consent_for_external_model is True

    @mail_event_consent_for_external_model.setter
    def mail_event_consent_for_external_model(self, value: bool) -> None:
        """布尔写入口；只有严格 ``True`` 才授权。"""
        if value is True:
            self.grant_mail_event_consent()
        else:
            self.revoke_mail_event_consent()

    # ---- 投递记录数据授权（独立于简历/材料/日程/邮件事件授权） -----------

    def grant_application_consent(self) -> None:
        """允许当前对话的投递记录只读工具查询本地模拟投递摘要。

        只由应用层在用户显式授权后调用；工具与模型无法修改该状态。
        """
        if not self._application_consent_for_external_model:
            self._application_consent_for_external_model = True
            self._bump_authorization_generation()

    def revoke_application_consent(self) -> None:
        """撤销投递记录数据授权；不影响其它授权，并递增历史授权代次。"""
        if self._application_consent_for_external_model:
            self._application_consent_for_external_model = False
            self._bump_authorization_generation()

    @property
    def application_consent_for_external_model(self) -> bool:
        """当前对话是否已明确授权 list_applications 使用本地投递记录摘要。"""
        return self._application_consent_for_external_model is True

    @application_consent_for_external_model.setter
    def application_consent_for_external_model(self, value: bool) -> None:
        """布尔写入口；只有严格 ``True`` 才授权。"""
        if value is True:
            self.grant_application_consent()
        else:
            self.revoke_application_consent()

    # ---- 日程数据授权（独立于简历画像授权） ------------------------------

    def grant_schedule_consent(self) -> None:
        """允许当前对话的日程只读工具使用日程数据（结果会进入外部模型上下文）。

        只由应用层在用户显式授权后调用；工具与模型都无法修改该状态。
        """
        if not self._schedule_consent_for_external_model:
            self._schedule_consent_for_external_model = True
            self._bump_authorization_generation()

    def revoke_schedule_consent(self) -> None:
        """撤销日程数据授权；不影响简历画像授权，并递增历史授权代次。"""
        if self._schedule_consent_for_external_model:
            self._schedule_consent_for_external_model = False
            self._bump_authorization_generation()

    @property
    def schedule_consent_for_external_model(self) -> bool:
        """当前对话是否已明确授权将日程数据用于工具并发送给外部模型。"""
        return self._schedule_consent_for_external_model is True

    @schedule_consent_for_external_model.setter
    def schedule_consent_for_external_model(self, value: bool) -> None:
        """布尔写入口；只有严格 ``True`` 才授权。"""
        if value is True:
            self.grant_schedule_consent()
        else:
            self.revoke_schedule_consent()

    def authorization_context_token(self) -> str:
        """当前对话授权上下文的不可复用标记（实例 UUID + 递增代次）。

        用于旧聊天历史隔离：授权撤销/变更、画像版本变化或岗位交接目标变化都会
        递增代次（含 A→B→A 恢复原状态）；重新创建实例或跨重启时实例 UUID 不同，
        即使授权状态相同，旧实例写入磁盘的历史轮次也不会重新进入模型上下文。
        """
        return f"auth-{self._authorization_instance_id}-gen-{self._authorization_generation}"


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
