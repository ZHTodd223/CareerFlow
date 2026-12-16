"""P2-02-C1 离线单元测试：全部岗位、公司、ID、链接均为合成数据。

不连接真实快照、网络或真实配置。部分测试用官方 jobsearchradar 3.0.0 的 SQLite
迁移在临时目录建立小型合成快照，再通过官方 search_jobs/get_job 查询；其余用
unittest.mock 精确模拟分页元数据、截断、异常。没有读取或提交真实岗位数据。
"""
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jobradar import local
from jobradar.core import queries as radar_queries
from jobradar.store.migrate import connect

from career.jobs import (
    Job,
    JobFreshness,
    JobQuery,
    JobRadarProvider,
    JobSearchStatus,
    JobSearchResult,
    JobStatus,
    RecruitType,
)
from career.jobs import job_radar
from career.jobs.job_radar import MAX_BATCH, SOURCE, _dedupe_key, row_to_job

SYNTHETIC_NOW = "2099-01-01T00:00:00Z"
SYNTHETIC_SNAPSHOT = "a" * 32


def synthetic_row(job_id="synthetic-source:full-001", **updates):
    """官方 search_jobs/get_job 行形状的合成样例，不用任何真实岗位。"""
    row = {
        "id": job_id,
        "source_id": "synthetic-source",
        "company": "合成青禾科技有限公司",
        "title": "合成智能体开发实习生",
        "url": "https://jobs.example.invalid/synthetic/full-001",
        "recruit_type": "intern",
        "cities": ["成都", "上海"],
        "degree_min": "本科",
        "grad_year": 2027,
        "publish_at": "2026-12-01",
        "apply_end": "2026-12-31",
        "first_seen": "2026-12-02T02:03:04Z",
        "last_seen": "2026-12-16T02:03:04Z",
        "closed_at": None,
        "url_scope": "unknown",
        "description": "合成职责：维护离线测试样例。",
        "requirements": "合成要求：了解 Python 与单元测试。",
        "availability": "observed_recently",
    }
    row.update(updates)
    return row


class SyntheticSnapshot:
    """在临时目录用官方迁移函数建立一个很小的合成 Job Radar 快照。"""

    def __init__(self, root: Path):
        self.root = root
        self.data_dir = root / "snapshots" / SYNTHETIC_SNAPSHOT
        self.data_dir.mkdir(parents=True)
        (root / ".active.json").write_text(
            json.dumps({"version": 1, "directory": f"snapshots/{SYNTHETIC_SNAPSHOT}"}),
            encoding="utf-8",
        )
        self.jobs = connect(self.data_dir / "jobs.db", "jobs")
        self.text = connect(self.data_dir / "jd_text.db", "text")
        self._companies: dict[str, int] = {}
        self._runs: set[tuple[str, str]] = set()

    def close(self):
        self.jobs.close()
        self.text.close()

    def add_run(self, source_id: str, ts: str = SYNTHETIC_NOW):
        if (source_id, ts) in self._runs:
            return
        self.jobs.execute(
            "INSERT INTO source_run (source_id, ts, status, job_count, duration_s) "
            "VALUES (?, ?, 'ok', 0, 0.0)",
            (source_id, ts),
        )
        self._runs.add((source_id, ts))

    def add_job(
        self,
        key: str,
        *,
        source_id: str = "synthetic-source",
        company: str = "合成青禾科技有限公司",
        title: str = "合成开发实习生",
        cities: list[str] | None = None,
        recruit_type: str = "intern",
        url: str = "",
        description: str | None = "合成职责正文。",
        requirements: str | None = "合成任职要求。",
        degree_min: str | None = "本科",
        grad_year: int | None = 2027,
        publish_at: str | None = "2026-12-01",
        apply_end: str | None = None,
        first_seen: str = SYNTHETIC_NOW,
        last_seen: str = SYNTHETIC_NOW,
        closed_at: str | None = None,
        fetched_at: str = "2026-12-16T03:00:00Z",
        has_text: bool = True,
        run_ts: str | None = SYNTHETIC_NOW,
    ) -> str:
        """添加合成岗位，返回上游完整 id；不传城市时用两个城市。"""
        job_id = f"{source_id}:{key}"
        if company not in self._companies:
            cursor = self.jobs.execute("INSERT INTO company(name) VALUES (?)", (company,))
            self._companies[company] = cursor.lastrowid
        if run_ts is not None:
            # 官方 source_annotations 需要来源最近成功运行时间；先登记再写岗位。
            self.add_run(source_id, run_ts)
        self.jobs.execute(
            "INSERT INTO job (id, company_id, source_id, source_job_id, url, title, "
            "category, subcategory, recruit_type, grad_year, batch, cities, degree_min, "
            "department, first_seen, last_seen, closed_at, miss_count, content_hash, "
            "apply_end, publish_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
            (
                job_id,
                self._companies[company],
                source_id,
                key,
                url or f"https://jobs.example.invalid/synthetic/{key}",
                title,
                "技术",
                "后端",
                recruit_type,
                grad_year,
                None,
                json.dumps(cities if cities is not None else ["成都"], ensure_ascii=False),
                degree_min,
                None,
                first_seen,
                last_seen,
                closed_at,
                "synthetic-content-hash-" + key,
                apply_end,
                publish_at,
            ),
        )
        if has_text:
            self.text.execute(
                "INSERT INTO job_text(job_id, description, requirements, fetched_at) VALUES (?, ?, ?, ?)",
                (job_id, description, requirements, fetched_at),
            )
        return job_id

    def commit(self):
        self.jobs.commit()
        self.text.commit()


