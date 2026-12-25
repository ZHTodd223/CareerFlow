"""P2-02-E：Job Radar 官方快照的受控更新与只读状态。

下载、解压、数据库契约校验、暂存、原子激活和读租约都复用
jobsearchradar 3.0.0。这里只负责编排：持有官方更新锁、比较发布摘要、
调用官方更新、在官方激活前额外核对候选代、记录本地 JSON 状态。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import uuid
from contextlib import closing, redirect_stderr, redirect_stdout
from threading import Lock
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Literal

from jobradar import cli as official_cli
from jobradar import local
from jobradar.compact_text import is_compact_text, register_compact_functions
from jobradar.file_lock import file_lock
from jobradar.store.validate import validate_database

from career.jobs.job_radar import official_jobradar_environment, resolve_jobradar_home

SOURCE = "job_radar"
STATE_FILENAME = "job_radar_update_state.json"
STATE_VERSION = 1
_GEN = re.compile(r"[a-f0-9]{20}")
_ACTIVE_VERSION = re.compile(r"[a-f0-9]{32}")
# Windows 的官方 msvcrt 文件锁是每进程语义；同进程两个线程不能只靠它。
# 此进程级锁只覆盖本模块 service 实例，不替代仍在外层持有的官方更新锁。
_PROCESS_UPDATES = Lock()
_OUTCOMES = {"success", "no_update", "failed"}
_LABELS = {"success": "更新成功", "no_update": "无需更新", "failed": "更新失败"}
UpdateOutcome = Literal["success", "no_update", "failed"]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


@dataclass(frozen=True)
class UpdateResult:
    """一次更新尝试的实际记录；started_at/finished_at 均是真实 UTC 时刻。"""

    outcome: UpdateOutcome
    message: str
    started_at: str
    finished_at: str
    active_version: str | None
    data_as_of: str | None
    previous_version: str | None = None
    remote_version: str | None = None


@dataclass(frozen=True)
class SnapshotStatus:
    """只读快照状态；获取它不检查远端也不下载。"""

    home: str | None
    available: bool
    active_version: str | None
    data_as_of: str | None
    message: str
    last_run: dict | None = None


def state_path(home: str | Path) -> Path:
    return Path(home) / STATE_FILENAME


def _record_payload(result: UpdateResult) -> dict:
    return {
        "outcome": result.outcome,
        "message": result.message,
        "started_at": result.started_at,
        "finished_at": result.finished_at,
        "active_version": result.active_version,
        "data_as_of": result.data_as_of,
        "previous_version": result.previous_version,
        "remote_version": result.remote_version,
    }


def _valid_record(value: object) -> dict | None:
    if not isinstance(value, dict) or value.get("outcome") not in _OUTCOMES:
        return None
    if not isinstance(value.get("message"), str):
        return None
    for key in ("started_at", "finished_at", "active_version", "data_as_of", "previous_version", "remote_version"):
        if value.get(key) is not None and not isinstance(value.get(key), str):
            return None
        if key in {"started_at", "finished_at"} and _parse_time(value.get(key)) is None:
            return None
        if key == "data_as_of" and value.get(key) is not None and _parse_time(value.get(key)) is None:
            return None
    fields = ("outcome", "message", "started_at", "finished_at", "active_version",
              "data_as_of", "previous_version", "remote_version")
    return {field: value.get(field) for field in fields}


def read_state(home: str | Path) -> dict | None:
    """读取最近一次记录的本地 JSON；缺失/损坏返回 None，不抛出。"""
    try:
        payload = json.loads(state_path(home).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("version") != STATE_VERSION:
            return None
        return _valid_record(payload.get("last_run"))
    except (OSError, ValueError, TypeError):
        return None


def save_state(home: str | Path, result: UpdateResult) -> None:
    """同目录临时文件 + fsync + 原子替换；不会留下半写的状态 JSON。"""
    directory = Path(home)
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / ("." + STATE_FILENAME + "." + uuid.uuid4().hex + ".tmp")
    payload = {"version": STATE_VERSION, "last_run": _record_payload(result)}
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, state_path(directory))
    finally:
        temporary.unlink(missing_ok=True)


def _active_directory(home: Path) -> Path | None:
    """只读官方活动指针；损坏/缺失入口视为无活动代（不修复、不下载）。"""
    try:
        active = local.data_dir()
    except (local.NoData, ValueError, OSError, TypeError):
        return None
    if not isinstance(active, Path) or not active.is_dir():
        return None
    return active


def _version(directory: Path | None) -> str | None:
    if directory is not None and _ACTIVE_VERSION.fullmatch(directory.name):
        return directory.name
    return None


def _data_as_of(directory: Path | None) -> str | None:
    """只读 jobs.db 的官方采集截至时间；不是文件 mtime，也不是本次下载时间。"""
    if directory is None:
        return None
    try:
        path = directory / local.DB_FILES["jobs"]
        if not path.is_file() or path.is_symlink():
            return None
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            stamp = conn.execute("SELECT MAX(ts) FROM source_run WHERE status='ok'").fetchone()[0]
        return stamp if isinstance(stamp, str) and _parse_time(stamp) else None
    except (sqlite3.DatabaseError, OSError, ValueError):
        return None


def _validate_database_files(directory: Path) -> None:
    """独立复核官方契约与数据库可读性；抛 ValueError/sqlite3.DatabaseError 则拒绝激活。"""
    for kind, name in local.DB_FILES.items():
        path = directory / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"快照缺少 {name}")
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            if kind == "text" and is_compact_text(conn):
                register_compact_functions(conn)
            validate_database(conn, kind)
    if _data_as_of(directory) is None:
        raise ValueError("快照缺少有效的 UTC 数据截至时间")


def _readable_snapshot_time(directory: Path) -> str | None:
    """页面读状态的轻量检查：文件可打开、主库能读到截至时间；不做全库扫描。"""
    try:
        for kind, name in local.DB_FILES.items():
            if kind == "jobs":
                continue  # _data_as_of 同时验证主库并读取采集时间。
            path = directory / name
            if path.is_symlink() or not path.is_file():
                return None
            with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
                conn.execute("PRAGMA query_only=ON")
                if conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None:
                    return None
        return _data_as_of(directory)
    except (sqlite3.DatabaseError, OSError, ValueError):
        return None


def _metadata_matches(metadata: object, remote: dict) -> bool:
    """官方 .sync.json 的已验证摘要是否覆盖三个必需库的当前发布摘要。"""
    trusted = metadata.get("_verified_assets") if isinstance(metadata, dict) else None
    if not isinstance(trusted, dict):
        return False
    for name in local.DB_FILES.values():
        if not any(remote.get(asset) and trusted.get(asset) == remote.get(asset)
                   for asset in (name + ".gz", name)):
            return False
    return True


def _local_matches(active: Path | None, remote: dict) -> bool:
    """沿用官方 no-update 判据：发布摘要可信匹配且三库可读才无需下载。"""
    if active is None:
        return False
    try:
        metadata = local.load_sync_meta()
    except (OSError, ValueError, TypeError):
        return False
    if not _metadata_matches(metadata, remote):
        return False
    try:
        return all(official_cli._local_db_ok(active / name) for name in local.DB_FILES.values())
    except (sqlite3.DatabaseError, OSError, ValueError):
        return False


def _parse_remote(remote: object) -> tuple[dict, str]:
    if not remote:
        raise ValueError("远端版本清单为空")
    generation = getattr(remote, "generation", None)
    if not isinstance(generation, str) or not _GEN.fullmatch(generation):
        raise ValueError("远端发布版本标记无效")
    selected = local.select_text_storage(remote)
    for name in local.DB_FILES.values():
        digest = selected.get(name + ".gz")
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
            raise ValueError("远端发布摘要不完整")
    return selected, generation


def _official_update(*, keep: int) -> None:
    """入口为固定官方版本的更新函数；不在内部重复获取官方更新锁。"""
    args = SimpleNamespace(
        keep=keep, jobs_only=False, plain_text=False, no_index=True,
        prepare_index=False, force=False, mirror=None,
    )
    official_cli._update_snapshot(args)


def _validate_candidate(directory: Path, home: Path, remote: dict) -> None:
    """官方 activate 前的最后一道独立检查，失败由官方更新清理暂存代。"""
    path = Path(directory)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("候选快照不可读")
    if path.resolve().parent != (home / "snapshots").resolve() or not _ACTIVE_VERSION.fullmatch(path.name):
        raise ValueError("候选快照不在受管快照目录")
    meta_path = path / ".sync.json"
    if meta_path.is_symlink() or not meta_path.is_file():
        raise ValueError("候选快照缺少已验证摘要")
    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raise ValueError("候选快照摘要文件无效") from None
    if not _metadata_matches(metadata, remote):
        raise ValueError("候选快照版本与远端清单不一致")
    _validate_database_files(path)


def read_snapshot_status(home: str | Path | None = None) -> SnapshotStatus:
    """页面/状态命令：读指针、SQLite 的 data_as_of 和本地 JSON，绝不检查远端。"""
    resolved = resolve_jobradar_home(home)
    if not resolved:
        return SnapshotStatus(None, False, None, None, "Job Radar 尚未配置 JOBRADAR_HOME。", None)
    path = Path(resolved)
    if not path.is_dir():
        return SnapshotStatus(str(path), False, None, None, "Job Radar 快照根目录不存在。", None)
    last = read_state(path)
    try:
        with official_jobradar_environment(str(path)):
            active = _active_directory(path)
            if active is None:
                return SnapshotStatus(str(path), False, None, None,
                                      "Job Radar 活动快照不存在或入口损坏；不会自动下载。", last)
            # 与搜索一样用官方读租约固定活动代，避免页面读状态时新代激活后
            # 旧目录被清理而读到半份数据；租约由官方 snapshot 退出时释放。
            with local.snapshot():
                active = local.data_dir()
                stamp = _readable_snapshot_time(active)
                if stamp is None:
                    return SnapshotStatus(str(path), False, _version(active), None,
                                          "Job Radar 活动快照不可读或缺少有效的数据截至时间。", last)
                return SnapshotStatus(str(path), True, _version(active), stamp, "活动快照可读。", last)
    except (local.NoData, sqlite3.DatabaseError, OSError, ValueError):
        return SnapshotStatus(str(path), False, None, None,
                              "Job Radar 活动快照当前不可读；不会自动下载。", last)


class SnapshotUpdateService:
    """一次同步更新（由手动命令或调度线程调用）；无重试循环。"""

    def __init__(self, home: str | Path | None = None, *, keep: int = 1,
                 remote_fetcher: Callable[[], object] | None = None,
                 updater: Callable[..., None] | None = None, quiet: bool = False):
        resolved = resolve_jobradar_home(home)
        self.home = Path(resolved) if resolved else None
        if type(keep) is not int or not 1 <= keep <= 10:
            raise ValueError("keep 必须是 1 到 10 的整数")
        self.keep = keep
        self.remote_fetcher = remote_fetcher or local.remote_digests
        self.updater = updater or _official_update
        self.quiet = quiet

    def _save(self, result: UpdateResult) -> UpdateResult:
        # 不存在的根目录也不能为了记录一次失败而被新建；只写既有数据根。
        if self.home is None or not self.home.is_dir():
            return result
        try:
            save_state(self.home, result)
        except OSError as error:
            return replace(result, message=result.message + f" 更新记录写入失败（{type(error).__name__}）。")
        return result

    def _failed(self, started: datetime, message: str, *, active: Path | None = None,
                previous: Path | None = None, remote_version: str | None = None) -> UpdateResult:
        return self._save(UpdateResult(
            "failed", message, _iso(started), _iso(_utc_now()), _version(active),
            _data_as_of(active), _version(previous), remote_version,
        ))

    def update_once(self) -> UpdateResult:
        started = _utc_now()
        if self.home is None:
            return self._save(UpdateResult(
                "failed", "Job Radar 尚未配置 JOBRADAR_HOME。", _iso(started), _iso(_utc_now()),
                None, None,
            ))
        if not self.home.is_dir():
            return self._save(UpdateResult(
                "failed", "Job Radar 快照根目录不存在。", _iso(started), _iso(_utc_now()),
                None, None,
            ))
        lock_path = self.home / ".update.lock"
        try:
            # 先拿跨进程官方更新锁（官方 CLI 使用同一路径），同进程重复触发
            # 也会在此立即失败，而不是排队重叠执行。锁覆盖检查、更新和激活。
            if not _PROCESS_UPDATES.acquire(blocking=False):
                return UpdateResult(
                    "failed", "已有更新任务正在执行；本次未启动、未发送网络请求。",
                    _iso(started), _iso(_utc_now()), None, None,
                )
            try:
                with official_jobradar_environment(str(self.home)):
                    with file_lock(lock_path, timeout=0):
                        return self._locked_run(started)
            finally:
                _PROCESS_UPDATES.release()
        except ValueError as error:
            if "快照锁" in str(error):
                # 上一任务正在运行：不改写它的记录，不重复请求远端。
                return UpdateResult(
                    "failed", "已有更新任务正在执行；本次未启动、未发送网络请求。",
                    _iso(started), _iso(_utc_now()), None, None,
                )
            return self._failed(started, f"更新准备失败（{type(error).__name__}）；活动快照未改动。")
        except (OSError, sqlite3.DatabaseError) as error:
            return self._failed(started, f"更新准备失败（{type(error).__name__}）；活动快照未改动。")

    def _locked_run(self, started: datetime) -> UpdateResult:
        home = self.home
        old = _active_directory(home)
        try:
            remote, remote_generation = _parse_remote(self.remote_fetcher())
        except Exception as error:
            return self._failed(started, f"远端版本检查失败（{type(error).__name__}）；保留原活动快照。",
                                active=old, previous=old)
        if old is not None and _local_matches(old, remote):
            return self._save(UpdateResult(
                "no_update", "远端与当前活动快照的已验证发布版本一致，无需下载。",
                _iso(started), _iso(_utc_now()), _version(old), _data_as_of(old),
                _version(old), remote_generation,
            ))

        original_activate = official_cli.activate
        def validate_then_activate(directory, *, keep=1):
            path = Path(directory)
            _validate_candidate(path, home, remote)
            original_activate(path, keep=keep)

        official_cli.activate = validate_then_activate
        try:
            try:
                if self.quiet:
                    # 常驻调度进程不输出官方下载进度/内部异常文字；结果写入状态文件。
                    with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
                        self.updater(keep=self.keep)
                else:
                    # 默认 _official_update 的 keep 是 keyword-only；调度器和
                    # 手动命令必须走同一默认入口，不能绕过为 mock 的自定义 updater。
                    self.updater(keep=self.keep)
            except (Exception, SystemExit, KeyboardInterrupt) as error:
                active = _active_directory(home)
                if active == old:
                    detail = ("；更新被中断。" if isinstance(error, KeyboardInterrupt)
                              else "；保留原活动快照。")
                    return self._failed(
                        started, f"更新未完成（{type(error).__name__}）{detail}",
                        active=active, previous=old, remote_version=remote_generation,
                    )
                if active is None:
                    return self._failed(started, f"更新失败（{type(error).__name__}）；找不到活动快照。",
                                        previous=old, remote_version=remote_generation)
                try:
                    _validate_candidate(active, home, remote)
                    detail = _data_as_of(active)
                except (ValueError, sqlite3.DatabaseError, OSError):
                    detail = None
                return self._save(UpdateResult(
                    "failed", f"更新异常（{type(error).__name__}）；当前活动版本已变化，请核对快照。",
                    _iso(started), _iso(_utc_now()), _version(active), detail,
                    _version(old), remote_generation,
                ))
            active = _active_directory(home)
            if active is None:
                return self._failed(started, "更新后找不到活动快照；未自动重试或回滚。",
                                    previous=old, remote_version=remote_generation)
            if active == old:
                return self._save(UpdateResult(
                    "no_update", "官方更新未切换活动快照；当前可用快照保持不变。",
                    _iso(started), _iso(_utc_now()), _version(active), _data_as_of(active),
                    _version(old), remote_generation,
                ))
            try:
                # 激活后再读一次实际活动代；首次验证已在 activate 前完成。
                _validate_candidate(active, home, remote)
            except (ValueError, sqlite3.DatabaseError, OSError) as error:
                return self._save(UpdateResult(
                    "failed", f"更新后快照复核失败（{type(error).__name__}）；请核对活动快照。",
                    _iso(started), _iso(_utc_now()), _version(active), _data_as_of(active),
                    _version(old), remote_generation,
                ))
            return self._save(UpdateResult(
                "success", "Job Radar 快照更新完成；完整性、版本与数据库校验通过，已激活。",
                _iso(started), _iso(_utc_now()), _version(active), _data_as_of(active),
                _version(old), remote_generation,
            ))
        finally:
            official_cli.activate = original_activate


def update_snapshot_once(home: str | Path | None = None, *, keep: int = 1,
                         remote_fetcher: Callable[[], object] | None = None,
                         updater: Callable[..., None] | None = None,
                         quiet: bool = False) -> UpdateResult:
    """手动命令、调度器和其它调用者共用的可复用更新入口。"""
    return SnapshotUpdateService(
        home, keep=keep, remote_fetcher=remote_fetcher, updater=updater, quiet=quiet,
    ).update_once()


def format_status(status: SnapshotStatus) -> str:
    lines = [
        f"活动快照：{'可读' if status.available else status.message}",
        f"活动版本：{status.active_version or '未记录'}",
        f"数据截至（UTC）：{status.data_as_of or '未提供'}",
    ]
    run = status.last_run
    if run is None:
        lines.append("最近更新：暂无记录")
    else:
        lines.append(f"最近更新：{run['outcome']}（{_LABELS[run['outcome']]}）")
        lines.append(f"说明：{run['message']}")
        lines.append(f"开始（UTC）：{run['started_at']} ｜ 结束（UTC）：{run['finished_at']}")
        lines.append(f"记录的活动版本：{run.get('active_version') or '未记录'} ｜ 数据截至：{run.get('data_as_of') or '未提供'}")
    return "\n".join(lines)


def _format_result(result: UpdateResult) -> str:
    return "\n".join((
        f"更新结果：{result.outcome}（{_LABELS[result.outcome]}）",
        result.message,
        f"活动版本：{result.active_version or '未记录'}",
        f"数据截至（UTC）：{result.data_as_of or '未提供'}",
        f"开始（UTC）：{result.started_at} ｜ 结束（UTC）：{result.finished_at}",
    ))


def _check_once() -> int:
    home = resolve_jobradar_home()
    if not home or not Path(home).is_dir():
        print("Job Radar 尚未配置或根目录不存在；未检查远端、未下载。")
        return 2
    with official_jobradar_environment(home):
        active = _active_directory(Path(home))
        try:
            remote = local.remote_digests()
            selected, generation = _parse_remote(remote)
        except Exception as error:
            print(f"版本检查失败（{type(error).__name__}）；未下载、未写更新记录。")
            return 1
        print(f"远端发布版本：{generation}")
        print(f"当前活动版本：{_version(active) or '未记录'}")
        print(f"当前数据截至（UTC）：{_data_as_of(active) or '未提供'}")
        if active is not None and _local_matches(active, selected):
            print("结论：无需更新（本地已验证发布摘要与远端一致）。未下载、未写更新记录。")
        else:
            print("结论：有新版本，或本地缺少完整可信的发布摘要；可手动执行一次更新。未下载、未写更新记录。")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="CareerFlow Job Radar 快照更新与只读状态")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="只检查版本；不下载、不写状态")
    group.add_argument("--status", action="store_true", help="只读活动快照和最近更新记录，不联网")
    parser.add_argument("--keep", type=int, default=1, help="官方保留快照代数（1-10，默认 1）")
    args = parser.parse_args(argv)
    if args.check:
        return _check_once()
    if args.status:
        status = read_snapshot_status()
        print(format_status(status))
        return 0 if status.available else 2
    try:
        result = update_snapshot_once(keep=args.keep)
    except ValueError as error:
        print(f"参数或配置错误（{type(error).__name__}）：{error}")
        return 2
    print(_format_result(result))
    return 0 if result.outcome != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
