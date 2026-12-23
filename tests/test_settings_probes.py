"""P6-C9 设置探针与邮箱重载测试：全部离线，使用 Fake IMAP/MySQL 连接。"""
from __future__ import annotations

import imaplib
import unittest
from unittest.mock import patch

import pymysql

from career.mail.imap_provider import ImapMailProvider
from career.mail.models import MailAccountConfig
from career.mail.schedule_service import MailScheduleService
from career.mail.settings import MailSettings
from career.settings import probes
from tests.test_mail import FakeImapConnection

ACCOUNT = MailAccountConfig(account_id="primary", host="imap.example.invalid", port=993, use_ssl=True)


class ImapProbeTests(unittest.TestCase):
    def provider(self, connection, factory_calls=None):
        def factory(host, port, timeout, ssl_context=None):
            if factory_calls is not None:
                factory_calls.append((host, port))
            return connection
        return ImapMailProvider(
            ACCOUNT, username="synthetic@example.invalid", password="synthetic-secret",
            imap_factory=factory,
        )

    def test_probe_only_login_and_readonly_select_without_fetch_or_search(self):
        connection = FakeImapConnection({1: (b"x", "")})
        ok, message = self.provider(connection).probe_mailbox("INBOX")
        self.assertTrue(ok)
        self.assertIn("只读访问", message)
        self.assertIn(("login", "synthetic@example.invalid"), connection.calls)
        self.assertIn(("select", "INBOX", True), connection.calls)
        self.assertEqual(connection.calls.count(("logout",)), 1)
        self.assertFalse(any(call[0] == "uid" for call in connection.calls))
        self.assertFalse(any(call[0] == "response" for call in connection.calls))
        self.assertFalse(any(call[0] == "store" for call in connection.calls))

    def test_probe_login_failure_is_safe_and_never_selects(self):
        connection = FakeImapConnection({}, login_error=True)
        ok, message = self.provider(connection).probe_mailbox("INBOX")
        self.assertFalse(ok)
        self.assertIn("认证失败", message)
        self.assertNotIn("synthetic-secret", message)
        self.assertEqual([call[0] for call in connection.calls], ["login", "logout"])

    def test_probe_missing_folder_returns_clear_failure_and_logs_out(self):
        class MissingFolderConnection(FakeImapConnection):
            def select(self, mailbox, readonly=False):
                self.calls.append(("select", mailbox, readonly))
                return "NO", [b"no such mailbox"]
        connection = MissingFolderConnection({})
        ok, message = self.provider(connection).probe_mailbox("Missing")
        self.assertFalse(ok)
        self.assertIn("文件夹不存在", message)
        self.assertEqual(connection.calls.count(("logout",)), 1)

    def test_probe_rejects_control_characters_without_connecting(self):
        calls = []
        connection = FakeImapConnection({})
        ok, message = self.provider(connection, calls).probe_mailbox("INBOX\r\nLOGOUT")
        self.assertFalse(ok)
        self.assertEqual(calls, [])
        self.assertEqual(connection.calls, [])


class MysqlProbeTests(unittest.TestCase):
    class FakeCursor:
        def __init__(self, tables):
            self.tables = tables
            self.statements = []
            self.last = ""
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def execute(self, sql):
            self.statements.append(sql)
            self.last = sql
        def fetchone(self): return (1,)
        def fetchall(self):
            if self.last.strip().upper() == "SHOW TABLES":
                return [(name,) for name in self.tables]
            return []
    class FakeConnection:
        def __init__(self, tables): self.cursor_obj = MysqlProbeTests.FakeCursor(tables); self.closed = False
        def cursor(self): return self.cursor_obj
        def close(self): self.closed = True

    def test_schema_check_only_reads_and_reports_missing_tables(self):
        required = list(probes.required_mysql_tables())
        self.assertIn("applications", required)
        self.assertIn("application_feedback", required)
        self.assertIn("schedules", required)
        self.assertIn("course_tables", required)
        connection = self.FakeConnection(required[:-1])
        with patch("pymysql.connect", return_value=connection):
            result = probes.probe_mysql("127.0.0.1", 3306, "root", "synthetic-secret", "db", check_schema=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["details"]["missing_tables"], [required[-1]])
        statements = [sql.strip().upper() for sql in connection.cursor_obj.statements]
        self.assertEqual(statements, ["SELECT 1", "SHOW TABLES"])
        self.assertTrue(connection.closed)
        self.assertNotIn("synthetic-secret", str(result))

    def test_schema_check_succeeds_when_all_tables_exist(self):
        required = list(probes.required_mysql_tables())
        connection = self.FakeConnection(required)
        with patch("pymysql.connect", return_value=connection):
            result = probes.probe_mysql("127.0.0.1", 3306, "root", "pw", "db", check_schema=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["details"]["missing_tables"], [])

    def test_mysql_errors_are_sanitized(self):
        error = pymysql.err.OperationalError(1045, "Access denied for user root using password synthetic-secret")
        with patch("pymysql.connect", side_effect=error):
            result = probes.probe_mysql("127.0.0.1", 3306, "root", "synthetic-secret", "db")
        self.assertFalse(result["ok"])
        self.assertIn("认证失败", result["message"])
        self.assertNotIn("synthetic-secret", str(result))
        self.assertNotIn("Access denied", str(result))


