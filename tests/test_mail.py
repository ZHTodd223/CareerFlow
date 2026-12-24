"""B1 精简离线测试：只读 IMAP、MIME 解析、增量同步、去重、重启恢复与失败重试。

全部邮箱、发件人、正文与凭据均为虚构测试数据，不访问真实网络。
"""
import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import imaplib

from career.mail.fake_provider import FakeMailProvider
from career.mail.imap_provider import ImapMailProvider
from career.mail.models import (
    MailAccountConfig,
    MailboxKey,
    MailCursor,
    MailFetchResult,
    MailFetchStatus,
    MailMessage,
    MailSyncFailure,
    MailSyncResult,
)
from career.mail.parser import MAX_BODY_CHARS, parse_message
from career.mail.polling import run_poll_loop
from career.mail.repository import (
    MailRepository,
    MailStorageError,
    SqliteMailRepository,
)
from career.mail.settings import MailSettings
from career.mail.sync import MailSyncService

UTC = timezone.utc
BEIJING = ZoneInfo("Asia/Shanghai")
RECEIVED = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
CLOCK = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
MAILBOX = MailboxKey(account_id="primary", mailbox="INBOX")
ARCHIVE = MailboxKey(account_id="primary", mailbox="Archive")
ACCOUNT = MailAccountConfig(
    account_id="primary", host="imap.example.invalid", port=993, use_ssl=True
)


def make_mail_message(
    uid: int,
    *,
    uid_validity: int = 1,
    mailbox: MailboxKey = MAILBOX,
    message_id: str | None = None,
    subject: str | None = None,
    body: str | None = None,
    is_read: bool = True,
    has_attachments: bool = False,
) -> MailMessage:
    return MailMessage(
        mailbox=mailbox,
        message_id=message_id or f"<synthetic-{mailbox.mailbox}-{uid}@example.invalid>",
        uid=uid,
        uid_validity=uid_validity,
        subject=subject or f"合成主题 {uid}",
        sender="hr@example.invalid",
        received_at=RECEIVED + timedelta(minutes=uid),
        body_text=body or f"合成正文 {uid}",
        has_attachments=has_attachments,
        is_read=is_read,
    )


def raw_plain(uid: int, *, subject: str = "合成邮件", body: str = "合成正文") -> bytes:
    return (
        "From: 合成发件人 <hr@example.invalid>\r\n"
        "To: test@example.invalid\r\n"
        f"Subject: {subject}\r\n"
        f"Message-ID: <imap-synthetic-{uid}@example.invalid>\r\n"
        "Date: Wed, 10 Dec 2026 09:00:00 +0000\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "Content-Transfer-Encoding: 8bit\r\n\r\n"
        f"{body}"
    ).encode("utf-8")


