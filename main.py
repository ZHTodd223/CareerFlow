"""命令行聊天，或通过 --index 单独建立知识库。"""
import argparse
import logging

from agent.react_agent import ReactAgent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", action="store_true")
    parser.add_argument("--session", default="default")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s")
    if args.index:
        from model.factory import get_embedding_model
        from rag.vector_store import index_documents, open_store

        store = open_store("knowledge", get_embedding_model())
        print("知识片段数", index_documents(store))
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
            print(agent.ask(question, args.session))
        except Exception as exc:
            print(f"本轮失败：{type(exc).__name__}，请检查模型、工具或本地存储。")


if __name__ == "__main__":
    main()