class SnapshotLayerTests(unittest.TestCase):
    """使用真实官方查询层，但只读临时目录中的合成快照。"""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.root = Path(folder.name)
        snapshot = SyntheticSnapshot(cls.root)
        cls.snapshot = snapshot

        # 成都 Java 后端实习：3 条，含不同城市列表、完整/缺失字段与非法链接。
        snapshot.add_job(
            "java-chengdu-full", title="合成Java后端实习生甲", cities=["成都"],
            description="合成职责：参与 Java 后端 API 开发。", degree_min="本科", grad_year=2027,
            publish_at="2026-11-01", apply_end="2099-12-31",
            first_seen="2099-03-01T00:00:00Z",
        )
        snapshot.add_job(
            "java-two-cities", title="合成Java后端实习生乙", cities=["成都", "重庆", "远程"],
            url="ftp://jobs.example.invalid/not-http",
            description="合成职责：Java 后端服务维护。", degree_min=None, grad_year=None,
            publish_at=None, apply_end=None, first_seen="2099-02-01T00:00:00Z",
        )
        snapshot.add_job(
            "java-chongqing", title="合成Java后端实习生丙", cities=["重庆"],
            description="合成职责：Java 后端数据接口。", first_seen="2099-01-01T00:00:00Z",
        )
        # 校招、社招以及另一个城市，用于不限类型/多类型、多城市和不限城市。
        snapshot.add_job(
            "java-campus", title="合成Java后端校招", cities=["成都"], recruit_type="campus",
            description="合成职责：Java 后端校招训练。", first_seen="2098-05-01T00:00:00Z",
        )
        snapshot.add_job(
            "java-social", title="合成Java后端社招", cities=["北京"], recruit_type="social",
            description="合成职责：Java 后端社招。", first_seen="2098-04-01T00:00:00Z",
        )
        # 不同时效，来源为合成 ID，避免依赖真实 catalog 中的具体来源。
        snapshot.add_job(
            "freshness-not-seen", source_id="synthetic-not-seen", title="合成Java后端未重现",
            cities=["成都"], description="合成 Java 后端岗位。", first_seen="2098-03-01T00:00:00Z",
            last_seen="2099-01-01T00:00:00Z", run_ts="2099-02-01T00:00:00Z",
        )
        snapshot.add_job(
            "freshness-stale", source_id="synthetic-stale", title="合成Java后端来源过期",
            cities=["成都"], description="合成 Java 后端岗位。", first_seen="2098-02-01T00:00:00Z",
            run_ts="2020-01-01T00:00:00Z",
        )
        snapshot.add_job(
            "freshness-aged", source_id="synthetic-aged", title="合成Java后端观测较早",
            cities=["成都"], description="合成 Java 后端岗位。", first_seen="2098-01-01T00:00:00Z",
            last_seen="2020-01-01T00:00:00Z", run_ts=SYNTHETIC_NOW,
        )
        # 已关闭、已过截止日应被官方默认查询排除。
        snapshot.add_job(
            "closed", title="合成Java后端已关闭", description="合成 Java 后端岗位。",
            closed_at=SYNTHETIC_NOW, first_seen="2099-04-01T00:00:00Z",
        )
        snapshot.add_job(
            "expired", title="合成Java后端已过截止", description="合成 Java 后端岗位。",
            apply_end="2000-01-01", first_seen="2099-05-01T00:00:00Z",
        )
        # 缺字段、缺正文与无效链接：没有 JD 时只能靠标题和筛选条件命中。
        snapshot.add_job(
            "minimal", source_id="synthetic-minimal", title="合成缺省岗位",
            cities=[], description=None, requirements=None, degree_min=None, grad_year=None,
            publish_at=None, apply_end=None, has_text=False, first_seen="2098-06-01T00:00:00Z",
        )
        snapshot.add_job(
            "bad-url", source_id="synthetic-bad-url", title="合成无效链接岗位",
            cities=["杭州"], url="javascript:alert(1)",
            publish_at="2026-12-05", first_seen="2098-07-01T00:00:00Z",
        )
        # 批量岗位：用于分页与 offset 合成快照；不要让它们匹配 Java 后端。
        for number in range(1, 7):
            snapshot.add_job(
                f"batch-{number}", title=f"合成分页岗位{number}", cities=["成都"],
                description=f"合成职责：批量任务编号 {number}。",
                first_seen=f"2097-01-0{number}T00:00:00Z",
            )
        snapshot.commit()
        cls.provider = JobRadarProvider(home=cls.root)
        # cleanup 按 LIFO 执行：后登记 cleanup 会先运行；先登记目录清理，
        # 后登记关闭，确保 Windows 上先关测试连接再删除临时目录。
        cls.addClassCleanup(folder.cleanup)
        cls.addClassCleanup(snapshot.close)

    def search(self, **kwargs):
        return self.provider.search(JobQuery(**kwargs))

    def test_full_job_fields_match_upstream_detail(self):
        result = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern"], limit=20)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual(result.source, "job_radar")
        by_id = {job.source_job_id: job for job in result.jobs}
        job_id = "synthetic-source:java-chengdu-full"
        self.assertIn(job_id, by_id)
        job = by_id[job_id]
        self.assertEqual(job.source, SOURCE)
        self.assertEqual(job.title, "合成Java后端实习生甲")
        self.assertEqual(job.company, "合成青禾科技有限公司")
        self.assertEqual(job.cities, ["成都"])
        self.assertEqual(job.recruit_types, [RecruitType.INTERN])
        self.assertEqual(job.recruit_labels, ["intern"])
        self.assertEqual(job.degree_min, "本科")
        self.assertEqual(job.grad_year, 2027)
        self.assertEqual(job.published_at, date(2026, 11, 1))
        self.assertEqual(job.deadline, date(2099, 12, 31))
        self.assertEqual(job.observed_at, datetime(2099, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(job.freshness, JobFreshness.RECENT)
        self.assertEqual(job.status, JobStatus.LISTED)
        self.assertIsNone(job.validity_note)
        self.assertEqual(job.identity, f"job_radar:{job_id}")
        self.assertEqual(job.source_url, f"https://jobs.example.invalid/synthetic/java-chengdu-full")
        self.assertIsNone(job.detail_url)
        self.assertIsNone(job.apply_url)

        # 与官方 get_job 逐项核对正文和真实读取时间（不是本地当前时间）。
        # 使用同一只读连接方式读官方查询层的结果，避免测试里误读真实默认目录。
        jobs_path = self.snapshot.data_dir / "jobs.db"
        text_path = self.snapshot.data_dir / "jd_text.db"
        jobs_conn = self.provider._open_readonly(jobs_path)
        text_conn = self.provider._open_readonly(text_path, compact_text=True)
        try:
            upstream = radar_queries.get_job(jobs_conn, text_conn, job_id)
        finally:
            # sqlite3.Connection 的 with 只管事务，不会关闭连接；Windows 上会锁住临时文件。
            text_conn.close()
            jobs_conn.close()
        self.assertEqual(job.description, upstream["description"])
        self.assertEqual(job.requirements, upstream["requirements"])
        self.assertEqual(job.observed_at, datetime.fromisoformat(upstream["last_seen"].replace("Z", "+00:00")))
        self.assertEqual(job.freshness.value, "recent")
        self.assertEqual(upstream["availability"], "observed_recently")
        self.assertEqual(job.status.value, "listed")

    def test_missing_fields_and_invalid_link_are_left_empty(self):
        result = self.search(keyword="缺省岗位", cities=["杭州"], recruit_types=["campus"], limit=1)
        # 缺省岗位是合成实习岗位，用实习类型查询；这里专门验证没有召回也被视为成功空。
        self.assertEqual(result.status, JobSearchStatus.EMPTY)
        result = self.search(keyword="缺省岗位", recruit_types=["intern"], limit=1)
        self.assertEqual(result.status, JobSearchStatus.OK)
        job = result.jobs[0]
        self.assertEqual(job.cities, [])
        self.assertIsNone(job.description)
        self.assertIsNone(job.requirements)
        self.assertIsNone(job.degree_min)
        self.assertIsNone(job.grad_year)
        self.assertIsNone(job.published_at)
        self.assertIsNone(job.deadline)
        self.assertEqual(job.freshness, JobFreshness.RECENT)
        self.assertEqual(job.status, JobStatus.LISTED)  # 官方未标关闭/过期，仅表示列表状态
        self.assertIsNotNone(job.observed_at)
        self.assertIsNone(job.detail_url)
        self.assertIsNone(job.apply_url)

        invalid = self.search(keyword="无效链接岗位", cities=["杭州"], recruit_types=["intern"], limit=1)
        self.assertEqual(invalid.status, JobSearchStatus.OK)
        self.assertIsNone(invalid.jobs[0].source_url)
        self.assertEqual(invalid.jobs[0].published_at, date(2026, 12, 5))

    def test_multi_city_keyword_single_city_and_unlimited_city(self):
        both = self.search(keyword="Java 后端", cities=["成都", "重庆"], recruit_types=["intern"], limit=20)
        self.assertEqual(both.status, JobSearchStatus.OK)
        self.assertTrue(both.jobs)
        self.assertTrue(all({"成都", "重庆"} & set(job.cities) for job in both.jobs))
        self.assertIn("synthetic-source:java-two-cities", [job.source_job_id for job in both.jobs])
        self.assertIn("synthetic-source:java-chongqing", [job.source_job_id for job in both.jobs])
        self.assertTrue(any("成都" in job.cities for job in both.jobs))
        self.assertTrue(any("重庆" in job.cities for job in both.jobs))

        chengdu = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern"], limit=20)
        self.assertTrue(all("成都" in job.cities for job in chengdu.jobs))
        self.assertNotIn("synthetic-source:java-chongqing", [job.source_job_id for job in chengdu.jobs])
        self.assertIn("synthetic-source:java-two-cities", [job.source_job_id for job in chengdu.jobs])

        nationwide = self.search(keyword="Java 后端", recruit_types=["intern"], limit=20)
        self.assertTrue(all(job.recruit_types == [RecruitType.INTERN] for job in nationwide.jobs))
        self.assertIn("synthetic-source:java-chongqing", [job.source_job_id for job in nationwide.jobs])
        self.assertGreater(len(nationwide.jobs), len(chengdu.jobs))

    def test_mixed_recruit_types_merge_without_duplicates(self):
        result = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern", "campus"], limit=20)
        self.assertEqual(result.status, JobSearchStatus.OK)
        ids = [job.source_job_id for job in result.jobs]
        self.assertEqual(len(ids), len(set(ids)))
        kind_by_id = {job.source_job_id: job.recruit_types for job in result.jobs}
        self.assertEqual(kind_by_id["synthetic-source:java-chengdu-full"], [RecruitType.INTERN])
        self.assertEqual(kind_by_id["synthetic-source:java-campus"], [RecruitType.CAMPUS])
        self.assertNotIn("synthetic-source:java-social", kind_by_id)
        self.assertIn(RecruitType.INTERN, {t for types in kind_by_id.values() for t in types})
        self.assertIn(RecruitType.CAMPUS, {t for types in kind_by_id.values() for t in types})

        unrestricted = self.search(keyword="Java 后端", cities=["成都"], limit=20)
        self.assertEqual({t for job in unrestricted.jobs for t in job.recruit_types}, {RecruitType.INTERN, RecruitType.CAMPUS})
        self.assertNotIn("synthetic-source:java-social", [job.source_job_id for job in unrestricted.jobs])

    def test_pagination_concatenates_without_gaps_or_repeats(self):
        full = self.search(keyword="批量任务", cities=["成都"], recruit_types=["intern"], limit=20)
        self.assertEqual(len(full.jobs), 6)
        full_ids = [job.source_job_id for job in full.jobs]
        pages = []
        for offset in (0, 2, 4):
            result = self.search(keyword="批量任务", cities=["成都"], recruit_types=["intern"], limit=2, offset=offset)
            self.assertEqual(result.status, JobSearchStatus.OK)
            self.assertEqual(len(result.jobs), 2)
            pages.extend(job.source_job_id for job in result.jobs)
        self.assertEqual(pages, full_ids)
        self.assertEqual(len(pages), len(set(pages)))

        tail = self.search(keyword="批量任务", cities=["成都"], recruit_types=["intern"], limit=2, offset=5)
        self.assertEqual([job.source_job_id for job in tail.jobs], full_ids[5:])
        beyond = self.search(keyword="批量任务", cities=["成都"], recruit_types=["intern"], limit=2, offset=6)
        self.assertEqual(beyond.status, JobSearchStatus.EMPTY)
        self.assertEqual(beyond.jobs, [])

    def test_pagination_across_types_deduplicates_and_applies_offset_unified(self):
        all_result = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern", "campus"], limit=20)
        full_ids = [job.source_job_id for job in all_result.jobs]
        first_page = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern", "campus"], limit=3, offset=0)
        second_page = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern", "campus"], limit=3, offset=3)
        merged = [job.source_job_id for job in first_page.jobs + second_page.jobs]
        self.assertEqual(merged, full_ids)
        self.assertEqual(len(merged), len(set(merged)))

    def test_details_only_loaded_for_returned_window(self):
        full = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern"], limit=20)
        self.assertGreaterEqual(len(full.jobs), 3)
        second = full.jobs[1]
        with (
            patch.object(radar_queries, "search_jobs", wraps=radar_queries.search_jobs) as search_spy,
            patch.object(radar_queries, "get_job", wraps=radar_queries.get_job) as detail_spy,
        ):
            page = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern"], limit=1, offset=1)
        self.assertEqual(page.status, JobSearchStatus.OK)
        self.assertEqual([job.source_job_id for job in page.jobs], [second.source_job_id])
        # 为了确认是否同源重复，候选需要读取正文；转换时复用这份详情，不二次读取。
        self.assertEqual([c.args[2] for c in detail_spy.call_args_list],
                         [full.jobs[0].source_job_id, second.source_job_id])
        search_spy.assert_called_once()
        kwargs = search_spy.call_args.kwargs
        self.assertEqual(kwargs["limit"], 2)  # 只为 offset+limit=2 的窗口取候选
        self.assertEqual(kwargs["cities"], ["成都"])
        self.assertEqual(kwargs["recruit_type"], "intern")
        self.assertEqual(kwargs["text"], "Java 后端")
        self.assertIs(kwargs["include_closed"], False)
        self.assertIs(kwargs["dedupe"], False)

    def test_nonexistent_keyword_is_successful_empty_without_details(self):
        with patch.object(radar_queries, "get_job", wraps=radar_queries.get_job) as detail_spy:
            result = self.search(keyword="合成绝不存在关键词", recruit_types=["intern"], limit=5)
        self.assertEqual(result.status, JobSearchStatus.EMPTY)
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.message, "")
        self.assertEqual(detail_spy.call_count, 0)

    def test_freshness_and_status_annotations_from_upstream(self):
        result = self.search(keyword="Java 后端", cities=["成都"], recruit_types=["intern"], limit=20)
        jobs = {job.source_job_id: job for job in result.jobs}
        not_seen = jobs["synthetic-not-seen:freshness-not-seen"]
        stale = jobs["synthetic-stale:freshness-stale"]
        aged = jobs["synthetic-aged:freshness-aged"]
        self.assertEqual(not_seen.freshness, JobFreshness.NOT_SEEN)
        self.assertEqual(stale.freshness, JobFreshness.STALE)
        # 已长期未再观测且来源最近成功运行 → 官方给 unconfirmed_not_seen；
        # 它优先于单独的超时 stale，不另造第二种新鲜度。
        self.assertEqual(aged.freshness, JobFreshness.NOT_SEEN)
        for job in (not_seen, stale, aged):
            self.assertIsNotNone(job.observed_at)
            self.assertEqual(job.status, JobStatus.LISTED)
        # 这三条记录的 last_seen 都是真实值，不是本次查询时间。
        self.assertEqual(not_seen.observed_at, datetime(2099, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(aged.observed_at, datetime(2020, 1, 1, tzinfo=timezone.utc))
        ids = {job.source_job_id for job in result.jobs}
        self.assertNotIn("synthetic-source:closed", ids)
        self.assertNotIn("synthetic-source:expired", ids)

    def test_environment_restored_and_no_reader_lease_left(self):
        with patch.dict(os.environ, {"JOBRADAR_HOME": str(self.root), "JOBRADAR_BUILD_SEARCH_INDEX": "1"}):
            result = self.search(keyword="缺省岗位", recruit_types=["intern"], limit=1)
            self.assertEqual(result.status, JobSearchStatus.OK)
            self.assertEqual(os.environ["JOBRADAR_HOME"], str(self.root))
            self.assertEqual(os.environ["JOBRADAR_BUILD_SEARCH_INDEX"], "1")
        self.assertEqual(list(self.snapshot.data_dir.glob(".reader-*")), [])


class ProviderBoundaryTests(unittest.TestCase):
    """边界条件，使用临时快照（仅作 home 路径）或 mock，不读取真实配置。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.provider = JobRadarProvider(home=self.root)
        self.query = JobQuery(recruit_types=["intern"], limit=3)

    def test_unconfigured_home_returns_unavailable(self):
        with (
            patch("config.settings", SimpleNamespace(jobradar_home="   ")),
            patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("JOBRADAR_HOME", None)
            provider = JobRadarProvider()
        self.assertIsNone(provider.home)
        result = provider.search(self.query)
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertTrue(result.message.strip())
        self.assertIn("JOBRADAR_HOME", result.message)
        self.assertEqual(result.jobs, [])

    def test_blank_explicit_home_falls_back_to_configuration(self):
        with (
            patch("config.settings", SimpleNamespace(jobradar_home=str(self.root))),
            patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("JOBRADAR_HOME", None)
            provider = JobRadarProvider(home="   ")
        self.assertEqual(provider.home, str(self.root.resolve()))

    def test_env_home_is_supported_when_settings_empty(self):
        with (
            patch("config.settings", SimpleNamespace(jobradar_home="")),
            patch.dict(os.environ, {"JOBRADAR_HOME": str(self.root)}),
        ):
            self.assertEqual(JobRadarProvider().home, str(self.root.resolve()))

    def test_explicit_home_overrides_environment(self):
        with patch.dict(os.environ, {"JOBRADAR_HOME": str(self.root / "ignored")}):
            self.assertEqual(JobRadarProvider(home=self.root).home, str(self.root.resolve()))

    def test_missing_home_directory_does_not_create_files(self):
        missing = self.root / "missing-snapshot-dir"
        result = JobRadarProvider(home=missing).search(self.query)
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertTrue(result.message.strip())
        self.assertIn("不会自动下载", result.message)
        self.assertFalse(missing.exists())

    def test_empty_home_directory_is_unavailable(self):
        result = self.provider.search(self.query)
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertTrue(result.message.strip())
        self.assertEqual(list(self.root.iterdir()), [])  # 不写缓存、租约或下载文件

    def test_corrupt_database_is_unavailable_not_empty(self):
        (self.root / "jobs.db").write_bytes(b"synthetic not a sqlite database")
        (self.root / "jd_text.db").write_bytes(b"synthetic not a sqlite database")
        result = self.provider.search(self.query)
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertTrue(result.message.strip())
        self.assertEqual(result.jobs, [])

    def test_empty_job_database_is_unavailable_not_empty(self):
        (self.root / "jobs.db").write_bytes(b"")
        (self.root / "jd_text.db").write_bytes(b"")
        result = self.provider.search(self.query)
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertIn("OperationalError", result.message)
        self.assertEqual(result.jobs, [])

    def test_broken_active_snapshot_pointer_is_unavailable(self):
        (self.root / ".active.json").write_text("{synthetic invalid", encoding="utf-8")
        result = self.provider.search(self.query)
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertIn("快照", result.message)

    def test_missing_official_snapshot_databases_is_unavailable(self):
        snapshot = self.root / "snapshots" / SYNTHETIC_SNAPSHOT
        snapshot.mkdir(parents=True)
        (self.root / ".active.json").write_text(
            json.dumps({"version": 1, "directory": f"snapshots/{SYNTHETIC_SNAPSHOT}"}), encoding="utf-8",
        )
        result = self.provider.search(self.query)
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertTrue(result.message.strip())
        self.assertIn("请先准备完整快照", result.message)
        self.assertFalse((snapshot / "jobs.db").exists())

    def test_unsupported_recruit_type_filter_fails_before_opening_snapshot(self):
        result = self.provider.search(JobQuery(recruit_types=["full_time"], limit=3))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("不支持", result.message)

    def test_unified_window_beyond_limit_fails_without_query(self):
        result = self.provider.search(JobQuery(limit=100, offset=MAX_BATCH - 99))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn(str(MAX_BATCH), result.message)


class MockedOfficialFunctionTests(unittest.TestCase):
    """用 mock 精确验证官方查询的调用参数、截断重试、去重和异常。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.provider = JobRadarProvider(home=self.root)
        # search 只要求根目录存在就可进入上下文；local.db/官方函数全部被 mock。
        (self.root / "jobs.db").write_bytes(b"")
        (self.root / "jd_text.db").write_bytes(b"")
        snapshot_dir = self.root / "snapshots" / SYNTHETIC_SNAPSHOT
        snapshot_dir.mkdir(parents=True)
        (snapshot_dir / "jobs.db").write_bytes(b"")
        (snapshot_dir / "jd_text.db").write_bytes(b"")
        self.calls: list[dict] = []
        self.detail_ids: list[str] = []
        self.job_details: dict[str, dict] = {}
        self.current_rows: list[dict] = []

    @staticmethod
    def _row(job_id: str, recruit_type="intern"):
        return synthetic_row(job_id, recruit_type=recruit_type)

    def _install(self, responder):
        def fake_search(conn, **kwargs):
            call = {key: kwargs[key] for key in (
                "cities", "recruit_type", "text", "limit", "include_closed", "dedupe", "text_conn",
            )}
            self.calls.append(call)
            rows, total = responder(kwargs)
            self.current_rows.extend(rows)
            meta = kwargs["meta"]
            meta.update(total=total, returned=len(rows), truncated=total > len(rows))
            return rows

        def fake_get_job(conn, text_conn, job_id):
            self.detail_ids.append(job_id)
            # 默认保留正文相同：这里是合成“同源重复岗位”，仅 ID/URL 不同；
            # 需要区分相似岗位的测试显式设定自己的 responder/job_details。
            raw = getattr(self, "job_details", {}).get(job_id)
            if raw is not None:
                return raw
            # 上游行同批可能带不同招聘类型；get_job 详情应保留该字段。
            matching_types = {}
            for row in self.current_rows:
                jid = row.get("id")
                if isinstance(jid, str) and jid not in matching_types:
                    matching_types[jid] = row.get("recruit_type", "intern")
            return synthetic_row(
                job_id,
                recruit_type=matching_types.get(job_id, "intern"),
                description="合成详情：" + job_id,
            )

        return (
            patch.object(job_radar.local, "snapshot", nullcontext),
            patch.object(job_radar.local, "data_dir", lambda: self.root / "snapshots" / SYNTHETIC_SNAPSHOT),
            patch.object(
                job_radar.JobRadarProvider,
                "_open_readonly",
                lambda *args, **kwargs: SimpleNamespace(close=lambda: None),
            ),
            patch.object(radar_queries, "search_jobs", side_effect=fake_search),
            patch.object(radar_queries, "get_job", side_effect=fake_get_job),
        )

    def _run(self, query, responder):
        # _install 内的 fake_search 更新 current_rows，让 mock 详情与候选行一致。
        patches = self._install(responder)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            return self.provider.search(query)

    def test_official_arguments_map_unified_query(self):
        def responder(kwargs):
            return [self._row("synthetic-source:a")], 1

        result = self._run(
            JobQuery(keyword="合成 后端", cities=["成都", "重庆"], recruit_types=["intern"], limit=1, offset=0),
            responder,
        )
        self.assertEqual(result.status, JobSearchStatus.OK)
        call = self.calls[0]
        self.assertEqual(call["text"], "合成 后端")
        self.assertEqual(call["cities"], ["成都", "重庆"])
        self.assertEqual(call["recruit_type"], "intern")
        self.assertIs(call["include_closed"], False)
        self.assertIs(call["dedupe"], False)
        self.assertEqual(call["limit"], 1)
        self.assertEqual(self.detail_ids, ["synthetic-source:a"])

    def test_unrestricted_types_pass_none_and_single_type_passes_one_bucket(self):
        def responder(kwargs):
            return [self._row("synthetic-source:a", kwargs["recruit_type"] or "intern")], 1

        self._run(JobQuery(limit=1), responder)
        self.assertIsNone(self.calls[0]["recruit_type"])
        self.calls.clear()
        self._run(JobQuery(recruit_types=["campus"], limit=1), responder)
        self.assertEqual(self.calls[0]["recruit_type"], "campus")
        self.assertEqual(len(self.calls), 1)

    def test_multiple_types_merge_dedupes_and_skips_duplicate_queries_when_enough(self):
        def responder(kwargs):
            bucket = kwargs["recruit_type"]
            if bucket == "intern":
                # 同批重复 ID：上游真实表不应重复，但合并层必须容错且只算一个。
                rows = ["synthetic-source:a", "synthetic-source:a", "synthetic-source:b"]
                return [self._row(job_id) for job_id in rows], 3
            if bucket == "campus":
                rows = ["synthetic-source:b", "synthetic-source:c"]
                return [self._row(job_id, "campus") for job_id in rows], 2
            return [], 0

        result = self._run(
            JobQuery(cities=["成都"], recruit_types=["intern", "campus"], limit=3),
            responder,
        )
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([job.source_job_id for job in result.jobs],
                         ["synthetic-source:a", "synthetic-source:b", "synthetic-source:c"])
        self.assertEqual([call["recruit_type"] for call in self.calls], ["intern", "campus"])
        self.assertEqual(len(self.detail_ids), 3)
        # 只传当前类型；第二类型返回的 b 与第一类型重复，但不重复输出、不重复取详情。
        self.assertEqual([call["limit"] for call in self.calls], [3, 1])

    def test_offset_counts_unique_results_across_types(self):
        def responder(kwargs):
            bucket = kwargs["recruit_type"]
            if bucket == "intern":
                rows = ["synthetic-source:a", "synthetic-source:b", "synthetic-source:a", "synthetic-source:b"]
                return [self._row(job_id) for job_id in rows], 4
            rows = ["synthetic-source:b", "synthetic-source:c", "synthetic-source:d"]
            return [self._row(job_id, "campus") for job_id in rows], 3

        result = self._run(
            JobQuery(recruit_types=["intern", "campus"], limit=3, offset=2),
            responder,
        )
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([job.source_job_id for job in result.jobs],
                         ["synthetic-source:c", "synthetic-source:d"])

    def test_duplicate_rows_do_not_starve_window_when_source_exhausted(self):
        def responder(kwargs):
            if kwargs["recruit_type"] == "intern":
                return [self._row("synthetic-source:a"), self._row("synthetic-source:a")], 2
            return [self._row("synthetic-source:a", "campus")], 1

        result = self._run(JobQuery(recruit_types=["intern", "campus"], limit=5), responder)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([job.source_job_id for job in result.jobs], ["synthetic-source:a"])
        # 来源查完只有一条新记录，这是成功返回 1 条而不是失败或重复。
        self.assertEqual(len(result.jobs), 1)

    def test_truncated_source_expands_limit_until_window_is_filled(self):
        rows = [self._row(f"synthetic-source:{index}") for index in range(7)]

        def responder(kwargs):
            limit = kwargs["limit"]
            return rows[:limit], len(rows)

        result = self._run(JobQuery(recruit_types=["intern"], limit=3), responder)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual(len(result.jobs), 3)
        self.assertEqual(self.calls[0]["limit"], 3)
        self.assertEqual(len(self.calls), 1)  # 3 个唯一新记录已够窗口，不因 total=7 多读

    def test_truncated_same_ids_are_not_mistaken_for_complete_results(self):
        all_ids = [f"synthetic-source:u{index}" for index in range(7)]
        all_rows = [self._row(job_id) for job_id in all_ids]

        def responder(kwargs):
            limit = kwargs["limit"]
            if len(self.calls) == 1:
                # 第一次请求 3 行却被上游截断且只有 1 个唯一 ID，剩余命中未读取。
                return [all_rows[0], all_rows[0], all_rows[0]], 7
            return all_rows[:limit], 7

        result = self._run(JobQuery(recruit_types=["intern"], limit=3), responder)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([job.source_job_id for job in result.jobs], all_ids[:3])
        self.assertEqual([call["limit"] for call in self.calls], [3, 7])

    def test_expanded_raw_id_duplicate_window_with_offset_pages_has_no_overflow_or_gaps(self):
        # 上游有序流含重复 ID：先看到 a、b 各两次，按原始 ID 去重后只剩 2 条，必须扩大窗口才能满足窗口。
        suffixes = ["a", "a", "b", "b", "c", "d", "e", "f", "e", "f"]
        stream = [f"synthetic-source:{suffix}" for suffix in suffixes]
        rows = [self._row(job_id) for job_id in stream]

        def responder(kwargs):
            return rows[: kwargs["limit"]], len(rows)

        collected = []
        for offset in (0, 2, 4):
            result = self._run(JobQuery(recruit_types=["intern"], limit=2, offset=offset), responder)
            self.assertEqual(result.status, JobSearchStatus.OK)
            ids = [job.source_job_id for job in result.jobs]
            self.assertLessEqual(len(ids), 2)
            self.assertEqual(len(ids), len(set(ids)))
            collected.extend(ids)

        expected = [f"synthetic-source:{suffix}" for suffix in ("a", "b", "c", "d", "e", "f")]
        self.assertEqual(collected, expected)
        # 三页都触发了截断扩大；首轮大小是 offset+limit，扩大后读完合成来源。
        # 每次扩到 max(上一窗口*2, 上游 total=10)，第三页初窗 6→12（不超过读取上限）。
        self.assertEqual([call["limit"] for call in self.calls], [2, 10, 4, 10, 6, 12])
        # 含重复 ID 的截断窗口可能重读候选并取详情确认内容；这些跨页重读是
        # 候选校验，不是输出重复。只输出上面验证过的去重窗口，且不重复调用转换。
        self.assertGreaterEqual(len(self.detail_ids), len(expected))
        self.assertTrue(set(self.detail_ids) <= set(expected))

    def test_truncated_beyond_maximum_fails_instead_of_partial_result(self):
        def responder(kwargs):
            return [self._row("synthetic-source:a")], MAX_BATCH + 1

        result = self._run(JobQuery(recruit_types=["intern"], limit=2), responder)
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("上限", result.message)
        self.assertEqual(result.jobs, [])

    def test_inconsistent_pagination_metadata_fails(self):
        def responder(kwargs):
            return [self._row("synthetic-source:a")], 5

        patches = self._install(responder)
        # 手工给一个“说有 5 条、只返回 1 条，却说未截断”的不一致 meta。
        with patches[0], patches[1], patches[2], patches[3] as search_mock, patches[4]:
            original_side_effect = search_mock.side_effect

            def inconsistent(conn, **kwargs):
                rows = original_side_effect(conn, **kwargs)
                kwargs["meta"]["truncated"] = False
                return rows

            search_mock.side_effect = inconsistent
            result = self.provider.search(JobQuery(recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("分页元数据", result.message)

    def test_missing_returned_or_total_in_meta_fails(self):
        patches = self._install(lambda kwargs: ([self._row("synthetic-source:a")], 1))
        with patches[0], patches[1], patches[2], patches[3] as search_mock, patches[4]:
            search_mock.side_effect = lambda conn, **kwargs: [self._row("synthetic-source:a")]
            result = self.provider.search(JobQuery(recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("分页元数据", result.message)

    def test_official_query_exception_returns_failed_with_message(self):
        patches = self._install(lambda kwargs: ([], 0))
        with patches[0], patches[1], patches[2], patches[3] as search_mock, patches[4]:
            search_mock.side_effect = RuntimeError("合成官方查询故障")
            result = self.provider.search(JobQuery(recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("合成官方查询故障", result.message)
        self.assertEqual(result.jobs, [])

    def test_missing_detail_returns_failed_not_partial(self):
        patches = self._install(lambda kwargs: ([self._row("synthetic-source:a")], 1))
        with patches[0], patches[1], patches[2], patches[3], patches[4] as detail_mock:
            detail_mock.side_effect = None
            detail_mock.return_value = None
            result = self.provider.search(JobQuery(recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("详情", result.message)
        self.assertEqual(result.jobs, [])

    def test_invalid_detail_values_return_failed_with_message(self):
        patches = self._install(lambda kwargs: ([self._row("synthetic-source:a")], 1))
        with patches[0], patches[1], patches[2], patches[3], patches[4] as detail_mock:
            detail_mock.side_effect = None
            detail_mock.return_value = synthetic_row("synthetic-source:a", last_seen="not-a-time")
            result = self.provider.search(JobQuery(recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertTrue(result.message.strip())
        self.assertEqual(result.jobs, [])

    def test_database_error_is_unavailable_not_a_query_exception(self):
        patches = self._install(lambda kwargs: ([], 0))
        with patches[0], patches[1], patches[2], patches[3] as search_mock, patches[4]:
            search_mock.side_effect = sqlite3.OperationalError("synthetic readonly database")
            result = self.provider.search(JobQuery(recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertIn("OperationalError", result.message)
        self.assertEqual(result.jobs, [])


class EnvironmentLockTests(unittest.TestCase):
    """官方 3.0.0 只从环境变量取根目录；验证同进程调用不会互相踩到临时配置。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def _home(self, name):
        home = self.root / name
        home.mkdir()
        (home / "jobs.db").write_bytes(b"")
        return home

    @staticmethod
    def _result(home):
        return JobSearchResult(
            source=SOURCE,
            status=JobSearchStatus.OK,
            jobs=[Job(
                source=SOURCE,
                source_job_id=Path(home).name,
                title="合成并发岗位",
                company="合成公司",
            )],
        )

    def test_concurrent_provider_searches_do_not_share_environment(self):
        home_a = self._home("home-a")
        home_b = self._home("home-b")
        providers = (JobRadarProvider(home=home_a), JobRadarProvider(home=home_b))
        a_entered = threading.Event()
        b_entered = threading.Event()
        release_a = threading.Event()
        entries = []
        results = {}
        failures = []

        @contextmanager
        def controlled_snapshot():
            home = os.environ.get("JOBRADAR_HOME")
            entries.append(("enter", home, os.environ.get("JOBRADAR_BUILD_SEARCH_INDEX")))
            if home == str(home_a):
                a_entered.set()
                release_a.wait(5)
            elif home == str(home_b):
                b_entered.set()
            try:
                yield
            finally:
                entries.append(("exit", home, os.environ.get("JOBRADAR_BUILD_SEARCH_INDEX")))

        def fake_query(provider, query):
            home = os.environ.get("JOBRADAR_HOME")
            entries.append(("query", home, os.environ.get("JOBRADAR_BUILD_SEARCH_INDEX")))
            return self._result(home)

        def worker(name, provider):
            try:
                results[name] = provider.search(JobQuery(limit=1))
            except BaseException as error:
                failures.append(error)

        threads = [
            threading.Thread(target=worker, args=("a", providers[0]), daemon=True),
            threading.Thread(target=worker, args=("b", providers[1]), daemon=True),
        ]
        baseline = {"JOBRADAR_HOME": "synthetic-prior-home", "JOBRADAR_BUILD_SEARCH_INDEX": "1"}
        with (
            patch.object(job_radar.local, "snapshot", controlled_snapshot),
            patch.object(JobRadarProvider, "_query_snapshot", fake_query),
            patch.dict(os.environ, baseline, clear=False),
        ):
            try:
                threads[0].start()
                self.assertTrue(a_entered.wait(2), "第一查询没有进入官方快照上下文")
                threads[1].start()
                # 第一查询仍停在快照内的屏障上，第二查询不能改走另一个 JOBRADAR_HOME。
                self.assertFalse(b_entered.wait(0.2), "两个查询同时进入了受环境变量影响的区域")
                # 第一查询可能正在官方上下文内运行：环境变量测试应在 barrier 内（测试替身）
                # 确认这一事实，不应在上下文外断言它仍然保留临时值。
                self.assertTrue(a_entered.is_set())
                self.assertFalse(b_entered.is_set())
            finally:
                release_a.set()
                for thread in threads:
                    if thread.ident is not None:
                        thread.join(timeout=3)

            self.assertEqual(failures, [])
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertTrue(b_entered.is_set())
            self.assertEqual(results["a"].jobs[0].source_job_id, "home-a")
            self.assertEqual(results["b"].jobs[0].source_job_id, "home-b")
            self.assertEqual(
                entries,
                [
                    ("enter", str(home_a), "0"), ("query", str(home_a), "0"), ("exit", str(home_a), "0"),
                    ("enter", str(home_b), "0"), ("query", str(home_b), "0"), ("exit", str(home_b), "0"),
                ],
            )
            self.assertEqual(os.environ["JOBRADAR_HOME"], baseline["JOBRADAR_HOME"])
            self.assertEqual(os.environ["JOBRADAR_BUILD_SEARCH_INDEX"], baseline["JOBRADAR_BUILD_SEARCH_INDEX"])
            self.assertFalse(job_radar._ENVIRONMENT_LOCK.locked())

    def test_query_error_restores_environment_and_releases_lock(self):
        home = self._home("home-error")
        provider = JobRadarProvider(home=home)
        baseline = {"JOBRADAR_HOME": "synthetic-prior-home", "JOBRADAR_BUILD_SEARCH_INDEX": "1"}
        attempts = 0

        def fake_query(provider, query):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("合成查询错误")
            return self._result(os.environ["JOBRADAR_HOME"])

        with (
            patch.object(job_radar.local, "snapshot", nullcontext),
            patch.object(JobRadarProvider, "_query_snapshot", fake_query),
            patch.dict(os.environ, baseline, clear=False),
        ):
            failed = provider.search(JobQuery(limit=1))
            self.assertEqual(failed.status, JobSearchStatus.FAILED)
            self.assertIn("合成查询错误", failed.message)
            self.assertEqual(os.environ["JOBRADAR_HOME"], baseline["JOBRADAR_HOME"])
            self.assertEqual(os.environ["JOBRADAR_BUILD_SEARCH_INDEX"], baseline["JOBRADAR_BUILD_SEARCH_INDEX"])
            self.assertFalse(job_radar._ENVIRONMENT_LOCK.locked())

            # 异常后锁没有遗留，下一次查询仍可成功并恢复环境变量。
            recovered = provider.search(JobQuery(limit=1))
            self.assertEqual(recovered.status, JobSearchStatus.OK)
            self.assertEqual(recovered.jobs[0].source_job_id, "home-error")
            self.assertEqual(os.environ["JOBRADAR_HOME"], baseline["JOBRADAR_HOME"])
            self.assertEqual(os.environ["JOBRADAR_BUILD_SEARCH_INDEX"], baseline["JOBRADAR_BUILD_SEARCH_INDEX"])
            self.assertFalse(job_radar._ENVIRONMENT_LOCK.locked())
        self.assertEqual(attempts, 2)


class RowMappingTests(unittest.TestCase):
    """不经过 SQLite 的字段级合成单测，覆盖真实查询里不易构造的状态。"""

    def test_timezone_is_preserved_not_replaced_with_current_time(self):
        row = synthetic_row(last_seen="2026-12-16T10:20:30+08:00")
        job = row_to_job(row)
        self.assertEqual(job.observed_at.utcoffset(), timedelta(hours=8))
        self.assertEqual(job.observed_at.hour, 10)
        self.assertNotEqual(job.observed_at, datetime.now(timezone.utc).astimezone())
        self.assertIsNone(row_to_job(synthetic_row(last_seen=None, availability="observed_recently")).observed_at)

    def test_naive_or_invalid_times_fail_loudly(self):
        for value in ("2026-12-16T10:20:30", "not-a-time", 12345):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    row_to_job(synthetic_row(last_seen=value))
        with self.assertRaises(ValueError):
            row_to_job(synthetic_row(closed_at="2026-12-16T10:20:30"))
        with self.assertRaises(ValueError):
            row_to_job(synthetic_row(apply_end="2026-13-99"))
        with self.assertRaises(ValueError):
            row_to_job(synthetic_row(grad_year=True))

    def test_missing_observation_time_cannot_be_fresh(self):
        for availability in ("observed_recently", "unconfirmed_stale", "unconfirmed_not_seen"):
            with self.subTest(availability=availability):
                job = row_to_job(synthetic_row(last_seen=None, availability=availability))
                self.assertIsNone(job.observed_at)
                self.assertEqual(job.freshness, JobFreshness.UNKNOWN)

    def test_status_and_freshness_mapping(self):
        closed = row_to_job(synthetic_row(closed_at="2026-12-15T00:00:00Z", availability="closed"))
        self.assertEqual(closed.status, JobStatus.CLOSED)
        expired = row_to_job(synthetic_row(availability="expired"))
        self.assertEqual(expired.status, JobStatus.EXPIRED)
        disabled = row_to_job(synthetic_row(availability="unconfirmed_disabled"))
        self.assertEqual(disabled.status, JobStatus.UNKNOWN)
        self.assertEqual(disabled.freshness, JobFreshness.UNKNOWN)
        observed = row_to_job(synthetic_row(availability="observed_recently"))
        self.assertEqual((observed.status, observed.freshness), (JobStatus.LISTED, JobFreshness.RECENT))
        stale = row_to_job(synthetic_row(availability="unconfirmed_stale"))
        self.assertEqual((stale.status, stale.freshness), (JobStatus.LISTED, JobFreshness.STALE))
        not_seen = row_to_job(synthetic_row(availability="unconfirmed_not_seen"))
        self.assertEqual((not_seen.status, not_seen.freshness), (JobStatus.LISTED, JobFreshness.NOT_SEEN))
        unknown = row_to_job(synthetic_row(availability="合成新状态"))
        self.assertEqual((unknown.status, unknown.freshness), (JobStatus.UNKNOWN, JobFreshness.UNKNOWN))

    def test_links_validate_http_or_https_and_never_infer_apply_url(self):
        valid = [
            "https://jobs.example.invalid/synthetic/a",
            "http://jobs.example.invalid/synthetic/b",
            "HTTPS://JOBS.EXAMPLE.INVALID:8443/synthetic/c?x=1#frag",
        ]
        for url in valid:
            with self.subTest(url=url):
                job = row_to_job(synthetic_row(url=url))
                self.assertEqual(job.source_url, url)
                self.assertIsNone(job.apply_url)
                self.assertIsNone(job.detail_url)
        invalid = [
            None, "", "  ", "ftp://jobs.example.invalid/a", "javascript:alert(1)",
            "data:text/plain,合成", "//jobs.example.invalid/a", "https://", "http:///a",
            "https://jobs.example.invalid/a b", "https://jobs.example.invalid:99999/a",
            "https://jobs.example.invalid:abc/a", 123, ["https://jobs.example.invalid/a"],
        ]
        for url in invalid:
            with self.subTest(url=url):
                job = row_to_job(synthetic_row(url=url))
                self.assertIsNone(job.source_url)
                self.assertIsNone(job.detail_url)
                self.assertIsNone(job.apply_url)
        # 上游给出 project_listing / source_notice 时也只证明来源链接的范围。
        listing = row_to_job(synthetic_row(url="https://jobs.example.invalid/list", url_scope="project_listing"))
        self.assertEqual(listing.source_url, "https://jobs.example.invalid/list")
        self.assertIsNone(listing.detail_url)
        self.assertIsNone(listing.apply_url)

    def test_unknown_original_recruit_type_is_not_dropped_or_wrongly_mapped(self):
        other = row_to_job(synthetic_row(recruit_type="synthetic_contract"))
        self.assertEqual(other.recruit_types, [RecruitType.OTHER])
        self.assertEqual(other.recruit_labels, ["synthetic_contract"])
        missing = row_to_job(synthetic_row(recruit_type=None))
        self.assertEqual(missing.recruit_types, [])
        self.assertEqual(missing.recruit_labels, [])
        self.assertEqual(row_to_job(synthetic_row(recruit_type="campus")).recruit_types, [RecruitType.CAMPUS])
        self.assertEqual(row_to_job(synthetic_row(recruit_type="social")).recruit_types, [RecruitType.SOCIAL])

    def test_city_labels_and_optional_values_are_cleaned_not_invented(self):
        job = row_to_job(synthetic_row(
            cities=[" 成都 ", "上海", "成都", ""], degree_min="", grad_year=None,
            publish_at="", apply_end=None, requirements="  \n ", description=None,
        ))
        self.assertEqual(job.cities, ["成都", "上海"])
        self.assertIsNone(job.degree_min)
        self.assertIsNone(job.grad_year)
        self.assertIsNone(job.published_at)
        self.assertIsNone(job.deadline)
        self.assertIsNone(job.requirements)
        self.assertIsNone(job.description)
        self.assertIsNone(job.validity_note)

    def test_invalid_structural_source_fields_fail(self):
        for changes in (
            {"id": None}, {"id": "  "}, {"title": ""}, {"company": None},
            {"cities": "成都"}, {"cities": ["成都", 123]}, {"grad_year": "2027"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(Exception):
                    row_to_job(synthetic_row(**changes))


class ContentDedupeUnitTests(unittest.TestCase):
    """_dedupe_key 只折叠完整正文和招聘条件都相同的同源记录。"""

    def test_different_source_ids_with_identical_content_share_key(self):
        a = synthetic_row("synthetic-source:a")
        b = synthetic_row(
            "synthetic-source:b", url="https://jobs.example.invalid/other-url",
            last_seen="2026-12-17T00:00:00Z", first_seen="2026-12-03T00:00:00Z",
            publish_at="2026-11-15",
        )
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(_dedupe_key(a), _dedupe_key(b))

    def test_city_label_order_duplicates_and_spaces_do_not_split_one_group(self):
        a = synthetic_row("synthetic-source:a", cities=["成都", "上海"])
        b = synthetic_row("synthetic-source:b", cities=[" 上海 ", "成都", "上海"])
        self.assertEqual(_dedupe_key(a), _dedupe_key(b))

    def test_similar_but_different_fields_do_not_share_key(self):
        changes = (
            {"source_id": "synthetic-other"}, {"cities": ["成都"]}, {"title": "合成智能体开发实习生（其他团队）"},
            {"company": "合成另一家公司"}, {"description": "合成职责：维护离线测试样例（变更）。"},
            {"requirements": "合成要求：熟悉 Python、SQL 与单元测试。"},
            {"degree_min": "硕士"}, {"grad_year": 2028},
            {"apply_end": "2027-01-31"},
            {"recruit_type": "campus"},
        )
        base = synthetic_row("synthetic-source:a")
        for change in changes:
            with self.subTest(change=change):
                self.assertNotEqual(_dedupe_key(base), _dedupe_key(synthetic_row("synthetic-source:b", **change)))

    def test_whitespace_or_punctuation_in_jd_is_not_normalized_away(self):
        base = synthetic_row("synthetic-source:a")
        for field, value in (("description", base["description"] + " "),
                             ("requirements", base["requirements"].replace("。", "."))):
            with self.subTest(field=field):
                self.assertNotEqual(_dedupe_key(base), _dedupe_key(synthetic_row("synthetic-source:b", **{field: value})))

    def test_missing_or_blank_jd_is_not_used_for_content_dedupe(self):
        for value in (None, "", "  \n"):
            with self.subTest(value=value):
                self.assertIsNone(_dedupe_key(synthetic_row("synthetic-source:a", description=value)))
                self.assertIsNone(_dedupe_key(synthetic_row("synthetic-source:a", requirements=value)))

    def test_invalid_structural_fields_fail_closed(self):
        for change in ({"id": None}, {"source_id": None}, {"company": None}, {"title": None},
                       {"cities": "成都"}, {"description": 3}, {"requirements": 3}):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    _dedupe_key(synthetic_row("synthetic-source:a", **change))


class QueryContentDedupeTests(unittest.TestCase):
    """通过 Provider 查询（不是页面）验证原文去重、原始身份与分页。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.provider = JobRadarProvider(home=self.root)
        snapshot_dir = self.root / "snapshots" / SYNTHETIC_SNAPSHOT
        snapshot_dir.mkdir(parents=True)
        for name in ("jobs.db", "jd_text.db"):
            (snapshot_dir / name).write_bytes(b"")
            (self.root / name).write_bytes(b"")
        self.calls: list[int] = []
        self.details: list[str] = []
        self.job_details: dict[str, dict] = {}
        self.rows: list[dict] = []

    def add(self, key, **changes):
        job_id = f"synthetic-source:{key}"
        details = synthetic_row(
            job_id, url=f"https://jobs.example.invalid/synthetic/{key}",
            description="合成职责：相同正文。", requirements="合成要求：相同要求。",
        )
        details.update(changes)
        details["id"] = job_id
        self.job_details[job_id] = details
        self.rows.append(details)
        return job_id

    def search(self, limit, offset=0, keyword="合成去重"):
        def fake_search(conn, **kwargs):
            self.calls.append(kwargs["limit"])
            self.assertEqual(kwargs["dedupe"], False)
            n = kwargs["limit"]
            rows = self.rows[:n]
            kwargs["meta"].update(total=len(self.rows), returned=len(rows),
                                  truncated=len(rows) < len(self.rows))
            return rows

        def fake_get_job(conn, text_conn, job_id):
            self.details.append(job_id)
            return self.job_details[job_id]

        with (
            patch.object(job_radar.local, "snapshot", nullcontext),
            patch.object(job_radar.local, "data_dir", lambda: self.root / "snapshots" / SYNTHETIC_SNAPSHOT),
            patch.object(job_radar.JobRadarProvider, "_open_readonly",
                         lambda *args, **kwargs: SimpleNamespace(close=lambda: None)),
            patch.object(radar_queries, "search_jobs", side_effect=fake_search),
            patch.object(radar_queries, "get_job", side_effect=fake_get_job),
        ):
            return self.provider.search(JobQuery(keyword=keyword, recruit_types=["intern"],
                                                 limit=limit, offset=offset))

    def test_different_ids_and_urls_with_same_complete_content_return_one_original_job(self):
        first = self.add("a")
        duplicate_ids = [
            self.add("b"),
            self.add("c", publish_at="2026-11-15", last_seen="2026-12-17T00:00:00Z",
                     first_seen="2026-12-03T00:00:00Z"),
        ]
        result = self.search(limit=10)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs], ["synthetic-source:a"])
        self.assertEqual(result.jobs[0].identity, f"job_radar:{first}")
        self.assertEqual(result.jobs[0].source_url, "https://jobs.example.invalid/synthetic/a")
        self.assertEqual(result.jobs[0].description, "合成职责：相同正文。")
        self.assertEqual(result.jobs[0].requirements, "合成要求：相同要求。")
        self.assertFalse({j.source_job_id for j in result.jobs} & set(duplicate_ids))
        self.assertEqual(len(self.details), len(set(self.details)))

    def test_similar_but_different_full_jd_city_or_conditions_are_all_kept(self):
        self.add("same")
        self.add("jd-description", description="合成职责：职责不一样。")
        self.add("jd-requirements", requirements="合成要求：任职要求不一样。")
        self.add("city", cities=["上海"])
        self.add("degree", degree_min="硕士")
        self.add("campus", recruit_type="campus")
        self.add("year", grad_year=2028)
        self.add("deadline", apply_end="2027-01-31")
        result = self.search(limit=20)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs],
                         ["synthetic-source:" + x for x in
                          ("same", "jd-description", "jd-requirements", "city", "degree", "campus", "year", "deadline")])
        self.assertEqual(result.jobs[1].description, "合成职责：职责不一样。")

    def test_deduped_pagination_has_no_gaps_and_duplicates_do_not_take_page_slots(self):
        # 原始顺序：a/b 后各跟一条同内容的副本；c/e 的职责或条件不同。
        self.add("a")
        self.add("a-copy")
        self.add("b")
        self.add("b-copy")
        self.add("c", description="合成职责：另一条不同的职责。")
        self.add("e", degree_min="硕士")
        self.assertEqual(len(self.rows), 6)
        pages = []
        for offset in (0, 1, 2):
            result = self.search(limit=1, offset=offset)
            self.assertEqual(result.status, JobSearchStatus.OK)
            self.assertEqual(len(result.jobs), 1)
            pages.extend(j.source_job_id for j in result.jobs)
        self.assertEqual(pages, ["synthetic-source:" + x for x in ("a", "c", "e")])
        self.assertEqual(self.search(limit=1, offset=3).status, JobSearchStatus.EMPTY)
        self.assertEqual([j.source_job_id for j in self.search(limit=2, offset=2).jobs],
                         ["synthetic-source:e"])
        self.assertEqual(len(self.search(limit=10).jobs), 3)

    def test_truncated_first_page_reads_ahead_and_hop_matches_later_real_records(self):
        # 首窗 a+副本，去重后只够 1 条；截断必须扩大读取、从零重新去重，
        # 找到后续 c/d，使返回 a/c。若错误地保留首窗 selected，会把副本 a-copy
        # 当成一条结果，c/d 都不会返回。
        self.add("a")
        self.add("a-copy")
        self.add("c", description="合成职责：另一条不同的职责。")
        self.add("d", requirements="合成要求：另一份不同的要求。")
        result = self.search(limit=2)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs],
                         ["synthetic-source:a", "synthetic-source:c"])
        self.assertEqual(self.calls, [2, 4])
        self.assertEqual([j.source_job_id for j in self.search(limit=2, offset=2).jobs],
                         ["synthetic-source:d"])
        self.assertEqual(self.search(limit=2, offset=3).status, JobSearchStatus.EMPTY)


if __name__ == "__main__":
    unittest.main()
