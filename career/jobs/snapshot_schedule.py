"""P2-02-E：独立的 Job Radar 快照调度进程（APScheduler 3）。"""
from __future__ import annotations

import argparse
import signal
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from career.jobs.snapshot_update import SnapshotUpdateService, format_status, read_snapshot_status
from config import settings

BEIJING = ZoneInfo("Asia/Shanghai")
JOB_ID = "job-radar-snapshot-update"


def build_scheduler(*, hour: int | None = None, minute: int | None = None,
                    misfire_grace_seconds: int | None = None,
                    service: SnapshotUpdateService | None = None) -> BackgroundScheduler:
    """只注册一次每日任务的内存调度器，执行线程串行、合并误点，不持久化队列。"""
    hour = settings.jobradar_update_hour if hour is None else hour
    minute = settings.jobradar_update_minute if minute is None else minute
    grace = (settings.jobradar_update_misfire_grace_seconds
             if misfire_grace_seconds is None else misfire_grace_seconds)
    if type(hour) is not int or not 0 <= hour <= 23:
        raise ValueError("调度小时必须为 0–23")
    if type(minute) is not int or not 0 <= minute <= 59:
        raise ValueError("调度分钟必须为 0–59")
    if type(grace) is not int or not 1 <= grace <= 86400:
        raise ValueError("misfire_grace_seconds 必须为 1–86400；APScheduler 要求正整数")
    update = service or SnapshotUpdateService(quiet=True)
    scheduler = BackgroundScheduler(
        timezone=BEIJING,
        executors={"default": ThreadPoolExecutor(max_workers=1)},
        jobstores={"default": MemoryJobStore()},
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": grace},
    )

    def run_snapshot_update():
        # 无重试封装：一次 APScheduler 触发至多调用 update_once 一次；真实锁
        # 防重叠并覆盖手动 CLI 与其它调度进程。quiet 只在调度线程隔离进度输出。
        return update.update_once()

    scheduler.add_job(
        run_snapshot_update,
        trigger=CronTrigger(hour=hour, minute=minute, timezone=BEIJING),
        id=JOB_ID,
        name="Job Radar 每日快照更新（北京时间）",
        replace_existing=False,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=grace,
    )
    return scheduler


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CareerFlow 独立 Job Radar 快照调度器（每天北京时间默认 06:00，不随 Streamlit 启动）",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--run-now", action="store_true", help="通过同一更新服务手动执行一次，然后退出")
    group.add_argument("--status", action="store_true", help="只读活动快照和最近更新记录，不联网")
    group.add_argument("--print-next", action="store_true", help="只输出调度器注册与下次计划，不启动")
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    if args.status:
        status = read_snapshot_status()
        print(format_status(status))
        return 0 if status.available else 2
    if args.run_now:
        result = SnapshotUpdateService().update_once()
        print(f"更新结果：{result.outcome} ｜ {result.message}")
        print(f"开始（UTC）：{result.started_at} ｜ 结束（UTC）：{result.finished_at}")
        print(f"活动版本：{result.active_version or '未记录'} ｜ 数据截至：{result.data_as_of or '未提供'}")
        return 0 if result.outcome != "failed" else 1

    scheduler = build_scheduler()
    job = scheduler.get_job(JOB_ID)
    if job is None or len(scheduler.get_jobs()) != 1:
        raise RuntimeError("调度器必须只有一条 Job Radar 更新任务")
    if args.print_next:
        scheduler.start(paused=True)
        try:
            job = scheduler.get_job(JOB_ID)
            print(f"任务 ID：{job.id}；时区：{scheduler.timezone}；触发：{job.trigger}")
            print(f"下一次计划：{job.next_run_time.isoformat()}")
            print("此命令只注册计划、不启动任务执行、不查询远端。")
        finally:
            scheduler.shutdown(wait=False)
        return 0
    stop = threading.Event()

    def request_stop(signum, frame):
        stop.set()

    prior = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            prior[sig] = signal.signal(sig, request_stop)
        except (ValueError, OSError):
            pass
    try:
        scheduler.start()
        job = scheduler.get_job(JOB_ID)
        print(f"Job Radar 调度器已启动；时区 {scheduler.timezone}；每日 {settings.jobradar_update_hour:02d}:"
              f"{settings.jobradar_update_minute:02d}；下次运行 {job.next_run_time.isoformat()}；按 Ctrl+C 停止。",
              flush=True)
        while not stop.wait(1.0):
            if not scheduler.running:
                break
    except KeyboardInterrupt:
        pass
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=True)
        for sig, handler in prior.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
    print("Job Radar 调度器已停止；进程关闭期间不会执行更新。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
