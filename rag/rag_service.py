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
    prompt_path = ROOT / "prompts/rag.txt"
    prompt_template = prompt_path.read_text(encoding="utf-8")
    prompt = PromptTemplate.from_template(prompt_template)
    # 保留 LangChain 管道：依次填充模板、请求模型、把模型消息提取成字符串。
    # 先组装前两步，再接输出解析器，仍然交给框架按顺序执行。
    prompt_and_model = prompt | model
    output_parser = StrOutputParser()
    chain = prompt_and_model | output_parser

    @tool
    def rag_summarize(query: str) -> str:
        """检索本地求职示例知识库，根据参考片段回答问题。"""
        docs = store.similarity_search(query, k=k)
        if not docs:
            return "没有检索到资料"

        context_lines = []
        for doc in docs:
            source = doc.metadata["source"]
            context_lines.append(f"[{source}] {doc.page_content}")
        context = "\n".join(context_lines)

        answer = chain.invoke({"question": query, "context": context})
        # 这是工具内部的额外模型请求。外层 Agent 随后还会读取工具返回值。
        source_names = set()
        for doc in docs:
            source_names.add(doc.metadata["source"])
        sources = sorted(source_names)
        # 来源列表表示检索到了哪些文件，不能单独证明总结中的每句话都有依据。
        source_list = "、".join(sources)
        return answer + "\n检索来源：" + source_list

    return rag_summarize
