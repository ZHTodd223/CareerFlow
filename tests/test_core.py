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
    def bind_tools(self, tools, **kwargs):
        return self


class CoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.history = Conversation(self.root / "turns.jsonl")

    def test_session_limit_and_restart(self):
        for user, sid, question in [("a", "1", "old"), ("a", "1", "new"),
                                    ("a", "2", "else"), ("b", "1", "other")]:
            self.history.save(user, sid, question, "ok")
        restored = Conversation(self.history.path)
        self.assertEqual(restored.history("a", "1", 1)[0]["content"], "new")
        self.assertEqual(len(restored.history("a", "1", 9)), 4)

    def test_tool_result_is_not_answer(self):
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
        agent = ReactAgent(model=ScriptedModel(responses=[AIMessage(content="")]),
                           tools=[], conversation=self.history)
        with self.assertRaises(RuntimeError):
            agent.ask("test", "s")
        self.assertFalse(self.history.path.exists())

    def test_memory_scope_and_duplicate(self):
        db = open_store("prefs", DeterministicFakeEmbedding(size=16), self.root)
        self.addCleanup(db._client.close)
        save, recall = memory_tools(db, "a", 3)
        self.assertEqual(save.invoke("成都"), "已保存偏好")
        self.assertIn("存在", save.invoke("成都"))
        self.assertEqual(recall.invoke("成都"), "成都")
        self.assertEqual(memory_tools(db, "b", 3)[1].invoke("成都"), "暂无记忆")

    def test_index_and_summary(self):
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
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.write(self.root / "blank.pdf")
        with self.assertRaisesRegex(ValueError, "OCR"):
            index_documents(None, self.root)
