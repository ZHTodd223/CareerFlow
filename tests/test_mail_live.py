"""真实测试邮箱的只读 IMAP 验收，默认跳过；凭据只从本地环境/.env 读取且不打印。"""
import os
from pathlib import Path
import tempfile
import unittest

from career.mail.imap_provider import ImapMailProvider
from career.mail.models import MailFetchStatus, MailboxKey
from career.mail.repository import SqliteMailRepository
from career.mail.settings import MailSettings
from career.mail.sync import MailSyncService

LIVE = os.environ.get("RUN_MAIL_LIVE_TESTS") == "1"


@unittest.skipUnless(LIVE, "需要真实邮箱；设置 RUN_MAIL_LIVE_TESTS=1 后运行")
class ImapLiveTests(unittest.TestCase):
    """仅使用授权只读的测试邮箱；不输出邮件正文、发件人或任何凭据。"""

    def test_read_only_real_mailbox_fetch_parse_persist_and_resync_idempotent(self):
        settings = MailSettings()
        if not settings.is_configured:
            self.fail(
                "缺少 MAIL_IMAP_HOST / MAIL_USERNAME / MAIL_PASSWORD，不能进行真实收件验收"
            )
        expected_subject = settings.mail_live_expected_subject.strip()
        expected_marker = settings.mail_live_expected_body_marker.strip()
        if not expected_subject or not expected_marker:
            self.fail(
                "缺少 MAIL_LIVE_EXPECTED_SUBJECT 或 MAIL_LIVE_EXPECTED_BODY_MARKER；"
                "需指定测试邮件的精确主题和正文标记"
            )
        self.assertIs(settings.mail_use_ssl, True)
        account = settings.account_config
        provider = ImapMailProvider(
            account,
            username=settings.mail_username,
            password=settings.mail_password,
            timeout=settings.mail_timeout_seconds,
        )
        mailbox = MailboxKey(
            account_id=account.account_id, mailbox=settings.mail_mailbox
        )
        # 真实验收使用隔离的临时库，不污染个人持久进度；只建立只读 SSL IMAP 会话。
        with tempfile.TemporaryDirectory() as folder:
            repository = SqliteMailRepository(Path(folder) / "live-mail.sqlite3")
            try:
                service = MailSyncService(
                    provider,
                    repository,
                    rescan_max_messages=settings.mail_rescan_max_messages,
                )
                first = service.sync_once(mailbox)
                # 空邮箱或连接成功不算收件验收：首轮必须真正拉取、解析并持久化。
                self.assertIs(first.status, MailFetchStatus.OK)
                self.assertEqual(first.mailbox, mailbox)
                self.assertGreaterEqual(first.uid_validity, 1)
                self.assertEqual(first.parse_failed, 0)
                self.assertGreaterEqual(first.new_messages, 1)
                self.assertGreaterEqual(first.cursor_advanced_to, 1)

                stored = repository.list_messages(mailbox)
                self.assertEqual(len(stored), first.new_messages)
                self.assertEqual(repository.count_messages(mailbox), len(stored))
                designated = [
                    message
                    for message in stored
                    if message.subject == expected_subject
                    and expected_marker in message.body_text
                ]
                self.assertEqual(
                    len(designated),
                    1,
                    "未在已拉取并保存的最近邮件中找到唯一一封指定测试邮件",
                )
                target = designated[0]
                self.assertEqual(target.mailbox, mailbox)
                self.assertEqual(target.uid_validity, first.uid_validity)
                self.assertGreaterEqual(target.uid, 1)
                self.assertLessEqual(target.uid, first.cursor_advanced_to)
                self.assertTrue(target.message_id)
                self.assertTrue(target.received_at.tzinfo is not None)
                self.assertTrue(target.sender)
                self.assertFalse(target.has_attachments)

                first_snapshot = [message.model_dump() for message in stored]
                # 同一持久化库再次同步：游标已覆盖首轮邮件，不应再次入库或重复计数。
                second = service.sync_once(mailbox)
                self.assertIs(second.status, MailFetchStatus.EMPTY)
                self.assertEqual(second.new_messages, 0)
                self.assertEqual(second.duplicates, 0)
                self.assertEqual(second.fetched, 0)
                self.assertEqual(second.cursor_advanced_to, first.cursor_advanced_to)
                self.assertEqual(repository.count_messages(mailbox), len(stored))
                self.assertEqual(
                    [message.model_dump() for message in repository.list_messages(mailbox)],
                    first_snapshot,
                )
                # 只输出非敏感的验收计数，不输出正文、发件人、主题或凭据。
                print(
                    f"[B1 live] first_sync new_messages={first.new_messages} "
                    f"fetched={first.fetched} designated_matches={len(designated)} "
                    f"stored={len(stored)} target_uid={target.uid} "
                    f"uid_validity={first.uid_validity}; second_sync "
                    f"status={second.status.value} new_messages={second.new_messages} "
                    f"stored={repository.count_messages(mailbox)}"
                )
            finally:
                repository.close()
