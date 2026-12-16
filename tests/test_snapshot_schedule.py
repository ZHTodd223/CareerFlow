"""P2-02-E 调度回归：不等待真实 06:00，不请求远端，不启动真实更新。"""
from __future__ import annotations

import io
import signal
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from apscheduler.triggers.cron import CronTrigger

from career.jobs import snapshot_schedule as schedule
from career.jobs.snapshot_schedule import BEIJING, JOB_ID, build_scheduler
from career.jobs.snapshot_update import SnapshotStatus, UpdateResult
from config import Settings


class FakeUpdateService:
    def __init__(self, outcomes=None):
        self.calls = 0
        self.outcomes = list(outcomes or [])

    def update_once(self):
        self.calls += 1
        if self.outcomes:
            return self.outcomes.pop(0)
        return UpdateResult("success", "合成成功", "2026-12-16T00:00:00Z",
                            "2026-12-16T00:00:05Z", "a" * 32, "2026-12-15T10:00:00Z")


class SchedulerRegistrationTests(unittest.TestCase):
    def make(self, *, service=None, hour=None, minute=None, grace=None):
        defaults = SimpleNamespace(jobradar_update_hour=6, jobradar_update_minute=0,
                                   jobradar_update_misfire_grace_seconds=300)
        kwargs = {"service": service or FakeUpdateService()}
        if hour is not None:
            kwargs["hour"] = hour
        if minute is not None:
            kwargs["minute"] = minute
        if grace is not None:
            kwargs["misfire_grace_seconds"] = grace
        with patch.object(schedule, "settings", defaults):
            scheduler = build_scheduler(**kwargs)
        self.addCleanup(lambda: scheduler.running and scheduler.shutdown(wait=False))
        return scheduler

    def test_registers_exactly_one_daily_beijing_job(self):
        scheduler = self.make()
        jobs = scheduler.get_jobs()
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.id, JOB_ID)
        self.assertEqual(str(scheduler.timezone), "Asia/Shanghai")
        self.assertIsInstance(job.trigger, CronTrigger)
        self.assertEqual(str(job.trigger), "cron[hour='6', minute='0']")
        self.assertEqual(job.trigger.timezone, BEIJING)
        self.assertEqual(job.trigger.get_next_fire_time(
            None, datetime(2026, 12, 16, 23, 0, tzinfo=BEIJING)), datetime(2026, 12, 17, 6, 0, tzinfo=BEIJING))
        self.assertEqual(job.trigger.get_next_fire_time(
            datetime(2026, 12, 17, 6, 0, tzinfo=BEIJING),
            datetime(2026, 12, 17, 6, 0, tzinfo=BEIJING)), datetime(2026, 12, 18, 6, 0, tzinfo=BEIJING))
        self.assertTrue(job.coalesce)
        self.assertEqual(job.max_instances, 1)
        self.assertEqual(job.misfire_grace_time, 300)
        self.assertEqual(scheduler._executors["default"]._pool._max_workers, 1)
        self.assertFalse(scheduler.running)

    def test_configurable_minute_hour_and_retention_behavior(self):
        scheduler = self.make(hour=23, minute=59, grace=42)
        job = scheduler.get_job(JOB_ID)
        self.assertEqual(str(job.trigger), "cron[hour='23', minute='59']")
        self.assertEqual(job.trigger.get_next_fire_time(
            None, datetime(2026, 12, 16, 23, 58, tzinfo=BEIJING)), datetime(2026, 12, 16, 23, 59, tzinfo=BEIJING))
        self.assertEqual(job.misfire_grace_time, 42)
        for values in ({"hour": -1}, {"hour": 24}, {"minute": -1}, {"minute": 60},
                       {"hour": True}, {"minute": 1.5}, {"grace": -1}, {"grace": 0}, {"grace": 86401}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.make(**values)

    def test_positive_grace_minimum_and_zero_rejected_before_scheduler_can_start(self):
        # APScheduler's Job rejects 0 ("must be either None or a positive integer").
        # Validate at our boundary and prove valid minimum 1 really starts.
        scheduler = self.make(grace=1)
        self.assertEqual(scheduler.get_job(JOB_ID).misfire_grace_time, 1)
        with self.assertRaises(ValueError):
            self.make(grace=0)
        with self.assertRaises(ValueError):
            Settings(_env_file=None, jobradar_update_misfire_grace_seconds=0)
        scheduler.start(paused=True)
        try:
            self.assertEqual(scheduler.get_job(JOB_ID).misfire_grace_time, 1)
        finally:
            scheduler.shutdown(wait=True)

    def test_start_paused_has_real_next_run_plan_and_shutdown_stops_scheduler(self):
        scheduler = self.make(hour=7, minute=30)
        # 未 start 的 BackgroundScheduler 不向 Job 注入 next_run_time。
        self.assertFalse(hasattr(scheduler.get_job(JOB_ID), "next_run_time"))
        scheduler.start(paused=True)
        try:
            job = scheduler.get_job(JOB_ID)
            planned = job.next_run_time
            self.assertTrue(scheduler.running)
            self.assertEqual((planned.hour, planned.minute), (7, 30))
            self.assertEqual(planned.tzinfo, BEIJING)
            self.assertEqual(len(scheduler.get_jobs()), 1)
            self.assertIs(scheduler.get_job(JOB_ID), job)
        finally:
            scheduler.shutdown(wait=True)
        self.assertFalse(scheduler.running)
        self.assertEqual(scheduler.get_jobs(), [])

    def test_job_function_calls_service_at_most_once_per_trigger_and_propagates_failure_once(self):
        service = FakeUpdateService()
        scheduler = self.make(service=service)
        job = scheduler.get_job(JOB_ID)
        result = job.func()
        self.assertEqual(result.outcome, "success")
        self.assertEqual(service.calls, 1)

        def broken():
            service.calls += 1
            raise TimeoutError("合成调度超时")
        with patch.object(service, "update_once", side_effect=broken):
            with self.assertRaises(TimeoutError):
                job.func()
        self.assertEqual(service.calls, 2)

    def test_rebuild_never_accumulates_jobs_and_never_persists(self):
        first, second = self.make(), self.make()
        self.assertEqual(len(first.get_jobs()), 1)
        self.assertEqual(len(second.get_jobs()), 1)
        self.assertFalse(first.running)
        # 新建调度器不读取/写入上次队列；注册只存在内存。
        self.assertEqual(len(self.make().get_jobs()), 1)


class SchedulerConfigurationTests(unittest.TestCase):
    def test_config_environment_and_validation(self):
        default = Settings(_env_file=None)
        self.assertEqual((default.jobradar_update_hour, default.jobradar_update_minute,
                          default.jobradar_update_misfire_grace_seconds), (6, 0, 300))
        with patch.dict("os.environ", {"JOBRADAR_UPDATE_HOUR": "7", "JOBRADAR_UPDATE_MINUTE": "15",
                                       "JOBRADAR_UPDATE_MISFIRE_GRACE_SECONDS": "45"}):
            configured = Settings(_env_file=None)
            self.assertEqual((configured.jobradar_update_hour, configured.jobradar_update_minute), (7, 15))
            self.assertEqual(configured.jobradar_update_misfire_grace_seconds, 45)
        for key, value in (("jobradar_update_hour", 24), ("jobradar_update_minute", 60),
                           ("jobradar_update_misfire_grace_seconds", -1), ("jobradar_update_misfire_grace_seconds", 0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                Settings(_env_file=None, **{key: value})

    def test_environment_configured_time_reaches_scheduler(self):
        with patch.dict("os.environ", {"JOBRADAR_UPDATE_HOUR": "4", "JOBRADAR_UPDATE_MINUTE": "25"},
                        clear=False):
            configured = Settings(_env_file=None)
        # 显式验证配置到 cron 的接线；不依赖 .env 里用户的当前配置。
        with patch.object(schedule, "settings", configured):
            scheduler = build_scheduler(service=FakeUpdateService())
        self.assertEqual(str(scheduler.get_job(JOB_ID).trigger), "cron[hour='4', minute='25']")


class SchedulerCommandTests(unittest.TestCase):
    def result(self, outcome, message="合成结果"):
        return UpdateResult(outcome, message, "2026-12-16T00:00:00Z", "2026-12-16T00:00:01Z",
                            "a" * 32, "2026-12-15T10:00:00Z")

    def run_main(self, argv, service=None):
        sink = io.StringIO()
        if service is not None:
            with patch.object(schedule, "SnapshotUpdateService", return_value=service):
                with redirect_stdout(sink):
                    code = schedule.main(argv)
            return code, sink.getvalue()
        with redirect_stdout(sink):
            code = schedule.main(argv)
        return code, sink.getvalue()

    def test_run_now_manual_once_success_no_update_and_failed_exit_codes(self):
        for outcome, expected in (("success", 0), ("no_update", 0), ("failed", 1)):
            with self.subTest(outcome=outcome):
                service = FakeUpdateService([self.result(outcome, f"合成 {outcome} 次")])
                code, output = self.run_main(["--run-now"], service)
                self.assertEqual(code, expected)
                self.assertEqual(service.calls, 1)
                self.assertIn(f"更新结果：{outcome}", output)
                self.assertIn("开始（UTC）", output)
                self.assertIn("结束（UTC）", output)

    def test_run_now_single_service_default_keep_and_failure_not_retried(self):
        service = FakeUpdateService([self.result("failed", "合成网络失败")])
        code, _ = self.run_main(["--run-now"], service)
        self.assertEqual(code, 1)
        self.assertEqual(service.calls, 1)

    def test_status_command_is_read_only_and_exit_codes(self):
        available = SnapshotStatus("/synthetic", True, "a" * 32, "2026-12-15T10:00:00Z", "活动快照可读。", None)
        for status, expected in ((available, 0), (SnapshotStatus("/synthetic", False, None, None,
                                                                 "合成不可用", None), 2)):
            with patch.object(schedule, "read_snapshot_status", return_value=status) as reader:
                code, output = self.run_main(["--status"])
            reader.assert_called_once_with()
            self.assertEqual(code, expected)
            self.assertIn("活动版本", output)
            if status.available:
                self.assertIn("活动快照：可读", output)
            else:
                self.assertIn("合成不可用", output)

    def test_print_next_does_not_execute_service_or_network(self):
        service = FakeUpdateService()
        defaults = SimpleNamespace(jobradar_update_hour=6, jobradar_update_minute=0,
                                   jobradar_update_misfire_grace_seconds=300)
        with patch.object(schedule, "settings", defaults), \
             patch("jobradar.local.remote_digests", side_effect=AssertionError("不得联网")):
            code, output = self.run_main(["--print-next"], service)
        self.assertEqual(code, 0)
        self.assertEqual(service.calls, 0)
        self.assertIn("Asia/Shanghai", output)
        self.assertIn("cron[hour='6', minute='0']", output)
        self.assertIn("下一次计划：", output)

    def test_sigint_requests_stop_and_shutdown_is_called_gracefully(self):
        state = {"running": False, "started": False, "shutdown": [], "handlers": {}}

        class FakeScheduler:
            running = False
            timezone = BEIJING

            def start(self):
                state["started"] = True
                state["running"] = True
                self.running = True
                # 模拟启动后用户 Ctrl+C 命中；主循环检查 event 后退出。
                state["handlers"][signal.SIGINT](signal.SIGINT, None)

            def get_job(self, job_id):
                return SimpleNamespace(next_run_time=datetime(2026, 12, 17, 6, 0, tzinfo=BEIJING),
                                       trigger=CronTrigger(hour=6, minute=0, timezone=BEIJING))

            def get_jobs(self):
                return [self.get_job(JOB_ID)]

            def shutdown(self, *, wait=True):
                state["shutdown"].append(wait)
                self.running = False

        defaults = SimpleNamespace(jobradar_update_hour=6, jobradar_update_minute=0,
                                   jobradar_update_misfire_grace_seconds=300)
        with patch.object(schedule, "settings", defaults), \
             patch.object(schedule, "build_scheduler", return_value=FakeScheduler()), \
             patch.object(schedule.signal, "signal",
                          side_effect=lambda sig, handler: state["handlers"].__setitem__(sig, handler) or signal.SIG_DFL):
            code, output = self.run_main([])
        self.assertEqual(code, 0)
        self.assertTrue(state["started"])
        self.assertEqual(state["shutdown"], [True])
        self.assertIn("已启动", output)
        self.assertIn("已停止", output)


if __name__ == "__main__":
    unittest.main()
