"""保留原来的检索 → 拼接上下文 → 调模型总结流程。"""
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langchain_core.tools import tool

from config import ROOT


def knowledge_tool(store, model, k):
    """把知识集合封装为一个 Agent 可调用的工具。

    store 提供检索，model 对片段进行总结，k 限制召回数量。
    返回装饰后的工具对象，交给 create_agent 注册。
    """
    prompt = PromptTemplate.from_template((ROOT / "prompts/rag.txt").read_text("utf-8"))
    chain = prompt | model | StrOutputParser()
    # 管道依次执行填充模板、请求模型、把模型消息提取成字符串。

    @tool
    def rag_summarize(query: str) -> str:
        """检索本地求职示例知识库，根据参考片段回答问题。"""
        docs = store.similarity_search(query, k=k)
        if not docs:
            return "没有检索到资料"
        context = "\n".join(f"[{d.metadata['source']}] {d.page_content}" for d in docs)
        answer = chain.invoke({"question": query, "context": context})
        # 这是工具内部的额外模型请求。外层 Agent 随后还会读取工具返回值。
        sources = sorted({d.metadata["source"] for d in docs})
        # 来源列表表示检索到了哪些文件，不能单独证明总结中的每句话都有依据。
        return answer + "\n检索来源：" + "、".join(sources)

    return rag_summarize
