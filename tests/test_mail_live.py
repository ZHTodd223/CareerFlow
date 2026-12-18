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

    def test_read_only_real_mailbox_fetch_and_parse(self):
        settings = MailSettings()
        if not settings.is_configured:
            self.skipTest("缺少 MAIL_IMAP_HOST / MAIL_USERNAME / MAIL_PASSWORD，真实接入待验")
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
        # 真实验收使用隔离的临时库，不污染个人持久进度；只建立只读 IMAP 会话。
        with tempfile.TemporaryDirectory() as folder:
            repository = SqliteMailRepository(Path(folder) / "live-mail.sqlite3")
            try:
                service = MailSyncService(
                    provider,
                    repository,
                    rescan_max_messages=settings.mail_rescan_max_messages,
                )
                result = service.sync_once(mailbox)
                stored_count = repository.count_messages(mailbox)
            finally:
                repository.close()
        self.assertIn(result.status, (MailFetchStatus.OK, MailFetchStatus.EMPTY))
        self.assertGreaterEqual(result.uid_validity, 1)
        self.assertGreaterEqual(result.new_messages, 0)
        self.assertEqual(stored_count, result.new_messages)
