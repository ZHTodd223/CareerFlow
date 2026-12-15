"""命令行聊天，或通过 --index 单独建立知识库。"""
import argparse
import logging

from agent.react_agent import ReactAgent


def main():
    """解析命令行参数，选择建库或进入多轮聊天。

    --index 建库后退出，--session 指定历史所属会话。
    循环中复用同一 Agent，每次 ask 自己加载历史，入口无需维护消息列表。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", action="store_true")
    parser.add_argument("--session", default="default")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s")
    if args.index:
        from model.factory import get_embedding_model
        from rag.vector_store import index_documents, open_store

        embedding = get_embedding_model()
        store = open_store("knowledge", embedding)
        chunk_count = index_documents(store)
        print("知识片段数", chunk_count)
        return

    agent = ReactAgent()
    while True:
        try:
            question = input("你（空行退出）> ").strip()
        except EOFError:
            break
        if not question:
            break
        try:
            answer = agent.ask(question, args.session)
            print(answer)
        except Exception as exc:
            print(f"本轮失败：{type(exc).__name__}，请检查模型、工具或本地存储。")


if __name__ == "__main__":
    main()
