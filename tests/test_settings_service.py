"""P6-C9 设置中心服务测试：存储、密钥、版本、热更新/待重启、邮箱隔离、向量兼容。

全部使用合成凭据、临时目录与 Fake 探针；不访问外部服务、不修改真实配置。
"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from config import Settings
from career.mail.models import MailboxKey, MailCursor
from career.mail.repository import SqliteMailRepository
from career.mail.settings import MailSettings, mail_source_version
from career.settings.errors import (
    SettingsConnectionRejected,
    SettingsRevisionConflict,
    SettingsSecretTargetConfirmationRequired,
    SettingsStoreError,
    SettingsValidationError,
)
from career.settings.schemas import (
    AiCandidate,
    AiSave,
    DatabaseCandidate,
    DatabaseSave,
    EmbeddingCandidate,
    EmbeddingSave,
    JobRadarCandidate,
    JobRadarSave,
    MailCandidate,
    MailSave,
    MemorySave,
    OfferDaoCandidate,
    OfferDaoSave,
)
from career.settings.service import SettingsService
from career.settings.store import (
    SettingsFileError,
    empty_payload,
    load_payload,
    load_payload_for_source,
    write_payload,
)

ROOT = Path(__file__).resolve().parents[1]
UTC = __import__("datetime").timezone.utc


def _release_chroma_handles() -> None:
    """Windows 下释放 Chroma 的全局客户端缓存，保证临时目录可清理。"""
    import gc
    gc.collect()
    try:
        from chromadb.api.shared_system_client import SharedSystemClient
        SharedSystemClient.clear_system_cache()
    except Exception:
        pass
    gc.collect()


def ai_payload(base="https://ai.example.invalid/v1", model="synthetic-model-1", key="sk-synthetic-chat"):
    return {"ai": {"base_url": base, "model_name": model, "api_key": key}}


@contextmanager
def settings_file_env(path: Path):
    with patch.dict(os.environ, {"CAREERFLOW_SETTINGS_FILE": str(path)}, clear=False):
        yield


class SettingsServiceTestBase(unittest.TestCase):
    def setUp(self) -> None:
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="p6c9-settings-", dir=TEST_TMP_ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(_release_chroma_handles)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / "settings.json"
        self.chroma_dir = self.root / "chroma"
        env_patch = patch.dict(os.environ, {"CAREERFLOW_SETTINGS_FILE": str(self.store_path)}, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def make_settings(self, **overrides) -> Settings:
        return Settings(_env_file=None, **overrides)

    def make_service(self, settings: Settings | None = None, **kwargs) -> SettingsService:
        settings = settings if settings is not None else self.make_settings()
        return SettingsService(
            path=self.store_path,
            runtime_settings=settings,
            chroma_directory=self.chroma_dir,
            **kwargs,
        )

    def write_store(self, values: dict, *, revision: int = 0, identities: dict | None = None) -> None:
        payload = empty_payload()
        payload["revision"] = revision
        payload["values"] = values
        if identities:
            payload["mail_identities"] = identities
        write_payload(self.store_path, payload)


class OverviewAndSecretTests(SettingsServiceTestBase):
    def test_overview_loads_mail_settings_once(self):
        service = self.make_service()
        with patch.object(service, "_mail_factory", wraps=service._mail_factory) as load:
            service.overview()
            load.assert_called_once()

    def test_vector_preload_only_imports_for_existing_index(self):
        service = self.make_service()
        with patch("career.settings.service.import_module") as load:
            service.preload_vector_library()
            load.assert_not_called()
            self.assertFalse(self.chroma_dir.exists())
            self.chroma_dir.mkdir()
            (self.chroma_dir / "chroma.sqlite3").touch()
            service.preload_vector_library()
            load.assert_called_once_with("chromadb.api.rust")
            load.return_value.PersistentClient.assert_not_called()
            load.side_effect = ImportError("synthetic")
            service.preload_vector_library()
            self.assertFalse(self.store_path.exists())

    def test_vector_overview_lists_once_and_counts_only_relevant_collections(self):
        from rag.vector_index import index_status

        self.chroma_dir.mkdir()
        (self.chroma_dir / "chroma.sqlite3").touch()
        knowledge, unrelated = MagicMock(), MagicMock()
        knowledge.name, unrelated.name = "knowledge", "other"
        knowledge.count.return_value = 3
        with patch("chromadb.PersistentClient") as client:
            client.return_value.list_collections.return_value = [knowledge, unrelated]
            status = index_status(self.chroma_dir, None)
        client.assert_called_once()
        client.return_value.list_collections.assert_called_once_with()
        unrelated.count.assert_not_called()
        self.assertEqual(status["collections"]["knowledge"]["vector_count"], 3)

    def test_overview_never_returns_secret_values(self):
        settings = self.make_settings(
            chat_api_key="sk-chat-secret-xyz",
            chat_base_url="https://ai.example.invalid/v1",
            chat_model_name="synthetic-chat-model",
            embedding_api_key="emb-secret-xyz",
            embedding_base_url="https://embed.example.invalid/v1",
            embedding_model_name="synthetic-embed-model",
            offerdao_api_key="offerdao-secret-xyz",
            careerflow_mysql_password="mysql-secret-xyz",
            careerflow_mysql_host="127.0.0.1",
            careerflow_mysql_database="synthetic_db",
            careerflow_mysql_user="synthetic_user",
        )
        mail_factory = lambda: MailSettings(
            _env_file=None,
            mail_imap_host="imap.example.invalid",
            mail_username="synthetic@example.invalid",
            mail_password="mail-secret-xyz",
            mail_mailbox="INBOX",
            mail_account_id="primary",
        )
        service = self.make_service(settings, mail_settings_factory=mail_factory)
        overview = service.overview()
        serialized = json.dumps(overview, ensure_ascii=False)
        for secret in (
            "sk-chat-secret-xyz",
            "emb-secret-xyz",
            "offerdao-secret-xyz",
            "mysql-secret-xyz",
            "mail-secret-xyz",
        ):
            self.assertNotIn(secret, serialized)
        self.assertTrue(overview["ai"]["saved"]["api_key_configured"])
        self.assertTrue(overview["embedding"]["saved"]["api_key_configured"])
        self.assertTrue(overview["mail"]["saved"]["password_configured"])
        self.assertTrue(overview["offerdao"]["saved"]["api_key_configured"])
        self.assertTrue(overview["database"]["saved"]["password_configured"])
        self.assertEqual(overview["runtime"]["project"]["source"], "pyproject.toml")
        self.assertTrue(overview["runtime"]["project"]["version"])
        self.assertEqual(overview["runtime"]["mode"], "real")
        self.assertEqual(overview["runtime"]["backend"]["status"], "running")

    def test_capabilities_are_not_inferred_from_model_name(self):
        settings = self.make_settings(
            chat_api_key="sk-synthetic",
            chat_base_url="https://ai.example.invalid/v1",
            chat_model_name="gpt-4o-vision-preview",
        )
        service = self.make_service(settings)
        caps = service.overview()["ai"]["capabilities"]
        for name in ("text_generation", "tool_calling", "structured_output", "vision"):
            self.assertEqual(caps[name]["status"], "unverified")
        with patch("career.settings.probes.probe_chat", return_value={
            "ok": True,
            "message": "ok",
            "details": {"text_generation_verified": True},
        }):
            service.test_ai(AiCandidate(
                base_url="https://ai.example.invalid/v1",
                model_name="gpt-4o-vision-preview",
                api_key="",
            ))
        caps = service.overview()["ai"]["capabilities"]
        self.assertEqual(caps["text_generation"]["status"], "verified")
        self.assertEqual(caps["tool_calling"]["status"], "unverified")
        self.assertEqual(caps["structured_output"]["status"], "unverified")
        self.assertEqual(caps["vision"]["status"], "unverified")


class PersistedPriorityTests(SettingsServiceTestBase):
    def test_persisted_values_override_env_and_explicit_init_still_wins(self):
        values = {
            "ai": {"base_url": "https://persisted.example.invalid/v1", "model_name": "persisted-model", "api_key": "persisted-key"},
            "memory": {"long_term_memory_enabled": False},
            "mail": {
                "host": "imap.persisted.invalid",
                "port": 993,
                "username": "persisted@example.invalid",
                "mailbox": "INBOX",
                "password": "persisted-mail-password",
                "account_id": "primary",
            },
        }
        self.write_store(values, revision=3)
        with patch.dict(os.environ, {"CHAT_MODEL_NAME": "env-model", "MAIL_IMAP_HOST": "imap.env.invalid"}, clear=False):
            loaded = Settings(_env_file=None)
            explicit = Settings(_env_file=None, chat_model_name="explicit-model")
            mail = MailSettings(_env_file=None)
        self.assertEqual(loaded.chat_model_name, "persisted-model")
        self.assertEqual(loaded.chat_api_key.get_secret_value(), "persisted-key")
        self.assertFalse(loaded.long_term_memory_enabled)
        self.assertEqual(explicit.chat_model_name, "explicit-model")
        self.assertEqual(mail.mail_imap_host, "imap.persisted.invalid")
        self.assertEqual(mail.mail_password.get_secret_value(), "persisted-mail-password")

    def test_saved_ai_persists_across_new_process_settings(self):
        settings = self.make_settings()
        service = self.make_service(settings)
        response = service.save_ai(AiSave(
            base_url="https://saved.example.invalid/v1",
            model_name="saved-model",
            api_key="saved-secret-key",
            expected_revision=0,
        ))
        self.assertTrue(response["result"]["applied"])
        self.assertEqual(load_payload(self.store_path)["revision"], 1)
        # 模拟重启：重新构造 Settings（持久化源优先于环境变量/.env）。
        restarted = Settings(_env_file=None)
        self.assertEqual(restarted.chat_base_url, "https://saved.example.invalid/v1")
        self.assertEqual(restarted.chat_model_name, "saved-model")
        self.assertEqual(restarted.chat_api_key.get_secret_value(), "saved-secret-key")
        restarted_service = self.make_service(restarted)
        overview = restarted_service.overview()
        self.assertEqual(overview["pending_restart"], [])
        self.assertEqual(overview["ai"]["saved"]["model_name"], "saved-model")
        self.assertEqual(overview["ai"]["runtime"]["model_name"], "saved-model")


class SecretHandlingTests(SettingsServiceTestBase):
    def test_blank_keeps_key_new_replaces_and_target_change_requires_confirmation(self):
        settings = self.make_settings(
            chat_api_key="old-secret-key",
            chat_base_url="https://old.example.invalid/v1",
            chat_model_name="m1",
        )
        calls = []
        fake_probe = lambda *args: calls.append(args) or {
            "ok": True, "message": "ok", "details": {"text_generation_verified": True},
        }
        service = self.make_service(settings)
        with self.assertRaises(SettingsSecretTargetConfirmationRequired):
            service.test_ai(AiCandidate(
                base_url="https://new.example.invalid/v1", model_name="m1", api_key="",
            ))
        self.assertEqual(calls, [])
        with patch("career.settings.probes.probe_chat", side_effect=fake_probe):
            result = service.test_ai(AiCandidate(
                base_url="https://new.example.invalid/v1", model_name="m1", api_key="",
                confirm_secret_reuse=True,
            ))
        self.assertTrue(result["ok"])
        self.assertEqual(calls[0][1], "old-secret-key")
        # 测试成功后不自动保存。
        self.assertEqual(load_payload(self.store_path)["revision"], 0)
        self.assertEqual(settings.chat_base_url, "https://old.example.invalid/v1")

        saved = service.save_ai(AiSave(
            base_url="https://new.example.invalid/v1", model_name="m1", api_key="",
            confirm_secret_reuse=True, expected_revision=0,
        ))
        self.assertTrue(saved["result"]["applied"])
        stored = load_payload(self.store_path)["values"]["ai"]
        self.assertEqual(stored["api_key"], "old-secret-key")
        self.assertEqual(settings.chat_base_url, "https://new.example.invalid/v1")
        self.assertNotIn("old-secret-key", json.dumps(saved))

        service.save_ai(AiSave(
            base_url="https://new.example.invalid/v1", model_name="m1", api_key="new-secret-key",
            expected_revision=1,
        ))
        self.assertEqual(load_payload(self.store_path)["values"]["ai"]["api_key"], "new-secret-key")
        self.assertEqual(settings.chat_api_key.get_secret_value(), "new-secret-key")

    def test_offerdao_clear_secret_and_write_failure_rolls_back(self):
        settings = self.make_settings(offerdao_api_key="offerdao-old-secret")
        service = self.make_service(settings)
        before_bytes = None
        response = service.save_offerdao(OfferDaoSave(api_key="", clear_secret=True, expected_revision=0))
        self.assertTrue(response["result"]["applied"])
        self.assertEqual(load_payload(self.store_path)["values"]["offerdao"]["api_key"], "")
        self.assertEqual(settings.offerdao_api_key.get_secret_value(), "")
        before = load_payload(self.store_path)
        before_bytes = self.store_path.read_bytes()
        with patch("career.settings.service.write_payload", side_effect=OSError("disk full")):
            with self.assertRaises(SettingsStoreError):
                service.save_offerdao(OfferDaoSave(api_key="new-secret", expected_revision=1))
        self.assertEqual(self.store_path.read_bytes(), before_bytes)
        self.assertEqual(load_payload(self.store_path), before)
        self.assertEqual(settings.offerdao_api_key.get_secret_value(), "")

    def test_target_change_with_new_key_does_not_need_reuse_confirmation(self):
        settings = self.make_settings(
            chat_api_key="old-secret-key", chat_base_url="https://old.example.invalid/v1", chat_model_name="m1",
        )
        service = self.make_service(settings)
        captured = []
        with patch("career.settings.probes.probe_chat", side_effect=lambda *args: captured.append(args) or {"ok": True, "message": "ok", "details": {}}):
            result = service.test_ai(AiCandidate(
                base_url="https://new.example.invalid/v1", model_name="m1", api_key="brand-new-key",
            ))
        self.assertTrue(result["ok"])
        self.assertEqual(captured[0][1], "brand-new-key")


class RuntimeEffectTests(SettingsServiceTestBase):
    def test_chat_hot_update_used_by_next_model_factory_call(self):
        settings = self.make_settings(
            chat_api_key="old-key", chat_base_url="https://old.example.invalid/v1", chat_model_name="old-model",
        )
        service = self.make_service(settings)
        with patch("model.factory.settings", settings):
            old_model = __import__("model.factory", fromlist=["get_chat_model"]).get_chat_model()
            self.assertEqual(old_model.model_name, "old-model")
            service.save_ai(AiSave(
                base_url="https://new.example.invalid/v1", model_name="new-model", api_key="new-key",
                expected_revision=0,
            ))
            new_model = __import__("model.factory", fromlist=["get_chat_model"]).get_chat_model()
        self.assertEqual(new_model.model_name, "new-model")
        self.assertEqual(new_model.openai_api_base, "https://new.example.invalid/v1")
        self.assertEqual(new_model.openai_api_key.get_secret_value(), "new-key")

    def test_jobradar_and_offerdao_hot_update_used_by_existing_providers(self):
        home_a = self.root / "radar-a"
        home_b = self.root / "radar-b"
        home_a.mkdir()
        home_b.mkdir()
        settings = self.make_settings(jobradar_home=str(home_a), offerdao_api_key="offerdao-key-a", CAREERFLOW_MYSQL_PORT=3306)
        service = self.make_service(settings)
        with patch("config.settings", settings):
            from career.jobs.job_radar import JobRadarProvider
            from career.jobs.offerdao import OfferDaoProvider

            radar = JobRadarProvider()
            offerdao = OfferDaoProvider()
            self.assertEqual(radar.home, str(home_a.resolve()))
            self.assertEqual(offerdao._current_api_key().get_secret_value(), "offerdao-key-a")
            service.save_jobradar(JobRadarSave(home=str(home_b), expected_revision=0))
            self.assertEqual(radar.home, str(home_b.resolve()))
            second = load_payload(self.store_path)["revision"]
            service.save_offerdao(OfferDaoSave(api_key="offerdao-key-b", expected_revision=second))
            self.assertEqual(offerdao._current_api_key().get_secret_value(), "offerdao-key-b")
            captured = {}
            from career.jobs.offerdao import _NoMatch
            def fake_collect(client, query):
                captured["key"] = offerdao._api_key.get_secret_value()
                raise _NoMatch()
            offerdao._collect_window = fake_collect
            result = offerdao.search(__import__("career.jobs.models", fromlist=["JobQuery"]).JobQuery(limit=1, recruit_types=["intern"]))
            self.assertEqual(captured["key"], "offerdao-key-b")
            self.assertEqual(result.status.value, "empty")

    def test_long_term_memory_toggle_controls_tool_registration_and_reads(self):
        from agent.react_agent import build_tools
        from langchain_core.tools import tool

        class FakeSettings:
            vectors_enabled = True
            top_k = 3
            long_term_memory_enabled = False

        class _NoopTool:
            name = "rag_summarize"

        called = []
        def fake_memory_tools(store, user, k, enabled=None):
            called.append(enabled)
            @tool
            def save_memory(content: str) -> str:
                """save"""
                return "saved"
            @tool
            def recall_memory(query: str) -> str:
                """recall"""
                return "recalled"
            return [save_memory, recall_memory]

        with patch("agent.react_agent.settings", FakeSettings()), \
             patch("agent.react_agent.get_embedding_model", return_value=object()), \
             patch("rag.vector_store.open_store", return_value=object()), \
             patch("rag.rag_service.knowledge_tool", return_value=_NoopTool()), \
             patch("memory.semantic.memory_tools", side_effect=fake_memory_tools):
            tools = build_tools(object(), "local", session_store=__import__("career.agent_tools.session_state", fromlist=["ToolSessionStore"]).ToolSessionStore())
            names = [tool.name for tool in tools]
            self.assertIn("rag_summarize", names)
            self.assertNotIn("save_memory", names)
            self.assertEqual(called, [])
            FakeSettings.long_term_memory_enabled = True
            tools2 = build_tools(object(), "local", session_store=__import__("career.agent_tools.session_state", fromlist=["ToolSessionStore"]).ToolSessionStore())
            names2 = [tool.name for tool in tools2]
            self.assertIn("save_memory", names2)
            self.assertEqual(len(called), 1)
            self.assertEqual(called[0](), True)
            FakeSettings.long_term_memory_enabled = False
            self.assertEqual(called[0](), False)

        from memory.semantic import memory_tools
        class ExplodingStore:
            def get(self, *a, **k):
                raise AssertionError("disabled memory must not read")
            def add_texts(self, *a, **k):
                raise AssertionError("disabled memory must not write")
            def similarity_search(self, *a, **k):
                raise AssertionError("disabled memory must not read")
        save, recall = memory_tools(ExplodingStore(), "u", 3, enabled=lambda: False)
        self.assertIn("停用", save.invoke({"content": "x"}))
        self.assertIn("停用", recall.invoke({"query": "x"}))

    def test_hot_apply_callback_failure_is_pending_restart_not_reported_applied(self):
        settings = self.make_settings(long_term_memory_enabled=True)
        def fail_callback() -> None:
            raise RuntimeError("synthetic apply failure")
        service = self.make_service(settings, on_agent_configuration_changed=fail_callback)
        result = service.save_memory(MemorySave(long_term_memory_enabled=False, expected_revision=0))
        self.assertTrue(result["result"]["restart_required"])
        self.assertFalse(result["result"]["applied"])
        self.assertIn("memory", result["overview"]["pending_restart"])
        self.assertIn("刷新失败", result["result"]["message"])
        self.assertFalse(settings.long_term_memory_enabled)
        restarted = Settings(_env_file=None)
        restarted_overview = self.make_service(restarted).overview()
        self.assertEqual(restarted_overview["pending_restart"], [])
        self.assertFalse(restarted_overview["memory"]["runtime"]["long_term_memory_enabled"])

    def test_memory_save_mutates_runtime_and_calls_agent_invalidation(self):
        settings = self.make_settings(long_term_memory_enabled=True)
        calls = []
        service = self.make_service(settings, on_agent_configuration_changed=lambda: calls.append("agent"))
        result = service.save_memory(MemorySave(long_term_memory_enabled=False, expected_revision=0))
        self.assertFalse(settings.long_term_memory_enabled)
        self.assertEqual(calls, ["agent"])
        self.assertTrue(result["result"]["applied"])
        self.assertFalse(result["overview"]["memory"]["saved"]["long_term_memory_enabled"])


class DatabasePendingRestartTests(SettingsServiceTestBase):
    def test_failed_probe_does_not_write_or_change_runtime(self):
        settings = self.make_settings(
            careerflow_storage_backend="memory",
            careerflow_mysql_host="127.0.0.1",
            careerflow_mysql_port=3306,
            careerflow_mysql_database="old_db",
            careerflow_mysql_user="root",
            careerflow_mysql_password="old-db-secret",
        )
        service = self.make_service(settings)
        with patch("career.settings.probes.probe_mysql", return_value={
            "ok": False, "message": "MySQL 认证失败（用户名或密码错误）。", "details": {"missing_tables": []},
        }):
            with self.assertRaises(SettingsConnectionRejected):
                service.save_database(DatabaseSave(
                    storage_backend="mysql", host="127.0.0.1", port=3306, database="new_db", user="root",
                    password="new-db-secret", acknowledge_no_migration=True, expected_revision=0,
                ))
        self.assertFalse(self.store_path.exists())
        self.assertEqual(settings.careerflow_storage_backend, "memory")
        self.assertEqual(settings.careerflow_mysql_database, "old_db")
        self.assertEqual(settings.careerflow_mysql_password.get_secret_value(), "old-db-secret")

    def test_save_database_is_pending_restart_then_active_after_restart(self):
        settings = self.make_settings(
            careerflow_storage_backend="memory",
            careerflow_mysql_host="127.0.0.1",
            careerflow_mysql_port=3306,
            careerflow_mysql_database="old_db",
            careerflow_mysql_user="root",
            careerflow_mysql_password="old-db-secret",
        )
        service = self.make_service(settings)
        probe = MagicMock(return_value={"ok": True, "message": "数据库连接成功，16 张必要表全部存在。", "details": {"missing_tables": []}})
        with patch("career.settings.probes.probe_mysql", probe):
            with self.assertRaises(SettingsValidationError):
                service.save_database(DatabaseSave(
                    storage_backend="mysql", host="db.example.invalid", port=3307, database="new_db", user="new_user",
                    password="new-db-secret", acknowledge_no_migration=False, expected_revision=0,
                ))
            self.assertEqual(probe.call_count, 0)
            result = service.save_database(DatabaseSave(
                storage_backend="mysql", host="db.example.invalid", port=3307, database="new_db", user="new_user",
                password="new-db-secret", acknowledge_no_migration=True, expected_revision=0,
            ))
        self.assertTrue(probe.called)
        self.assertTrue(probe.call_args.kwargs.get("check_schema"))
        self.assertTrue(result["result"]["restart_required"])
        self.assertFalse(result["result"]["applied"])
        self.assertIn("database", result["overview"]["pending_restart"])
        self.assertEqual(result["overview"]["database"]["runtime"]["storage_backend"], "memory")
        self.assertEqual(result["overview"]["database"]["saved"]["storage_backend"], "mysql")
        # 当前运行配置（共享 BusinessServices 依据）保持不变。
        self.assertEqual(settings.careerflow_storage_backend, "memory")
        self.assertEqual(settings.careerflow_mysql_database, "old_db")
        restarted = Settings(_env_file=None)
        self.assertEqual(restarted.careerflow_storage_backend, "mysql")
        self.assertEqual(restarted.careerflow_mysql_host, "db.example.invalid")
        self.assertEqual(restarted.careerflow_mysql_port, 3307)
        self.assertEqual(restarted.careerflow_mysql_database, "new_db")
        self.assertEqual(restarted.careerflow_mysql_password.get_secret_value(), "new-db-secret")
        restarted_overview = self.make_service(restarted).overview()
        self.assertEqual(restarted_overview["pending_restart"], [])
        self.assertEqual(restarted_overview["database"]["runtime"]["database"], "new_db")


class RevisionAndConcurrencyTests(SettingsServiceTestBase):
    def test_stale_revision_conflict_does_not_overwrite(self):
        service = self.make_service()
        service.save_memory(MemorySave(long_term_memory_enabled=False, expected_revision=0))
        with self.assertRaises(SettingsRevisionConflict):
            service.save_memory(MemorySave(long_term_memory_enabled=True, expected_revision=0))
        payload = load_payload(self.store_path)
        self.assertEqual(payload["revision"], 1)
        self.assertFalse(payload["values"]["memory"]["long_term_memory_enabled"])

    def test_concurrent_saves_only_one_wins(self):
        service = self.make_service()
        barrier = threading.Barrier(2)
        results = []
        def attempt(value: bool):
            barrier.wait()
            try:
                service.save_memory(MemorySave(long_term_memory_enabled=value, expected_revision=0))
                results.append(("ok", value))
            except SettingsRevisionConflict:
                results.append(("conflict", value))
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt, value) for value in (True, False)]
            for future in futures:
                future.result()
        self.assertEqual(sorted(item[0] for item in results), ["conflict", "ok"])
        payload = load_payload(self.store_path)
        self.assertEqual(payload["revision"], 1)
        winner = next(value for status, value in results if status == "ok")
        self.assertEqual(payload["values"]["memory"]["long_term_memory_enabled"], winner)


class MailIdentityIsolationTests(SettingsServiceTestBase):
    def setUp(self) -> None:
        super().setUp()
        mail_env = patch.dict(os.environ, {
            "MAIL_IMAP_HOST": "imap.example.invalid",
            "MAIL_IMAP_PORT": "993",
            "MAIL_USERNAME": "first@example.invalid",
            "MAIL_PASSWORD": "synthetic-mail-password",
            "MAIL_MAILBOX": "INBOX",
            "MAIL_ACCOUNT_ID": "primary",
        }, clear=False)
        mail_env.start()
        self.addCleanup(mail_env.stop)
        self.mail_factory = lambda: MailSettings(_env_file=None)

    def test_account_and_mailbox_changes_use_isolated_cursors(self):
        settings = self.make_settings()
        callbacks = []
        service = self.make_service(
            settings,
            mail_settings_factory=self.mail_factory,
            on_mail_configuration_changed=lambda: callbacks.append("mail"),
        )
        base = service.overview()
        self.assertEqual(base["mail"]["runtime"]["account_id"], "primary")
        first = service.save_mail(MailSave(
            username="first@example.invalid", host="imap.example.invalid", port=993,
            mailbox="INBOX", password="", expected_revision=0,
        ))
        self.assertEqual(first["overview"]["mail"]["saved"]["account_id"], "primary")
        db_path = self.root / "mail.db"
        repository = SqliteMailRepository(db_path)
        self.addCleanup(repository.close)
        old_mailbox = MailboxKey(account_id="primary", mailbox="INBOX")
        repository.commit_sync([], MailCursor(
            mailbox=old_mailbox, uid_validity=9, last_uid=5,
            updated_at=__import__("datetime").datetime(2026, 12, 23, tzinfo=UTC),
        ))
        second = service.save_mail(MailSave(
            username="second@example.invalid", host="imap.example.invalid", port=993,
            mailbox="INBOX", password="", confirm_secret_reuse=True, expected_revision=1,
        ))
        new_account = second["overview"]["mail"]["saved"]["account_id"]
        self.assertNotEqual(new_account, "primary")
        self.assertTrue(new_account.startswith("mail-"))
        new_mailbox = MailboxKey(account_id=new_account, mailbox="INBOX")
        self.assertIsNone(repository.get_cursor(new_mailbox))
        self.assertEqual(repository.get_cursor(old_mailbox).last_uid, 5)
        repository.commit_sync([], MailCursor(
            mailbox=new_mailbox, uid_validity=3, last_uid=2,
            updated_at=__import__("datetime").datetime(2026, 12, 23, tzinfo=UTC),
        ))
        third = service.save_mail(MailSave(
            username="second@example.invalid", host="imap.example.invalid", port=993,
            mailbox="Archive", password="", expected_revision=2,
        ))
        self.assertEqual(third["overview"]["mail"]["saved"]["account_id"], new_account)
        archive = MailboxKey(account_id=new_account, mailbox="Archive")
        self.assertIsNone(repository.get_cursor(archive))
        self.assertEqual(repository.get_cursor(new_mailbox).last_uid, 2)
        self.assertEqual(repository.get_cursor(old_mailbox).last_uid, 5)
        self.assertIn("mail", callbacks)
        self.assertIn("独立保存", third["result"]["message"])

    def test_saved_mail_generation_never_reuses_a_b_a_and_never_exposes_password_digest(self):
        import hashlib

        settings = self.make_settings()
        service = self.make_service(settings, mail_settings_factory=self.mail_factory)
        first = service.save_mail(MailSave(
            username="first@example.invalid", host="imap.example.invalid", port=993,
            mailbox="INBOX", password="", expected_revision=0,
        ))
        mail_a = self.mail_factory()
        version_a = mail_source_version(mail_a)
        self.assertTrue(version_a)
        # 先切到 B 再切回 A，每次保存都必须产生全新代次，不能复用旧 A 版本。
        service.save_mail(MailSave(
            username="second@example.invalid", host="imap.example.invalid", port=993,
            mailbox="INBOX", password="", confirm_secret_reuse=True, expected_revision=1,
        ))
        mail_b = self.mail_factory()
        version_b = mail_source_version(mail_b)
        service.save_mail(MailSave(
            username="first@example.invalid", host="imap.example.invalid", port=993,
            mailbox="INBOX", password="", confirm_secret_reuse=True, expected_revision=2,
        ))
        mail_a2 = self.mail_factory()
        version_a2 = mail_source_version(mail_a2)
        self.assertEqual(len({version_a, version_b, version_a2}), 3)
        self.assertNotEqual(version_a, version_a2)
        self.assertEqual(version_a, mail_a.mail_source_generation)
        # 对外版本只是不可复用随机代次，不暴露密码或其确定性摘要。
        password = "synthetic-mail-password"
        password_digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
        for surface in (version_a, version_b, version_a2, json.dumps(first, ensure_ascii=False)):
            self.assertNotIn(password, surface)
            self.assertNotIn(password_digest[:16], surface)
            self.assertNotIn(password_digest, surface)
        # 同一代次内，助手作用域与工作区/逐封提取读到一致来源版本。
        from career.mail.settings import mail_source_scope
        self.assertEqual(
            mail_source_scope(mail_a2),
            f"{mail_a2.mail_account_id}|{mail_a2.mail_mailbox}|{version_a2}",
        )


class EmbeddingIndexCompatibilityTests(SettingsServiceTestBase):
    def test_model_change_uses_separate_collection_and_keeps_old_index(self):
        from chromadb import PersistentClient
        from chromadb.config import Settings as ChromaSettings
        from langchain_core.embeddings import DeterministicFakeEmbedding
        from rag.vector_index import identity_from_values, index_status
        from rag.vector_store import open_store

        class IdentityEmbedding:
            def __init__(self, model: str, base_url: str):
                self.model = model
                self.openai_api_base = base_url
                self._inner = DeterministicFakeEmbedding(size=16)
            def embed_documents(self, texts):
                return self._inner.embed_documents(texts)
            def embed_query(self, text):
                return self._inner.embed_query(text)

        emb_a = IdentityEmbedding("embed-model-a", "https://a.example.invalid/v1")
        emb_b = IdentityEmbedding("embed-model-b", "https://b.example.invalid/v1")
        store_a = open_store("knowledge", emb_a, self.chroma_dir)
        store_a.add_texts(["alpha"], ids=["a-1"])
        self.assertEqual(len(store_a.get()["ids"]), 1)
        identity_a = identity_from_values("https://a.example.invalid/v1", "embed-model-a")
        self.assertEqual(index_status(self.chroma_dir, identity_a)["status"], "ready")

        settings = self.make_settings(
            embedding_api_key="embed-key-a",
            embedding_base_url="https://a.example.invalid/v1",
            embedding_model_name="embed-model-a",
        )
        service = self.make_service(settings)
        self.assertEqual(service.overview()["embedding"]["vector"]["status"], "ready")
        result = service.save_embedding(EmbeddingSave(
            base_url="https://b.example.invalid/v1",
            model_name="embed-model-b",
            api_key="embed-key-b",
            expected_revision=0,
        ))
        overview = result["overview"]
        self.assertEqual(overview["embedding"]["vector"]["status"], "incompatible")
        self.assertIn("重新", result["result"]["message"])
        # 旧集合与旧向量保留，未被删除。
        client = PersistentClient(path=str(self.chroma_dir), settings=ChromaSettings(anonymized_telemetry=False))
        old_collection = store_a._collection.name
        self.assertGreaterEqual(client.get_collection(old_collection).count(), 1)
        self.assertEqual(settings.embedding_model_name, "embed-model-b")
        store_b = open_store("knowledge", emb_b, self.chroma_dir)
        self.assertNotEqual(store_b._collection.name, old_collection)
        self.assertEqual(store_b.get()["ids"], [])
        store_b.add_texts(["beta"], ids=["b-1"])
        self.assertEqual(store_b.get()["ids"], ["b-1"])
        self.assertGreaterEqual(client.get_collection(old_collection).count(), 1)
        # 新身份重建后状态为 ready，旧身份索引保留但不参与当前检索。
        self.assertEqual(index_status(self.chroma_dir, identity_from_values("https://b.example.invalid/v1", "embed-model-b"))["status"], "ready")

    def test_legacy_same_name_collection_is_not_reused_after_sealed_change(self):
        from chromadb import PersistentClient
        from chromadb.config import Settings as ChromaSettings
        from langchain_core.embeddings import DeterministicFakeEmbedding
        from rag.vector_index import identity_from_values, resolve_collection_name, seal_legacy_collections, index_status

        client = PersistentClient(path=str(self.chroma_dir), settings=ChromaSettings(anonymized_telemetry=False))
        collection = client.get_or_create_collection("knowledge")
        collection.add(ids=["legacy-1"], embeddings=[[0.1] * 16], documents=["legacy"])
        identity_a = identity_from_values("https://a.example.invalid/v1", "legacy-model-a")
        identity_b = identity_from_values("https://b.example.invalid/v1", "legacy-model-b")
        seal_legacy_collections(self.chroma_dir, identity_a)
        status = index_status(self.chroma_dir, identity_b)
        self.assertEqual(status["status"], "incompatible")
        class FakeEmb:
            def __init__(self, model, base): self.model, self.base_url = model, base
        name_b = resolve_collection_name("knowledge", FakeEmb("legacy-model-b", "https://b.example.invalid/v1"), self.chroma_dir)
        self.assertNotEqual(name_b, "knowledge")
        self.assertEqual(collection.count(), 1)


class ProbeValidationTests(SettingsServiceTestBase):
    def test_base_url_validation_rejects_non_http_credentials_and_redirect_targets(self):
        service = self.make_service(self.make_settings(chat_api_key="k", chat_base_url="https://ok.example.invalid/v1", chat_model_name="m"))
        for bad in (
            "ftp://example.invalid/v1",
            "https://user:pass@example.invalid/v1",
            "https://example.invalid/v1?x=1",
            "https://169.254.169.254/latest",
            "http://metadata.google.internal/v1",
            "not-a-url",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(SettingsValidationError):
                    service.test_ai(AiCandidate(base_url=bad, model_name="m", api_key="", confirm_secret_reuse=True))

    def test_jobradar_test_reports_snapshot_status_without_network(self):
        home = self.root / "radar"
        home.mkdir()
        result = self.make_service().test_jobradar(JobRadarCandidate(home=str(home)))
        self.assertTrue(result["ok"])
        self.assertIn("未找到", result["message"])
        self.assertFalse(result["details"]["snapshot"]["available"])
        missing = self.root / "missing"
        result_missing = self.make_service().test_jobradar(JobRadarCandidate(home=str(missing)))
        self.assertFalse(result_missing["ok"])
        self.assertFalse(missing.exists())

    def test_database_schema_check_reports_missing_tables_and_never_writes(self):
        settings = self.make_settings(careerflow_mysql_password="db-secret")
        service = self.make_service(settings)
        with patch("career.settings.probes.probe_mysql", return_value={
            "ok": False, "message": "连接成功，但目标数据库缺少必要表结构：",
            "details": {"missing_tables": ["applications"], "required_count": 16},
        }) as probe:
            result = service.check_database_schema(DatabaseCandidate(
                host="127.0.0.1", port=3306, database="db", user="root", password="db-secret",
            ))
        self.assertFalse(result["ok"])
        self.assertEqual(result["details"]["missing_tables"], ["applications"])
        self.assertTrue(probe.call_args.kwargs["check_schema"])
        self.assertEqual(service.overview()["revision"], 0)

    def test_offerdao_probe_uses_saved_key_without_writing_records(self):
        service = self.make_service(self.make_settings(offerdao_api_key="offerdao-secret"))
        with patch("career.settings.probes.probe_offerdao", return_value={"ok": True, "message": "ok", "details": {}}) as probe:
            result = service.test_offerdao(OfferDaoCandidate(api_key=""))
        self.assertTrue(result["ok"])
        self.assertEqual(probe.call_args.args[0], "offerdao-secret")
        self.assertEqual(service.overview()["revision"], 0)


class SettingsFileIntegrityTests(SettingsServiceTestBase):
    def test_corrupt_or_empty_file_is_reported_and_never_overwritten(self):
        for content in ("{not json", ""):
            self.store_path.unlink(missing_ok=True)
            prior_settings = self.make_settings()
            self.store_path.write_text(content, encoding="utf-8")
            with self.assertRaises(SettingsFileError):
                load_payload_for_source()
            with self.assertRaises(SettingsFileError):
                Settings(_env_file=None)
            service = self.make_service(prior_settings)
            overview = service.overview()
            self.assertFalse(overview["store_ok"])
            self.assertIn("损坏", overview["store_message"])
            with self.assertRaises(SettingsStoreError):
                service.save_memory(MemorySave(long_term_memory_enabled=False, expected_revision=0))
            self.assertEqual(self.store_path.read_text(encoding="utf-8"), content)

    def test_unreadable_file_is_not_treated_as_missing(self):
        self.store_path.write_text("{}", encoding="utf-8")
        with patch.object(Path, "read_text", side_effect=PermissionError("synthetic denied")):
            with self.assertRaises(SettingsFileError):
                load_payload_for_source()

    def test_permission_hardening_failure_keeps_old_file_and_cleans_temp(self):
        write_payload(self.store_path, empty_payload())
        before = self.store_path.read_bytes()
        changed = empty_payload()
        changed["revision"] = 99
        with patch("career.settings.store.secure_local_file", side_effect=OSError("synthetic denied")):
            with self.assertRaises(OSError):
                write_payload(self.store_path, changed)
        self.assertEqual(self.store_path.read_bytes(), before)
        self.assertEqual([path.name for path in self.root.iterdir() if path.name.endswith(".tmp")], [])

    def test_written_settings_and_lock_files_are_owner_only(self):
        from career.settings.store import settings_file_lock
        with settings_file_lock(self.store_path):
            write_payload(self.store_path, empty_payload())
        lock_path = self.store_path.with_name("." + self.store_path.name + ".lock")
        if os.name == "nt":
            import subprocess
            for path in (self.store_path, lock_path):
                output = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True).stdout
                self.assertNotIn("BUILTIN\\Users", output)
                self.assertNotIn("Everyone", output)
                self.assertNotIn("Authenticated Users", output)
                self.assertIn("(F)", output)
        else:
            import stat
            self.assertEqual(stat.S_IMODE(self.store_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(lock_path.stat().st_mode), 0o600)

    def test_gitignore_covers_runtime_settings_and_derivatives(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".runtime/", ignore)


class SchemaContractOverviewTests(SettingsServiceTestBase):
    def test_schema_contract_error_is_exposed_in_overview_and_probe(self):
        from career.settings import schema_contract
        with patch.object(schema_contract, "SCHEMA_FILES", (self.root / "missing-schema.sql",)):
            service = self.make_service()
            overview = service.overview()
            self.assertEqual(overview["database"]["required_tables"], [])
            self.assertIn("结构约定文件", overview["database"]["schema_contract_error"])
            result = service.check_database_schema(DatabaseCandidate(
                host="127.0.0.1", port=3306, database="synthetic_db", user="root", password="synthetic-db-secret",
            ))
        self.assertFalse(result["ok"])
        self.assertIn("结构约定文件", result["message"])
        self.assertFalse(result["details"]["schema_contract_available"])


class AddressPolicyTests(SettingsServiceTestBase):
    def test_local_compatible_base_urls_allowed_and_unsafe_blocked(self):
        from career.settings.address import BaseUrlError, normalize_base_url
        for url in ("http://127.0.0.1:11434/v1/", "http://localhost:8000/v1", "http://192.168.1.10:1234/v1"):
            self.assertEqual(normalize_base_url(url), url.rstrip("/"))
        for url in (
            "ftp://example.invalid/v1",
            "https://user:pass@example.invalid/v1",
            "http://169.254.169.254/latest",
            "http://metadata.google.internal/v1",
            "http://[fe80::1]/v1",
            "http://[::ffff:169.254.169.254]/v1",
        ):
            with self.subTest(url=url):
                with self.assertRaises(BaseUrlError):
                    normalize_base_url(url)

    def test_formal_model_builders_share_safe_url_policy_and_http_redirect_setting(self):
        from model.factory import build_chat_model, build_embedding_model, build_http_client
        for builder in (build_chat_model, build_embedding_model):
            with self.assertRaises(ValueError):
                builder(api_key="synthetic-key", base_url="http://169.254.169.254/v1", model_name="m")
        client = build_http_client(1.0)
        try:
            self.assertFalse(client.follow_redirects)
            local_model = build_chat_model(
                api_key="synthetic-key", base_url="http://127.0.0.1:11434/v1",
                model_name="local-model", http_client=client,
            )
            self.assertEqual(local_model.openai_api_base, "http://127.0.0.1:11434/v1")
        finally:
            client.close()



if __name__ == "__main__":
    unittest.main()
