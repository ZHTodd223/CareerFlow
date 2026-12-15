"""两个界面共用同一执行入口。模型、历史存储和工具都可替换为测试对象。"""
from langchain.agents import create_agent
from langchain_core.messages import AIMessage

from agent.middleware import log_before_model, monitor_tool
from config import ROOT, settings
from memory.conversation import Conversation
from model.factory import get_chat_model, get_embedding_model


def build_tools(model, user):
    """为当前用户组装工具列表。

    model 用于检索后的总结，user 用于限定偏好所属用户。
    未配置嵌入服务时返回空列表；配置完整时返回一个知识工具和两个记忆工具。
    """
    if not settings.vectors_enabled:
        return []
    from memory.semantic import memory_tools
    from rag.rag_service import knowledge_tool
    from rag.vector_store import open_store

    embedding = get_embedding_model()
    knowledge = open_store("knowledge", embedding)
    preferences = open_store("preferences", embedding)

    knowledge_search = knowledge_tool(knowledge, model, settings.top_k)
    preference_tools = memory_tools(preferences, user, settings.top_k)

    tools = [knowledge_search]
    tools.extend(preference_tools)
    return tools


class ReactAgent:
    """协调模型、工具和历史存储，供命令行及网页复用。"""

    def __init__(self, user="local", *, model=None, tools=None, conversation=None):
        """创建一个可执行工具循环的 Agent。

        星号后的参数只能按名称传入。测试可以注入假模型、工具列表和临时历史文件，
        从而无需真实 API。tools=None 自动组装工具，tools=[] 明确禁用所有工具。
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

        # None 表示自动组装工具；空列表表示测试或调用方明确禁用所有工具。
        if tools is None:
            agent_tools = build_tools(chat_model, user)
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

    def ask(self, question: str, session: str) -> str:
        """执行一轮问答并返回最终正文。

        question 是本次输入，session 是调用方指定的会话 ID。
        先加载当前用户在该会话的历史，再追加一次新问题。框架在 invoke 内完成
        模型请求、工具执行和结果回填。只有得到完整回答后才写入历史。
        参数错误或执行失败向调用方抛出异常，由界面决定怎样提示。
        """
        # 分开校验，按原有顺序在遇到第一个空参数时立即报错。
        if not question.strip():
            raise ValueError("问题和会话 ID 不能为空")
        if not session.strip():
            raise ValueError("问题和会话 ID 不能为空")

        messages = self.conversation.history(self.user, session, settings.max_history_turns)
        print("① 历史消息：", messages)

        messages.append({"role": "user", "content": question})
        print("② 拼接后的消息：", messages)

        # invoke 等待工具循环结束。递归限制约束图的执行步数，并非工具调用次数。
        graph_input = {"messages": messages}
        invoke_config = {"recursion_limit": 16}
        state = self.agent.invoke(graph_input, config=invoke_config)
        print("③ Agent 返回的状态：", state)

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

        self.conversation.save(self.user, session, question, answer)
        return answer
