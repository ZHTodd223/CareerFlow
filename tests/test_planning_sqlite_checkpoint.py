"""L5-B2 关键场景 6：SQLite 检查点跨进程恢复一个等待中的任务。

两个真正独立的 Python 子进程共享同一个 SQLite 检查点文件；任务来源与日程仓储是
内存实现，在每个子进程里用相同的合成数据重建 —— 检查点持久化不等于业务数据持久化。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TASK_ID = "synthetic-sqlite-task"


class PlanningSqliteCrossProcessTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.checkpoint_path = Path(self._tmpdir.name) / "planning-checkpoint.db"
        self.repo_root = Path(__file__).resolve().parents[1]
        self.worker = self.repo_root / "tests" / "fixtures" / "planning_sqlite_worker.py"
        self.env = os.environ.copy()
        self.env["PYTHONIOENCODING"] = "utf-8"
        self.env["PYTHONPATH"] = os.pathsep.join(
            part for part in (str(self.repo_root), self.env.get("PYTHONPATH", "")) if part
        )

    def _run_worker(self, action: str) -> dict:
        completed = subprocess.run(
            [
                sys.executable,
                str(self.worker),
                action,
                str(self.checkpoint_path),
                TASK_ID,
            ],
            cwd=str(self.repo_root),
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"worker failed: {action}\nstdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        results = [
            line for line in completed.stdout.splitlines() if line.startswith("RESULT_JSON=")
        ]
        self.assertTrue(results, msg=f"no RESULT_JSON in stdout: {completed.stdout}")
        return json.loads(results[-1].split("=", 1)[1])

    def test_waiting_task_survives_process_exit_and_resumes_in_another_process(self):
        started = self._run_worker("start")
        self.assertEqual(started["stage"], "awaiting_input")
        self.assertEqual(started["waiting_type"], "candidate_selection")
        self.assertEqual(started["plan_version"], 1)
        self.assertEqual(started["candidate_ids"], ["candidate-1", "candidate-2"])
        self.assertTrue(self.checkpoint_path.exists())
        self.assertGreater(self.checkpoint_path.stat().st_size, 0)

        # 进程 1 已退出；下面由另一个独立 Python 进程打开同一检查点继续。
        resumed = self._run_worker("resume")
        self.assertEqual(resumed["inspected_before"], started)
        self.assertEqual(resumed["outcome"], "registered")
        self.assertEqual(
            resumed["registered_item_id"], f"planning-schedule:{TASK_ID}"
        )
        self.assertEqual(resumed["registered_start"], "2026-12-17T14:00:00+08:00")
        self.assertEqual(resumed["registered_end"], "2026-12-17T15:00:00+08:00")
        self.assertEqual(resumed["repository_count"], 3)


if __name__ == "__main__":
    unittest.main()