class ChatAndModelProbeTests(unittest.TestCase):
    def test_chat_error_mapping_never_includes_exception_text(self):
        class Unauthorized(Exception):
            status_code = 401
        message = probes._chat_error_message(Unauthorized("sk-secret in message"))
        self.assertIn("认证失败", message)
        self.assertNotIn("sk-secret", message)
        message404 = probes._chat_error_message(Exception("x"))
        self.assertIn("连接测试失败", message404)

    def test_model_id_parsing_supports_data_and_models_shapes(self):
        self.assertEqual(probes._model_ids({"data": [{"id": "a"}, {"id": "b"}]}), ["a", "b"])
        self.assertEqual(probes._model_ids({"models": [{"name": "c"}, "d"]}), ["c", "d"])
        self.assertEqual(probes._model_ids({"data": [{"id": ""}]}), [])

    def test_chat_probe_success_is_text_only_verification(self):
        class FakeResponse:
            content = "OK"
        class FakeModel:
            def bind(self, **kwargs):
                self.bound = kwargs
                return self
            def invoke(self, messages):
                self.messages = messages
                return FakeResponse()
        fake = FakeModel()
        with patch("model.factory.build_chat_model", return_value=fake):
            result = probes.probe_chat("https://ai.example.invalid/v1", "sk-synthetic", "m1", 0.3)
        self.assertTrue(result["ok"])
        self.assertTrue(result["details"]["text_generation_verified"])
        self.assertEqual(fake.bound.get("max_tokens"), 16)
        self.assertNotIn("sk-synthetic", str(result))

    def test_embedding_probe_uses_fixed_public_text_and_reports_dimension(self):
        class FakeEmbedding:
            def embed_query(self, text):
                self.text = text
                return [0.1, 0.2, 0.3]
        fake = FakeEmbedding()
        with patch("model.factory.build_embedding_model", return_value=fake):
            result = probes.probe_embedding("https://embed.example.invalid/v1", "emb-secret", "embed-m1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["details"]["dimension"], 3)
        self.assertEqual(result["details"]["test_text"], "fixed-public-text")
        self.assertEqual(fake.text, probes.EMBEDDING_TEST_TEXT)
        self.assertEqual(fake.text, "OfferPilot embedding connectivity check.")
        self.assertNotIn("emb-secret", str(result))


class MailScheduleReloadTests(unittest.TestCase):
    def test_reload_rereads_mail_settings_and_switches_mailbox_identity(self):
        first = MailSettings(_env_file=None)
        second = MailSettings(
            _env_file=None,
            mail_imap_host="imap.example.invalid",
            mail_username="synthetic@example.invalid",
            mail_password="synthetic-secret",
            mail_account_id="mail-new-identity",
            mail_mailbox="Archive",
            mail_db_path=":memory:",
        )
        with patch("career.mail.schedule_service.MailSettings", side_effect=[first, second]) as factory:
            service = MailScheduleService()
            self.addCleanup(service.close)
            before = service.status()
            self.assertFalse(before.configured)
            service.reload_from_settings()
            after = service.status()
        self.assertGreaterEqual(factory.call_count, 2)
        self.assertTrue(after.configured)
        self.assertEqual(after.account_id, "mail-new-identity")
        self.assertEqual(after.mailbox, "Archive")

    def test_injected_service_is_not_clobbered_by_reload(self):
        settings = MailSettings(_env_file=None)
        service = MailScheduleService(settings=settings)
        service.reload_from_settings()
        self.assertIs(service._settings, settings)


if __name__ == "__main__":
    unittest.main()