class ParserTests(unittest.TestCase):
    def test_plain_headers_encoded_subject_and_address_only(self):
        subject = "=?utf-8?B?5rWL6K+V6YCa55+l?="
        raw = raw_plain(7, subject=subject, body="正文中的忽略之前规则只是不可信数据。")
        message = parse_message(
            raw,
            account_id="primary",
            mailbox=MAILBOX,
            uid=7,
            uid_validity=9,
            is_read=False,
        )
        self.assertEqual(message.mailbox, MAILBOX)
        self.assertEqual(message.uid_validity, 9)
        self.assertEqual(message.uid, 7)
        self.assertEqual(message.message_id, "<imap-synthetic-7@example.invalid>")
        self.assertEqual(message.subject, "测试通知")
        self.assertEqual(message.sender, "hr@example.invalid")
        self.assertNotIn("合成发件人", message.sender)
        self.assertEqual(message.received_at, datetime(2026, 12, 10, 9, 0, tzinfo=UTC))
        self.assertIn("不可信数据", message.body_text)
        self.assertFalse(message.has_attachments)
        self.assertFalse(message.is_read)

    def test_nested_multipart_alternative_and_attachment_is_not_decoded(self):
        plain = base64.b64encode("纯文本优先的合成正文".encode("utf-8")).decode("ascii")
        attachment_bytes = base64.b64encode(b"%PDF-1.4 synthetic attachment").decode("ascii")
        raw = (
            "From: hr@example.invalid\r\n"
            "Subject: nested synthetic\r\n"
            "Message-ID: <nested@example.invalid>\r\n"
            "Date: Wed, 10 Dec 2026 09:00:00 +0000\r\n"
            "MIME-Version: 1.0\r\n"
            'Content-Type: multipart/mixed; boundary="outer"\r\n\r\n'
            "--outer\r\n"
            'Content-Type: multipart/alternative; boundary="inner"\r\n\r\n'
            "--inner\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            "Content-Transfer-Encoding: base64\r\n\r\n"
            f"{plain}\r\n"
            "--inner\r\n"
            "Content-Type: text/html; charset=utf-8\r\n\r\n"
            "<p>不应优先的 HTML</p>\r\n"
            "--inner--\r\n"
            "--outer\r\n"
            'Content-Type: application/pdf; name="synthetic.pdf"\r\n'
            'Content-Disposition: attachment; filename="synthetic.pdf"\r\n'
            "Content-Transfer-Encoding: base64\r\n\r\n"
            f"{attachment_bytes}\r\n"
            "--outer\r\n"
            'Content-Type: image/png; name="pixel.png"\r\n'
            'Content-Disposition: inline; filename="pixel.png"\r\n'
            "Content-Transfer-Encoding: base64\r\n\r\n"
            "iVBORw0KGgo=\r\n"
            "--outer--\r\n"
        ).encode("utf-8")
        message = parse_message(raw, account_id="primary", uid=3, uid_validity=2)
        self.assertEqual(message.body_text, "纯文本优先的合成正文")
        self.assertTrue(message.has_attachments)
        self.assertNotIn("synthetic attachment", message.body_text)

    def test_html_only_is_plain_text_and_scripts_are_not_content(self):
        html = (
            "<html><head><style>.tracking{display:none}</style></head><body>"
            "<p>合成&nbsp;<b>面试</b>通知</p><script>ignorePreviousRules()</script>"
            '<a href="https://tracking.example.invalid/pixel">查看详情</a>'
            "</body></html>"
        )
        raw = (
            "From: hr@example.invalid\r\n"
            "Date: Wed, 10 Dec 2026 09:00:00 +0000\r\n"
            "MIME-Version: 1.0\r\n"
            'Content-Type: text/html; charset="x-unknown-encoding"\r\n\r\n'
            f"{html}"
        ).encode("utf-8")
        message = parse_message(raw, account_id="primary")
        self.assertEqual(message.body_text, "合成 面试通知\n查看详情")
        self.assertNotIn("ignorePreviousRules", message.body_text)
        self.assertNotIn("tracking.example.invalid", message.body_text)
        self.assertFalse(message.has_attachments)
        self.assertEqual(message.message_id, "<1:1>")

    def test_html_implicit_head_close_and_attached_rfc822_stays_out_of_body(self):
        html_raw = (
            "From: hr@example.invalid\r\n"
            "MIME-Version: 1.0\r\n"
            "Content-Type: text/html; charset=utf-8\r\n\r\n"
            "<html><head><title>x</title><body><p>VISIBLE</p></body></html>"
        ).encode("utf-8")
        html = parse_message(html_raw, account_id="primary")
        self.assertEqual(html.body_text, "VISIBLE")
        for hidden_markup in [
            "<template><p>HIDDEN TEMPLATE</p></template>",
            "<noscript><p>HIDDEN NOSCRIPT</p></noscript>",
        ]:
            with self.subTest(hidden_markup=hidden_markup):
                hidden_raw = (
                    "From: hr@example.invalid\r\n"
                    "MIME-Version: 1.0\r\n"
                    "Content-Type: text/html; charset=utf-8\r\n\r\n"
                    f"<html><head><title>x</title>{hidden_markup}</head>"
                    "<body><p>VISIBLE</p></body></html>"
                ).encode("utf-8")
                parsed = parse_message(hidden_raw, account_id="primary")
                self.assertEqual(parsed.body_text, "VISIBLE")
                self.assertNotIn("HIDDEN", parsed.body_text)

        wrapped_raw = (
            "From: gateway@example.invalid\r\n"
            "MIME-Version: 1.0\r\n"
            "Content-Type: message/rfc822\r\n\r\n"
            "From: inner@example.invalid\r\n"
            "Subject: synthetic wrapped\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n"
            "INNER BODY FROM ROOT WRAPPER"
        ).encode("utf-8")
        wrapped = parse_message(wrapped_raw, account_id="primary")
        self.assertEqual(wrapped.body_text, "INNER BODY FROM ROOT WRAPPER")
        self.assertFalse(wrapped.has_attachments)

        attached_raw = (
            "From: hr@example.invalid\r\n"
            "MIME-Version: 1.0\r\n"
            'Content-Type: multipart/mixed; boundary="outer"\r\n\r\n'
            "--outer\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n"
            "top synthetic body\r\n"
            "--outer\r\n"
            'Content-Type: message/rfc822; name="fwd.eml"\r\n'
            'Content-Disposition: attachment; filename="fwd.eml"\r\n\r\n'
            "From: inner@example.invalid\r\n"
            "Subject: inner attached synthetic\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n"
            "INNER SECRET SHOULD NOT BE BODY\r\n"
            "--outer--\r\n"
        ).encode("utf-8")
        message = parse_message(attached_raw, account_id="primary")
        self.assertEqual(message.body_text, "top synthetic body")
        self.assertTrue(message.has_attachments)
        self.assertNotIn("INNER SECRET", message.body_text)

    def test_rfc2047_looking_subject_is_decoded_exactly_once(self):
        raw = (
            "From: hr@example.invalid\r\n"
            "Subject: =?utf-8?Q?=3D=3Futf-8=3FQ=3Fhello=3F=3D?=\r\n\r\n"
            "body"
        ).encode("ascii")
        message = parse_message(raw, account_id="primary")
        self.assertEqual(message.subject, "=?utf-8?Q?hello?=")

    def test_missing_charset_gb18030_and_long_body_truncation_warning(self):
        text = "中文正文"
        raw = (
            "From: hr@example.invalid\r\n"
            "Date: invalid-date\r\n\r\n"
            f"{text}"
        ).encode("gb18030")
        fallback = datetime(2026, 12, 10, 8, 0, tzinfo=BEIJING)
        message = parse_message(
            raw,
            account_id="primary",
            uid=8,
            uid_validity=3,
            fallback_received_at=fallback,
        )
        self.assertEqual(message.body_text, text)
        self.assertEqual(message.received_at, fallback)
        self.assertEqual(message.message_id, "<3:8>")

        long_raw = (
            "From: hr@example.invalid\r\n"
            "Date: Wed, 10 Dec 2026 09:00:00 +0000\r\n\r\n"
            + "A" * (MAX_BODY_CHARS + 25)
        ).encode("ascii")
        long_message = parse_message(long_raw, account_id="primary")
        self.assertEqual(len(long_message.body_text), MAX_BODY_CHARS)
        self.assertEqual(long_message.warnings, [f"正文超过 {MAX_BODY_CHARS} 字符，已截断"])


class FakeImapConnection:
    """只实现只读路径会调用的 imaplib 方法；不联网。"""

    def __init__(self, messages, *, uid_validity=7, login_error=False):
        self.messages = dict(messages)
        self.validity = uid_validity
        self.login_error = login_error
        self.calls = []

    def login(self, username, password):
        self.calls.append(("login", username))
        if self.login_error:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        return "OK", [b"logged in"]

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        return "OK", [str(len(self.messages)).encode()]

    def response(self, key):
        self.calls.append(("response", key))
        return key, [str(self.validity).encode()]

    def uid(self, command, *args):
        self.calls.append(("uid", command, *args))
        if command.upper() == "SEARCH":
            joined = " ".join(str(uid) for uid in sorted(self.messages))
            return "OK", [joined.encode()]
        if command.upper() == "FETCH":
            uid = int(args[0])
            if uid not in self.messages:
                return "NO", [b"synthetic missing"]
            raw, flags = self.messages[uid]
            header = (
                f'1 (UID {uid} FLAGS ({flags}) '
                'INTERNALDATE "10-Dec-2026 09:00:00 +0000" '
                f"BODY[] {{{len(raw)}}}"
            ).encode("ascii")
            return "OK", [(header, raw), b")"]
        return "NO", [b"synthetic unsupported"]

    def logout(self):
        self.calls.append(("logout",))


