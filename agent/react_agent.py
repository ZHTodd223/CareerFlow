"""两个界面共用同一执行入口。模型、历史存储和工具都可替换为测试对象。"""
from langchain.agents import create_agent
from langchain_core.messages import AIMessage

from agent.middleware import log_before_model, monitor_tool
from career.agent_tools.job_tools import SESSION_CONFIG_KEY
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import ToolSessionStore
from config import ROOT, settings
from memory.conversation import Conversation
from model.factory import get_chat_model, get_embedding_model


def build_tools(
    model,
    user,
    *,
    session_store=None,
    schedule_service=None,
    material_service=None,
    application_service=None,
    job_service=None,
    matching_service=None,
    explanation_service=None,
    mail_event_settings_loader=None,
    mail_event_repository_factory=None,
):
    """为当前用户组装工具列表。

    model 用于检索后的总结，user 用于限定偏好所属用户。

    工具分两组，注册顺序固定：

    1. **求职业务工具**（``search_jobs`` / ``match_jobs`` / ``explain_job_match``）、
       材料草稿生成工具（``generate_material``）、两个只读日程工具
        （``check_schedule_conflicts`` / ``find_free_slots``）与只读邮件事件查询工具
        （``list_mail_events``）、只读投递记录查询工具（``list_applications``）。
       它们只依赖已实现的 ``career/jobs``、``career/matching``、``career/schedule``、
       ``career/materials``、``career/mail``，**不依赖 Embedding**；关闭知识库后仍然可用。
    2. **知识库与长期记忆工具**只在 ``vectors_enabled`` 为真时组装，行为与之前一致。

    ``session_store`` 用于保存当前对话的可信岗位对象与授权；省略时新建一个，
    这样不同对话之间不会互相污染。``schedule_service`` 必须是调用方注入的
    当前用户实际使用的 ``ScheduleService``；省略时日程工具仍注册但返回
    ``unavailable``，不会在工具侧新建空仓储冒充真实日程。``material_service`` 为
    可选的材料服务/测试替身注入点，省略时由 ``build_career_tools`` 构造默认
    ``MaterialService``（模型调用惰性）。``application_service`` 必须是调用方注入的
    共享 ``ApplicationService``；省略时 ``list_applications`` 返回 ``unavailable``，
    不会新建 MemoryDatabase/空记录。``mail_event_settings_loader`` /
    ``mail_event_repository_factory`` 是邮件事件工具的可选注入点；省略时每次调用
    按可信 ``MailSettings`` 临时打开 SQLite，不在 Agent 中长期持有 Repository。
    """
    store = session_store if session_store is not None else ToolSessionStore()
    tools = list(
        build_career_tools(
            session_store=store,
            schedule_service=schedule_service,
            material_service=material_service,
            application_service=application_service,
            job_service=job_service,
            matching_service=matching_service,
            explanation_service=explanation_service,
            mail_event_settings_loader=mail_event_settings_loader,
            mail_event_repository_factory=mail_event_repository_factory,
        ).tools
    )

    if not settings.vectors_enabled:
        return tools

    from memory.semantic import memory_tools
    from rag.rag_service import knowledge_tool
    from rag.vector_store import open_store

    embedding = get_embedding_model()
    knowledge = open_store("knowledge", embedding)

    knowledge_search = knowledge_tool(knowledge, model, settings.top_k)
    tools.append(knowledge_search)
    # 长期记忆是可独立停用的开关；停用后不再打开偏好集合，也不再注册记忆读写工具。
    # 用 getattr 兼容只声明了 vectors_enabled/top_k 的测试替身，默认保持原行为（启用）。
    if getattr(settings, "long_term_memory_enabled", True):
        preferences = open_store("preferences", embedding)
        preference_tools = memory_tools(
            preferences,
            user,
            settings.top_k,
            # 已创建的长驻 Agent（如 Streamlit 会话）在下次调用工具时也能看到最新开关。
            enabled=lambda: getattr(settings, "long_term_memory_enabled", True),
        )
        tools.extend(preference_tools)
    return tools


