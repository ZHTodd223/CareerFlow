"""标准库 imaplib 的只读 IMAP 实现。

只调用登录、EXAMINE（select readonly=True）、UID SEARCH、UID FETCH BODY.PEEK[]
与 LOGOUT；不调用发送、删除、移动或标记已读命令。凭据只保存在实例私有字段。
"""
from collections.abc import Callable
import base64
from datetime import datetime
from email.utils import parsedate_to_datetime
import imaplib
import re
import ssl

from pydantic import SecretStr

from career.mail.models import (
    MailAccountConfig,
    MailboxKey,
    MailCursor,
    MailError,
    MailFetchResult,
    MailFetchStatus,
    MailMessage,
    MailParseError,
    MailScanScope,
)
from career.mail.parser import parse_message
from career.mail.provider import MailProvider

_UID_RE = re.compile(r"\bUID\s+(\d+)", re.IGNORECASE)
_FLAGS_RE = re.compile(r"\bFLAGS\s+\(([^)]*)\)", re.IGNORECASE)
_INTERNALDATE_RE = re.compile(r'\bINTERNALDATE\s+"([^"]+)"', re.IGNORECASE)
_DIGITS_RE = re.compile(r"\d+")


def _encode_modified_utf7(value: str) -> str:
    """RFC 3501 modified UTF-7：非 ASCII 文件夹名安全编码为 IMAP 可传输文本。"""
    output: list[str] = []
    pending: list[str] = []

    def flush_non_ascii() -> None:
        if not pending:
            return
        raw = "".join(pending).encode("utf-16-be")
        encoded = base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")
        output.append(f"&{encoded}-")
        pending.clear()

    for character in value:
        code = ord(character)
        if 0x20 <= code <= 0x7E:
            flush_non_ascii()
            output.append("&-" if character == "&" else character)
        else:
            pending.append(character)
    flush_non_ascii()
    return "".join(output)


def _imap_mailbox_argument(value: str) -> str:
    """校验并引用 mailbox 参数，拒绝控制字符，避免拼接出额外 IMAP 命令。"""
    if not value or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        raise ValueError("邮箱文件夹名包含非法控制字符")
    try:
        encoded = _encode_modified_utf7(value)
    except UnicodeEncodeError as exc:
        raise ValueError("邮箱文件夹名无法编码") from exc
    if all(character.isalnum() or character in "._-" for character in encoded):
        return encoded
    escaped = encoded.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _is_ok(response) -> bool:
    return bool(response) and response[0] in ("OK", b"OK")


