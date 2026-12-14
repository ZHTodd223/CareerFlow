"""长期偏好跨会话共享，限定在指定用户内。"""
from hashlib import sha256

from langchain_core.tools import tool


def memory_tools(store, user: str, k: int):
    # 闭包绑定可信的 user，模型只能给出记忆内容和检索词。
    @tool
    def save_memory(content: str) -> str:
        """仅在用户明确要求记住某项偏好时，保存这条偏好。"""
        content = content.strip()
        if not content:
            return "内容为空，未保存"
        uid = sha256(f"{user}\0{content}".encode()).hexdigest()
        if store.get(ids=[uid])["ids"]:
            return "偏好已经存在"
        store.add_texts([content], ids=[uid], metadatas=[{"user": user}])
        return "已保存偏好"

    @tool
    def recall_memory(query: str) -> str:
        """根据问题查询当前用户曾明确保存的偏好。"""
        hits = store.similarity_search(query, k=k, filter={"user": user})
        return "\n".join(doc.page_content for doc in hits) or "暂无记忆"

    return [save_memory, recall_memory]
