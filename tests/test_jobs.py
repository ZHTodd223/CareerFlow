"""P2-02-B 离线单元测试。

下面所有岗位、公司、链接和标识都是明确虚构的合成数据，只用于验证统一模型与
JobProvider 接口。测试不导入真实数据源 SDK、不读取快照、不发送 HTTP 请求。
"""
import unittest
from datetime import date, datetime, timedelta, timezone

from pydantic import ValidationError

from career.jobs import (
    Job,
    JobFreshness,
    JobProvider,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobStatus,
    RecruitType,
)


# 合成样例：模拟 Job Radar 适配器未来可产出的字段完整岗位，不代表真实招聘。
SYNTHETIC_RADAR_JOB = {
    "source": "job_radar",
    "source_job_id": "synthetic-radar-001",
    "title": "合成智能体开发实习生",
    "company": "合成青禾科技有限公司",
    "cities": ["成都", "上海"],
    "recruit_types": ["intern"],
    "recruit_labels": ["intern"],
    "description": "合成职责：维护离线样例服务。",
    "requirements": "合成要求：了解 Python 与单元测试。",
    "degree_min": "本科",
    "grad_year": 2027,
    "published_at": date(2026, 12, 1),
    "deadline": date(2026, 12, 31),
    "observed_at": datetime(2026, 12, 16, 2, 0, tzinfo=timezone.utc),
    "freshness": "recent",
    "status": "listed",
    "source_url": "https://jobs.example.invalid/radar/synthetic-001",
    "detail_url": "https://jobs.example.invalid/radar/synthetic-001",
}

# 合成样例：模拟 OfferDao 一张多岗位卡片的子岗位，所有值均为虚构。
SYNTHETIC_OFFERDAO_CHILD = {
    "source": "offerdao",
    "source_job_id": "synthetic_card_001#0",
    "title": "合成算法实习生（智能体方向）",
    "company": "合成星辰实验室",
    "cities": ["北京", "远程"],
    "recruit_types": ["intern", "campus"],
    "recruit_labels": ["实习", "校招"],
    "description": "合成职责：整理离线测试样例。",
    "requirements": "合成要求：能阅读 Python 代码。",
    "published_at": date(2026, 12, 2),
    "validity_note": "招满即止",
    "status": "unknown",
    "source_url": "https://jobs.example.invalid/original/synthetic-post",
    "detail_url": "https://offerdao.ai/j/synthetic_card_001",
}