class ReactAgent:
    """协调模型、工具和历史存储，供命令行及网页复用。"""

    def __init__(
        self,
        user="local",
        *,
        model=None,
        tools=None,
        conversation=None,
        session_store=None,
        schedule_service=None,
        material_service=None,
        application_service=None,
        job_service=None,
        matching_service=None,
        explanation_service=None,
        mail_event_settings_loader=None,
        mail_event_repository_factory=None,
    ):
        """创建一个可执行工具循环的 Agent。

        星号后的参数只能按名称传入。测试可以注入假模型、工具列表和临时历史文件，
        从而无需真实 API。tools=None 自动组装工具，tools=[] 明确禁用所有工具。
        session_store 保存当前对话的可信岗位对象与授权状态，界面用它写入
        已确认画像和用户授权。schedule_service 是由调用方注入的当前用户实际
        使用的日程服务；不传时日程只读工具会返回 unavailable，工具不会自建空仓储。
        material_service 为可选的材料服务/测试替身注入点，省略时使用默认
        MaterialService（只在用户明确要求并授权材料生成时才调用模型）。
        application_service 为调用方注入的共享投递业务服务；省略时只读投递工具返回
        unavailable，不会自建空仓储。
        mail_event_settings_loader / mail_event_repository_factory 为邮件事件只读工具
        的可选测试注入点；默认不长期持有 SQLite Repository，每次调用临时打开并关闭。
        """
        self.user = user
        if conversation:
            self.conversation = conversation
        else:
            self.conversation = Conversation()

        if model is not None:
            chat_model = model
        else:
            chat_model = get_chat_model()

        # 即使显式禁用工具，也保留存储对象：界面写入授权和画像的路径保持一致。
        self.session_store = (
            session_store if session_store is not None else ToolSessionStore()
        )

        # None 表示自动组装工具；空列表表示测试或调用方明确禁用所有工具。
        if tools is None:
            agent_tools = build_tools(
                chat_model,
                user,
                session_store=self.session_store,
                schedule_service=schedule_service,
                material_service=material_service,
                application_service=application_service,
                job_service=job_service,
                matching_service=matching_service,
                explanation_service=explanation_service,
                mail_event_settings_loader=mail_event_settings_loader,
                mail_event_repository_factory=mail_event_repository_factory,
            )
        else:
            agent_tools = tools

        system_prompt_path = ROOT / "prompts/system.txt"
        system_prompt = system_prompt_path.read_text(encoding="utf-8")
        middleware = [monitor_tool, log_before_model]
        self.agent = create_agent(
            model=chat_model,
            tools=agent_tools,
            system_prompt=system_prompt,
            middleware=middleware,
        )

    def session_state(self, session: str):
        """当前对话的可信对象状态；界面用它写入画像与授权。"""
        return self.session_store.for_session(session)

    def ask(self, question: str, session: str) -> str:
        """执行一轮问答并返回最终正文。

        question 是本次输入，session 是调用方指定的会话 ID。
        先加载当前用户在该会话的历史，再追加一次新问题。框架在 invoke 内完成
        模型请求、工具执行和结果回填。只有得到完整回答后才写入历史。
        参数错误或执行失败向调用方抛出异常，由界面决定怎样提示。

        会话 ID 通过 ``config.configurable`` 传给工具：它是运行上下文，不是工具
        参数，模型无法修改，因此不会读到别的对话里的岗位。
        """
        # 分开校验，按原有顺序在遇到第一个空参数时立即报错。
        if not question.strip():
            raise ValueError("问题和会话 ID 不能为空")
        if not session.strip():
            raise ValueError("问题和会话 ID 不能为空")

        authorization_token = self.session_store.for_session(session).authorization_context_token()
        messages = self.conversation.history(
            self.user,
            session,
            settings.max_history_turns,
            authorization_token=authorization_token,
        )
        messages.append({"role": "user", "content": question})

        # invoke 等待工具循环结束。递归限制约束图的执行步数，并非工具调用次数。
        graph_input = {"messages": messages}
        invoke_config = {
            "recursion_limit": 16,
            "configurable": {SESSION_CONFIG_KEY: session},
        }
        state = self.agent.invoke(graph_input, config=invoke_config)

        final = state["messages"][-1]
        if not isinstance(final, AIMessage):
            raise RuntimeError("没有得到完整助手回答")
        # 带 tool_calls 的助手消息仍在请求执行工具，不能作为最终答案保存。
        if final.tool_calls:
            raise RuntimeError("没有得到完整助手回答")
        if final.invalid_tool_calls:
            raise RuntimeError("没有得到完整助手回答")

        answer = final.text.strip()
        if not answer:
            raise RuntimeError("没有得到完整助手回答")

        self.conversation.save(
            self.user,
            session,
            question,
            answer,
            metadata={"authorization_token": authorization_token},
        )
        return answer
