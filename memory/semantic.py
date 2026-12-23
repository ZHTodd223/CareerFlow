"""长期偏好跨会话共享，限定在指定用户内。"""
from hashlib import sha256

from langchain_core.tools import tool


def memory_tools(store, user: str, k: int, *, enabled=None):
    """返回绑定指定用户的保存和召回工具。

    store 是偏好向量集合，k 是最多召回的条数。嵌套函数通过闭包保留这些对象，
    因此模型只需填写 content 或 query，不会获得切换用户的参数。
    enabled 是可选开关函数：设置页停用长期记忆后，已创建的 Agent 在下一次
    保存/召回前也会立即拒绝读写；不传时保持启用（兼容原调用）。
    """
    # 闭包绑定可信的 user，模型只能给出记忆内容和检索词。
    @tool
    def save_memory(content: str) -> str:
        """仅在用户明确要求记住某项偏好时，保存这条偏好。"""
        if enabled is not None and not enabled():
            return "长期记忆已停用，未保存偏好"
        content = content.strip()
        if not content:
            return "内容为空，未保存"
        memory_key = f"{user}\0{content}"
        preference_id = sha256(memory_key.encode()).hexdigest()
        # 用户和正文共同决定稳定 ID，同一用户的相同内容不会重复嵌入。
        existing = store.get(ids=[preference_id])
        if existing["ids"]:
            return "偏好已经存在"
        store.add_texts([content], ids=[preference_id], metadatas=[{"user": user}])
        return "已保存偏好"

    @tool
    def recall_memory(query: str) -> str:
        """根据问题查询当前用户曾明确保存的偏好。"""
        if enabled is not None and not enabled():
            return "长期记忆已停用，暂无记忆"
        hits = store.similarity_search(query, k=k, filter={"user": user})
        # filter 限定用户范围；向量相似度只用于排序，没有额外的相关性阈值。
        contents = []
        for doc in hits:
            contents.append(doc.page_content)

        result = "\n".join(contents)
        if not result:
            return "暂无记忆"
        return result

    return [save_memory, recall_memory]