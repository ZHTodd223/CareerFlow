"""P2-02-E 离线更新/调度回归：所有快照、摘要、网络结果均为合成数据。"""
from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from jobradar import local
from jobradar.store.migrate import connect as official_connect
from jobradar.compact_text import export_compact_text
from jobradar.text_stream import export_text_stream

from career.jobs import JobQuery, JobRadarProvider, JobSearchStatus
from career.jobs.snapshot_update import (
    SnapshotUpdateService, UpdateResult, _official_update, format_status,
    read_snapshot_status, read_state, save_state, update_snapshot_once,
)

OLD = "1" * 32
NEW = "2" * 32
OLD_TIME = "2026-12-14T10:07:01Z"
NEW_TIME = "2026-12-15T10:07:01Z"


def _hash(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _trusted_for(files: dict[str, Path]):
    actual = {local.DB_FILES[name] + ".gz": _hash(path) for name, path in files.items()}
    return {"_verified_assets": {**actual, **{local.DB_FILES[name]: actual[local.DB_FILES[name] + ".gz"] for name in files}}}


def _make_plain_db(root: Path, timestamp: str) -> dict[str, Path]:
    """用官方迁移建三库，只写入合成公司、合成岗位和合成运行时间。"""
    root.mkdir(parents=True, exist_ok=True)
    paths = {k: root / name for k, name in local.DB_FILES.items()}
    with closing(official_connect(paths["jobs"], "jobs")) as jobs, closing(
        official_connect(paths["text"], "text")
    ) as text, closing(official_connect(paths["calendar"], "calendar")) as calendar:
        cursor = jobs.execute("INSERT INTO company(name) VALUES (?)", ("合成岗位公司",))
        jobs.execute(
            "INSERT INTO source_run(source_id,ts,status,job_count,duration_s) VALUES (?,?,?,?,?)",
            ("synthetic", timestamp, "ok", 1, 0.1),
        )
        jobs.execute(
            "INSERT INTO job(id,company_id,source_id,source_job_id,url,title,recruit_type,cities,"
            "first_seen,last_seen,miss_count,content_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("synthetic:job-1", cursor.lastrowid, "synthetic", "job-1",
             "https://jobs.example.invalid/synthetic/job-1", "合成快照测试实习生", "intern",
             json.dumps(["成都"], ensure_ascii=False), timestamp, timestamp, 0, "synthetic-content"),
        )
        text.execute(
            "INSERT INTO job_text(job_id,description,requirements,fetched_at) VALUES (?,?,?,?)",
            ("synthetic:job-1", "合成职责，含 Python。", "合成要求：了解 SQL。", timestamp),
        )
        calendar.execute(
            "INSERT INTO build(id,ts,manual,auto,data_as_of) VALUES (1,?,?,'[]',?)",
            (timestamp, 1, timestamp),
        )
        jobs.commit()
        text.commit()
        calendar.commit()
    return paths


def _build_home(root: Path, timestamp: str = OLD_TIME) -> tuple[Path, dict]:
    """在 home/snapshots/<version> 中放可读快照与摘要，返回官方形状远端数据。"""
    plain = root / "original"
    files = _make_plain_db(plain, timestamp)
    version_dir = root / "snapshots" / OLD
    version_dir.mkdir(parents=True)
    for name, path in files.items():
        (version_dir / path.name).write_bytes(path.read_bytes())
    # 单元只模拟官方摘要记录；下载/解压一致性由官方实现验证，真实链路见 E2E 测试。
    meta = _trusted_for(files)
    (version_dir / ".sync.json").write_text(json.dumps(meta), encoding="utf-8")
    pointer = root / ".active.json"
    pointer.write_text(json.dumps({"version": 1, "directory": f"snapshots/{OLD}"}), encoding="utf-8")
    return version_dir, meta


class UpdateServiceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.home = Path(self.folder.name)
        self.active, self.meta = _build_home(self.home)
        self.calls = []
        self.remote_calls = []

    def remote(self, generation="1" * 20, **changes):
        values = {name: digest for name, digest in self.meta["_verified_assets"].items() if name.endswith(".gz")}
        values.update(changes)
        return local.RemoteDigests(values, generation=generation)

    def service(self, *, remote=None, updater=None):
        remote_value = remote
        def fetch():
            self.remote_calls.append(True)
            return remote_value if remote_value is not None else self.remote()
        def update(*, keep):
            self.calls.append(keep)
            if updater is not None:
                return updater(keep=keep)
        return SnapshotUpdateService(self.home, remote_fetcher=fetch, updater=update)

    def make_new_version(self, timestamp=NEW_TIME):
        staging = self.home / "snapshots" / NEW
        if staging.exists():
            # 重调用同一 fixture 时重新生成内容，保留原首代不切换的对照。
            for child in staging.iterdir():
                if child.is_file():
                    child.unlink()
        files = _make_plain_db(staging, timestamp)
        meta = _trusted_for(files)
        (staging / ".sync.json").write_text(json.dumps(meta), encoding="utf-8")
        return staging, local.RemoteDigests(
            {local.DB_FILES[name] + ".gz": _hash(path) for name, path in files.items()}, generation="2" * 20)

    def test_no_new_version_skips_download_and_keeps_old_active(self):
        result = self.service().update_once()
        self.assertEqual(result.outcome, "no_update")
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads((self.home / ".active.json").read_text())["directory"], f"snapshots/{OLD}")
        self.assertEqual(result.data_as_of, OLD_TIME)
        state = read_state(self.home)
        self.assertEqual(state["outcome"], "no_update")
        self.assertEqual(state["active_version"], OLD)
        self.assertEqual(len(self.remote_calls), 1)

    def test_no_trusted_digest_with_same_remote_generation_still_calls_official_update(self):
        (self.active / ".sync.json").unlink()
        # 本地缺摘要、远端仍指向当前代时也不能跳过更新；用一个确实能
        # 通过校验的新代验证服务会走成功切换并报到 success。
        staging, remote = self.make_new_version()
        same_remote = local.RemoteDigests(dict(remote), generation="1" * 20)
        def updater(*, keep):
            local.activate(staging, keep=keep)
        result = self.service(remote=same_remote, updater=updater).update_once()
        self.assertEqual(self.calls, [1])
        self.assertEqual(result.outcome, "success")
        self.assertEqual(result.active_version, NEW)

    def test_new_version_success_validates_and_switches_without_removing_old_data(self):
        staging, remote = self.make_new_version()
        old_pointer = (self.home / ".active.json").read_text()
        def updater(*, keep):
            self.assertEqual(json.loads((self.home / ".active.json").read_text()), json.loads(old_pointer))
            local.activate(staging, keep=keep)
        result = self.service(remote=remote, updater=updater).update_once()
        self.assertEqual(result.outcome, "success")
        self.assertEqual(result.previous_version, OLD)
        self.assertEqual(result.active_version, NEW)
        self.assertEqual(result.data_as_of, NEW_TIME)
        state = read_state(self.home)
        self.assertEqual(state["outcome"], "success")
        self.assertEqual(state["active_version"], NEW)
        self.assertEqual(json.loads((self.home / ".active.json").read_text())["directory"], f"snapshots/{NEW}")
        query = JobRadarProvider(home=self.home).search(JobQuery(keyword="合成", recruit_types=["intern"], limit=1))
        self.assertEqual(query.status, JobSearchStatus.OK)
        self.assertEqual(query.jobs[0].title, "合成快照测试实习生")

    def test_failed_download_or_timeout_preserves_old_snapshot_and_records_failure(self):
        class NetworkTimeout(TimeoutError):
            pass
        staging, remote = self.make_new_version()
        for error in (NetworkTimeout("synthetic socket timeout"), ValueError("synthetic bad digest")):
            # 已留下一个临时暂存目录，但指针未提交。
            with self.subTest(error=type(error).__name__):
                def updater(*, keep):
                    raise error
                result = self.service(remote=remote, updater=updater).update_once()
                self.assertEqual(result.outcome, "failed")
                self.assertEqual(result.active_version, OLD)
                self.assertEqual(read_state(self.home)["outcome"], "failed")
                self.assertEqual(read_snapshot_status(self.home).active_version, OLD)
                query = JobRadarProvider(home=self.home).search(JobQuery(keyword="合成", recruit_types=["intern"], limit=1))
                self.assertEqual(query.status, JobSearchStatus.OK)
                self.assertEqual(query.jobs[0].description, "合成职责，含 Python。")
                self.assertNotIn("synthetic socket timeout", result.message)

    def test_remote_timeout_and_missing_manifest_never_download_or_destroy_active(self):
        for fetch in (lambda: (_ for _ in ()).throw(TimeoutError("synthetic-socket")),
                      lambda: {}, lambda: local.RemoteDigests({"jobs.db.gz": "bad"}, generation="bad")):
            service = SnapshotUpdateService(self.home, remote_fetcher=fetch, updater=lambda *, keep: self.calls.append(keep))
            result = service.update_once()
            self.assertEqual(result.outcome, "failed")
            self.assertEqual(self.calls, [])
            self.assertEqual(read_snapshot_status(self.home).active_version, OLD)
            self.assertEqual(read_snapshot_status(self.home).data_as_of, OLD_TIME)
            self.assertNotIn("synthetic-socket", result.message)

    def test_validation_failure_before_activation_keeps_old_active_and_readable(self):
        staging, remote = self.make_new_version()
        corrupt = staging / "jobs.db"
        corrupt.write_bytes(b"not sqlite; synthetic")
        def updater(*, keep):
            # 模拟官方激活调用；本实现钩子会在真正切换前拒绝。
            from jobradar import cli
            cli.activate(staging, keep=keep)
        result = self.service(remote=remote, updater=updater).update_once()
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(result.active_version, OLD)
        self.assertEqual(json.loads((self.home / ".active.json").read_text())["directory"], f"snapshots/{OLD}")
        self.assertEqual(read_snapshot_status(self.home).active_version, OLD)
        self.assertEqual(JobRadarProvider(home=self.home).search(
            JobQuery(keyword="合成", recruit_types=["intern"], limit=1)).status, JobSearchStatus.OK)

    def test_mismatched_remote_generation_reject_candidate_before_pointer_switch(self):
        staging, remote = self.make_new_version()
        # 正文库、元数据都在，但远端代标记/摘要不匹配：在 activate 前必须拒绝。
        result = self.service(remote=local.select_text_storage(remote, compact=False), updater=lambda *, keep: None).update_once()
        # 没切换的代：不把空更新算 success；旧代继续可用。
        self.assertNotEqual(result.outcome, "success")
        self.assertEqual(json.loads((self.home / ".active.json").read_text())["directory"], f"snapshots/{OLD}")

    def test_repeat_update_rejected_while_first_update_is_in_progress(self):
        entered, release = threading.Event(), threading.Event()
        outcomes = []
        staging_path, remote = self.make_new_version()
        def updater(*, keep):
            entered.set()
            try:
                # 阻塞一次真实的激活路径，模拟更新中段；完成后只切换一次。
                self.assertTrue(release.wait(3))
            finally:
                if release.is_set():
                    local.activate(staging_path, keep=keep)
        first = threading.Thread(target=lambda: outcomes.append(
            self.service(remote=remote, updater=updater).update_once()))
        first.start()
        self.assertTrue(entered.wait(3))
        second = self.service(remote=remote, updater=updater)
        result = second.update_once()
        self.assertEqual(result.outcome, "failed")
        self.assertIn("正在执行", result.message)
        self.assertEqual(len(self.remote_calls), 1)
        release.set()
        first.join(timeout=5)
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0].outcome, "success")
        self.assertEqual(outcomes[0].active_version, NEW)
        self.assertEqual(json.loads((self.home / ".active.json").read_text())["directory"], f"snapshots/{NEW}")

    def test_other_process_holding_official_update_lock_blocks_before_remote_check(self):
        # 真实子进程持有与官方 CLI 同路径的 .update.lock；不是仅 mock 锁。
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import sys; from pathlib import Path; from jobradar.file_lock import file_lock; "
             "lock=file_lock(Path(sys.argv[1]),timeout=0); lock.__enter__(); print('locked',flush=True); "
             "sys.stdin.readline(); lock.__exit__(None,None,None)",
             str(self.home / ".update.lock")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.addCleanup(lambda: (holder.poll() is None and holder.terminate(), holder.wait(timeout=5), holder.stdout.close(), holder.stdin.close()))
        self.assertEqual(holder.stdout.readline().strip(), "locked")
        save_state(self.home, UpdateResult("success", "先前的真实完成记录", "2026-12-16T00:00:00Z",
                                           "2026-12-16T00:00:05Z", OLD, OLD_TIME))
        result = self.service(updater=lambda *, keep: self.fail("锁被占用时不应进入 updater")).update_once()
        self.assertEqual(result.outcome, "failed")
        self.assertIn("正在执行", result.message)
        self.assertEqual(self.remote_calls, [])
        self.assertEqual(self.calls, [])
        # 锁忙不是新一轮执行：不覆盖正在运行任务完成后的既有记录。
        self.assertEqual(read_state(self.home)["message"], "先前的真实完成记录")
        self.assertEqual(read_snapshot_status(self.home).active_version, OLD)
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(timeout=5)
        self.assertEqual(holder.returncode, 0)

    def test_status_reads_collection_time_only_once(self):
        from career.jobs import snapshot_update

        with patch.object(snapshot_update, "_data_as_of", wraps=snapshot_update._data_as_of) as read:
            self.assertEqual(read_snapshot_status(self.home).data_as_of, OLD_TIME)
            read.assert_called_once()

    def test_status_and_json_safe_io_do_not_fetch_network(self):
        with patch("jobradar.local.remote_digests", side_effect=AssertionError("must not query remote")):
            status = read_snapshot_status(self.home)
        self.assertTrue(status.available)
        self.assertEqual(status.active_version, OLD)
        self.assertEqual(status.data_as_of, OLD_TIME)
        self.assertIsNone(status.last_run)
        save_state(self.home, UpdateResult("failed", "合成失败", "2026-12-16T00:00:00Z",
                                           "2026-12-16T00:00:05Z", OLD, OLD_TIME))
        self.assertEqual(read_state(self.home)["message"], "合成失败")
        self.assertIn("更新失败", format_status(read_snapshot_status(self.home)))
        state_file = self.home / "job_radar_update_state.json"
        original = state_file.read_bytes()
        for bad in (b"not-json", b"{}", b'{"version": 1, "last_run": {"outcome":"bogus"}}'):
            state_file.write_bytes(bad)
            self.assertIsNone(read_state(self.home))
            self.assertTrue(read_snapshot_status(self.home).available)
        state_file.write_bytes(original)
        self.assertEqual(read_state(self.home)["message"], "合成失败")

    def test_missing_or_corrupt_active_snapshot_is_reported_without_download(self):
        pointer = self.home / ".active.json"
        pointer.unlink()
        status = read_snapshot_status(self.home)
        self.assertFalse(status.available)
        self.assertIsNone(status.active_version)
        pointer.write_text("not-json")
        self.assertFalse(read_snapshot_status(self.home).available)
        result = update_snapshot_once(self.home, remote_fetcher=lambda: self.remote(), updater=lambda *, keep: None)
        self.assertNotEqual(result.outcome, "success")
        self.assertEqual(self.calls, [])


