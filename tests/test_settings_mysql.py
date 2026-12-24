"""P6-C9 设置中心真实 MySQL 集成测试（默认跳过）。

运行前置：设置 RUN_MYSQL_TESTS=1，并让 CAREERFLOW_MYSQL_DATABASE 指向以 _test 结尾的隔离库。
仅连接隔离测试库，执行只读检测/表结构检查；保存测试只写临时设置文件，不切换真实运行服务。
"""
from __future__ import annotations

from tests._test_env import TEST_TMP_ROOT
from pathlib import Path
import os
import re
import tempfile
import unittest

import pymysql

from career.settings import probes
from career.settings.errors import SettingsConnectionRejected
from career.settings.schemas import DatabaseSave
from career.settings.service import SettingsService
from config import Settings

ROOT = Path(__file__).resolve().parents[1]
MYSQL = os.environ.get("RUN_MYSQL_TESTS") == "1"
SCHEMA_PATHS = (
    ROOT / "career" / "db" / "schema.sql",
    ROOT / "career" / "db" / "approval_schema.sql",
    ROOT / "career" / "db" / "feedback_schema.sql",
    ROOT / "career" / "db" / "planning_schema.sql",
    ROOT / "career" / "db" / "course_schema.sql",
)


def schema_statements() -> list[str]:
    statements: list[str] = []
    for path in SCHEMA_PATHS:
        lines = [
            line for line in path.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("--")
        ]
        statements.extend(part.strip() for part in "\n".join(lines).split(";") if part.strip())
    return statements


@unittest.skipUnless(MYSQL, "需要真实 MySQL；设置 RUN_MYSQL_TESTS=1 后运行")
class SettingsMysqlIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        base = Settings()
        if not base.careerflow_mysql_database.endswith("_test"):
            raise RuntimeError("真实 MySQL 测试库名必须以 _test 结尾，拒绝操作其他数据库")
        cls.host = base.careerflow_mysql_host
        cls.port = base.careerflow_mysql_port
        cls.user = base.careerflow_mysql_user
        cls.password = base.careerflow_mysql_password.get_secret_value()
        cls.database = base.careerflow_mysql_database
        cls.missing_database = cls.database + "_empty"
        cls._ensure_database(cls.database)
        cls._ensure_database(cls.missing_database)
        with cls._connect(cls.database) as connection:
            with connection.cursor() as cursor:
                for statement in schema_statements():
                    cursor.execute(statement)
            connection.commit()

    @classmethod
    def _connect(cls, database: str | None = None):
        return pymysql.connect(
            host=cls.host, port=cls.port, user=cls.user, password=cls.password,
            database=database, charset="utf8mb4", connect_timeout=5, read_timeout=5,
            write_timeout=5, autocommit=True,
        )

    @classmethod
    def _ensure_database(cls, name: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            raise RuntimeError("隔离测试库名不合法")
        connection = cls._connect(None)
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4")
        finally:
            connection.close()

    def setUp(self) -> None:
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="p6c9-mysql-", dir=TEST_TMP_ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.store_path = Path(self.tmp.name) / "settings.json"
        env = __import__("unittest.mock", fromlist=["patch"]).patch.dict(
            os.environ, {"CAREERFLOW_SETTINGS_FILE": str(self.store_path)}, clear=False,
        )
        env.start()
        self.addCleanup(env.stop)
        self.runtime = Settings()
        self.runtime.careerflow_storage_backend = "memory"
        self.service = SettingsService(
            path=self.store_path,
            runtime_settings=self.runtime,
            mail_settings_factory=lambda: __import__("career.mail.settings", fromlist=["MailSettings"]).MailSettings(_env_file=None),
            chroma_directory=Path(self.tmp.name) / "chroma",
        )

    def test_real_schema_probe_reads_required_tables_without_ddl(self):
        before = self._table_names()
        result = probes.probe_mysql(
            self.host, self.port, self.user, self.password, self.database, check_schema=True,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["details"]["missing_tables"], [])
        self.assertEqual(result["details"]["required_count"], len(probes.required_mysql_tables()))
        self.assertFalse(result["details"]["write_permission_verified"])
        self.assertIn("业务写入权限未验证", result["message"])
        self.assertTrue(result["details"]["schema_contract_verified"])
        self.assertEqual(self._table_names(), before)
        connection_result = probes.probe_mysql(
            self.host, self.port, self.user, self.password, self.database, check_schema=False,
        )
        self.assertTrue(connection_result["ok"])
        self.assertTrue(connection_result["details"]["connected"])

    def test_missing_schema_is_detected_and_save_is_rejected_without_side_effects(self):
        missing = probes.probe_mysql(
            self.host, self.port, self.user, self.password, self.missing_database, check_schema=True,
        )
        self.assertFalse(missing["ok"])
        self.assertIn("表结构校验未通过", missing["message"])
        self.assertIn("缺少表", missing["message"])
        self.assertEqual(set(missing["details"]["missing_tables"]), set(probes.required_mysql_tables()))
        before = self.service.overview()
        with self.assertRaises(SettingsConnectionRejected):
            self.service.save_database(DatabaseSave(
                storage_backend="mysql", host=self.host, port=self.port, user=self.user,
                database=self.missing_database, password="", confirm_secret_reuse=True,
                acknowledge_no_migration=True, expected_revision=before["revision"],
            ))
        after = self.service.overview()
        self.assertEqual(after["revision"], before["revision"])
        self.assertEqual(after["pending_restart"], [])
        self.assertEqual(self.runtime.careerflow_mysql_database, self.database)
        self.assertNotIn(self.password, repr(missing))

    def test_save_valid_database_requires_restart_and_leaves_runtime_unchanged(self):
        before = self.service.overview()
        result = self.service.save_database(DatabaseSave(
            storage_backend="mysql", host=self.host, port=self.port, user=self.user,
            database=self.database, password="", acknowledge_no_migration=True,
            expected_revision=before["revision"],
        ))
        self.assertTrue(result["result"]["restart_required"])
        self.assertFalse(result["result"]["applied"])
        self.assertEqual(result["overview"]["database"]["saved"]["database"], self.database)
        self.assertEqual(result["overview"]["database"]["runtime"]["storage_backend"], "memory")
        self.assertEqual(self.runtime.careerflow_storage_backend, "memory")
        self.assertIn("database", result["overview"]["pending_restart"])
        import json
        self.assertNotIn(self.password, json.dumps(result, ensure_ascii=False))

    def _table_names(self) -> set[str]:
        connection = self._connect(self.database)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SHOW TABLES")
                return {row[0] for row in cursor.fetchall()}
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()