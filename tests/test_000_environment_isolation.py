"""测试入口隔离回归：必须先于其他测试模块导入，确保应用模块读到隔离配置。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

# 在 unittest discover 场景下由首个模块触发包隔离；单模块运行由 tests/__init__.py 触发。
from tests import _test_env

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNTIME_FILES = (
    ROOT / ".runtime" / "resume.db",
    ROOT / ".runtime" / "assistant.db",
    ROOT / ".runtime" / "settings.json",
    ROOT / ".runtime" / "job_exploration_trusted_jobs.json",
    ROOT / ".runtime" / "mail.db",
    ROOT / ".runtime" / "workflows" / "checkpoint.db",
)


class TestEnvironmentIsolationTests(unittest.TestCase):
    def test_environment_paths_are_isolated_before_app_import(self):
        runtime = Path(os.environ["CAREERFLOW_TEST_RUNTIME_DIR"]).resolve()
        self.assertNotIn(ROOT / ".runtime", runtime.parents)
        for key in (
            "CAREERFLOW_SETTINGS_FILE",
            "CAREERFLOW_ASSISTANT_DB",
            "CAREERFLOW_RESUME_DB",
            "CAREERFLOW_TRUSTED_JOBS_FILE",
            "CAREERFLOW_WORKFLOW_CHECKPOINT_FILE",
            "MAIL_DB_PATH",
        ):
            value = Path(os.environ[key]).resolve()
            # 路径必须位于隔离运行目录内（不在隔离目录时会抛 ValueError）。
            value.relative_to(runtime)
            self.assertNotIn(ROOT / ".runtime", value.parents)
        self.assertEqual(os.environ["CAREERFLOW_STORAGE_BACKEND"], "memory")
        self.assertEqual(os.environ.get("CHAT_API_KEY"), "")
        self.assertEqual(os.environ.get("CHAT_BASE_URL"), "")
        self.assertEqual(os.environ.get("CHAT_MODEL_NAME"), "")
        self.assertNotEqual(os.environ.get("RUN_MYSQL_TESTS"), "1")

    def test_default_runtime_files_are_not_created_or_modified_by_app_import(self):
        before = {
            path: (path.stat().st_mtime_ns, path.stat().st_size)
            for path in DEFAULT_RUNTIME_FILES
            if path.exists()
        }
        from career.api.app import create_app

        app = create_app()
        self.assertIsNotNone(app.state.resume_store)
        after = {
            path: (path.stat().st_mtime_ns, path.stat().st_size)
            for path in DEFAULT_RUNTIME_FILES
            if path.exists()
        }
        self.assertEqual(before, after)
        runtime = Path(os.environ["CAREERFLOW_TEST_RUNTIME_DIR"]).resolve()
        self.assertTrue(
            str(Path(os.environ["CAREERFLOW_RESUME_DB"]).resolve()).startswith(str(runtime))
        )


class TestEnvironmentIsolationNegativeTests(unittest.TestCase):
    @staticmethod
    def _child_env(**overrides: str) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("CAREERFLOW_TEST_MYSQL_DATABASE_AUTO", None)
        env.pop("RUN_MYSQL_TESTS", None)
        env["PYTHONPATH"] = str(ROOT)
        env["PYTHONIOENCODING"] = "utf-8"
        env.update(overrides)
        return env

    def _run_import_child(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        script = (
            "import json, os\n"
            "from tests import _test_env\n"
            "keys = ['CAREERFLOW_STORAGE_BACKEND', 'CAREERFLOW_TEST_RUNTIME_DIR', "
            "'CAREERFLOW_SETTINGS_FILE', 'CAREERFLOW_ASSISTANT_DB', 'CAREERFLOW_RESUME_DB', "
            "'CAREERFLOW_TRUSTED_JOBS_FILE', 'CAREERFLOW_WORKFLOW_CHECKPOINT_FILE', "
            "'MAIL_DB_PATH', 'CHAT_API_KEY', 'CHAT_BASE_URL', 'CHAT_MODEL_NAME', "
            "'EMBEDDING_API_KEY', 'EMBEDDING_BASE_URL', 'EMBEDDING_MODEL_NAME', "
            "'OFFERDAO_API_KEY', 'JOBRADAR_HOME', 'MAIL_IMAP_HOST', 'MAIL_USERNAME', "
            "'MAIL_PASSWORD', 'CAREERFLOW_HOST_TOKEN', 'CAREERFLOW_MYSQL_DATABASE', "
            "'CAREERFLOW_TEST_MYSQL_DATABASE_AUTO']\n"
            "print(json.dumps({key: os.environ.get(key) for key in keys}, ensure_ascii=True))\n"
        )
        return subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env=self._child_env(**overrides),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    def test_inherited_runtime_still_forces_isolation_and_child_keeps_parent_dir(self):
        inherited = Path(
            tempfile.mkdtemp(prefix="inherit-runtime-", dir=str(_test_env._TEST_RUNTIME_ROOT))
        )
        self.addCleanup(shutil.rmtree, inherited, True)
        real_settings = str(ROOT / ".runtime" / "settings.json")
        result = self._run_import_child(
            CAREERFLOW_TEST_RUNTIME_DIR=str(inherited),
            CAREERFLOW_STORAGE_BACKEND="mysql",
            CAREERFLOW_SETTINGS_FILE=real_settings,
            CAREERFLOW_ASSISTANT_DB=str(ROOT / ".runtime" / "assistant.db"),
            CAREERFLOW_RESUME_DB=str(ROOT / ".runtime" / "resume.db"),
            CAREERFLOW_TRUSTED_JOBS_FILE=str(ROOT / ".runtime" / "job.json"),
            CAREERFLOW_WORKFLOW_CHECKPOINT_FILE=str(ROOT / ".runtime" / "checkpoint.db"),
            MAIL_DB_PATH=str(ROOT / ".runtime" / "mail.db"),
            CHAT_API_KEY="real-chat-placeholder",
            CHAT_BASE_URL="https://real-model.example.invalid/v1",
            CHAT_MODEL_NAME="real-chat-model",
            EMBEDDING_API_KEY="real-embedding-placeholder",
            EMBEDDING_BASE_URL="https://real-embedding.example.invalid/v1",
            EMBEDDING_MODEL_NAME="real-embedding-model",
            OFFERDAO_API_KEY="real-offerdao-placeholder",
            JOBRADAR_HOME=str(ROOT / "real-jobradar-home"),
            MAIL_IMAP_HOST="imap.real.example.invalid",
            MAIL_USERNAME="real-user@example.invalid",
            MAIL_PASSWORD="real-mail-password-placeholder",
            CAREERFLOW_HOST_TOKEN="real-host-token-placeholder",
            CAREERFLOW_MYSQL_DATABASE="careerflow",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        child_env = json.loads(result.stdout.strip())
        runtime = inherited.resolve()
        self.assertEqual(Path(child_env["CAREERFLOW_TEST_RUNTIME_DIR"]).resolve(), runtime)
        self.assertEqual(child_env["CAREERFLOW_STORAGE_BACKEND"], "memory")
        for key in (
            "CAREERFLOW_SETTINGS_FILE",
            "CAREERFLOW_ASSISTANT_DB",
            "CAREERFLOW_RESUME_DB",
            "CAREERFLOW_TRUSTED_JOBS_FILE",
            "CAREERFLOW_WORKFLOW_CHECKPOINT_FILE",
            "MAIL_DB_PATH",
        ):
            value = Path(child_env[key]).resolve()
            value.relative_to(runtime)
            self.assertNotIn(ROOT / ".runtime", value.parents)
        for key in (
            "CHAT_API_KEY",
            "CHAT_BASE_URL",
            "CHAT_MODEL_NAME",
            "EMBEDDING_API_KEY",
            "EMBEDDING_BASE_URL",
            "EMBEDDING_MODEL_NAME",
            "OFFERDAO_API_KEY",
            "JOBRADAR_HOME",
            "MAIL_IMAP_HOST",
            "MAIL_USERNAME",
            "MAIL_PASSWORD",
            "CAREERFLOW_HOST_TOKEN",
        ):
            self.assertEqual(child_env[key], "", key)
        self.assertEqual(child_env["CAREERFLOW_MYSQL_DATABASE"], "careerflow_test")
        self.assertEqual(child_env["CAREERFLOW_TEST_MYSQL_DATABASE_AUTO"], "1")
        # 子进程退出后不清理父进程拥有的运行目录。
        self.assertTrue(inherited.is_dir())

    def test_unsafe_preset_runtime_dirs_are_rejected(self):
        fd, not_a_dir_name = tempfile.mkstemp(
            prefix="not-dir-", dir=str(_test_env._TEST_RUNTIME_ROOT)
        )
        os.close(fd)
        not_a_dir = Path(not_a_dir_name)
        self.addCleanup(not_a_dir.unlink, True)
        candidates = [
            str(ROOT / ".runtime"),
            str(ROOT / ".test-runtime"),
            "relative-runtime",
            str(not_a_dir),
        ]
        if os.name == "nt":
            candidates.append("C:/Temp/careerflow-test-runtime")
        for candidate in candidates:
            with self.subTest(candidate=candidate):
                result = self._run_import_child(CAREERFLOW_TEST_RUNTIME_DIR=candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("不安全", result.stderr)

    def test_mysql_entry_guard_rejects_formal_default_and_mismatched_databases(self):
        from career.db.session import MySQLConfig
        from tests._test_env import require_mysql_test_database

        with patch.dict(
            os.environ,
            {
                "RUN_MYSQL_TESTS": "1",
                "CAREERFLOW_MYSQL_DATABASE": "careerflow",
                "CAREERFLOW_TEST_MYSQL_DATABASE_AUTO": "0",
            },
            clear=False,
        ):
            for database in ("careerflow", "careerflow_prod"):
                with self.assertRaises(RuntimeError):
                    require_mysql_test_database(MySQLConfig(database=database))
        with patch.dict(
            os.environ,
            {
                "RUN_MYSQL_TESTS": "1",
                "CAREERFLOW_MYSQL_DATABASE": "careerflow_test",
                "CAREERFLOW_TEST_MYSQL_DATABASE_AUTO": "1",
            },
            clear=False,
        ):
            with self.assertRaises(RuntimeError):
                require_mysql_test_database(MySQLConfig(database="careerflow_test"))
        with patch.dict(
            os.environ,
            {
                "RUN_MYSQL_TESTS": "1",
                "CAREERFLOW_MYSQL_DATABASE": "careerflow_audit_test",
                "CAREERFLOW_TEST_MYSQL_DATABASE_AUTO": "0",
            },
            clear=False,
        ):
            self.assertEqual(
                require_mysql_test_database(MySQLConfig(database="careerflow_audit_test")),
                "careerflow_audit_test",
            )
            with self.assertRaises(RuntimeError):
                require_mysql_test_database(MySQLConfig(database="careerflow_other_test"))
        with patch.dict(
            os.environ,
            {
                "RUN_MYSQL_TESTS": "1",
                "CAREERFLOW_MYSQL_DATABASE": "prod_shape_test",
                "CAREERFLOW_TEST_MYSQL_DATABASE_AUTO": "0",
            },
            clear=False,
        ), patch("tests._test_env._formal_mysql_database_names", return_value={"prod_shape_test"}):
            with self.assertRaises(RuntimeError):
                require_mysql_test_database(MySQLConfig(database="prod_shape_test"))

    def test_all_mysql_integration_entries_reject_formal_database(self):
        entries = {
            "tests.test_db_mysql": "MySQLRepositoryTests",
            "tests.test_application_management_mysql": "ApplicationManagementMySQLTests",
            "tests.test_job_exploration_mysql": "JobExplorationMySQLTests",
            "tests.test_course_import_mysql": "MySQLCourseImportTests",
            "tests.test_i2_integration": "I2MySQLIntegrationTests",
            "tests.test_l4c_approval": "FormalApprovalMySQLTests",
            "tests.test_l5c_planning": "MySQLPlanningPersistenceTests",
            "tests.test_p6c7_review_mysql": "P6C7ReviewMysqlTests",
            "tests.test_p6c8_dashboard_mysql": "DashboardMysqlTests",
            "tests.test_settings_mysql": "SettingsMysqlIntegrationTests",
        }
        script = (
            "import importlib\n"
            f"entries = {entries!r}\n"
            "for module_name, class_name in entries.items():\n"
            "    module = importlib.import_module(module_name)\n"
            "    klass = getattr(module, class_name)\n"
            "    try:\n"
            "        klass.setUpClass()\n"
            "    except RuntimeError as exc:\n"
            "        message = str(exc)\n"
            "        if '拒绝' not in message:\n"
            "            raise SystemExit(f'{module_name}: unexpected error: {message}')\n"
            "    else:\n"
            "        raise SystemExit(f'{module_name}: formal database was not rejected')\n"
            "print('all-rejected')\n"
        )
        env = self._child_env(
            RUN_MYSQL_TESTS="1",
            CAREERFLOW_MYSQL_DATABASE="careerflow",
            CAREERFLOW_MYSQL_HOST="127.0.0.1",
            CAREERFLOW_MYSQL_PORT="1",
            CAREERFLOW_STORAGE_BACKEND="memory",
        )
        env.pop("CAREERFLOW_TEST_RUNTIME_DIR", None)
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("all-rejected", result.stdout)


if __name__ == "__main__":
    unittest.main()
