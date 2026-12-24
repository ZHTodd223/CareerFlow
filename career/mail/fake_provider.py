"""测试用邮件来源：从内存列表返回已解析邮件，不访问网络。"""
from career.mail.models import (
    MailboxKey,
    MailCursor,
    MailFetchResult,
    MailFetchStatus,
    MailMessage,
    MailScanScope,
)
from career.mail.provider import MailProvider


class FakeMailProvider(MailProvider):
    """可模拟成功、空、失败、异常、UIDVALIDITY 变化与单封解析失败。

    ``parse_failed_uids`` 中的 UID 仍须出现在 ``messages`` 列表中（作为被拉取
    的原始批次），返回时这些 UID 不进入 messages，而放入 parse_failed_uids。
    """

    def __init__(
        self,
        messages: list[MailMessage] | None = None,
        *,
        uid_validity: int = 1,
        status: MailFetchStatus = MailFetchStatus.OK,
        error: Exception | None = None,
        message: str = "合成失败",
        parse_failed_uids: set[int] | None = None,
    ) -> None:
        self.messages = list(messages or [])
        self.uid_validity = uid_validity
        self.status = status
        self.error = error
        self.message = message
        self.parse_failed_uids = set(parse_failed_uids or ())
        self.calls: list[MailCursor | None] = []
        self.retry_calls: list[tuple[MailboxKey, int, list[int]]] = []
        self.retry_error: Exception | None = None

    def fetch_since(
        self,
        mailbox: MailboxKey,
        cursor: MailCursor | None,
        *,
        limit: int = 50,
    ) -> MailFetchResult:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit 必须是正整数")
        self.calls.append(cursor)
        if self.error is not None:
            raise self.error
        if self.status != MailFetchStatus.OK:
            return MailFetchResult(
                status=self.status,
                mailbox=mailbox,
                uid_validity=self.uid_validity,
                message=self.message,
            )

        changed = cursor is not None and cursor.uid_validity != self.uid_validity
        ordered = sorted(
            (item for item in self.messages if item.mailbox == mailbox),
            key=lambda item: item.uid,
        )
        scope: MailScanScope | None = None
        if changed:
            eligible = ordered
            selected = eligible[:limit]
            scope = MailScanScope(
                mailbox=mailbox,
                uid_validity=self.uid_validity,
                from_uid=1,
                to_uid=selected[-1].uid if selected else None,
                truncated=len(eligible) > len(selected),
            )
        elif cursor is None:
            # 首次同步：从最新 UID 向前取最近 limit 封，返回时按 UID 升序。
            selected = ordered[-limit:]
        else:
            selected = [item for item in ordered if item.uid > cursor.last_uid][:limit]

        if not selected:
            return MailFetchResult(
                status=MailFetchStatus.EMPTY,
                mailbox=mailbox,
                uid_validity=self.uid_validity,
                uid_validity_changed=changed,
                scope=scope,
            )

        failed_uids = sorted(
            item.uid for item in selected if item.uid in self.parse_failed_uids
        )
        parsed = [item for item in selected if item.uid not in self.parse_failed_uids]
        return MailFetchResult(
            status=MailFetchStatus.OK,
            mailbox=mailbox,
            uid_validity=self.uid_validity,
            messages=parsed,
            uid_validity_changed=changed,
            scope=scope,
            parse_failed_uids=failed_uids,
        )

    def fetch_uids(
        self,
        mailbox: MailboxKey,
        uid_validity: int,
        uids: list[int],
    ) -> MailFetchResult:
        requested = sorted(set(uids))
        self.retry_calls.append((mailbox, uid_validity, list(requested)))
        if self.retry_error is not None:
            raise self.retry_error
        if self.error is not None:
            raise self.error
        if self.status != MailFetchStatus.OK:
            status = (
                self.status
                if self.status in (MailFetchStatus.FAILED, MailFetchStatus.UNAVAILABLE)
                else MailFetchStatus.EMPTY
            )
            return MailFetchResult(
                status=status,
                mailbox=mailbox,
                uid_validity=self.uid_validity,
                message=self.message,
            )
        if self.uid_validity != uid_validity:
            return MailFetchResult(
                status=MailFetchStatus.FAILED,
                mailbox=mailbox,
                uid_validity=self.uid_validity,
                message="UIDVALIDITY 已变化，旧失败邮件记录不再适用。",
            )
        by_uid = {
            item.uid: item for item in self.messages if item.mailbox == mailbox
        }
        if not requested:
            return MailFetchResult(
                status=MailFetchStatus.EMPTY,
                mailbox=mailbox,
                uid_validity=uid_validity,
            )
        failed_uids = sorted(
            uid
            for uid in requested
            if uid not in by_uid or uid in self.parse_failed_uids
        )
        parsed = [
            by_uid[uid]
            for uid in requested
            if uid in by_uid and uid not in self.parse_failed_uids
        ]
        return MailFetchResult(
            status=MailFetchStatus.OK,
            mailbox=mailbox,
            uid_validity=uid_validity,
            messages=parsed,
            parse_failed_uids=failed_uids,
        )
