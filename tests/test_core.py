"""离线使用真实 create_agent 和 Chroma，模型与向量由本地替身提供。"""
import tempfile
import unittest
from pathlib import Path

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from pypdf import PdfWriter

from agent.react_agent import ReactAgent
from memory.conversation import Conversation
from memory.semantic import memory_tools
from rag.rag_service import knowledge_tool
from rag.vector_store import index_documents, open_store


class ScriptedModel(FakeMessagesListChatModel):
    """依次返回预设消息，让测试可以确定地触发工具调用或最终回答。"""

    def bind_tools(self, tools, **kwargs):
        """接收框架的工具绑定请求，直接返回自身，不调用真实模型。"""
        return self


class CoreTests(unittest.TestCase):
    def setUp(self):
        """每个测试使用独立临时目录，并在结束后清理。"""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.history = Conversation(self.root / "turns.jsonl")

    def test_session_limit_and_restart(self):
        """验证重新创建存储对象后，历史仍按用户、会话和轮数筛选。"""
        for user, sid, question in [("a", "1", "old"), ("a", "1", "new"),
                                    ("a", "2", "else"), ("b", "1", "other")]:
            self.history.save(user, sid, question, "ok")
        restored = Conversation(self.history.path)
        self.assertEqual(restored.history("a", "1", 1)[0]["content"], "new")
        self.assertEqual(len(restored.history("a", "1", 9)), 4)

    def test_tool_result_is_not_answer(self):
        """真实运行框架工具循环，确认只保存最终助手正文。"""
        calls = []

        @tool
        def lookup(query: str) -> str:
            """查示例。"""
            calls.append(query)
            return "内部数据"

        model = ScriptedModel(responses=[
            AIMessage(content="", tool_calls=[dict(name="lookup", args={"query": "X"}, id="1")]),
            AIMessage(content=[{"type": "text", "text": "最终回答"}]),
        ])
        agent = ReactAgent(model=model, tools=[lookup], conversation=self.history)
        self.assertEqual(agent.ask("提问", "s"), "最终回答")
        self.assertEqual(calls, ["X"])
        self.assertEqual(self.history.sessions("local")["s"][0]["answer"], "最终回答")

    def test_no_partial_save(self):
        """空回答属于失败，不应生成一轮完整历史。"""
        agent = ReactAgent(model=ScriptedModel(responses=[AIMessage(content="")]),
                           tools=[], conversation=self.history)
        with self.assertRaises(RuntimeError):
            agent.ask("test", "s")
        self.assertFalse(self.history.path.exists())

    def test_history_without_authorization_metadata_is_not_resent_to_model(self):
        """升级前无授权标记的旧轮次不再作为旧入口模型上下文发送。"""
        self.history.save("local", "s", "旧问题", "旧回答")
        approved = [m for m in self.history.history("local", "s", 5, authorization_token="{}")]
        self.assertEqual(approved, [])

    def test_revoked_authorization_drops_prior_turns_from_model_context(self):
        """旧 Streamlit/CLI 授权撤销后，之前依赖授权的轮次不再发给模型。"""
        from career.agent_tools.session_state import ToolSessionStore

        seen = []

        class FakeGraph:
            def invoke(self, graph_input, config=None):
                seen.append(list(graph_input["messages"]))
                return {"messages": [AIMessage(content="回答")]}

        store = ToolSessionStore()
        state = store.for_session("s")
        state.grant_schedule_consent()
        agent = ReactAgent(
            model=ScriptedModel(responses=[]),
            tools=[],
            conversation=self.history,
            session_store=store,
        )
        agent.agent = FakeGraph()
        agent.ask("授权时的问题", "s")
        state.revoke_schedule_consent()
        agent.ask("撤销后的问题", "s")
        self.assertEqual([m["content"] for m in seen[0]], ["授权时的问题"])
        self.assertEqual([m["content"] for m in seen[1]], ["撤销后的问题"])
        # 同授权上下文内的新轮次仍可正常回放。
        agent.ask("撤销后的下一问", "s")
        self.assertEqual(
            [m["content"] for m in seen[2]],
            ["撤销后的问题", "回答", "撤销后的下一问"],
        )

    def test_authorization_token_round_trip_a_b_a_is_not_reused(self):
        """授权 A→B→A 恢复原状态后，旧代次历史不得重新进入模型上下文。"""
        from career.agent_tools.session_state import ToolSessionStore

        seen = []

        class FakeGraph:
            def invoke(self, graph_input, config=None):
                seen.append(list(graph_input["messages"]))
                return {"messages": [AIMessage(content="回答")]}

        store = ToolSessionStore()
        state = store.for_session("s")
        agent = ReactAgent(
            model=ScriptedModel(responses=[]),
            tools=[],
            conversation=self.history,
            session_store=store,
        )
        agent.agent = FakeGraph()
        state.grant_schedule_consent()
        token_a = state.authorization_context_token()
        agent.ask("A 授权时的问题", "s")
        state.revoke_schedule_consent()
        token_b = state.authorization_context_token()
        agent.ask("B 撤销后的问题", "s")
        state.grant_schedule_consent()
        token_a_again = state.authorization_context_token()
        agent.ask("A 恢复后的问题", "s")
        self.assertNotEqual(token_a, token_b)
        self.assertNotEqual(token_a, token_a_again)
        # 重新授权虽恢复原授权状态，但代次不复用，首个 A 轮次不会再次发送。
        self.assertEqual([m["content"] for m in seen[2]], ["A 恢复后的问题"])

    def test_authorization_token_not_reused_across_restarted_store_and_agent(self):
        """同一 Conversation 文件重启 Store/ReactAgent 后，无论授权是否相同都不恢复旧历史。"""
        from career.agent_tools.session_state import ToolSessionStore

        class FakeGraph:
            def __init__(self):
                self.seen = []

            def invoke(self, graph_input, config=None):
                self.seen.append(list(graph_input["messages"]))
                return {"messages": [AIMessage(content="回答")]}

        def new_agent():
            store = ToolSessionStore()
            conversation = Conversation(path=self.history.path)
            agent = ReactAgent(
                model=ScriptedModel(responses=[]),
                tools=[],
                conversation=conversation,
                session_store=store,
            )
            graph = FakeGraph()
            agent.agent = graph
            return agent, store, graph

        # 同一实例、同一授权上下文内正常回放历史。
        agent1, store1, graph1 = new_agent()
        state1 = store1.for_session("s")
        state1.grant_schedule_consent()
        agent1.ask("实例一第一问", "s")
        agent1.ask("实例一第二问", "s")
        self.assertEqual(
            [m["content"] for m in graph1.seen[1]],
            ["实例一第一问", "回答", "实例一第二问"],
        )

        # 重建 Store/Agent，使用相同授权状态：新实例标记不同，旧实例历史不回放。
        agent2, store2, graph2 = new_agent()
        state2 = store2.for_session("s")
        state2.grant_schedule_consent()
        self.assertNotEqual(
            state1.authorization_context_token(), state2.authorization_context_token(),
        )
        agent2.ask("实例二相同授权的问题", "s")
        self.assertEqual(
            [m["content"] for m in graph2.seen[0]], ["实例二相同授权的问题"],
        )

        # 重建后使用不同授权类型，同样不会恢复旧实例历史。
        agent3, store3, graph3 = new_agent()
        state3 = store3.for_session("s")
        state3.grant_mail_event_consent()
        agent3.ask("实例三不同授权的问题", "s")
        self.assertEqual(
            [m["content"] for m in graph3.seen[0]], ["实例三不同授权的问题"],
        )
        # 持久化历史文件仍保留，可供本地界面查看。
        saved = Conversation(path=self.history.path).sessions("local")["s"]
        self.assertEqual([turn["question"] for turn in saved], [
            "实例一第一问", "实例一第二问", "实例二相同授权的问题", "实例三不同授权的问题",
        ])

    def test_memory_scope_and_duplicate(self):
        """相同内容去重，同用户能召回，其他用户无法召回。"""
        db = open_store("prefs", DeterministicFakeEmbedding(size=16), self.root)
        self.addCleanup(db._client.close)
        save, recall = memory_tools(db, "a", 3)
        self.assertEqual(save.invoke("成都"), "已保存偏好")
        self.assertIn("存在", save.invoke("成都"))
        self.assertEqual(recall.invoke("成都"), "成都")
        self.assertEqual(memory_tools(db, "b", 3)[1].invoke("成都"), "暂无记忆")

    def test_index_and_summary(self):
        """覆盖空库、重复入库、来源改名、重新建库和工具总结路径。"""
        folder = self.root / "docs"
        folder.mkdir()
        path = folder / "a.txt"
        path.write_text("成都", encoding="utf-8")
        embedding = DeterministicFakeEmbedding(size=16)
        db = open_store("knowledge", embedding, self.root)
        self.addCleanup(db._client.close)
        model = ScriptedModel(responses=[AIMessage(content="答案")])
        search = knowledge_tool(db, model, 3)
        self.assertEqual(search.invoke("城市"), "没有检索到资料")
        for _ in range(2):
            self.assertEqual(index_documents(db, folder), 1)
        self.assertEqual(len(db.get()["ids"]), 1)
        self.assertIn("a.txt", search.invoke("成都"))
        path.rename(folder / "b.txt")
        index_documents(db, folder)
        self.assertEqual(db.get()["ids"], ["b.txt:0"])
        rebuilt = open_store("rebuilt", embedding, self.root)
        self.addCleanup(rebuilt._client.close)
        self.assertEqual(index_documents(rebuilt, folder), 1)

    def test_blank_pdf(self):
        """扫描件或空白 PDF 无文本时明确失败，避免静默建立空索引。"""
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.write(self.root / "blank.pdf")
        with self.assertRaisesRegex(ValueError, "OCR"):
            index_documents(None, self.root)
