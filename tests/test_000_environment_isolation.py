"""测试入口隔离回归：必须先于其他测试模块导入，确保应用模块读到隔离配置。"""
from __future__ import annotations

import os
from pathlib import Path
import unittest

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


if __name__ == "__main__":
    unittest.main()
