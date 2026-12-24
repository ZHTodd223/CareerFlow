"""邮件增量同步：拉取、解析结果落库、去重、单封失败记录重试、最后原子推进游标。"""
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
    MailSyncFailure,
    MailSyncResult,
)
from career.mail.provider import MailProvider
from career.mail.repository import MailRepository, MailStorageError


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _uid_list_text(uids: list[int]) -> str:
    return ", ".join(str(uid) for uid in uids)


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

    def _retry_failed_messages(
        self,
        mailbox: MailboxKey,
        uid_validity: int,
        existing_by_uid: dict[int, MailSyncFailure],
        retry_candidates: list[MailSyncFailure],
        updated_at: datetime,
    ) -> tuple[
        dict[int, MailMessage],
        dict[int, MailSyncFailure],
        list[int],
        list[int],
        int,
        str,
    ]:
        """按 UID 重试历史失败邮件，返回成功、仍失败、恢复、尝试数量与网络失败说明。"""
        if not retry_candidates:
            return {}, {}, [], [], 0, ""
        requested_uids = [failure.uid for failure in retry_candidates]
        try:
            result = self._provider.fetch_uids(
                mailbox, uid_validity, requested_uids
            )
        except Exception as exc:
            detail = str(exc) if isinstance(exc, MailError) else type(exc).__name__
            return (
                {},
                {},
                [],
                [],
                0,
                f"重试历史失败邮件时读取邮箱失败（{detail}），失败记录保留，下次同步将重试。",
            )
        if not isinstance(result, MailFetchResult):
            return (
                {},
                {},
                [],
                [],
                0,
                "重试历史失败邮件时邮件来源未返回 MailFetchResult，失败记录保留，下次同步将重试。",
            )
        if result.mailbox != mailbox:
            return (
                {},
                {},
                [],
                [],
                0,
                "重试历史失败邮件时邮件来源返回了其他账户或文件夹的结果，失败记录保留，下次同步将重试。",
            )
        if result.status in (MailFetchStatus.FAILED, MailFetchStatus.UNAVAILABLE):
            reason = result.message or "邮箱当前不可用"
            return (
                {},
                {},
                [],
                [],
                0,
                f"重试历史失败邮件失败（{reason}），失败记录保留，下次同步将重试。",
            )
        if result.status is not MailFetchStatus.OK:
            return (
                {},
                {},
                [],
                [],
                0,
                "重试历史失败邮件未返回有效结果，失败记录保留，下次同步将重试。",
            )
        if result.uid_validity != uid_validity or result.uid_validity_changed:
            return (
                {},
                {},
                [],
                [],
                0,
                "重试历史失败邮件时发现 UIDVALIDITY 已变化，失败记录暂保留，下次同步将重扫该文件夹。",
            )

        requested = set(requested_uids)
        retry_failed = {
            uid for uid in result.parse_failed_uids if uid in requested
        }
        recovered: dict[int, MailMessage] = {}
        for message in result.messages:
            if message.uid not in requested:
                continue
            if message.mailbox != mailbox or message.uid_validity != uid_validity:
                retry_failed.add(message.uid)
                recovered.pop(message.uid, None)
                continue
            if message.uid not in retry_failed and message.uid not in recovered:
                recovered[message.uid] = message
        for uid in requested_uids:
            if uid not in recovered and uid not in retry_failed:
                retry_failed.add(uid)

        failure_updates: dict[int, MailSyncFailure] = {}
        for uid in sorted(retry_failed):
            previous = existing_by_uid.get(uid)
            if previous is None:
                failure_updates[uid] = MailSyncFailure(
                    mailbox=mailbox,
                    uid=uid,
                    uid_validity=uid_validity,
                    error="邮件解析失败",
                    attempts=1,
                    first_failed_at=updated_at,
                    last_failed_at=updated_at,
                )
            else:
                failure_updates[uid] = MailSyncFailure(
                    mailbox=mailbox,
                    uid=uid,
                    uid_validity=uid_validity,
                    error="邮件解析失败",
                    attempts=previous.attempts + 1,
                    first_failed_at=previous.first_failed_at,
                    last_failed_at=updated_at,
                )
        return (
            recovered,
            failure_updates,
            sorted(retry_failed),
            sorted(recovered),
            len(requested_uids),
            "",
        )

    def sync_once(self, mailbox: MailboxKey) -> MailSyncResult:
        """拉取一个文件夹的增量并提交，先写邮件/失败记录后在同一事务写游标。

        重复调用幂等；整体拉取失败不改游标；单封解析失败会持久化失败记录并让游标
        越过该 UID 继续推进，后续同步按 UID 重试失败邮件，不阻塞新邮件同步。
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
        try:
            stored_failures = self._repository.list_failures(mailbox)
        except (MailStorageError, MailCursorError):
            return self._failed_result(
                mailbox,
                stored_cursor,
                uid_validity=(
                    stored_cursor.uid_validity if stored_cursor else 1
                ),
                message="读取邮件失败记录失败，未访问邮箱。",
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

        processed_uids = sorted(set(successes) | failed_uids)
        fetched_count = len(processed_uids)
        main_failed_uids = sorted(failed_uids)
        # 单封解析失败不再阻塞游标：游标推进到本批已处理的最大 UID，失败记录单独保留。
        new_last_uid = max([baseline, *processed_uids])

        try:
            updated_at = self._clock()
            if (
                not isinstance(updated_at, datetime)
                or updated_at.tzinfo is None
                or updated_at.utcoffset() is None
            ):
                raise MailError("clock 必须返回带时区的 datetime")
        except (MailStorageError, MailError, ValueError, TypeError):
            return self._failed_result(
                mailbox,
                stored_cursor,
                uid_validity=fetched_result.uid_validity,
                message="邮件入库失败，本批邮件与游标均未提交，下次将重试。",
                fetched=fetched_count,
                parse_failed=len(main_failed_uids),
                rescan_triggered=rescan_triggered,
            )

        existing_by_uid = {
            failure.uid: failure
            for failure in stored_failures
            if failure.uid_validity == fetched_result.uid_validity
        }
        messages_by_uid: dict[int, MailMessage] = dict(successes)
        resolved_uids: set[int] = {
            uid for uid in existing_by_uid if uid in successes
        }
        failure_updates: dict[int, MailSyncFailure] = {}
        for uid in main_failed_uids:
            previous = existing_by_uid.get(uid)
            if previous is None:
                failure_updates[uid] = MailSyncFailure(
                    mailbox=mailbox,
                    uid=uid,
                    uid_validity=fetched_result.uid_validity,
                    error="邮件解析失败",
                    attempts=1,
                    first_failed_at=updated_at,
                    last_failed_at=updated_at,
                )
            else:
                failure_updates[uid] = MailSyncFailure(
                    mailbox=mailbox,
                    uid=uid,
                    uid_validity=fetched_result.uid_validity,
                    error="邮件解析失败",
                    attempts=previous.attempts + 1,
                    first_failed_at=previous.first_failed_at,
                    last_failed_at=updated_at,
                )

        # 优先重试最久未尝试的失败记录；同时间按 UID 稳定排序，避免较大 UID 长期饥饿。
        retry_candidates = sorted(
            (
                failure
                for uid, failure in existing_by_uid.items()
                if uid not in successes and uid not in failed_uids
            ),
            key=lambda failure: (failure.last_failed_at, failure.uid),
        )[: self._rescan_max_messages]
        (
            retried_messages,
            retry_failure_updates,
            retry_failed_uids,
            retry_recovered_uids,
            retry_fetched_count,
            retry_error_note,
        ) = self._retry_failed_messages(
            mailbox,
            fetched_result.uid_validity,
            existing_by_uid,
            retry_candidates,
            updated_at,
        )
        messages_by_uid.update(retried_messages)
        failure_updates.update(retry_failure_updates)
        resolved_uids.update(retry_recovered_uids)

        unresolved_uids = (
            {uid for uid in existing_by_uid if uid not in resolved_uids}
            | set(failure_updates)
        )
        parse_failed_count = len(unresolved_uids)
        messages_to_store = [
            messages_by_uid[uid] for uid in sorted(messages_by_uid)
        ]
        total_fetched = fetched_count + retry_fetched_count

        try:
            cursor = MailCursor(
                mailbox=mailbox,
                uid_validity=fetched_result.uid_validity,
                last_uid=new_last_uid,
                updated_at=updated_at,
            )
            failure_records = [
                failure_updates[uid] for uid in sorted(failure_updates)
            ]
            resolved_list = sorted(resolved_uids)
            if failure_records or resolved_list:
                inserted = self._repository.commit_sync(
                    messages_to_store,
                    cursor,
                    failure_updates=failure_records,
                    resolved_failure_uids=resolved_list,
                )
            else:
                inserted = self._repository.commit_sync(
                    messages_to_store, cursor
                )
        except (MailStorageError, MailError, ValueError, TypeError):
            return self._failed_result(
                mailbox,
                stored_cursor,
                uid_validity=fetched_result.uid_validity,
                message="邮件入库失败，本批邮件与游标均未提交，下次将重试。",
                fetched=total_fetched,
                parse_failed=parse_failed_count,
                rescan_triggered=rescan_triggered,
            )

        if unresolved_uids:
            status = MailFetchStatus.PARTIAL
        elif total_fetched:
            status = MailFetchStatus.OK
        else:
            status = MailFetchStatus.EMPTY

        notes: list[str] = []
        if fetched_result.message:
            notes.append(fetched_result.message)
        if main_failed_uids:
            prefix = (
                "其余邮件已保存，"
                if successes or retried_messages
                else "本批无其他可保存邮件，"
            )
            notes.append(
                f"部分邮件解析失败（UID {_uid_list_text(main_failed_uids)}）；"
                f"{prefix}失败记录已保留，游标已推进到 UID {new_last_uid}，"
                "下次同步将重试失败邮件。"
            )
        if retry_failed_uids:
            notes.append(
                f"重试历史失败邮件后 UID {_uid_list_text(retry_failed_uids)} 仍解析失败，"
                "失败记录继续保留，下次同步将重试。"
            )
        if retry_recovered_uids:
            notes.append(
                f"已重试恢复历史失败邮件 UID {_uid_list_text(retry_recovered_uids)}。"
            )
        if retry_error_note:
            notes.append(retry_error_note)
        if rescan_triggered and scope is not None and scope.truncated:
            notes.append("UIDVALIDITY 已变化，本批重扫被截断；下次从新游标继续重扫。")

        return MailSyncResult(
            status=status,
            mailbox=mailbox,
            uid_validity=fetched_result.uid_validity,
            fetched=total_fetched,
            new_messages=inserted,
            duplicates=len(messages_to_store) - inserted,
            parse_failed=parse_failed_count,
            cursor_advanced_to=new_last_uid,
            cursor_blocked_by_uid=None,
            rescan_triggered=rescan_triggered,
            message=" ".join(notes),
        )
