"""邮件增量同步：拉取、解析结果落库、去重、失败不跳洞、最后原子推进游标。"""
from collections.abc import Callable
from datetime import datetime, timezone

from career.mail.models import (
    MailboxKey,
    MailCursor,
    MailCursorError,
    MailError,
    MailFetchResult,
    MailFetchStatus,
    MailMessage,
    MailSyncResult,
)
from career.mail.provider import MailProvider
from career.mail.repository import MailRepository, MailStorageError


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MailSyncService:
    """单次同步的确定性状态机；定时轮询由外层按间隔重复调用 sync_once。"""

    def __init__(
        self,
        provider: MailProvider,
        repository: MailRepository,
        *,
        rescan_max_messages: int = 500,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if (
            isinstance(rescan_max_messages, bool)
            or not isinstance(rescan_max_messages, int)
            or rescan_max_messages < 1
        ):
            raise ValueError("rescan_max_messages 必须是正整数")
        self._provider = provider
        self._repository = repository
        self._rescan_max_messages = rescan_max_messages
        self._clock = clock or _utc_now

    @staticmethod
    def _failed_result(
        mailbox: MailboxKey,
        stored_cursor: MailCursor | None,
        *,
        status: MailFetchStatus = MailFetchStatus.FAILED,
        uid_validity: int,
        message: str,
        fetched: int = 0,
        parse_failed: int = 0,
        rescan_triggered: bool = False,
    ) -> MailSyncResult:
        return MailSyncResult(
            status=status,
            mailbox=mailbox,
            uid_validity=uid_validity,
            fetched=fetched,
            new_messages=0,
            duplicates=0,
            parse_failed=parse_failed,
            cursor_advanced_to=stored_cursor.last_uid if stored_cursor else 0,
            cursor_blocked_by_uid=None,
            rescan_triggered=rescan_triggered,
            message=message,
        )

    def sync_once(self, mailbox: MailboxKey) -> MailSyncResult:
        """拉取一个文件夹的增量并提交，先写邮件后在同一事务写游标。

        重复调用幂等；整体拉取失败不改游标；单封失败时不越过其 UID，但会保存
        同批已成功解析的邮件，下次重试时已存邮件按 message_id 计为 duplicates。
        """
        try:
            stored_cursor = self._repository.get_cursor(mailbox)
        except (MailStorageError, MailCursorError):
            return self._failed_result(
                mailbox,
                None,
                uid_validity=1,
                message="读取邮件处理进度失败，未访问邮箱。",
            )

        old_uid_validity = (
            stored_cursor.uid_validity if stored_cursor else 1
        )
        try:
            fetched_result = self._provider.fetch_since(
                mailbox,
                stored_cursor,
                limit=self._rescan_max_messages,
            )
        except Exception as exc:
            detail = str(exc) if isinstance(exc, MailError) else type(exc).__name__
            return self._failed_result(
                mailbox,
                stored_cursor,
                uid_validity=old_uid_validity,
                message=f"拉取邮件失败（{detail}），游标保持不变。",
            )

        if not isinstance(fetched_result, MailFetchResult):
            return self._failed_result(
                mailbox,
                stored_cursor,
                uid_validity=old_uid_validity,
                message="邮件来源未返回 MailFetchResult，游标保持不变。",
            )
        if fetched_result.mailbox != mailbox:
            return self._failed_result(
                mailbox,
                stored_cursor,
                uid_validity=old_uid_validity,
                message="邮件来源返回了其他账户或文件夹的结果，游标保持不变。",
            )
        if fetched_result.status in (
            MailFetchStatus.FAILED,
            MailFetchStatus.UNAVAILABLE,
        ):
            return self._failed_result(
                mailbox,
                stored_cursor,
                status=fetched_result.status,
                uid_validity=fetched_result.uid_validity,
                message=fetched_result.message,
                fetched=len(fetched_result.messages)
                + len(fetched_result.parse_failed_uids),
                parse_failed=len(fetched_result.parse_failed_uids),
            )

        validity_mismatch = (
            stored_cursor is not None
            and stored_cursor.uid_validity != fetched_result.uid_validity
        )
        rescan_triggered = bool(
            validity_mismatch
            or (stored_cursor is not None and fetched_result.uid_validity_changed)
        )
        scope = fetched_result.scope
        if rescan_triggered:
            if scope is None:
                return self._failed_result(
                    mailbox,
                    stored_cursor,
                    uid_validity=fetched_result.uid_validity,
                    message="UIDVALIDITY 已变化但缺少显式重扫范围，游标保持不变。",
                )
            if scope.truncated and scope.to_uid is None:
                return self._failed_result(
                    mailbox,
                    stored_cursor,
                    uid_validity=fetched_result.uid_validity,
                    message="重扫范围标记截断但缺少截止 UID，游标保持不变。",
                )
            baseline = scope.from_uid - 1
        else:
            baseline = stored_cursor.last_uid if stored_cursor else 0

        # 同一 UID 的失败优先于成功；UID 不在批次中的数值空洞不代表漏信。
        failed_uids = {
            uid for uid in fetched_result.parse_failed_uids if uid > baseline
        }
        successes: dict[int, MailMessage] = {}
        for message in fetched_result.messages:
            if message.uid <= baseline:
                continue
            if (
                message.mailbox != mailbox
                or message.uid_validity != fetched_result.uid_validity
            ):
                failed_uids.add(message.uid)
                successes.pop(message.uid, None)
                continue
            if message.uid not in failed_uids and message.uid not in successes:
                successes[message.uid] = message

        fetched_count = len(set(successes) | failed_uids)
        parse_failed_count = len(failed_uids)
        new_last_uid = baseline
        blocked_by: int | None = None
        for uid in sorted(set(successes) | failed_uids):
            if uid in failed_uids:
                if blocked_by is None:
                    blocked_by = uid
                continue
            if blocked_by is None:
                new_last_uid = uid

        messages_to_store = [successes[uid] for uid in sorted(successes)]
        try:
            updated_at = self._clock()
            if (
                not isinstance(updated_at, datetime)
                or updated_at.tzinfo is None
                or updated_at.utcoffset() is None
            ):
                raise MailError("clock 必须返回带时区的 datetime")
            cursor = MailCursor(
                mailbox=mailbox,
                uid_validity=fetched_result.uid_validity,
                last_uid=new_last_uid,
                updated_at=updated_at,
            )
            inserted = self._repository.commit_sync(messages_to_store, cursor)
        except (MailStorageError, MailError, ValueError, TypeError):
            return self._failed_result(
                mailbox,
                stored_cursor,
                uid_validity=fetched_result.uid_validity,
                message="邮件入库失败，本批邮件与游标均未提交，下次将重试。",
                fetched=fetched_count,
                parse_failed=parse_failed_count,
                rescan_triggered=rescan_triggered,
            )

        status = MailFetchStatus.OK if fetched_count else MailFetchStatus.EMPTY
        notes: list[str] = []
        if fetched_result.message:
            notes.append(fetched_result.message)
        if blocked_by is not None:
            notes.append(
                f"部分邮件解析失败；成功邮件已保存，游标在 UID {blocked_by} 处受阻，"
                "下次将重试失败邮件及其后的邮件。"
            )
        elif rescan_triggered and scope is not None and scope.truncated:
            notes.append("UIDVALIDITY 已变化，本批重扫被截断；下次从新游标继续重扫。")

        return MailSyncResult(
            status=status,
            mailbox=mailbox,
            uid_validity=fetched_result.uid_validity,
            fetched=fetched_count,
            new_messages=inserted,
            duplicates=len(messages_to_store) - inserted,
            parse_failed=parse_failed_count,
            cursor_advanced_to=new_last_uid,
            cursor_blocked_by_uid=blocked_by,
            rescan_triggered=rescan_triggered,
            message=" ".join(notes),
        )