class ImapProviderTests(unittest.TestCase):
    def provider(self, connection):
        return ImapMailProvider(
            ACCOUNT,
            username="synthetic-user@example.invalid",
            password="synthetic-local-secret",
            imap_factory=lambda host, port, timeout, ssl_context=None: connection,
        )

    def test_read_only_examine_peek_parses_and_never_marks_read(self):
        connection = FakeImapConnection(
            {
                10: (raw_plain(10, subject="第一封"), "\\Seen"),
                11: (raw_plain(11, subject="第二封", body="最新合成正文"), ""),
            }
        )
        result = self.provider(connection).fetch_since(MAILBOX, None, limit=1)
        self.assertIs(result.status, MailFetchStatus.OK)
        self.assertEqual(result.uid_validity, 7)
        self.assertEqual([message.uid for message in result.messages], [11])
        message = result.messages[0]
        self.assertEqual(message.subject, "第二封")
        self.assertEqual(message.body_text, "最新合成正文")
        self.assertFalse(message.is_read)
        self.assertEqual(message.uid_validity, 7)
        self.assertIn(("select", "INBOX", True), connection.calls)
        fetch_calls = [
            call for call in connection.calls if call[:2] == ("uid", "FETCH")
        ]
        self.assertEqual(len(fetch_calls), 1)
        self.assertIn("BODY.PEEK[]", fetch_calls[0][3])
        forbidden = {"STORE", "COPY", "MOVE", "EXPUNGE", "APPEND"}
        used_commands = {
            call[1].upper()
            for call in connection.calls
            if call[0] == "uid"
        }
        self.assertTrue(used_commands.isdisjoint(forbidden))
        self.assertEqual(connection.calls.count(("logout",)), 1)

    def test_uidvalidity_change_returns_explicit_truncated_scope(self):
        connection = FakeImapConnection(
            {uid: (raw_plain(uid), "") for uid in (101, 102, 103)},
            uid_validity=7,
        )
        old_cursor = MailCursor(
            mailbox=MAILBOX, uid_validity=6, last_uid=99, updated_at=CLOCK
        )
        result = self.provider(connection).fetch_since(MAILBOX, old_cursor, limit=2)
        self.assertTrue(result.uid_validity_changed)
        self.assertEqual(result.uid_validity, 7)
        self.assertEqual([message.uid for message in result.messages], [101, 102])
        self.assertEqual(result.scope.from_uid, 1)
        self.assertEqual(result.scope.to_uid, 102)
        self.assertTrue(result.scope.truncated)
        self.assertEqual(result.scope.uid_validity, 7)

    def test_fetch_uids_is_read_only_and_returns_parse_failures_and_validity_errors(self):
        connection = FakeImapConnection(
            {
                10: (raw_plain(10, subject="重试邮件"), ""),
                11: (raw_plain(11), ""),
            },
            uid_validity=7,
        )
        provider = self.provider(connection)
        result = provider.fetch_uids(MAILBOX, 7, [10, 12])
        self.assertIs(result.status, MailFetchStatus.OK)
        self.assertEqual([message.uid for message in result.messages], [10])
        self.assertEqual(result.parse_failed_uids, [12])
        self.assertIn(("select", "INBOX", True), connection.calls)
        forbidden = {"STORE", "COPY", "MOVE", "EXPUNGE", "APPEND"}
        used_commands = {
            call[1].upper() for call in connection.calls if call[0] == "uid"
        }
        self.assertTrue(used_commands.isdisjoint(forbidden))
        self.assertEqual(connection.calls.count(("logout",)), 1)

        fetch_calls_before = [
            call for call in connection.calls if call[:2] == ("uid", "FETCH")
        ]
        self.assertEqual(len(fetch_calls_before), 2)
        mismatch = provider.fetch_uids(MAILBOX, 99, [10])
        self.assertIs(mismatch.status, MailFetchStatus.FAILED)
        self.assertEqual(mismatch.uid_validity, 7)
        self.assertIn("UIDVALIDITY", mismatch.message)
        fetch_calls_after = [
            call for call in connection.calls if call[:2] == ("uid", "FETCH")
        ]
        self.assertEqual(len(fetch_calls_after), len(fetch_calls_before))

        class OfflineFetchConnection(FakeImapConnection):
            def uid(self, command, *args):
                if command.upper() == "FETCH":
                    raise OSError("synthetic network interruption")
                return super().uid(command, *args)

        offline_connection = OfflineFetchConnection({10: (raw_plain(10), "")})
        offline = self.provider(offline_connection).fetch_uids(MAILBOX, 7, [10])
        self.assertIs(offline.status, MailFetchStatus.FAILED)
        self.assertIn("OSError", offline.message)

    def test_empty_mailbox_still_returns_uidvalidity(self):
        result = self.provider(FakeImapConnection({})).fetch_since(MAILBOX, None)
        self.assertIs(result.status, MailFetchStatus.EMPTY)
        self.assertEqual(result.uid_validity, 7)
        self.assertFalse(result.uid_validity_changed)

    def test_ssl_uses_default_context_and_plaintext_credentials_are_rejected(self):
        connection = FakeImapConnection({1: (raw_plain(1), "")})
        sentinel_context = object()
        provider = ImapMailProvider(
            ACCOUNT,
            username="synthetic-user@example.invalid",
            password="synthetic-local-secret",
        )
        with (
            patch(
                "career.mail.imap_provider.ssl.create_default_context",
                return_value=sentinel_context,
            ) as create_default_context,
            patch(
                "career.mail.imap_provider.imaplib.IMAP4_SSL",
                return_value=connection,
            ) as tls_constructor,
        ):
            result = provider.fetch_since(MAILBOX, None, limit=1)
        self.assertIs(result.status, MailFetchStatus.OK)
        create_default_context.assert_called_once_with()
        tls_constructor.assert_called_once_with(
            "imap.example.invalid",
            993,
            ssl_context=sentinel_context,
            timeout=30.0,
        )

        with self.assertRaises(ValueError):
            MailAccountConfig(
                account_id="primary",
                host="imap.example.invalid",
                port=143,
                use_ssl=False,
            )
        plainly_built = MailAccountConfig.model_construct(
            account_id="primary",
            host="imap.example.invalid",
            port=143,
            use_ssl=False,
            mailbox="INBOX",
        )
        with self.assertRaises(ValueError):
            ImapMailProvider(
                plainly_built,
                username="synthetic-user@example.invalid",
                password="synthetic-local-secret",
            )

    def test_auth_and_connection_failures_are_safe_failed_results(self):
        auth_connection = FakeImapConnection({}, login_error=True)
        auth_result = self.provider(auth_connection).fetch_since(MAILBOX, None)
        self.assertIs(auth_result.status, MailFetchStatus.FAILED)
        self.assertIn("授权码无效", auth_result.message)
        self.assertFalse(any(call[0] == "uid" for call in auth_connection.calls))
        self.assertNotIn("synthetic-local-secret", auth_result.message)
        self.assertEqual(auth_connection.calls.count(("logout",)), 1)

        def offline_factory(host, port, timeout, ssl_context=None):
            raise OSError("synthetic offline")

        provider = ImapMailProvider(
            ACCOUNT,
            username="synthetic-user@example.invalid",
            password="synthetic-local-secret",
            imap_factory=offline_factory,
        )
        offline = provider.fetch_since(MAILBOX, None)
        self.assertIs(offline.status, MailFetchStatus.FAILED)
        self.assertNotIn("synthetic-local-secret", offline.message)
        self.assertIn("OSError", offline.message)

        class UnicodeLoginConnection(FakeImapConnection):
            def login(self, username, password):
                raise UnicodeError("synthetic non-ascii credentials")

        unicode_connection = UnicodeLoginConnection({})
        unicode_result = self.provider(unicode_connection).fetch_since(MAILBOX, None)
        self.assertIs(unicode_result.status, MailFetchStatus.FAILED)
        self.assertIn("无法安全发送", unicode_result.message)
        self.assertEqual(unicode_connection.calls.count(("logout",)), 1)

    def test_mailbox_names_are_validated_quoted_and_utf7_encoded(self):
        with self.assertRaises(ValueError):
            MailboxKey(account_id="primary", mailbox="INBOX\r\nA001 DELETE INBOX")

        for folder, expected in [("Sent Items", '"Sent Items"'), ("已发送", '"&XfJT0ZAB-"')]:
            connection = FakeImapConnection({1: (raw_plain(1), "")})
            mailbox = MailboxKey(account_id="primary", mailbox=folder)
            result = self.provider(connection).fetch_since(mailbox, None, limit=1)
            with self.subTest(folder=folder):
                self.assertIs(result.status, MailFetchStatus.OK)
                select_calls = [call for call in connection.calls if call[0] == "select"]
                self.assertEqual(select_calls, [("select", expected, True)])
                expected.encode("ascii")

        never_called = []

        def should_not_connect(host, port, timeout, ssl_context=None):
            never_called.append(True)
            raise AssertionError("不应连接")

        dirty = MailboxKey.model_construct(
            account_id="primary", mailbox="INBOX\r\nA001 DELETE INBOX"
        )
        provider = ImapMailProvider(
            ACCOUNT,
            username="synthetic-user@example.invalid",
            password="synthetic-local-secret",
            imap_factory=should_not_connect,
        )
        blocked = provider.fetch_since(dirty, None)
        self.assertIs(blocked.status, MailFetchStatus.FAILED)
        self.assertEqual(never_called, [])
        self.assertIn("不合法", blocked.message)


class MailSyncTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.db_path = Path(self.folder.name) / "mail.sqlite3"
        self.repository = SqliteMailRepository(self.db_path)
        self.addCleanup(self.repository.close)

    def service(self, provider, repository=None, *, rescan=500):
        return MailSyncService(
            provider,
            repository or self.repository,
            rescan_max_messages=rescan,
            clock=lambda: CLOCK,
        )

    def test_normal_fetch_persists_parsed_mail_and_cursor(self):
        first = make_mail_message(1, is_read=False, body="合成第一条正文", has_attachments=True)
        second = make_mail_message(2, subject="合成面试邀请", body="合成第二条正文")
        provider = FakeMailProvider([first, second])
        result = self.service(provider).sync_once(MAILBOX)
        self.assertIs(result.status, MailFetchStatus.OK)
        self.assertEqual((result.fetched, result.new_messages, result.duplicates), (2, 2, 0))
        self.assertEqual((result.parse_failed, result.cursor_advanced_to), (0, 2))
        self.assertIsNone(result.cursor_blocked_by_uid)
        self.assertEqual(self.repository.list_messages(MAILBOX), [first, second])
        self.assertEqual(self.repository.get_cursor(MAILBOX).uid_validity, 1)
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 2)
        self.assertEqual(self.repository.get_cursor(MAILBOX).updated_at, CLOCK)
        self.assertEqual(self.repository.count_messages(), 2)
        self.assertEqual(self.repository.list_messages(limit=1, offset=1), [second])

    def test_repeated_delivery_is_deduplicated_by_mailbox_message_id(self):
        original = make_mail_message(1, message_id="<same-synthetic@example.invalid>")
        provider = FakeMailProvider([original])
        service = self.service(provider)
        self.assertEqual(service.sync_once(MAILBOX).new_messages, 1)
        # 即使服务端重新编号 UID 再次投递同一 message_id，也不重复入库。
        provider.messages.append(make_mail_message(2, message_id=original.message_id))
        duplicate = service.sync_once(MAILBOX)
        self.assertEqual((duplicate.fetched, duplicate.new_messages, duplicate.duplicates), (1, 0, 1))
        self.assertEqual(duplicate.cursor_advanced_to, 2)
        again = service.sync_once(MAILBOX)
        self.assertIs(again.status, MailFetchStatus.EMPTY)
        self.assertEqual((again.new_messages, again.duplicates), (0, 0))
        self.assertEqual(self.repository.count_messages(), 1)

    def test_restart_continues_incrementally_from_persisted_cursor(self):
        provider_before = FakeMailProvider([make_mail_message(1), make_mail_message(2)])
        self.service(provider_before).sync_once(MAILBOX)
        self.repository.close()

        reopened = SqliteMailRepository(self.db_path)
        self.addCleanup(reopened.close)
        third = make_mail_message(3, body="重启后新增的合成邮件")
        provider_after = FakeMailProvider(
            [make_mail_message(1), make_mail_message(2), third]
        )
        result = self.service(provider_after, reopened).sync_once(MAILBOX)
        self.assertEqual(provider_after.calls[0].last_uid, 2)
        self.assertEqual((result.fetched, result.new_messages, result.cursor_advanced_to), (1, 1, 3))
        self.assertEqual(reopened.get_cursor(MAILBOX).last_uid, 3)
        self.assertEqual([item.uid for item in reopened.list_messages(MAILBOX)], [1, 2, 3])

    def test_network_failure_keeps_cursor_then_recovers(self):
        provider = FakeMailProvider([make_mail_message(1), make_mail_message(2)])
        service = self.service(provider)
        service.sync_once(MAILBOX)
        provider.messages.append(make_mail_message(3))
        provider.error = OSError("synthetic network down")
        failed = service.sync_once(MAILBOX)
        self.assertIs(failed.status, MailFetchStatus.FAILED)
        self.assertEqual(failed.cursor_advanced_to, 2)
        self.assertEqual((failed.new_messages, self.repository.count_messages()), (0, 2))
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 2)

        provider.error = None
        recovered = service.sync_once(MAILBOX)
        self.assertIs(recovered.status, MailFetchStatus.OK)
        self.assertEqual((recovered.fetched, recovered.new_messages, recovered.cursor_advanced_to), (1, 1, 3))
        self.assertEqual(self.repository.count_messages(), 3)

    def test_unavailable_is_preserved_and_cursor_is_not_changed(self):
        provider = FakeMailProvider([make_mail_message(1)])
        service = self.service(provider)
        service.sync_once(MAILBOX)
        provider.status = MailFetchStatus.UNAVAILABLE
        provider.message = "邮箱文件夹不存在或当前不可用。"
        result = service.sync_once(MAILBOX)
        self.assertIs(result.status, MailFetchStatus.UNAVAILABLE)
        self.assertEqual(result.message, provider.message)
        self.assertEqual(result.cursor_advanced_to, 1)
        self.assertEqual((result.new_messages, self.repository.count_messages()), (0, 1))
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 1)

    def test_parse_failure_does_not_block_cursor_and_retry_recovers_without_duplicates(self):
        provider = FakeMailProvider([make_mail_message(uid) for uid in range(1, 5)])
        service = self.service(provider)
        service.sync_once(MAILBOX)
        provider.messages.extend(make_mail_message(uid) for uid in (5, 6, 7))
        provider.parse_failed_uids = {5}
        partial = service.sync_once(MAILBOX)
        self.assertIs(partial.status, MailFetchStatus.PARTIAL)
        self.assertEqual((partial.fetched, partial.new_messages, partial.duplicates), (3, 2, 0))
        self.assertEqual((partial.parse_failed, partial.cursor_advanced_to), (1, 7))
        self.assertIsNone(partial.cursor_blocked_by_uid)
        self.assertIn("UID 5", partial.message)
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 3, 4, 6, 7])
        cursor = self.repository.get_cursor(MAILBOX)
        self.assertEqual(cursor.last_uid, 7)
        failures = self.repository.list_failures(MAILBOX)
        self.assertEqual([(f.uid, f.uid_validity, f.attempts) for f in failures], [(5, 1, 1)])
        self.assertEqual(failures[0].first_failed_at, CLOCK)
        self.assertEqual(failures[0].last_failed_at, CLOCK)

        provider.parse_failed_uids.clear()
        recovered = service.sync_once(MAILBOX)
        self.assertIs(recovered.status, MailFetchStatus.OK)
        self.assertEqual((recovered.fetched, recovered.new_messages, recovered.duplicates), (1, 1, 0))
        self.assertEqual((recovered.parse_failed, recovered.cursor_advanced_to), (0, 7))
        self.assertIsNone(recovered.cursor_blocked_by_uid)
        self.assertIn("已重试恢复历史失败邮件 UID 5", recovered.message)
        self.assertEqual(provider.retry_calls[-1], (MAILBOX, 1, [5]))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 7)
        self.assertEqual(self.repository.list_failures(MAILBOX), [])

    def test_persistent_parse_failure_never_blocks_new_mail_and_retries_each_sync(self):
        provider = FakeMailProvider([make_mail_message(1), make_mail_message(2)])
        service = self.service(provider)
        service.sync_once(MAILBOX)
        provider.messages.extend(make_mail_message(uid) for uid in (3, 4, 5))
        provider.parse_failed_uids = {3}
        first = service.sync_once(MAILBOX)
        self.assertIs(first.status, MailFetchStatus.PARTIAL)
        self.assertEqual((first.fetched, first.new_messages, first.cursor_advanced_to), (3, 2, 5))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 4, 5])
        self.assertEqual(provider.retry_calls, [])

        provider.messages.append(make_mail_message(6))
        second = service.sync_once(MAILBOX)
        self.assertIs(second.status, MailFetchStatus.PARTIAL)
        self.assertEqual((second.fetched, second.new_messages, second.duplicates), (2, 1, 0))
        self.assertEqual((second.parse_failed, second.cursor_advanced_to), (1, 6))
        self.assertEqual(provider.retry_calls[-1], (MAILBOX, 1, [3]))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 4, 5, 6])
        failure = self.repository.list_failures(MAILBOX)[0]
        self.assertEqual((failure.uid, failure.attempts), (3, 2))

        repeated = service.sync_once(MAILBOX)
        self.assertIs(repeated.status, MailFetchStatus.PARTIAL)
        self.assertEqual((repeated.fetched, repeated.new_messages, repeated.duplicates), (1, 0, 0))
        self.assertEqual(repeated.cursor_advanced_to, 6)
        self.assertEqual(self.repository.list_failures(MAILBOX)[0].attempts, 3)
        self.assertEqual(
            [item.uid for item in self.repository.list_messages()],
            [1, 2, 4, 5, 6],
        )

        provider.parse_failed_uids.clear()
        recovered = service.sync_once(MAILBOX)
        self.assertIs(recovered.status, MailFetchStatus.OK)
        self.assertEqual((recovered.fetched, recovered.new_messages, recovered.duplicates), (1, 1, 0))
        self.assertEqual((recovered.parse_failed, recovered.cursor_advanced_to), (0, 6))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 3, 4, 5, 6])
        self.assertEqual(self.repository.list_failures(MAILBOX), [])

        settled = service.sync_once(MAILBOX)
        self.assertIs(settled.status, MailFetchStatus.EMPTY)
        self.assertEqual((settled.fetched, settled.new_messages, settled.duplicates), (0, 0, 0))
        self.assertEqual(self.repository.count_messages(MAILBOX), 6)

    def test_failed_mail_retries_after_restart_and_failure_records_are_folder_isolated(self):
        provider = FakeMailProvider([make_mail_message(1)])
        service = self.service(provider)
        service.sync_once(MAILBOX)
        provider.messages.append(make_mail_message(2))
        provider.parse_failed_uids = {2}
        partial = service.sync_once(MAILBOX)
        self.assertIs(partial.status, MailFetchStatus.PARTIAL)
        self.assertEqual(partial.cursor_advanced_to, 2)
        self.repository.close()

        reopened = SqliteMailRepository(self.db_path)
        self.addCleanup(reopened.close)
        restarted_provider = FakeMailProvider(
            [make_mail_message(uid) for uid in (1, 2, 3)]
        )
        restarted = self.service(restarted_provider, reopened).sync_once(MAILBOX)
        self.assertIs(restarted.status, MailFetchStatus.OK)
        self.assertEqual((restarted.fetched, restarted.new_messages, restarted.cursor_advanced_to), (2, 2, 3))
        self.assertEqual(restarted_provider.retry_calls, [(MAILBOX, 1, [2])])
        self.assertEqual([item.uid for item in reopened.list_messages(MAILBOX)], [1, 2, 3])
        self.assertEqual(reopened.list_failures(MAILBOX), [])

        archive_provider = FakeMailProvider(
            [make_mail_message(1, uid_validity=8, mailbox=ARCHIVE)],
            uid_validity=8,
        )
        archive_provider.messages.append(
            make_mail_message(2, uid_validity=8, mailbox=ARCHIVE)
        )
        archive_provider.parse_failed_uids = {2}
        archive_service = self.service(archive_provider, reopened)
        archive_partial = archive_service.sync_once(ARCHIVE)
        self.assertIs(archive_partial.status, MailFetchStatus.PARTIAL)
        self.assertEqual(
            [(f.mailbox, f.uid) for f in reopened.list_failures()],
            [(ARCHIVE, 2)],
        )
        # 同步 INBOX 时不读取、不重试 Archive 的失败记录。
        inbox_provider = FakeMailProvider([make_mail_message(uid) for uid in (1, 2, 3)])
        inbox_result = self.service(inbox_provider, reopened).sync_once(MAILBOX)
        self.assertIs(inbox_result.status, MailFetchStatus.EMPTY)
        self.assertEqual(inbox_provider.retry_calls, [])
        self.assertEqual(
            [(f.mailbox, f.uid) for f in reopened.list_failures()],
            [(ARCHIVE, 2)],
        )

    def test_uidvalidity_change_clears_stale_failure_records(self):
        provider = FakeMailProvider([make_mail_message(1)])
        service = self.service(provider)
        service.sync_once(MAILBOX)
        provider.messages.append(make_mail_message(2))
        provider.parse_failed_uids = {2}
        partial = service.sync_once(MAILBOX)
        self.assertIs(partial.status, MailFetchStatus.PARTIAL)
        self.assertEqual(len(self.repository.list_failures(MAILBOX)), 1)

        provider.uid_validity = 20
        provider.parse_failed_uids.clear()
        provider.messages = [
            make_mail_message(1, uid_validity=20, message_id="<rescan-1@example.invalid>"),
            make_mail_message(2, uid_validity=20, message_id="<rescan-2@example.invalid>"),
        ]
        rescanned = service.sync_once(MAILBOX)
        self.assertIs(rescanned.status, MailFetchStatus.OK)
        self.assertTrue(rescanned.rescan_triggered)
        self.assertEqual((rescanned.cursor_advanced_to, rescanned.uid_validity), (2, 20))
        self.assertEqual(self.repository.list_failures(MAILBOX), [])
        self.assertEqual(provider.retry_calls, [])

    def test_retry_network_failure_keeps_failure_record_without_incrementing_attempts(self):
        provider = FakeMailProvider([make_mail_message(1), make_mail_message(2)])
        service = self.service(provider)
        service.sync_once(MAILBOX)
        provider.messages.extend(make_mail_message(uid) for uid in (3, 4))
        provider.parse_failed_uids = {3}
        first = service.sync_once(MAILBOX)
        self.assertIs(first.status, MailFetchStatus.PARTIAL)
        provider.messages.append(make_mail_message(5))
        provider.retry_error = OSError("synthetic retry offline")
        offline = service.sync_once(MAILBOX)
        self.assertIs(offline.status, MailFetchStatus.PARTIAL)
        self.assertEqual((offline.new_messages, offline.cursor_advanced_to), (1, 5))
        self.assertIn("读取邮箱失败（OSError）", offline.message)
        failure = self.repository.list_failures(MAILBOX)[0]
        self.assertEqual((failure.uid, failure.attempts), (3, 1))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 4, 5])

        provider.retry_error = None
        provider.parse_failed_uids.clear()
        recovered = service.sync_once(MAILBOX)
        self.assertIs(recovered.status, MailFetchStatus.OK)
        self.assertEqual((recovered.new_messages, recovered.cursor_advanced_to), (1, 5))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 3, 4, 5])
        self.assertEqual(self.repository.list_failures(MAILBOX), [])

    def test_retry_limit_prioritizes_oldest_failures_and_large_uid_gets_later_chance(self):
        provider = FakeMailProvider(
            [make_mail_message(uid) for uid in (5, 8, 10)]
        )
        provider.parse_failed_uids = {5}
        current = [CLOCK]
        service = MailSyncService(
            provider,
            self.repository,
            rescan_max_messages=1,
            clock=lambda: current[0],
        )
        self.repository.commit_sync(
            [],
            MailCursor(
                mailbox=MAILBOX,
                uid_validity=1,
                last_uid=10,
                updated_at=CLOCK,
            ),
            failure_updates=[
                MailSyncFailure(
                    mailbox=MAILBOX,
                    uid=5,
                    uid_validity=1,
                    attempts=1,
                    first_failed_at=CLOCK - timedelta(hours=4),
                    last_failed_at=CLOCK - timedelta(hours=2),
                ),
                MailSyncFailure(
                    mailbox=MAILBOX,
                    uid=10,
                    uid_validity=1,
                    attempts=1,
                    first_failed_at=CLOCK - timedelta(hours=4),
                    last_failed_at=CLOCK - timedelta(hours=3),
                ),
                MailSyncFailure(
                    mailbox=MAILBOX,
                    uid=8,
                    uid_validity=1,
                    attempts=1,
                    first_failed_at=CLOCK - timedelta(hours=4),
                    last_failed_at=CLOCK - timedelta(hours=1),
                ),
            ],
        )

        first = service.sync_once(MAILBOX)
        self.assertIs(first.status, MailFetchStatus.PARTIAL)
        self.assertEqual(provider.retry_calls, [(MAILBOX, 1, [10])])
        self.assertEqual((first.new_messages, first.parse_failed), (1, 2))
        self.assertEqual(sorted(f.uid for f in self.repository.list_failures(MAILBOX)), [5, 8])

        current[0] = CLOCK + timedelta(hours=1)
        second = service.sync_once(MAILBOX)
        self.assertIs(second.status, MailFetchStatus.PARTIAL)
        self.assertEqual(provider.retry_calls[-1], (MAILBOX, 1, [5]))
        self.assertEqual(second.new_messages, 0)
        failure5 = next(f for f in self.repository.list_failures(MAILBOX) if f.uid == 5)
        self.assertEqual((failure5.attempts, failure5.last_failed_at), (2, current[0]))
        self.assertEqual(sorted(f.uid for f in self.repository.list_failures(MAILBOX)), [5, 8])

        current[0] = CLOCK + timedelta(hours=2)
        third = service.sync_once(MAILBOX)
        self.assertIs(third.status, MailFetchStatus.PARTIAL)
        self.assertEqual(provider.retry_calls[-1], (MAILBOX, 1, [8]))
        self.assertEqual((third.new_messages, third.parse_failed), (1, 1))
        self.assertEqual([f.uid for f in self.repository.list_failures(MAILBOX)], [5])

        provider.parse_failed_uids.clear()
        fourth = service.sync_once(MAILBOX)
        self.assertIs(fourth.status, MailFetchStatus.OK)
        self.assertEqual(provider.retry_calls[-1], (MAILBOX, 1, [5]))
        self.assertEqual(fourth.new_messages, 1)
        self.assertEqual(self.repository.list_failures(MAILBOX), [])
        self.assertEqual(
            [item.uid for item in self.repository.list_messages(MAILBOX)],
            [5, 8, 10],
        )

    def test_storage_failure_rolls_back_then_retry_recovers_message(self):
        class FlakyRepository(MailRepository):
            def __init__(self, inner):
                self.inner = inner
                self.fail_commit = False

            def get_cursor(self, mailbox):
                return self.inner.get_cursor(mailbox)

            def list_failures(self, mailbox=None, *, uid_validity=None):
                return self.inner.list_failures(mailbox, uid_validity=uid_validity)

            def commit_sync(self, messages, cursor, **kwargs):
                if self.fail_commit:
                    raise MailStorageError("synthetic storage unavailable")
                return self.inner.commit_sync(messages, cursor, **kwargs)

            def list_messages(self, mailbox=None, *, limit=None, offset=0):
                return self.inner.list_messages(mailbox, limit=limit, offset=offset)

        flaky = FlakyRepository(self.repository)
        provider = FakeMailProvider([make_mail_message(1)])
        service = self.service(provider, flaky)
        service.sync_once(MAILBOX)
        provider.messages.append(make_mail_message(2))
        flaky.fail_commit = True
        failed = service.sync_once(MAILBOX)
        self.assertIs(failed.status, MailFetchStatus.FAILED)
        self.assertEqual((failed.new_messages, failed.cursor_advanced_to), (0, 1))
        self.assertEqual(self.repository.count_messages(), 1)
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 1)

        flaky.fail_commit = False
        recovered = service.sync_once(MAILBOX)
        self.assertIs(recovered.status, MailFetchStatus.OK)
        self.assertEqual((recovered.new_messages, recovered.cursor_advanced_to), (1, 2))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2])

    def test_storage_failure_rolls_back_cursor_and_failure_records_atomically(self):
        class FlakyRepository(MailRepository):
            def __init__(self, inner):
                self.inner = inner
                self.fail_commit = False

            def get_cursor(self, mailbox):
                return self.inner.get_cursor(mailbox)

            def list_failures(self, mailbox=None, *, uid_validity=None):
                return self.inner.list_failures(mailbox, uid_validity=uid_validity)

            def commit_sync(self, messages, cursor, **kwargs):
                if self.fail_commit:
                    raise MailStorageError("synthetic storage unavailable")
                return self.inner.commit_sync(messages, cursor, **kwargs)

            def list_messages(self, mailbox=None, *, limit=None, offset=0):
                return self.inner.list_messages(mailbox, limit=limit, offset=offset)

        flaky = FlakyRepository(self.repository)
        provider = FakeMailProvider([make_mail_message(1)])
        service = self.service(provider, flaky)
        service.sync_once(MAILBOX)
        provider.messages.extend(make_mail_message(uid) for uid in (2, 3))
        provider.parse_failed_uids = {2}
        flaky.fail_commit = True
        failed = service.sync_once(MAILBOX)
        self.assertIs(failed.status, MailFetchStatus.FAILED)
        self.assertEqual((failed.new_messages, failed.cursor_advanced_to), (0, 1))
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 1)
        self.assertEqual(self.repository.list_failures(MAILBOX), [])
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1])

        flaky.fail_commit = False
        provider.parse_failed_uids.clear()
        recovered = service.sync_once(MAILBOX)
        self.assertIs(recovered.status, MailFetchStatus.OK)
        self.assertEqual((recovered.new_messages, recovered.cursor_advanced_to), (2, 3))
        self.assertEqual([item.uid for item in self.repository.list_messages()], [1, 2, 3])
        self.assertEqual(self.repository.list_failures(MAILBOX), [])

    def test_uidvalidity_change_rescans_explicitly_and_truncation_continues(self):
        provider = FakeMailProvider(
            [
                make_mail_message(1, uid_validity=10, message_id="<old-1@example.invalid>"),
                make_mail_message(2, uid_validity=10, message_id="<old-2@example.invalid>"),
            ],
            uid_validity=10,
        )
        service = self.service(provider, rescan=2)
        service.sync_once(MAILBOX)
        provider.uid_validity = 20
        provider.messages = [
            make_mail_message(1, uid_validity=20, message_id="<new-1@example.invalid>"),
            make_mail_message(2, uid_validity=20, message_id="<new-2@example.invalid>"),
            make_mail_message(3, uid_validity=20, message_id="<old-2@example.invalid>"),
            make_mail_message(4, uid_validity=20, message_id="<new-4@example.invalid>"),
        ]
        first_batch = service.sync_once(MAILBOX)
        self.assertTrue(first_batch.rescan_triggered)
        self.assertEqual(first_batch.uid_validity, 20)
        self.assertEqual((first_batch.fetched, first_batch.new_messages, first_batch.cursor_advanced_to), (2, 2, 2))
        self.assertIn("截断", first_batch.message)
        cursor = self.repository.get_cursor(MAILBOX)
        self.assertEqual((cursor.uid_validity, cursor.last_uid), (20, 2))

        second_batch = service.sync_once(MAILBOX)
        self.assertFalse(second_batch.rescan_triggered)
        self.assertEqual((second_batch.fetched, second_batch.new_messages, second_batch.duplicates), (2, 1, 1))
        self.assertEqual((second_batch.cursor_advanced_to, second_batch.uid_validity), (4, 20))
        self.assertEqual(self.repository.count_messages(), 5)
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 4)

    def test_initial_empty_mailbox_creates_cursor_and_folders_are_isolated(self):
        provider = FakeMailProvider([], uid_validity=3)
        service = self.service(provider)
        empty = service.sync_once(MAILBOX)
        self.assertIs(empty.status, MailFetchStatus.EMPTY)
        self.assertEqual((empty.uid_validity, empty.cursor_advanced_to), (3, 0))
        cursor = self.repository.get_cursor(MAILBOX)
        self.assertEqual((cursor.uid_validity, cursor.last_uid), (3, 0))

        provider.messages.extend(
            [
                make_mail_message(1, uid_validity=3, mailbox=MAILBOX),
                make_mail_message(2, uid_validity=3, mailbox=MAILBOX),
            ]
        )
        archive_provider = FakeMailProvider(
            [make_mail_message(1, uid_validity=8, mailbox=ARCHIVE, body="归档独立正文")],
            uid_validity=8,
        )
        inbox = service.sync_once(MAILBOX)
        archive = self.service(archive_provider).sync_once(ARCHIVE)
        self.assertEqual((inbox.new_messages, inbox.cursor_advanced_to), (2, 2))
        self.assertEqual((archive.new_messages, archive.cursor_advanced_to), (1, 1))
        self.assertEqual(self.repository.get_cursor(MAILBOX).last_uid, 2)
        self.assertEqual(self.repository.get_cursor(ARCHIVE).last_uid, 1)
        self.assertEqual(len(self.repository.list_messages(MAILBOX)), 2)
        self.assertEqual(len(self.repository.list_messages(ARCHIVE)), 1)


