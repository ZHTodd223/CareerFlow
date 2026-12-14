"""本地教学版。每行保存一轮完整问答，失败时不会留下半轮。"""
import json
from pathlib import Path

from config import ROOT


class Conversation:
    def __init__(self, path: Path = ROOT / ".runtime" / "turns.jsonl"):
        self.path = path

    def save(self, user, session, question, answer):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        turn = dict(user=user, session=session, question=question, answer=answer)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(turn, ensure_ascii=False) + "\n")

    def sessions(self, user):
        """先按用户分组。会话标识由入口传入，不由模型选择。"""
        result = {}
        if self.path.exists():
            with self.path.open(encoding="utf-8") as file:
                for line in file:
                    if not line.strip():
                        continue
                    turn = json.loads(line)
                    if turn["user"] == user:
                        result.setdefault(turn["session"], []).append(turn)
        return result

    def history(self, user, session, limit):
        # 截取的是当前会话的轮数，而非所有会话的最后若干条消息。
        turns = self.sessions(user).get(session, [])[-limit:]
        return [message for turn in turns for message in (
            {"role": "user", "content": turn["question"]},
            {"role": "assistant", "content": turn["answer"]},
        )]
