"""保留原来的检索 → 拼接上下文 → 调模型总结流程。"""
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langchain_core.tools import tool

from config import ROOT


def knowledge_tool(store, model, k):
    prompt = PromptTemplate.from_template((ROOT / "prompts/rag.txt").read_text("utf-8"))
    chain = prompt | model | StrOutputParser()

    @tool
    def rag_summarize(query: str) -> str:
        """检索本地求职示例知识库，根据参考片段回答问题。"""
        docs = store.similarity_search(query, k=k)
        if not docs:
            return "没有检索到资料"
        context = "\n".join(f"[{d.metadata['source']}] {d.page_content}" for d in docs)
        answer = chain.invoke({"question": query, "context": context})
        sources = sorted({d.metadata["source"] for d in docs})
        return answer + "\n检索来源：" + "、".join(sources)

    return rag_summarize
