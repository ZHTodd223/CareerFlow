"""只读邮件来源的最小抽象。"""
from abc import ABC, abstractmethod

from career.mail.models import MailboxKey, MailCursor, MailFetchResult


class MailProvider(ABC):
    """只读邮件来源的最小接口。不提供发送、删除、标记已读或移动邮件。"""

    @abstractmethod
    def fetch_since(
        self,
        mailbox: MailboxKey,
        cursor: MailCursor | None,
        *,
        limit: int = 50,
    ) -> MailFetchResult:
        """按游标拉取一个文件夹的增量。

        cursor=None 表示该文件夹首次同步：从当前最新 UID 起向前取最近 limit 封。
        cursor 非 None 但 UIDVALIDITY 与文件夹当前值不一致时，必须返回
        uid_validity_changed=True 并给出重扫 scope，不得沿用旧 UID。
        """