class ImapMailProvider(MailProvider):
    """每个 fetch_since 新建一次只读会话；失败用四态结果表达，不抛出给上层。"""

    def __init__(
        self,
        config: MailAccountConfig,
        *,
        username: str,
        password: str | SecretStr,
        timeout: float = 30.0,
        imap_factory: Callable[..., imaplib.IMAP4] | None = None,
    ) -> None:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout 必须是正数秒")
        if config.use_ssl is not True:
            raise MailError("只允许通过 SSL/TLS 加密连接读取邮箱，禁止明文发送凭据")
        self._config = config
        self._username = username
        self._password = (
            password.get_secret_value()
            if isinstance(password, SecretStr)
            else str(password)
        )
        self._timeout = float(timeout)
        self._imap_factory = imap_factory

    def _connect(self):
        ssl_context = ssl.create_default_context()
        if self._imap_factory is not None:
            return self._imap_factory(
                self._config.host,
                self._config.port,
                timeout=self._timeout,
                ssl_context=ssl_context,
            )
        return imaplib.IMAP4_SSL(
            self._config.host,
            self._config.port,
            ssl_context=ssl_context,
            timeout=self._timeout,
        )

    @staticmethod
    def _logout(connection) -> None:
        if connection is None:
            return
        try:
            connection.logout()
        except (imaplib.IMAP4.error, OSError, TimeoutError):
            pass

    @staticmethod
    def _read_uid_validity(connection) -> int | None:
        _, data = connection.response("UIDVALIDITY")
        chunks = data if isinstance(data, (list, tuple)) else [data]
        for chunk in chunks:
            if isinstance(chunk, bytes):
                text = chunk.decode("ascii", errors="ignore")
            else:
                text = str(chunk or "")
            match = _DIGITS_RE.search(text)
            if match:
                value = int(match.group(0))
                if value >= 1:
                    return value
        return None

    @staticmethod
    def _search_uids(connection) -> tuple[bool, list[int]]:
        response = connection.uid("SEARCH", None, "ALL")
        if not _is_ok(response):
            return False, []
        data = response[1]
        chunks = data if isinstance(data, (list, tuple)) else [data]
        uids: set[int] = set()
        for chunk in chunks:
            if isinstance(chunk, bytes):
                text = chunk.decode("ascii", errors="ignore")
            else:
                text = str(chunk or "")
            uids.update(
                int(token)
                for token in text.split()
                if token.isdigit() and int(token) >= 1
            )
        return True, sorted(uids)

    @staticmethod
    def _parse_fetch_item(data) -> tuple[bytes, str, datetime | None] | None:
        raw: bytes | None = None
        header = ""
        for item in data or []:
            if isinstance(item, tuple) and len(item) >= 2:
                possible_header, payload = item[0], item[1]
                if isinstance(possible_header, bytes):
                    header = possible_header.decode("latin-1", errors="replace")
                elif isinstance(possible_header, str):
                    header = possible_header
                if isinstance(payload, bytes):
                    raw = payload
                elif isinstance(payload, bytearray):
                    raw = bytes(payload)
            elif isinstance(item, bytes) and not header:
                header = item.decode("latin-1", errors="replace")
        if raw is None:
            return None
        flags_match = _FLAGS_RE.search(header)
        flags = flags_match.group(1) if flags_match else ""
        internal_at: datetime | None = None
        date_match = _INTERNALDATE_RE.search(header)
        if date_match:
            try:
                parsed = parsedate_to_datetime(date_match.group(1))
            except (TypeError, ValueError, OverflowError):
                parsed = None
            if parsed is not None and parsed.tzinfo is not None and parsed.utcoffset() is not None:
                internal_at = parsed
        return raw, flags, internal_at

    def _fetch_one(
        self,
        connection,
        mailbox: MailboxKey,
        uid: int,
        uid_validity: int,
    ) -> MailMessage:
        response = connection.uid(
            "FETCH", str(uid), "(UID FLAGS INTERNALDATE BODY.PEEK[])"
        )
        if not _is_ok(response):
            raise MailParseError(f"无法读取 UID {uid} 的邮件原文")
        parsed_fetch = self._parse_fetch_item(response[1])
        if parsed_fetch is None:
            raise MailParseError(f"UID {uid} 的 FETCH 响应缺少邮件原文")
        raw, flags, internal_at = parsed_fetch
        return parse_message(
            raw,
            account_id=mailbox.account_id,
            mailbox=mailbox,
            uid=uid,
            uid_validity=uid_validity,
            is_read="\\seen" in flags.lower(),
            fallback_received_at=internal_at,
        )

    def _fetch_selected(
        self,
        connection,
        mailbox: MailboxKey,
        uids: list[int],
        uid_validity: int,
    ) -> tuple[list[MailMessage], list[int]]:
        messages: list[MailMessage] = []
        failed_uids: list[int] = []
        for uid in uids:
            try:
                messages.append(
                    self._fetch_one(connection, mailbox, uid, uid_validity)
                )
            except (MailError, ValueError, TypeError, KeyError):
                failed_uids.append(uid)
        return messages, failed_uids

    def probe_mailbox(self, mailbox_name: str) -> tuple[bool, str]:
        """最小只读检测：SSL 连接、登录、EXAMINE 目标文件夹，不拉取/修改任何邮件。

        不调用 UID SEARCH、FETCH 或 STORE；只确认登录与文件夹可访问。"""
        try:
            mailbox_argument = _imap_mailbox_argument(mailbox_name)
        except ValueError:
            return False, "邮箱文件夹名不合法，未连接服务器。"
        connection = None
        try:
            try:
                connection = self._connect()
            except (imaplib.IMAP4.error, OSError, TimeoutError) as exc:
                return False, f"无法连接邮箱服务（{type(exc).__name__}）。"
            try:
                login_response = connection.login(self._username, self._password)
            except imaplib.IMAP4.error:
                return False, "邮箱认证失败：授权码无效或已过期，请检查本地配置。"
            except UnicodeError:
                return False, "邮箱用户名或授权码包含无法安全发送的字符，请检查本地配置。"
            except (OSError, TimeoutError) as exc:
                return False, f"登录邮箱时网络异常（{type(exc).__name__}）。"
            if not _is_ok(login_response):
                return False, "邮箱认证失败：授权码无效或已过期，请检查本地配置。"
            try:
                selected = connection.select(mailbox_argument, readonly=True)
            except (imaplib.IMAP4.error, OSError, TimeoutError) as exc:
                return False, f"读取邮箱文件夹失败（{type(exc).__name__}）。"
            if not _is_ok(selected):
                return False, "邮箱文件夹不存在或当前不可访问。"
            return True, "IMAP 登录成功，目标文件夹可只读访问（未同步邮件、未修改已读状态）。"
        finally:
            self._logout(connection)

    def fetch_since(
       self,
       mailbox: MailboxKey,
       cursor: MailCursor | None,
       *,
       limit: int = 50,
   ) -> MailFetchResult:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit 必须是正整数")
        fallback_validity = cursor.uid_validity if cursor is not None else 1
        try:
            mailbox_argument = _imap_mailbox_argument(mailbox.mailbox)
        except ValueError:
            return MailFetchResult(
                status=MailFetchStatus.FAILED,
                mailbox=mailbox,
                uid_validity=fallback_validity,
                message="邮箱文件夹名不合法，未连接服务器。",
            )
        connection = None
        try:
            try:
                connection = self._connect()
            except (imaplib.IMAP4.error, OSError, TimeoutError) as exc:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message=f"无法连接邮箱服务（{type(exc).__name__}），未读取任何邮件。",
                )

            try:
                login_response = connection.login(self._username, self._password)
            except imaplib.IMAP4.error:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message="邮箱认证失败：授权码无效或已过期，请更新本地配置。",
                )
            except UnicodeError:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message="邮箱用户名或授权码包含无法安全发送的字符，请检查本地配置。",
                )
            except (OSError, TimeoutError) as exc:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message=f"登录邮箱时网络异常（{type(exc).__name__}）。",
                )
            if not _is_ok(login_response):
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message="邮箱认证失败：授权码无效或已过期，请更新本地配置。",
                )

            try:
                selected = connection.select(mailbox_argument, readonly=True)
                if not _is_ok(selected):
                    return MailFetchResult(
                        status=MailFetchStatus.UNAVAILABLE,
                        mailbox=mailbox,
                        uid_validity=fallback_validity,
                        message="邮箱文件夹不存在或当前不可用。",
                    )
                uid_validity = self._read_uid_validity(connection)
                if uid_validity is None:
                    return MailFetchResult(
                        status=MailFetchStatus.FAILED,
                        mailbox=mailbox,
                        uid_validity=fallback_validity,
                        message="邮箱服务器未返回有效的 UIDVALIDITY。",
                    )
                searched, all_uids = self._search_uids(connection)
                if not searched:
                    return MailFetchResult(
                        status=MailFetchStatus.FAILED,
                        mailbox=mailbox,
                        uid_validity=uid_validity,
                        message="读取邮箱 UID 列表失败。",
                    )

                changed = cursor is not None and cursor.uid_validity != uid_validity
                scope: MailScanScope | None = None
                if changed:
                    selected_uids = all_uids[:limit]
                    scope = MailScanScope(
                        mailbox=mailbox,
                        uid_validity=uid_validity,
                        from_uid=1,
                        to_uid=selected_uids[-1] if selected_uids else None,
                        truncated=len(all_uids) > len(selected_uids),
                    )
                elif cursor is None:
                    selected_uids = all_uids[-limit:]
                else:
                    selected_uids = [
                        uid for uid in all_uids if uid > cursor.last_uid
                    ][:limit]

                if not selected_uids:
                    return MailFetchResult(
                        status=MailFetchStatus.EMPTY,
                        mailbox=mailbox,
                        uid_validity=uid_validity,
                        uid_validity_changed=changed,
                        scope=scope,
                    )

                messages, failed_uids = self._fetch_selected(
                    connection, mailbox, selected_uids, uid_validity
                )
                return MailFetchResult(
                    status=MailFetchStatus.OK,
                    mailbox=mailbox,
                    uid_validity=uid_validity,
                    messages=messages,
                    uid_validity_changed=changed,
                    scope=scope,
                    parse_failed_uids=failed_uids,
                )
            except (imaplib.IMAP4.error, OSError, TimeoutError) as exc:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message=f"读取邮箱失败（{type(exc).__name__}），游标保持不变。",
                )
        finally:
            self._logout(connection)

    def fetch_uids(
        self,
        mailbox: MailboxKey,
        uid_validity: int,
        uids: list[int],
    ) -> MailFetchResult:
        if (
            isinstance(uid_validity, bool)
            or not isinstance(uid_validity, int)
            or uid_validity < 1
        ):
            raise ValueError("uid_validity 必须是正整数")
        if not isinstance(uids, list) or any(
            isinstance(uid, bool) or not isinstance(uid, int) or uid < 1
            for uid in uids
        ):
            raise ValueError("uids 必须是正整数 UID 列表")
        requested_uids = sorted(set(uids))
        if not requested_uids:
            return MailFetchResult(
                status=MailFetchStatus.EMPTY,
                mailbox=mailbox,
                uid_validity=uid_validity,
            )
        fallback_validity = uid_validity
        try:
            mailbox_argument = _imap_mailbox_argument(mailbox.mailbox)
        except ValueError:
            return MailFetchResult(
                status=MailFetchStatus.FAILED,
                mailbox=mailbox,
                uid_validity=fallback_validity,
                message="邮箱文件夹名不合法，未连接服务器。",
            )
        connection = None
        try:
            try:
                connection = self._connect()
            except (imaplib.IMAP4.error, OSError, TimeoutError) as exc:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message=f"无法连接邮箱服务（{type(exc).__name__}）。",
                )
            try:
                login_response = connection.login(self._username, self._password)
            except imaplib.IMAP4.error:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message="邮箱认证失败：授权码无效或已过期，请更新本地配置。",
                )
            except UnicodeError:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message="邮箱用户名或授权码包含无法安全发送的字符，请检查本地配置。",
                )
            except (OSError, TimeoutError) as exc:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message=f"登录邮箱时网络异常（{type(exc).__name__}）。",
                )
            if not _is_ok(login_response):
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message="邮箱认证失败：授权码无效或已过期，请更新本地配置。",
                )
            try:
                selected = connection.select(mailbox_argument, readonly=True)
                if not _is_ok(selected):
                    return MailFetchResult(
                        status=MailFetchStatus.UNAVAILABLE,
                        mailbox=mailbox,
                        uid_validity=fallback_validity,
                        message="邮箱文件夹不存在或当前不可用。",
                    )
                current_validity = self._read_uid_validity(connection)
                if current_validity is None:
                    return MailFetchResult(
                        status=MailFetchStatus.FAILED,
                        mailbox=mailbox,
                        uid_validity=fallback_validity,
                        message="邮箱服务器未返回有效的 UIDVALIDITY。",
                    )
                if current_validity != uid_validity:
                    return MailFetchResult(
                        status=MailFetchStatus.FAILED,
                        mailbox=mailbox,
                        uid_validity=current_validity,
                        message="UIDVALIDITY 已变化，旧失败邮件记录不再适用。",
                    )
                messages, failed_uids = self._fetch_selected(
                    connection, mailbox, requested_uids, current_validity
                )
                return MailFetchResult(
                    status=MailFetchStatus.OK,
                    mailbox=mailbox,
                    uid_validity=current_validity,
                    messages=messages,
                    parse_failed_uids=failed_uids,
                )
            except (imaplib.IMAP4.error, OSError, TimeoutError) as exc:
                return MailFetchResult(
                    status=MailFetchStatus.FAILED,
                    mailbox=mailbox,
                    uid_validity=fallback_validity,
                    message=f"读取邮箱失败（{type(exc).__name__}），失败记录保留。",
                )
        finally:
            self._logout(connection)
