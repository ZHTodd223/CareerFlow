"""只读邮件来源的最小抽象。"""
from abc import ABC, abstractmethod

from career.mail.models import (
    MailboxKey,
    MailCursor,
    MailFetchError,
    MailFetchResult,
)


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

    def fetch_uids(
        self,
        mailbox: MailboxKey,
        uid_validity: int,
        uids: list[int],
    ) -> MailFetchResult:
        """按显式 UID 列表重试读取历史失败邮件；只读，不改变游标。

        逐封解析失败放入 parse_failed_uids；网络/协议整体失败返回 failed/unavailable。
        若当前 UIDVALIDITY 与请求不一致，应返回 failed 并回显新观测到的 UIDVALIDITY。
        旧的自定义来源可继承此默认实现：不重试但保留失败记录，不静默丢弃。
        """
        raise MailFetchError("邮件来源不支持按 UID 重试历史失败邮件")
