"""Agent 工具的注册入口。

把"哪些工具、绑定哪个服务实例"集中在这里，``agent/react_agent.py`` 只调用
一个函数。这样拆开的原因很实际：

- **求职业务工具不依赖 Embedding 配置。** 关掉知识库后 ``search_jobs`` /
  ``match_jobs`` / ``explain_job_match`` 仍然可用，因为它们只需要
  ``JobService`` / ``MatchingService`` / ``MatchExplanationService``。
- **知识库与长期记忆工具依赖 Embedding 配置**，只在 ``vectors_enabled`` 为真时
  才组装，保持原有行为。
- 注册顺序稳定，便于测试断言"关闭 Embedding 后仍有三个求职工具"。
"""
from dataclasses import dataclass

from langchain_core.tools import BaseTool

from career.agent_tools.application_tools import make_list_applications_tool
from career.agent_tools.job_tools import (
    make_explain_job_match_tool,
    make_match_jobs_tool,
    make_search_jobs_tool,
)
from career.agent_tools.mail_tools import (
    MailEventRepositoryFactory,
    MailSettingsLoader,
    make_list_mail_events_tool,
)
from career.agent_tools.material_tools import make_generate_material_tool
from career.agent_tools.schedule_tools import (
    make_check_schedule_conflicts_tool,
    make_find_free_slots_tool,
)
from career.agent_tools.session_state import (
    DEFAULT_SESSION_STORE,
    ToolSessionStore,
)
from career.applications.service import ApplicationService
from career.jobs.service import JobService
from career.matching.explanation_service import MatchExplanationService
from career.matching.service import MatchingService
from career.materials.service import MaterialService
from career.schedule.service import ScheduleService


@dataclass(frozen=True)
class CareerTools:
    """一组已绑定的求职业务工具，按注册顺序排列。

    ``services`` 暴露工厂实际用到的服务实例，测试可以断言"工具用的是注入的
    那一个"，而不是工具内部自己 new 出来的。
    """

    tools: tuple[BaseTool, ...]
    session_store: ToolSessionStore
    job_service: JobService
    matching_service: MatchingService
    explanation_service: MatchExplanationService
    schedule_service: ScheduleService | None = None
    material_service: MaterialService | None = None
    application_service: ApplicationService | None = None
    mail_event_settings_loader: MailSettingsLoader | None = None
    mail_event_repository_factory: MailEventRepositoryFactory | None = None


def build_career_tools(
    *,
    session_store: ToolSessionStore = DEFAULT_SESSION_STORE,
    job_service: JobService | None = None,
    matching_service: MatchingService | None = None,
    explanation_service: MatchExplanationService | None = None,
    schedule_service: ScheduleService | None = None,
    material_service: MaterialService | None = None,
    application_service: ApplicationService | None = None,
    mail_event_settings_loader: MailSettingsLoader | None = None,
    mail_event_repository_factory: MailEventRepositoryFactory | None = None,
) -> CareerTools:
    """组装求职工具、日程只读工具、材料草稿、邮件事件与投递记录只读工具。

    所有依赖都可以注入；``JobService`` / ``MatchingService`` / ``MatchExplanationService`` /
    ``MaterialService`` 省略时按默认构造（``MaterialService`` 的模型调用是惰性的）。
    ``schedule_service`` **不会在省略时自动创建**：尚未接入当前用户实际使用的
    日程服务时保持 None，日程工具仍注册但调用返回 ``unavailable``，不会用空仓储
    冒充真实用户日程。
    ``application_service`` 同样 **不会在省略时自动创建**：未注入时
    ``list_applications`` 仍注册但调用返回 ``unavailable``，不会新建空库/伪造空记录。
    ``mail_event_settings_loader`` / ``mail_event_repository_factory`` 为邮件事件工具的
    可选测试注入点；默认使用与 B4 页面相同的 ``MailSettings`` 配置，每次调用临时打开并
    关闭 SQLite Repository，不在 Registry/工具中长期持有 Repository 实例。
    """
    jobs = job_service if job_service is not None else JobService()
    matching = matching_service if matching_service is not None else MatchingService()
    explanation = (
        explanation_service
        if explanation_service is not None
        else MatchExplanationService()
    )
    material = (
        material_service if material_service is not None else MaterialService()
    )

    tools = (
        make_search_jobs_tool(jobs, store=session_store),
        make_match_jobs_tool(matching, store=session_store),
        make_explain_job_match_tool(explanation, store=session_store),
        make_check_schedule_conflicts_tool(schedule_service, store=session_store),
        make_find_free_slots_tool(schedule_service, store=session_store),
        make_generate_material_tool(material, store=session_store),
        make_list_mail_events_tool(
            store=session_store,
            settings_loader=mail_event_settings_loader,
            repository_factory=mail_event_repository_factory,
        ),
        make_list_applications_tool(
            application_service,
            store=session_store,
        ),
    )
    return CareerTools(
        tools=tools,
        session_store=session_store,
        job_service=jobs,
        matching_service=matching,
        explanation_service=explanation,
        schedule_service=schedule_service,
        material_service=material,
        application_service=application_service,
        mail_event_settings_loader=mail_event_settings_loader,
        mail_event_repository_factory=mail_event_repository_factory,
    )


__all__ = ["CareerTools", "build_career_tools"]
