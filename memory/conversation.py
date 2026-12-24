"""本地教学版。每行保存一轮完整问答，失败时不会留下半轮。"""
import json
from pathlib import Path

from config import ROOT


class Conversation:
    """用 JSONL 保存和读取完整问答，当前适用于本机顺序写入。"""

    def __init__(self, path: Path = ROOT / ".runtime" / "turns.jsonl"):
        """指定记录路径。构造时不创建文件，测试可传入临时目录下的路径。"""
        self.path = path

    def save(self, user, session, question, answer, *, metadata=None):
        """追加一轮问答，无返回值。

        user 和 session 用于后续筛选。ensure_ascii=False 保留可读中文，
        JSON 编码会转义正文换行，因此一轮记录在文件中仍占一行。
        metadata 可选保存该轮生成时的授权上下文标记，供 history 过滤旧敏感历史。
        写入错误会向上传播；这里没有提供并发事务或损坏文件恢复机制。
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        turn = {
            "user": user,
            "session": session,
            "question": question,
            "answer": answer,
        }
        if metadata:
            turn["metadata"] = metadata
        serialized_turn = json.dumps(turn, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as file:
            # 换行是 JSONL 的记录分隔符，一轮问答必须保持在同一行。
            file.write(serialized_turn + "\n")

    def sessions(self, user):
        """返回指定用户的会话字典，键为会话 ID，值为按写入顺序排列的问答。

        文件不存在时返回空字典。会话标识由入口传入，模型不能指定用户身份。
        读取时保留完整轮次，供界面展示和 history 进一步截取。
        """
        result = {}
        if not self.path.exists():
            return result

        with self.path.open(encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue

                turn = json.loads(line)
                if turn["user"] != user:
                    continue

                # 同一会话可能有多轮：第一次先创建列表，后续轮次按读取顺序追加。
                session_id = turn["session"]
                if session_id not in result:
                    result[session_id] = []
                result[session_id].append(turn)
        return result

    def history(self, user, session, limit, *, authorization_token=None):
        """取当前会话最近 limit 轮，转为模型接受的角色消息列表。

        每轮拆成 user、assistant 两条消息。会话不存在时返回空列表。
        调用方应传入正数 limit，配置层已对此作约束。
        指定 authorization_token 时仅回放授权上下文完全一致的轮次；
        授权变更、撤销或缺少标记的旧轮次不会再次发送给模型。
        """
        # 截取的是当前会话的轮数，而非所有会话的最后若干条消息。
        sessions = self.sessions(user)
        all_turns = sessions.get(session, [])
        if authorization_token is not None:
            all_turns = [
                turn
                for turn in all_turns
                if isinstance(turn.get("metadata"), dict)
                and turn["metadata"].get("authorization_token") == authorization_token
            ]
        recent_turns = all_turns[-limit:]

        messages = []
        for turn in recent_turns:
            # 每一轮问答要还原为模型消息协议中的两条消息，顺序不能颠倒。
            user_message = {"role": "user", "content": turn["question"]}
            assistant_message = {"role": "assistant", "content": turn["answer"]}
            messages.append(user_message)
            messages.append(assistant_message)
        return messages