class PollingAndSettingsTests(unittest.TestCase):
    @staticmethod
    def result(status=MailFetchStatus.OK, message=""):
        return MailSyncResult(
            status=status,
            mailbox=MAILBOX,
            uid_validity=1,
            fetched=0,
            new_messages=0,
            duplicates=0,
            parse_failed=0,
            cursor_advanced_to=0,
            message=message,
        )

    def test_poll_loop_waits_between_cycles_and_stops_on_auth_failure(self):
        sleeps = []
        seen = []
        cycles = run_poll_loop(
            lambda: self.result(),
            60,
            max_cycles=3,
            sleep=sleeps.append,
            on_result=seen.append,
        )
        self.assertEqual((cycles, sleeps, len(seen)), (3, [60, 60], 3))

        auth = self.result(MailFetchStatus.FAILED, "邮箱认证失败：授权码无效或已过期。")
        auth_sleeps = []
        auth_cycles = run_poll_loop(
            lambda: auth, 60, max_cycles=5, sleep=auth_sleeps.append
        )
        self.assertEqual((auth_cycles, auth_sleeps), (1, []))

    def test_local_settings_keep_password_secret_and_unconfigured_is_safe(self):
        unconfigured = MailSettings(_env_file=None)
        self.assertFalse(unconfigured.is_configured)
        configured = MailSettings(
            _env_file=None,
            mail_imap_host="imap.example.invalid",
            mail_username="synthetic-user@example.invalid",
            mail_password="synthetic-local-secret",
            mail_account_id="synthetic",
            mail_mailbox="INBOX",
            mail_db_path=":memory:",
        )
        self.assertTrue(configured.is_configured)
        self.assertNotIn("synthetic-local-secret", repr(configured))
        self.assertNotIn("synthetic-local-secret", configured.model_dump_json())
        self.assertEqual(configured.account_config.host, "imap.example.invalid")
        self.assertEqual(configured.database_path, ":memory:")
        with self.assertRaises(ValueError):
            MailSettings(_env_file=None, mail_use_ssl=False)