class JobModelTests(unittest.TestCase):
    def test_full_job_keeps_all_fields(self):
        job = Job(**SYNTHETIC_RADAR_JOB)
        self.assertEqual(job.identity, "job_radar:synthetic-radar-001")
        self.assertEqual(job.cities, ["成都", "上海"])
        self.assertEqual(job.recruit_types, [RecruitType.INTERN])
        self.assertEqual(job.recruit_labels, ["intern"])
        self.assertEqual(job.description, "合成职责：维护离线样例服务。")
        self.assertEqual(job.requirements, "合成要求：了解 Python 与单元测试。")
        self.assertEqual(job.degree_min, "本科")
        self.assertEqual(job.grad_year, 2027)
        self.assertEqual(job.published_at, date(2026, 12, 1))
        self.assertEqual(job.deadline, date(2026, 12, 31))
        self.assertEqual(
            job.observed_at,
            datetime(2026, 12, 16, 2, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(job.freshness, JobFreshness.RECENT)
        self.assertEqual(job.status, JobStatus.LISTED)
        self.assertEqual(job.source_url, SYNTHETIC_RADAR_JOB["source_url"])
        self.assertEqual(job.detail_url, SYNTHETIC_RADAR_JOB["detail_url"])
        self.assertIsNone(job.apply_url)
        self.assertIsNone(job.validity_note)

    def test_only_identity_title_and_company_are_required(self):
        job = Job(source="job_radar", source_job_id="synthetic-minimal", title="合成岗位", company="合成公司")
        self.assertEqual(job.cities, [])
        self.assertEqual(job.recruit_types, [])
        self.assertEqual(job.recruit_labels, [])
        for field in (
            "description", "requirements", "degree_min", "grad_year",
            "published_at", "deadline", "observed_at", "validity_note",
            "source_url", "detail_url", "apply_url",
        ):
            self.assertIsNone(getattr(job, field), field)
        self.assertEqual(job.freshness, JobFreshness.UNKNOWN)
        self.assertEqual(job.status, JobStatus.UNKNOWN)
        self.assertEqual(job.identity, "job_radar:synthetic-minimal")

    def test_blank_optional_text_is_stored_as_none(self):
        job = Job(
            source="offerdao",
            source_job_id="synthetic-blank",
            title="合成岗位",
            company="合成公司",
            description="   ",
            requirements="",
            source_url=None,
            detail_url="  https://offerdao.ai/j/synthetic-blank  ",
        )
        self.assertIsNone(job.description)
        self.assertIsNone(job.requirements)
        self.assertIsNone(job.source_url)
        self.assertIsNone(job.apply_url)
        self.assertEqual(job.detail_url, "https://offerdao.ai/j/synthetic-blank")

    def test_missing_required_text_or_unknown_field_is_rejected(self):
        base = {"source": "job_radar", "source_job_id": "synthetic-001", "title": "合成岗位", "company": "合成公司"}
        for field in ("source", "source_job_id", "title", "company"):
            with self.subTest(field=field):
                data = dict(base)
                data[field] = "   "
                with self.assertRaises(ValidationError):
                    Job(**data)

        with self.assertRaises(ValidationError):
            Job(**base, salary="合成月薪，不应被随便加入")
        with self.assertRaises(ValidationError):
            Job(**base, is_open=True)
        with self.assertRaises(ValidationError):
            Job(**{**base, "source": "Job Radar"})

    def test_multiple_cities_and_mixed_types_are_kept(self):
        job = Job(
            source="offerdao",
            source_job_id="synthetic-mixed",
            title="合成运营 / 合成开发",
            company="合成公司",
            cities=["北京", "上海", "远程"],
            recruit_types=["intern", "campus"],
            recruit_labels=["实习", "校招", "博士项目"],
        )
        self.assertEqual(job.cities, ["北京", "上海", "远程"])
        self.assertEqual(job.recruit_types, [RecruitType.INTERN, RecruitType.CAMPUS])
        # 原始标签原样保留，包括本模型没有单独归一化的标签。
        self.assertEqual(job.recruit_labels, ["实习", "校招", "博士项目"])

    def test_empty_or_unknown_enum_entries_fail_loudly(self):
        base = {"source": "job_radar", "source_job_id": "synthetic-002", "title": "合成岗位", "company": "合成公司"}
        with self.assertRaises(ValidationError):
            Job(**base, cities=["成都", " "])
        with self.assertRaises(ValidationError):
            Job(**base, recruit_types=["unknown"])
        with self.assertRaises(ValidationError):
            Job(**base, recruit_labels=[" "])
        # 来源没有给招聘类型依据时留空，不默认算实习。
        self.assertEqual(Job(**base).recruit_types, [])

    def test_observed_time_requires_timezone(self):
        base = {"source": "job_radar", "source_job_id": "synthetic-003", "title": "合成岗位", "company": "合成公司"}
        with self.assertRaises(ValidationError):
            Job(**base, observed_at=datetime(2026, 12, 16, 10, 0))
        job = Job(**base, observed_at=datetime(2026, 12, 16, 10, 0, tzinfo=timezone(timedelta(hours=8))))
        self.assertEqual(job.observed_at.utcoffset(), timedelta(hours=8))
        self.assertIsNone(job.published_at)

    def test_job_identity_is_not_company_title_city_or_recruit_type(self):
        base = {"source": "job_radar", "source_job_id": "synthetic-101", "title": "合成实习生", "company": "合成公司", "cities": ["成都"], "recruit_types": ["intern"]}
        first = Job(**base)
        same_attributes_other_id = Job(**{**base, "source_job_id": "synthetic-102"})
        same_id_other_source = Job(**{**base, "source": "offerdao"})
        different_publish_version = Job(**{**base, "published_at": date(2026, 12, 10)})

        self.assertNotEqual(first.identity, same_attributes_other_id.identity)
        self.assertNotEqual(first.identity, same_id_other_source.identity)
        self.assertNotEqual(first, different_publish_version)
        self.assertEqual(first.identity, different_publish_version.identity)
        self.assertEqual(len({first.identity, same_attributes_other_id.identity, same_id_other_source.identity}), 3)

    def test_offerdao_subpositions_have_distinct_identities(self):
        # 同一张合成卡片的两个子岗位共用 posting_id、公司、地点和发布时间，但岗位不同。
        card_id = "synthetic_card_007"
        shared = {
            "source": "offerdao",
            "company": "合成公司",
            "cities": ["北京"],
            "recruit_types": ["intern"],
            "recruit_labels": ["实习"],
            "published_at": date(2026, 12, 3),
            "detail_url": f"https://offerdao.ai/j/{card_id}",
        }
        first = Job(**shared, source_job_id=f"{card_id}#0", title="合成数据实习生")
        second = Job(**shared, source_job_id=f"{card_id}#1", title="合成设计实习生")

        self.assertNotEqual(first.identity, second.identity)
        self.assertEqual(first.identity, "offerdao:synthetic_card_007#0")
        self.assertEqual(second.identity, "offerdao:synthetic_card_007#1")
        self.assertEqual(first.detail_url, second.detail_url)
        # 单岗位卡片不加 # 后缀。
        single = Job(**shared, source_job_id="synthetic_single_001", title="合成单岗位")
        self.assertEqual(single.identity, "offerdao:synthetic_single_001")

    def test_model_can_round_trip_through_dict(self):
        job = Job(**SYNTHETIC_RADAR_JOB)
        restored = Job.model_validate(job.model_dump())
        self.assertEqual(restored, job)
        self.assertEqual(job.model_dump(mode="json")["recruit_types"], ["intern"])
        self.assertEqual(job.model_dump(mode="json")["published_at"], "2026-12-01")


class JobQueryTests(unittest.TestCase):
    def test_empty_query_uses_bounded_defaults(self):
        query = JobQuery()
        self.assertIsNone(query.keyword)
        self.assertEqual(query.cities, [])
        self.assertEqual(query.recruit_types, [])
        self.assertEqual(query.limit, 20)
        self.assertEqual(query.offset, 0)

    def test_keyword_city_and_types_are_normalized(self):
        query = JobQuery(
            keyword="  合成开发  ",
            cities=[" 成都 ", "上海", "成都", "  上海  "],
            recruit_types=["intern", "campus", "intern"],
            limit=100,
            offset=10,
        )
        self.assertEqual(query.keyword, "合成开发")
        self.assertEqual(query.cities, ["成都", "上海"])
        self.assertEqual(query.recruit_types, [RecruitType.INTERN, RecruitType.CAMPUS])
        self.assertEqual(query.limit, 100)
        self.assertEqual(query.offset, 10)

    def test_keyword_rejects_empty_or_excessively_long_text(self):
        for keyword in ("", "   ", "合" * 201):
            with self.subTest(keyword_length=len(keyword)):
                with self.assertRaises(ValidationError):
                    JobQuery(keyword=keyword)
        self.assertEqual(JobQuery(keyword="合" * 200).keyword, "合" * 200)

    def test_city_list_rejects_blank_items_but_accepts_empty_list(self):
        self.assertEqual(JobQuery(cities=[]).cities, [])
        with self.assertRaises(ValidationError):
            JobQuery(cities=["成都", "  "])
        with self.assertRaises(ValidationError):
            JobQuery(cities="成都")

    def test_invalid_recruit_type_and_unknown_query_field_are_rejected(self):
        with self.assertRaises(ValidationError):
            JobQuery(recruit_types=["unknown"])
        # 平台自己的参数或拼写错误不能悄悄穿过统一查询层。
        for extra in ("q", "role", "employment_type", "page", "per_page"):
            with self.subTest(extra=extra):
                with self.assertRaises(ValidationError):
                    JobQuery(**{extra: "合成值"})

    def test_limit_and_offset_boundaries(self):
        self.assertEqual(JobQuery(limit=1, offset=0).limit, 1)
        self.assertEqual(JobQuery(limit=100, offset=999).offset, 999)
        for limit in (0, -1, 101):
            with self.subTest(limit=limit):
                with self.assertRaises(ValidationError):
                    JobQuery(limit=limit)
        for offset in (-1,):
            with self.subTest(offset=offset):
                with self.assertRaises(ValidationError):
                    JobQuery(offset=offset)

    def test_pagination_rejects_boolean_and_non_integer_values(self):
        for value in (True, False):
            with self.subTest(field="limit", value=value):
                with self.assertRaises(ValidationError):
                    JobQuery(limit=value)
            with self.subTest(field="offset", value=value):
                with self.assertRaises(ValidationError):
                    JobQuery(offset=value)
        for kwargs in ({"limit": "二十"}, {"limit": 1.5}, {"offset": 2.5}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValidationError):
                    JobQuery(**kwargs)


class JobSearchResultTests(unittest.TestCase):
    def setUp(self):
        self.jobs = [
            Job(**SYNTHETIC_RADAR_JOB),
            Job(
                source="job_radar",
                source_job_id="synthetic-radar-002",
                title="合成测试实习生",
                company="合成青禾科技有限公司",
            ),
        ]

    def test_ok_result_requires_jobs(self):
        result = JobSearchResult(source="job_radar", status="ok", jobs=self.jobs)
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual(result.jobs, self.jobs)
        self.assertEqual(result.message, "")
        with self.assertRaises(ValidationError):
            JobSearchResult(source="job_radar", status="ok", jobs=[])

    def test_empty_failed_and_unavailable_are_successful_distinct_results(self):
        empty = JobSearchResult(source="job_radar", status="empty")
        failed = JobSearchResult(source="offerdao", status="failed", message="网络异常：离线模拟，未返回任何岗位。")
        unavailable = JobSearchResult(source="offerdao", status="unavailable", message="未配置个人 API Key。")

        self.assertEqual(empty.status, JobSearchStatus.EMPTY)
        self.assertEqual(failed.status, JobSearchStatus.FAILED)
        self.assertEqual(unavailable.status, JobSearchStatus.UNAVAILABLE)
        self.assertEqual(len({empty.status, failed.status, unavailable.status, JobSearchStatus.OK}), 4)
        for result in (empty, failed, unavailable):
            self.assertEqual(result.jobs, [])
        self.assertEqual(empty.message, "")
        self.assertTrue(failed.message)
        self.assertTrue(unavailable.message)
        # 失败和不可用仍可序列化返回，上层不必靠异常文本推断状态。
        self.assertEqual(failed.model_dump()["status"], "failed")
        self.assertEqual(unavailable.model_dump()["status"], "unavailable")

    def test_non_ok_result_cannot_carry_jobs(self):
        for status in ("empty", "failed", "unavailable"):
            with self.subTest(status=status):
                with self.assertRaises(ValidationError):
                    JobSearchResult(source="job_radar", status=status, jobs=self.jobs[:1])

    def test_result_source_must_match_every_job(self):
        with self.assertRaises(ValidationError):
            JobSearchResult(source="offerdao", status="ok", jobs=self.jobs)

    def test_result_rejects_unknown_status_and_extra_fields(self):
        with self.assertRaises(ValidationError):
            JobSearchResult(source="job_radar", status="partial")
        with self.assertRaises(ValidationError):
            JobSearchResult(source="job_radar", status="empty", error="拼错的字段")

    def test_failed_and_unavailable_require_readable_message(self):
        for status in ("failed", "unavailable"):
            for message in ("", "   ", "\n\t"):
                with self.subTest(status=status, message=repr(message)):
                    with self.assertRaises(ValidationError):
                        JobSearchResult(source="job_radar", status=status, message=message)
            with self.subTest(status=status, message="trimmed"):
                result = JobSearchResult(source="job_radar", status=status, message="  请检查本地配置  ")
                self.assertEqual(result.message, "请检查本地配置")
                self.assertEqual(result.jobs, [])
        # empty 是查询成功无结果，不要求错误说明。
        self.assertEqual(JobSearchResult(source="job_radar", status="empty").message, "")


class SyntheticProvider(JobProvider):
    """测试替身：按预先给定的合成结果返回，并记录上层传入的查询。"""

    def __init__(self, result: JobSearchResult):
        self.result = result
        self.queries: list[JobQuery] = []

    def search(self, query: JobQuery) -> JobSearchResult:
        self.queries.append(query)
        return self.result


class JobProviderTests(unittest.TestCase):
    def test_provider_is_a_simple_abstract_interface(self):
        self.assertEqual(JobProvider.__abstractmethods__, frozenset({"search"}))
        with self.assertRaises(TypeError):
            JobProvider()

        class IncompleteProvider(JobProvider):
            pass

        with self.assertRaises(TypeError):
            IncompleteProvider()

    def test_search_accepts_unified_query_and_returns_unified_result(self):
        job = Job(**SYNTHETIC_RADAR_JOB)
        provider = SyntheticProvider(JobSearchResult(source="job_radar", status="ok", jobs=[job]))
        query = JobQuery(keyword="合成开发", cities=["成都"], recruit_types=["intern"], limit=10)

        result = provider.search(query)

        self.assertEqual(provider.queries, [query])
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([item.identity for item in result.jobs], ["job_radar:synthetic-radar-001"])
        self.assertIsInstance(result.jobs[0], Job)

    def test_provider_can_report_all_four_outcomes(self):
        job = Job(**SYNTHETIC_RADAR_JOB)
        cases = [
            (JobSearchResult(source="job_radar", status="ok", jobs=[job]), JobSearchStatus.OK),
            (JobSearchResult(source="job_radar", status="empty"), JobSearchStatus.EMPTY),
            (JobSearchResult(source="job_radar", status="failed", message="合成异常"), JobSearchStatus.FAILED),
            (JobSearchResult(source="job_radar", status="unavailable", message="合成未配置"), JobSearchStatus.UNAVAILABLE),
        ]
        for result, expected in cases:
            with self.subTest(expected=expected):
                provider = SyntheticProvider(result)
                self.assertEqual(provider.search(JobQuery()).status, expected)

    def test_two_sources_share_one_model_and_one_call_flow(self):
        radar_job = Job(**SYNTHETIC_RADAR_JOB)
        offerdao_job = Job(**SYNTHETIC_OFFERDAO_CHILD, apply_url=None)
        providers: list[JobProvider] = [
            SyntheticProvider(JobSearchResult(source="job_radar", status="ok", jobs=[radar_job])),
            SyntheticProvider(JobSearchResult(source="offerdao", status="ok", jobs=[offerdao_job])),
        ]
        query = JobQuery(keyword="合成", cities=["成都", "北京"], recruit_types=["intern"], limit=10)

        results = [provider.search(query) for provider in providers]
        jobs = [job for result in results for job in result.jobs]

        self.assertTrue(all(isinstance(job, Job) for job in jobs))
        self.assertTrue(all(isinstance(result, JobSearchResult) for result in results))
        self.assertEqual([job.source for job in jobs], ["job_radar", "offerdao"])
        self.assertEqual(jobs[0].recruit_types, [RecruitType.INTERN])
        self.assertEqual(
            jobs[1].recruit_types,
            [RecruitType.INTERN, RecruitType.CAMPUS],
        )
        # 两个来源的信息完整度不同，但都能表示；缺的字段留空。
        self.assertEqual(jobs[0].degree_min, "本科")
        self.assertIsNone(jobs[1].degree_min)
        self.assertIsNone(jobs[1].grad_year)
        self.assertIsNone(jobs[1].observed_at)
        self.assertEqual(jobs[1].freshness, JobFreshness.UNKNOWN)
        self.assertEqual(jobs[1].status, JobStatus.UNKNOWN)
        self.assertIsNone(jobs[1].apply_url)
        self.assertEqual(len({job.identity for job in jobs}), 2)


if __name__ == "__main__":
    unittest.main()
