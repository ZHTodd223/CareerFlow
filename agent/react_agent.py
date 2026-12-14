"""两个界面共用同一执行入口。模型、历史存储和工具都可替换为测试对象。"""
from langchain.agents import create_agent
from langchain_core.messages import AIMessage

from agent.middleware import log_before_model, monitor_tool
from config import ROOT, settings
from memory.conversation import Conversation
from model.factory import get_chat_model, get_embedding_model


def build_tools(model, user):
    if not settings.vectors_enabled:
        return []
    from memory.semantic import memory_tools
    from rag.rag_service import knowledge_tool
    from rag.vector_store import open_store

    embedding = get_embedding_model()
    knowledge = open_store("knowledge", embedding)
    preferences = open_store("preferences", embedding)
    return [knowledge_tool(knowledge, model, settings.top_k),
            *memory_tools(preferences, user, settings.top_k)]


class ReactAgent:
    def __init__(self, user="local", *, model=None, tools=None, conversation=None):
        self.user = user
        self.conversation = conversation or Conversation()
        model = model if model is not None else get_chat_model()
        self.agent = create_agent(
            model=model,
            tools=build_tools(model, user) if tools is None else tools,
            system_prompt=(ROOT / "prompts/system.txt").read_text("utf-8"),
            middleware=[monitor_tool, log_before_model],
        )

    def ask(self, question: str, session: str) -> str:
        """历史由这里统一加载，UI 不重复拼接。一次成功调用只保存一轮。"""
        if not question.strip() or not session.strip():
            raise ValueError("问题和会话 ID 不能为空")
        messages = self.conversation.history(self.user, session, settings.max_history_turns)
        messages.append({"role": "user", "content": question})
        # invoke 等待工具循环结束。递归限制约束图的执行步数，并非工具调用次数。
        state = self.agent.invoke({"messages": messages}, config={"recursion_limit": 16})
        final = state["messages"][-1]
        if (not isinstance(final, AIMessage) or final.tool_calls or final.invalid_tool_calls
                or not final.text.strip()):
            raise RuntimeError("没有得到完整助手回答")
        answer = final.text.strip()
        self.conversation.save(self.user, session, question, answer)
        return answer