def jobradar_gzip(path: Path) -> bytes:
    return gzip.compress(path.read_bytes(), mtime=0)


class OfficialUpdateEndToEndTests(unittest.TestCase):
    """官方完整更新函数 + 校验/激活，仅下载字节来自本地合成压缩发布物。"""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.releases = self.root / "release-assets"
        self.releases.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.assets: dict[str, bytes] = {}

    def _make_release(self, timestamp: str, *, title: str, bad_jobs: bool = False) -> local.RemoteDigests:
        plain = self.root / ("plain-" + hashlib.sha256(timestamp.encode()).hexdigest()[:8])
        paths = _make_plain_db(plain, timestamp)
        if title != "合成快照测试实习生":
            with closing(sqlite3.connect(paths["jobs"])) as conn:
                conn.execute("UPDATE job SET title=?", (title,))
                conn.commit()
        compact = plain / "compact.db"
        stream = plain / "rows.xz"
        export_compact_text(paths["text"], compact)
        export_text_stream(compact, stream)
        entries = {
            "jobs.db.gz": jobradar_gzip(paths["jobs"]),
            "calendar.db.gz": jobradar_gzip(paths["calendar"]),
            "jd_text.db.gz": jobradar_gzip(compact),
            # 让候选快照的 .sync.json 记录与官方更新下载的正文流对应；
            # 官方 _download 通过 text_stream 变体将流导入 jd_text.db。
        }
        if bad_jobs:
            entries["jobs.db.gz"] = b"not a gzip or database; synthetic corrupt release"
        self.assets = entries
        self.stream_bytes = stream.read_bytes()
        (self.releases / "synthetic-text-stream").write_bytes(self.stream_bytes)
        digests = {}
        for name, data in entries.items():
            (self.releases / name).write_bytes(data)
            digests[name] = "sha256:" + hashlib.sha256(data).hexdigest()
        stream_meta = {"version": 1, "sha256": hashlib.sha256(self.stream_bytes).hexdigest(),
                       "size": len(self.stream_bytes), "asset": "synthetic-text-stream",
                       "source_sha256": hashlib.sha256(entries["jd_text.db.gz"]).hexdigest()}
        return local.RemoteDigests(digests, generation="b" * 20, asset_names={k: k for k in entries},
                                   text_stream=stream_meta, compact_text=None, text_transport="stream")

    def _run_private_update(self, *, keep):
        """调用服务默认的真实官方入口；绝不携带真实网络地址或远端数据。"""
        from jobradar import cli, local as radar_local

        original_remote = radar_local.remote_digests
        original_fetch = cli._fetch
        original_asset_urls = cli.asset_urls
        src = "https://synthetic.invalid/"
        def fetch(client, url, headers, dest_dir, **kwargs):
            assert url.startswith(src), url
            relative = url.split(src, 1)[1]
            targets = {}
            for key in self.assets:
                targets[key] = key
                targets[key.removesuffix(".gz")] = key
                # For text stream official _download calls name + '.gz' with
                # asset_names; it produces an xz stream then imports as SQLite.
                if key == "jd_text.db.gz":
                    targets["jd_text.db.gz"] = key
            real = self.releases / relative
            if not real.exists():
                return None
            # 用本地合成字节替代 HTTP 读，但仍走官方 _fetch 结果约定。
            tmp = dest_dir / (".synthetic-" + hashlib.sha256(url.encode()).hexdigest() + ".part")
            tmp.write_bytes(real.read_bytes())
            return tmp
        def asset_urls(name, prefer=None, **kwargs):
            # 官方文本流模式的 jd_text.db.gz 实际映射到独立的文本流资产。
            asset = (kwargs.get("asset_names") or {}).get(name, name)
            return [("test", src + asset)]
        cli._fetch = fetch
        cli.asset_urls = asset_urls
        radar_local.remote_digests = lambda *args, **kwargs: self.e2e_remote
        self.actual_update_calls = getattr(self, "actual_update_calls", 0) + 1
        try:
            return _official_update(keep=keep)
        finally:
            cli._fetch = original_fetch
            cli.asset_urls = original_asset_urls
            radar_local.remote_digests = original_remote

    def test_default_updater_accepts_keep_used_by_service_and_scheduler(self):
        # Regression: the real keyword-only default was previously called with a
        # positional arg; synthetic E2E tests had replaced updater and missed it.
        from career.jobs import snapshot_schedule
        from career.jobs import snapshot_update as service_module
        import inspect

        remote = self._make_release(NEW_TIME, title="合成默认入口实习生")
        self.e2e_remote = remote
        original_fetch = service_module.official_cli._fetch
        original_urls = service_module.official_cli.asset_urls
        original_remote = service_module.local.remote_digests
        src = "https://synthetic.invalid/"
        self.assertIs(service_module.SnapshotUpdateService(home=self.home).updater,
                      service_module._official_update)
        self.assertEqual(inspect.signature(service_module._official_update).parameters["keep"].kind,
                         inspect.Parameter.KEYWORD_ONLY)
        # Scheduler builds the same default service type; its single job calls
        # update_once() on that service, not a bare positional-updater wrapper.
        scheduler = snapshot_schedule.build_scheduler(
            service=service_module.SnapshotUpdateService(home=self.home, quiet=True))
        self.assertTrue(callable(scheduler.get_job(snapshot_schedule.JOB_ID).func))

        def synthetic_fetch(client, url, headers, dest_dir, **kwargs):
            assert url.startswith(src), url
            real = self.releases / url.split(src, 1)[1]
            if not real.exists():
                return None
            tmp = dest_dir / (".default-" + hashlib.sha256(url.encode()).hexdigest() + ".part")
            tmp.write_bytes(real.read_bytes())
            return tmp
        def synthetic_urls(name, prefer=None, **kwargs):
            return [("test", src + (kwargs.get("asset_names") or {}).get(name, name))]
        service_module.official_cli._fetch = synthetic_fetch
        service_module.official_cli.asset_urls = synthetic_urls
        service_module.local.remote_digests = lambda *args, **kwargs: self.e2e_remote
        try:
            # Deliberately omit updater: this exercises the production default.
            result = update_snapshot_once(self.home, remote_fetcher=lambda: remote)
        finally:
            service_module.official_cli._fetch = original_fetch
            service_module.official_cli.asset_urls = original_urls
            service_module.local.remote_digests = original_remote
        self.assertEqual(result.outcome, "success", result.message)
        self.assertRegex(result.active_version, r"^[a-f0-9]{32}$")
        self.assertEqual(read_snapshot_status(self.home).active_version, result.active_version)
        self.assertEqual(read_snapshot_status(self.home).data_as_of, NEW_TIME)
        q = JobRadarProvider(home=self.home).search(JobQuery(keyword="合成", recruit_types=["intern"], limit=1))
        self.assertEqual(q.status, JobSearchStatus.OK)
        self.assertEqual(q.jobs[0].title, "合成默认入口实习生")

    def test_synthetic_official_update_download_validates_and_activates(self):
        remote = self._make_release(NEW_TIME, title="合成快照新代实习生")
        self.e2e_remote = remote
        result = update_snapshot_once(self.home, remote_fetcher=lambda: remote,
                                      updater=self._run_private_update)
        self.assertEqual(result.outcome, "success", result.message)
        # 官方每次更新在 snapshots/ 下建立独立随机 commit ID；它不等于远端
        # release generation 是正常的，记录应报告实际活动目录名。
        self.assertRegex(result.active_version, r"^[a-f0-9]{32}$")
        self.assertEqual(result.remote_version, remote.generation)
        self.assertEqual(result.data_as_of, NEW_TIME)
        self.assertEqual(result.previous_version, None)
        self.assertEqual(self.actual_update_calls, 1)
        status = read_snapshot_status(self.home)
        self.assertTrue(status.available)
        self.assertEqual(status.active_version, result.active_version)
        self.assertNotEqual(result.active_version, remote.generation)
        self.assertEqual(status.data_as_of, NEW_TIME)
        result_query = JobRadarProvider(home=self.home).search(JobQuery(keyword="合成", recruit_types=["intern"], limit=1))
        self.assertEqual(result_query.status, JobSearchStatus.OK)
        self.assertEqual(result_query.jobs[0].title, "合成快照新代实习生")
        self.assertTrue(all((self.home / "snapshots" / result.active_version / name).is_file()
                            for name in local.DB_FILES.values()))

    def test_synthetic_official_update_corrupt_database_never_activates_or_changes_search(self):
        old = self._make_release(OLD_TIME, title="合成快照旧代实习生")
        # 先真走一遍建立旧活动快照。
        self.e2e_remote = old
        initial = update_snapshot_once(self.home, remote_fetcher=lambda: old, updater=self._run_private_update)
        self.assertEqual(initial.outcome, "success", initial.message)
        new = self._make_release(NEW_TIME, title="合成快照坏代实习生", bad_jobs=True)
        self.e2e_remote = new
        # 修改旧本地元数据的 nonce，使本地 old 不因摘要比较跳过；否则同摘要
        # 测试无意义。旧库仍然可读，指针不变。
        old_commit = initial.active_version
        old_dir = self.home / "snapshots" / old_commit
        sync = old_dir / ".sync.json"
        saved = json.loads(sync.read_text(encoding="utf-8"))
        saved["_verified_assets"]["jobs.db.gz"] = "sha256:" + "0" * 64
        sync.write_text(json.dumps(saved), encoding="utf-8")
        result = update_snapshot_once(self.home, remote_fetcher=lambda: new, updater=self._run_private_update)
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(result.active_version, old_commit)
        self.assertEqual(result.previous_version, old_commit)
        self.assertIn("保留原活动快照", result.message)
        self.assertEqual(json.loads((self.home / ".active.json").read_text(encoding="utf-8"))["directory"],
                         "snapshots/" + old_commit)
        self.assertEqual(read_snapshot_status(self.home).active_version, old_commit)
        old_query = JobRadarProvider(home=self.home).search(
            JobQuery(keyword="合成", recruit_types=["intern"], limit=1))
        self.assertEqual(old_query.status, JobSearchStatus.OK)
        self.assertEqual(old_query.jobs[0].title, "合成快照旧代实习生")
        self.assertEqual(read_state(self.home)["outcome"], "failed")

    def test_official_update_no_activation_hook_does_not_leave_success_state(self):
        remote = self._make_release(NEW_TIME, title="合成无切换实习生")
        self.calls = 0
        def updater(*, keep):
            self.calls += 1
            return None
        result = update_snapshot_once(self.home, remote_fetcher=lambda: remote, updater=updater)
        self.assertEqual(result.outcome, "no_update")
        self.assertEqual(self.calls, 1)
        self.assertIsNone(read_snapshot_status(self.home).active_version)

if __name__ == "__main__":
    unittest.main()
