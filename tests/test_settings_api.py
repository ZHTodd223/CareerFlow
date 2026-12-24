"""P6-C9 设置 API 测试：本地访问保护、不返回密钥、候选检测不保存、版本冲突。

使用真实 FastAPI TestClient + 内存业务服务 + Fake 探针，不访问外部服务。
"""
from __future__ import annotations
from tests._test_env import TEST_TMP_ROOT
from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.business_services import build_business_services
from career.mail.settings import MailSettings
from career.settings.service import SettingsService
from config import Settings

ROOT = Path(__file__).resolve().parents[1]
HEADERS = {"X-CareerFlow-Settings": "1"}


class SettingsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="p6c9-api-", dir=TEST_TMP_ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / "settings.json"
        self.env = patch.dict(os.environ, {
            "CAREERFLOW_SETTINGS_FILE": str(self.store_path),
            "MAIL_DB_PATH": str(self.root / "mail.db"),
        }, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.settings = Settings(
            _env_file=None,
            chat_api_key="sk-api-chat-secret",
            chat_base_url="https://ai.example.invalid/v1",
            chat_model_name="synthetic-api-model",
            embedding_api_key="embed-api-secret",
            embedding_base_url="https://embed.example.invalid/v1",
            embedding_model_name="synthetic-embed-model",
            offerdao_api_key="offerdao-api-secret",
            careerflow_mysql_password="mysql-api-secret",
            careerflow_mysql_host="127.0.0.1",
            careerflow_mysql_database="synthetic_db",
            careerflow_mysql_user="root",
            jobradar_home="",
            long_term_memory_enabled=True,
        )
        mail_factory = lambda: MailSettings(
            _env_file=None,
            mail_imap_host="imap.example.invalid",
            mail_username="synthetic@example.invalid",
            mail_password="mail-api-secret",
            mail_mailbox="INBOX",
            mail_account_id="primary",
        )
        self.service = SettingsService(
            path=self.store_path,
            runtime_settings=self.settings,
            mail_settings_factory=mail_factory,
            chroma_directory=self.root / "chroma",
        )
        self.services = build_business_services(storage_backend="memory")
        self.app = create_app(
            services=self.services,
            storage_backend="memory",
            assistant_store_path=str(self.root / "assistant.db"),
            resume_store_path=str(self.root / "resume.db"),
            settings_service=self.service,
        )
        self.client = TestClient(
            self.app,
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 50051),
        )

    def tearDown(self) -> None:
        self.client.close()

    def test_jobradar_schedule_and_manual_update(self):
        url = "/api/settings/jobradar"
        body = {"expected_revision": 0, "home": str(self.root), "auto_update": True, "hour": 8, "minute": 15}
        with (
            patch("career.jobs.snapshot_schedule.build_scheduler") as schedule,
            patch("career.jobs.snapshot_update.SnapshotUpdateService.update_once") as update,
        ):
            self.service.start_jobradar_schedule()
            self.addCleanup(self.service.stop_jobradar_schedule)
            schedule.assert_not_called()
            for invalid in [{"hour": 24}, {"minute": 60}, {"auto_update": 1}, {"home": ""}]:
                self.assertEqual(self.client.put(url, headers=HEADERS, json=body | invalid).status_code, 422)
            response = self.client.put(url, headers=HEADERS, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["overview"]["jobradar"]["runtime"]["auto_update"])
            self.assertEqual(schedule.call_args.kwargs["hour"], 8)
            self.assertEqual(schedule.call_args.kwargs["minute"], 15)
            schedule.return_value.start.assert_called_once()
            self.assertTrue(Settings(_env_file=None).jobradar_auto_update)
            update.assert_not_called()
            update.return_value.outcome = "no_update"
            self.assertEqual(self.client.post(url + "/update", headers=HEADERS, json={"expected_revision": 0}).status_code, 409)
            result = self.client.post(url + "/update", headers=HEADERS, json={"expected_revision": 1})
            self.assertEqual(result.json()["outcome"], "no_update")
            update.assert_called_once()
            off = self.client.put(url, headers=HEADERS, json=body | {"expected_revision": 1, "auto_update": False})
            self.assertEqual(off.status_code, 200)
            schedule.return_value.shutdown.assert_called_once()

    def test_index_requires_local_access_consent_and_current_revision(self):
        url = "/api/settings/knowledge/index"
        body = {"expected_revision": 0, "consented": True}
        with patch("model.factory.build_embedding_model") as build:
            self.assertEqual(self.client.post(url, json=body).status_code, 403)
            for changes, status in [
                ({"consented": False}, 422), ({"consented": 1}, 422),
                ({"expected_revision": 1}, 409), ({"folder": "other"}, 422),
            ]:
                response = self.client.post(url, headers=HEADERS, json=body | changes)
                self.assertEqual(response.status_code, status, response.text)
            build.assert_not_called()

    def test_index_syncs_only_knowledge_and_redacts_failures(self):
        folder = self.root / "data" / "knowledge"
        folder.mkdir(parents=True)
        url = "/api/settings/knowledge/index"
        body = {"expected_revision": 0, "consented": True}
        with (
            patch("career.settings.service.ROOT", self.root),
            patch("model.factory.build_embedding_model") as build,
            patch("rag.vector_store.open_store") as open_store,
        ):
            self.assertEqual(self.client.post(url, headers=HEADERS, json=body).status_code, 422)
            build.assert_not_called()
            (folder / "test.txt").write_text("synthetic document", encoding="utf-8")
            store = open_store.return_value
            store.get.return_value = {"ids": ["old.txt:0", "test.txt:0"]}
            response = self.client.post(url, headers=HEADERS, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["count"], 1)
            self.assertIn("vector", response.json())
            self.assertNotIn("embed-api-secret", response.text)
            open_store.assert_called_once_with("knowledge", build.return_value, self.root / "chroma")
            store.delete.assert_called_once_with(ids=["old.txt:0"])
            store.add_texts.side_effect = RuntimeError("embed-api-secret")
            failure = self.client.post(url, headers=HEADERS, json=body)
            self.assertEqual(failure.status_code, 400)
            self.assertNotIn("embed-api-secret", failure.text)

    def test_get_settings_is_local_header_protected_and_never_returns_secrets(self):
        response = self.client.get("/api/settings", headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("no-store", response.headers.get("cache-control", ""))
        body = response.text
        for secret in (
            "sk-api-chat-secret", "embed-api-secret", "offerdao-api-secret", "mysql-api-secret", "mail-api-secret",
        ):
            self.assertNotIn(secret, body)
        data = response.json()
        self.assertTrue(data["ai"]["saved"]["api_key_configured"])
        self.assertEqual(data["runtime"]["mode"], "real")
        self.assertEqual(data["runtime"]["project"]["source"], "pyproject.toml")
        self.assertEqual(data["pending_restart"], [])

    def test_missing_custom_header_is_rejected(self):
        response = self.client.get("/api/settings")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "settings_header_required")

    def test_cross_site_origin_is_rejected(self):
        response = self.client.get(
            "/api/settings",
            headers={**HEADERS, "Origin": "https://evil.example"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "settings_local_only")

    def test_non_loopback_host_and_client_are_rejected(self):
        evil_host = TestClient(self.app, base_url="http://evil.example", client=("127.0.0.1", 50052))
        response = evil_host.get("/api/settings", headers=HEADERS)
        evil_host.close()
        self.assertEqual(response.status_code, 403)
        remote_client = TestClient(self.app, base_url="http://127.0.0.1:8000", client=("203.0.113.9", 50053))
        response = remote_client.get("/api/settings", headers={**HEADERS, "Origin": "http://127.0.0.1:8000"})
        remote_client.close()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "settings_local_only")

    def test_save_memory_and_stale_revision_conflict_through_api(self):
        payload = {"long_term_memory_enabled": False, "expected_revision": 0}
        response = self.client.put("/api/settings/memory", json=payload, headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["result"]["applied"])
        self.assertFalse(body["overview"]["memory"]["saved"]["long_term_memory_enabled"])
        self.assertFalse(self.settings.long_term_memory_enabled)

        stale = self.client.put(
            "/api/settings/memory",
            json={"long_term_memory_enabled": True, "expected_revision": 0},
            headers=HEADERS,
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["detail"]["code"], "settings_revision_conflict")
        self.assertFalse(self.settings.long_term_memory_enabled)
        self.assertEqual(self.service.overview()["revision"], 1)

    def test_candidate_ai_test_does_not_save_and_requires_reuse_confirmation(self):
        call_count = 0
        def fake_probe(*args):
            nonlocal call_count
            call_count += 1
            return {"ok": True, "message": "ok", "details": {"text_generation_verified": True}}
        with patch("career.settings.probes.probe_chat", side_effect=fake_probe):
            response = self.client.post(
                "/api/settings/ai/test",
                json={"base_url": "https://new.example.invalid/v1", "model_name": "new-model", "api_key": ""},
                headers=HEADERS,
            )
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()["detail"]["code"], "settings_secret_target_confirmation_required")
            self.assertEqual(call_count, 0)
            response = self.client.post(
                "/api/settings/ai/test",
                json={
                    "base_url": "https://new.example.invalid/v1", "model_name": "new-model", "api_key": "",
                    "confirm_secret_reuse": True,
                },
                headers=HEADERS,
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["ok"])
            self.assertEqual(call_count, 1)
        after = self.client.get("/api/settings", headers=HEADERS).json()
        self.assertEqual(after["revision"], 0)
        self.assertEqual(after["ai"]["saved"]["base_url"], "https://ai.example.invalid/v1")
        self.assertEqual(self.settings.chat_base_url, "https://ai.example.invalid/v1")

    def test_extra_unknown_fields_are_rejected(self):
        response = self.client.put(
            "/api/settings/ai",
            json={
                "base_url": "https://ai.example.invalid/v1",
                "model_name": "synthetic-api-model",
                "api_key": "",
                "temperature": 0.9,
                "expected_revision": 0,
            },
            headers=HEADERS,
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.service.overview()["revision"], 0)

    def test_initial_get_does_not_call_any_external_probe(self):
        with patch("career.settings.probes.probe_chat", side_effect=AssertionError("no chat")) as chat, \
             patch("career.settings.probes.probe_embedding", side_effect=AssertionError("no embed")) as embed, \
             patch("career.settings.probes.probe_imap", side_effect=AssertionError("no imap")) as imap, \
             patch("career.settings.probes.probe_offerdao", side_effect=AssertionError("no offerdao")) as offerdao, \
             patch("career.settings.probes.probe_mysql", side_effect=AssertionError("no mysql")) as mysql:
            response = self.client.get("/api/settings", headers=HEADERS)
            self.assertEqual(response.status_code, 200, response.text)
        for mock in (chat, embed, imap, offerdao, mysql):
            self.assertEqual(mock.call_count, 0)

    def test_save_failure_message_is_safe(self):
        with patch("career.settings.service.write_payload", side_effect=OSError("C:/secret/path/.env")):
            response = self.client.put(
                "/api/settings/memory",
                json={"long_term_memory_enabled": False, "expected_revision": 0},
                headers=HEADERS,
            )
        self.assertEqual(response.status_code, 500, response.text)
        text = response.text
        self.assertIn("配置写入失败", text)
        self.assertNotIn("secret/path", text)
        self.assertEqual(self.service.overview()["revision"], 0)

    def test_database_save_validation_and_pending_restart_over_api(self):
        ok_probe = {"ok": True, "message": "数据库连接成功，16 张必要表全部存在。", "details": {"missing_tables": []}}
        payload = {
            "storage_backend": "mysql", "host": "db.example.invalid", "port": 3307,
            "database": "new_db", "user": "new_user", "password": "new-api-secret",
            "acknowledge_no_migration": True, "expected_revision": 0,
        }
        with patch("career.settings.probes.probe_mysql", return_value=ok_probe) as probe:
            response = self.client.put("/api/settings/database", json=payload, headers=HEADERS)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertTrue(body["result"]["restart_required"])
            self.assertFalse(body["result"]["applied"])
            self.assertIn("database", body["overview"]["pending_restart"])
            self.assertEqual(body["overview"]["database"]["saved"]["host"], "db.example.invalid")
            self.assertEqual(body["overview"]["database"]["runtime"]["storage_backend"], "memory")
            self.assertTrue(probe.call_args.kwargs.get("check_schema"))
        self.assertEqual(self.settings.careerflow_mysql_database, "synthetic_db")
        self.assertEqual(self.settings.careerflow_storage_backend, "memory")
        self.assertNotIn("new-api-secret", self.client.get("/api/settings", headers=HEADERS).text)

    def test_database_schema_failure_blocks_save(self):
        failed = {"ok": False, "message": "连接成功，但目标数据库缺少必要表结构：", "details": {"missing_tables": ["applications"]}}
        payload = {
            "storage_backend": "mysql", "host": "127.0.0.1", "port": 3306,
            "database": "synthetic_db", "user": "root", "password": "mysql-api-secret",
            "acknowledge_no_migration": True, "expected_revision": 0,
        }
        with patch("career.settings.probes.probe_mysql", return_value=failed):
            response = self.client.put("/api/settings/database", json=payload, headers=HEADERS)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["code"], "settings_candidate_invalid")
        self.assertEqual(self.service.overview()["revision"], 0)

    def test_reverse_proxy_forwarded_headers_are_rejected(self):
        for header in (
            "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Port",
            "Forwarded", "Via", "X-Real-IP",
        ):
            with self.subTest(header=header):
                response = self.client.get("/api/settings", headers={**HEADERS, header: "203.0.113.9"})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["detail"]["code"], "settings_local_only")

    def test_settings_validation_errors_do_not_echo_submitted_secret(self):
        secret = "sk-validation-secret-should-never-echo"
        response = self.client.put(
            "/api/settings/ai",
            json={
                "base_url": "https://ai.example.invalid/v1", "model_name": "m",
                "api_key": [secret], "expected_revision": 0,
            },
            headers=HEADERS,
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(secret, response.text)
        self.assertEqual(response.json()["detail"]["code"], "settings_invalid")

        long_secret = "sk-" + "x" * 5000
        response = self.client.put(
            "/api/settings/ai",
            json={
                "base_url": "https://ai.example.invalid/v1", "model_name": "m",
                "api_key": long_secret, "expected_revision": 0,
            },
            headers=HEADERS,
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("sk-xxx", response.text)
        self.assertEqual(response.json()["detail"]["code"], "settings_invalid")



if __name__ == "__main__":
    unittest.main()