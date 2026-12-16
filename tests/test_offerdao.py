"""P2-02-C2 离线单元测试：所有卡片、公司、职位、Key 和响应均为合成。

不发送 HTTP 请求，不读取真实 .env、OfferDao 预研原始响应或真实岗位文本。
默认 mock httpx.Client；另有 httpx.MockTransport 验证实际客户端请求和异常。
"""
import json
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pydantic import SecretStr

from career.jobs import (
    Job,
    JobFreshness,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobStatus,
    OfferDaoProvider,
    RecruitType,
)
from career.jobs.offerdao import PAGE_LIMIT, card_to_jobs, OfferDaoError
from config import Settings

SYNTHETIC_KEY = "synthetic-offerdao-key-not-a-credential"


def card(card_id="synthetic-card-1", **updates):
    row = {
        "posting_id": card_id,
        "organization": "合成青禾科技有限公司",
        "role": "合成软件实习生",
        "employment_type": ["实习"],
        "location": "成都 / 重庆",
        "description": "合成职责：维护离线合成样例。",
        "requirements": "合成要求：了解 Python 与单元测试。",
        "published_at": "2026-12-01",
        "valid_period": None,
        "source_url": "https://jobs.example.invalid/posts/synthetic-card-1",
        "positions": None,
    }
    row.update(updates)
    return row


def position(title="合成子岗位", types=None, description="合成子岗位职责。", requirements="合成子岗位要求。"):
    return {
        "role": title,
        "employment_type": ["实习"] if types is None else types,
        "description": description,
        "requirements": requirements,
    }


def positions(*items):
    return json.dumps(list(items), ensure_ascii=False)


class FakeResponse:
    def __init__(self, status=200, payload=None, headers=None, *, bad_json=False):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("合成非法 JSON 或原始响应片段不应外泄")
        return self._payload


class FakeClient:
    """模拟 httpx.Client；记录 URL、参数和请求头，不访问网络。"""

    def __init__(self, responder, shared):
        self.responder = responder
        self.shared = shared
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def get(self, url, *, params=None, headers=None, timeout=None):
        call = {"url": url, "params": dict(params or {}), "headers": dict(headers or {}), "timeout": timeout}
        self.shared["calls"].append(call)
        self.shared["closed"] = self.closed
        return self.responder(url, params, headers)


def paged_response(cards, *, total=None, limit=None, offset=0, status=200, headers=None, bad_json=False):
    return FakeResponse(
        status=status,
        payload={
            "items": cards,
            "total": len(cards) if total is None else total,
            "limit": min(PAGE_LIMIT, max(1, len(cards))) if limit is None else limit,
            "offset": offset,
        },
        headers=headers,
        bad_json=bad_json,
    )


class FakeClientMixin:
    def setUp(self):
        self.calls = []
        self.closed = False

    def provider(self, responder, **kwargs):
        def factory(timeout):
            shared = {"calls": self.calls, "closed": self.closed}
            return FakeClient(responder, shared)

        return OfferDaoProvider(api_key=SecretStr(SYNTHETIC_KEY), client_factory=factory, **kwargs)

    def assert_no_key_in_result(self, result):
        dumped = result.model_dump_json()
        self.assertTrue(SYNTHETIC_KEY not in dumped)
        self.assertTrue(SYNTHETIC_KEY not in result.message)


class MappingTests(unittest.TestCase):
    def test_single_position_card_maps_source_fields_without_inference(self):
        source = card(
            "synthetic-single",
            employment_type=["实习", "正式"], location="北京 / 上海 · 杭州、远程",
            published_at="2026-11-30", valid_period="招满即止",
            source_url="https://jobs.example.invalid/single-post",
            description="原文第一行\n原文第二行", requirements="原文要求",
        )
        job = card_to_jobs(source)[0]
        self.assertEqual(job.source, "offerdao")
        self.assertEqual(job.source_job_id, "synthetic-single")
        self.assertEqual(job.identity, "offerdao:synthetic-single")
        self.assertEqual((job.title, job.company), ("合成软件实习生", "合成青禾科技有限公司"))
        self.assertEqual(job.cities, ["北京", "上海", "杭州", "远程"])
        self.assertEqual(job.recruit_labels, ["实习", "正式"])
        self.assertEqual(job.recruit_types, [RecruitType.INTERN, RecruitType.FULL_TIME])
        self.assertEqual(job.description, "原文第一行\n原文第二行")
        self.assertEqual(job.requirements, "原文要求")
        self.assertEqual(job.published_at, date(2026, 11, 30))
        self.assertEqual(job.validity_note, "招满即止")
        self.assertIsNone(job.deadline)
        self.assertIsNone(job.observed_at)
        self.assertEqual(job.freshness, JobFreshness.UNKNOWN)
        self.assertEqual(job.status, JobStatus.UNKNOWN)
        self.assertIsNone(job.degree_min)
        self.assertIsNone(job.grad_year)
        self.assertIsNone(job.apply_url)
        self.assertEqual(job.source_url, "https://jobs.example.invalid/single-post")
        self.assertEqual(job.detail_url, "https://offerdao.ai/j/synthetic-single")

    def test_multi_position_card_uses_each_subpositions_own_data(self):
        source = card(
            "synthetic-multi", role="合成卡片标题", employment_type=["正式", "兼职"],
            description="合成顶层正文", requirements="合成顶层要求",
            positions=positions(
                position("合成 Agent 开发实习生", ["实习"], "子岗甲正文", "子岗甲要求"),
                position("合成算法工程师", ["正式", "校招", "社招"], "", None),
                position("合成研究助理", ["研究助理"], "子岗丙正文", ""),
            ),
        )
        jobs = card_to_jobs(source)
        self.assertEqual([j.source_job_id for j in jobs], ["synthetic-multi#0", "synthetic-multi#1", "synthetic-multi#2"])
        self.assertEqual([j.title for j in jobs], ["合成 Agent 开发实习生", "合成算法工程师", "合成研究助理"])
        self.assertEqual(jobs[0].recruit_labels, ["实习"])
        self.assertEqual(jobs[0].recruit_types, [RecruitType.INTERN])
        self.assertEqual((jobs[0].description, jobs[0].requirements), ("子岗甲正文", "子岗甲要求"))
        self.assertEqual(jobs[1].recruit_labels, ["正式", "校招", "社招"])
        self.assertEqual(jobs[1].recruit_types, [RecruitType.FULL_TIME, RecruitType.CAMPUS, RecruitType.SOCIAL])
        # 子岗位的正文为空，不能借用顶层非空文本。
        self.assertIsNone(jobs[1].description)
        self.assertIsNone(jobs[1].requirements)
        self.assertEqual(jobs[2].recruit_types, [RecruitType.OTHER])
        self.assertEqual(jobs[2].recruit_labels, ["研究助理"])
        self.assertEqual(jobs[2].description, "子岗丙正文")
        self.assertIsNone(jobs[2].requirements)
        for job in jobs:
            self.assertEqual(job.company, "合成青禾科技有限公司")
            self.assertEqual(job.cities, ["成都", "重庆"])
            # 子岗位没有独立日期，统一卡片发布日期仍是可核对的卡片级事实。
            self.assertEqual(job.published_at, date(2026, 12, 1))
            self.assertEqual(job.detail_url, "https://offerdao.ai/j/synthetic-multi")
            self.assertIsNone(job.apply_url)
            self.assertIsNone(job.observed_at)
        self.assertEqual(len({j.identity for j in jobs}), 3)

    def test_card_does_not_inherit_an_intern_label_from_top_level(self):
        source = card(
            "synthetic-top-intern", employment_type=["实习"], positions=positions(
                position("合成开发", ["正式"], "正文甲"),
                position("合成运营", ["实习"], "正文乙"),
            ),
        )
        jobs = card_to_jobs(source)
        self.assertEqual(jobs[0].recruit_types, [RecruitType.FULL_TIME])
        self.assertEqual(jobs[1].recruit_types, [RecruitType.INTERN])
        top_only = card("synthetic-top-only", employment_type=["实习"], positions=positions(
            position("合成开发", ["正式"], "正文甲"),
        ))
        self.assertEqual(card_to_jobs(top_only)[0].recruit_types, [RecruitType.FULL_TIME])

    def test_missing_values_unknown_tags_and_invalid_json_card(self):
        source = card(
            "synthetic-missing", location=None, description=None, requirements="   ",
            published_at=None, valid_period=None, employment_type=["访问", "未知合成标签"],
            role_tags=["Agent"], intro="这不是完整职责", source_url="javascript:alert(1)",
        )
        job = card_to_jobs(source)[0]
        self.assertEqual(job.cities, [])
        self.assertIsNone(job.description)
        self.assertIsNone(job.requirements)
        self.assertIsNone(job.published_at)
        self.assertIsNone(job.validity_note)
        self.assertEqual(job.recruit_types, [RecruitType.OTHER])
        self.assertEqual(job.recruit_labels, ["访问", "未知合成标签"])
        self.assertIsNone(job.source_url)
        self.assertIsNone(job.degree_min)
        self.assertIsNone(job.grad_year)
        self.assertIsNone(job.deadline)
        self.assertIsNone(job.observed_at)
        self.assertEqual(job.detail_url, "https://offerdao.ai/j/synthetic-missing")
        with self.assertRaises(OfferDaoError):
            card_to_jobs(card("bad-positions", positions="{synthetic invalid json"))
        with self.assertRaises(OfferDaoError):
            card_to_jobs(card("bad-position-list", positions=json.dumps({"role": "合成"})))
        with self.assertRaises(OfferDaoError):
            card_to_jobs(card("bad-subtitle", positions=positions(position(""))))
        with self.assertRaises(OfferDaoError):
            card_to_jobs(card("bad-date", published_at="合成非法日期"))
        with self.assertRaises(OfferDaoError):
            card_to_jobs(card("bad-labels", employment_type="实习"))
        no_type = card_to_jobs(card("no-type", employment_type=None))[0]
        self.assertEqual(no_type.recruit_labels, [])
        self.assertEqual(no_type.recruit_types, [])

    def test_location_variants_are_conservative_and_preserve_real_labels(self):
        cases = {
            "北京 / 上海": ["北京", "上海"],
            "北京·上海": ["北京", "上海"],
            "北京、上海、杭州、深圳、/": ["北京", "上海", "杭州", "深圳"],
            "北京 · 上海 · 深圳 · / · 长沙": ["北京", "上海", "深圳", "长沙"],
            "北京（西二旗） · 北京": ["北京"],
            "上海（上交徐汇校区附近）": ["上海"],
            "北京（可远程）": ["北京"],
            "远程 / 北京": ["远程", "北京"],
            "北京/远程": ["北京", "远程"],
            "Remote": ["Remote"],
            "": [],
            None: [],
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                job = card_to_jobs(card(location=raw))[0]
                self.assertEqual(job.cities, expected)

    def test_links_are_http_only_and_detail_uses_posting_id_as_url_encoded(self):
        for value in ("https://jobs.example.invalid/x", "http://jobs.example.invalid/x?y=1",
                      "HTTPS://JOBS.EXAMPLE.INVALID:8443/x#frag"):
            with self.subTest(value=value):
                self.assertEqual(card_to_jobs(card(source_url=value))[0].source_url, value)
        for value in (None, "", "   ", "ftp://jobs.example.invalid/x", "javascript:alert(1)",
                      "data:text/plain,x", "//jobs.example.invalid/x", "https://", "http:///x",
                      "https://jobs.example.invalid/a b", "https://jobs.example.invalid:99999/x",
                      "https://jobs.example.invalid:abc/x", 123, ["https://jobs.example.invalid/x"]):
            with self.subTest(value=value):
                job = card_to_jobs(card(source_url=value))[0]
                self.assertIsNone(job.source_url)
                self.assertIsNone(job.apply_url)
                self.assertEqual(job.detail_url, "https://offerdao.ai/j/synthetic-card-1")
        job = card_to_jobs(card("合成/id?#", contact_link="https://jobs.example.invalid/contact",
                                contact_email="synthetic-contact@example.invalid"))[0]
        self.assertEqual(job.detail_url, "https://offerdao.ai/j/%E5%90%88%E6%88%90%2Fid%3F%23")
        self.assertIsNone(job.apply_url)
        self.assertNotIn("synthetic-contact@example.invalid", job.model_dump_json())


class ProviderOfflineTests(FakeClientMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.query = JobQuery(keyword="合成关键词", recruit_types=["intern"], limit=1)

    def test_request_urls_headers_timeouts_and_local_filters(self):
        def responder(url, params, headers):
            return paged_response([card("synthetic-a", organization="合成甲", location="成都")])

        provider = self.provider(responder, timeout=7.5)
        result = provider.search(JobQuery(
            keyword="合成 关键词", cities=["成都", "重庆"],
            recruit_types=["intern", "campus"], limit=1, offset=0,
        ))
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual(result.source, "offerdao")
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.jobs[0].source_job_id, "synthetic-a")
        self.assertEqual(len(self.calls), 1)
        call = self.calls[0]
        self.assertEqual(call["url"], "https://offerdao.ai/api/v1/postings/search")
        self.assertEqual(call["headers"], {"Authorization": f"Bearer {SYNTHETIC_KEY}", "Accept": "application/json"})
        self.assertNotIn("X-API-Key", call["headers"])
        self.assertEqual(call["timeout"], 7.5)
        # 请求不使用 employment_type 筛选（会漏子岗位）；先按第一个城市关键词查询。
        self.assertEqual(call["params"], {"limit": 30, "sort_by": "published", "order": "desc",
                                         "q": "合成 关键词", "location": "成都", "offset": 0})
        self.assertNotIn("employment_type", call["params"])

    def test_subposition_type_filtering_and_city_filter_prevent_false_positives(self):
        def responder(url, params, headers):
            if params["location"] not in ("成都", "上海"):
                return paged_response([], total=0, limit=30, offset=0)
            return paged_response([card(
                "synthetic-mixed", employment_type=["实习"], location="成都 / 上海",
                positions=positions(
                    position("合成正式岗位", ["正式"], "甲正文"),
                    position("合成实习岗位", ["实习"], "乙正文"),
                ),
            )], total=1, limit=30)

        result = self.provider(responder).search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=5))
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs], ["synthetic-mixed#1"])
        self.assertEqual(result.jobs[0].title, "合成实习岗位")
        self.assertEqual(result.jobs[0].description, "乙正文")
        self.assertEqual(len(self.calls), 1)

        # 正式：命中第一个子岗位；两种类型则全部；不限类型保留两子岗。城市不含成都不命中。
        formal = self.provider(responder).search(JobQuery(cities=["成都"], recruit_types=["full_time"], limit=5))
        self.assertEqual([j.source_job_id for j in formal.jobs], ["synthetic-mixed#0"])
        both = self.provider(responder).search(JobQuery(cities=["上海"], recruit_types=["intern", "full_time"], limit=5))
        self.assertEqual([j.source_job_id for j in both.jobs], ["synthetic-mixed#0", "synthetic-mixed#1"])
        no_type = self.provider(responder).search(JobQuery(cities=["上海"], limit=5))
        self.assertEqual([j.source_job_id for j in no_type.jobs], ["synthetic-mixed#0", "synthetic-mixed#1"])
        unmatched = self.provider(responder).search(JobQuery(cities=["北京"], recruit_types=["intern"], limit=5))
        self.assertEqual(unmatched.status, JobSearchStatus.EMPTY)

    def test_nonzero_offset_expands_multi_position_cards_and_respects_limit(self):
        cards = []
        for i in range(6):
            # 每张卡混合正式和实习；只应把实习子岗纳入本地分页。
            cards.append(card(
                f"synthetic-{i}", employment_type=["正式", "实习"], location="成都",
                positions=positions(
                    position(f"合成正式{i}", ["正式"]),
                    position(f"合成实习{i}", ["实习"]),
                    position(f"合成兼职{i}", ["兼职"]),
                ),
            ))

        def responder(url, params, headers):
            start = params["offset"]
            return paged_response(cards[start:start + params["limit"]], total=len(cards), offset=start)

        all_result = self.provider(responder).search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=10))
        expected = [f"synthetic-{i}#1" for i in range(6)]
        self.assertEqual([j.source_job_id for j in all_result.jobs], expected)
        page1 = self.provider(responder).search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=2, offset=2))
        page2 = self.provider(responder).search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=2, offset=4))
        self.assertEqual([j.source_job_id for j in page1.jobs], expected[2:4])
        self.assertEqual([j.source_job_id for j in page2.jobs], expected[4:6])
        self.assertLessEqual(len(page1.jobs), 2)
        self.assertLessEqual(len(page2.jobs), 2)
        past = self.provider(responder).search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=2, offset=6))
        self.assertEqual(past.status, JobSearchStatus.EMPTY)
        self.assertEqual([j.source_job_id for j in page1.jobs + page2.jobs],
                         expected[2:6])

    def test_multiple_cities_merge_and_deduplicate_cards_across_queries(self):
        city_cards = {
            "成都": [card("synthetic-both", location="成都 / 重庆"),
                     card("synthetic-chengdu", location="成都、上海")],
            "重庆": [card("synthetic-both", location="成都 / 重庆"),
                     card("synthetic-chongqing", location="重庆")],
        }
        each = {"成都": 2, "重庆": 2}

        def responder(url, params, headers):
            city = params.get("location")
            return paged_response(city_cards[city], total=each[city], limit=30, offset=params["offset"])

        result = self.provider(responder).search(JobQuery(cities=["成都", "重庆"], recruit_types=["intern"], limit=10))
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs],
                         ["synthetic-both", "synthetic-chengdu", "synthetic-chongqing"])
        self.assertEqual([c["params"]["location"] for c in self.calls], ["成都", "重庆"])
        self.assertEqual(len({j.identity for j in result.jobs}), 3)
        # limit 足够小的时候，第一个城市已满足，不再请求后面的城市。
        self.calls.clear()
        first_only = self.provider(responder).search(JobQuery(cities=["成都", "重庆"], recruit_types=["intern"], limit=1))
        self.assertEqual(first_only.status, JobSearchStatus.OK)
        self.assertEqual(len(first_only.jobs), 1)
        self.assertEqual([c["params"]["location"] for c in self.calls], ["成都"])
        # 同一通配词跨城市重复不能占据两个分页名额。
        self.calls.clear()
        second_page = self.provider(responder).search(
            JobQuery(cities=["成都", "重庆"], recruit_types=["intern"], limit=2, offset=1))
        self.assertEqual([j.source_job_id for j in second_page.jobs], ["synthetic-chengdu", "synthetic-chongqing"])

    def test_coarse_server_location_matches_are_not_dropped_from_a_later_city_query(self):
        # 官方 location 是子串：备注里的“北京”会让卡片出现在北京候选页中，但本地
        # 可确认地点只有上海；后续上海查询仍须命中同一卡片，不能在第一轮就记为已见。
        noted = card("synthetic-noted-place", location="上海（北京西路附近）")

        def responder(url, params, headers):
            city = params.get("location")
            rows = [noted] if city in ("北京", "上海") else []
            return paged_response(rows, total=len(rows), limit=30)

        result = self.provider(responder).search(JobQuery(
            cities=["北京", "上海"], recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs], ["synthetic-noted-place"])
        self.assertEqual(result.jobs[0].cities, ["上海"])
        self.assertEqual([c["params"]["location"] for c in self.calls], ["北京", "上海"])

    def test_response_limit_controls_page_size_and_stops_when_enough(self):
        cards = [card(f"synthetic-{i}", location="成都") for i in range(12)]

        def responder(url, params, headers):
            start = params["offset"]
            requested = params["limit"]
            shown = min(requested, 4)  # 服务端按自己的上限缩短每页
            return paged_response(cards[start:start + shown], total=len(cards), limit=4, offset=start)

        result = self.provider(responder).search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=6))
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs], [f"synthetic-{i}" for i in range(6)])
        self.assertEqual([c["params"]["offset"] for c in self.calls], [0, 4])
        # 第二个请求仍足够凑出 6 条不完整页后不再请求。
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all(c["params"]["limit"] == 30 for c in self.calls))

    def test_duplicate_pages_and_duplicate_card_ids_do_not_fill_window(self):
        unique = [card("synthetic-a"), card("synthetic-b")]

        def repeated_page(url, params, headers):
            # 全是正式岗位，实习筛选下第一页无有效结果；第二页仍返回同一批卡片。
            rows = [card("synthetic-a", employment_type=["正式"]), card("synthetic-b", employment_type=["正式"])]
            return paged_response(rows, total=6, limit=2, offset=0)

        result = self.provider(repeated_page).search(JobQuery(recruit_types=["intern"], limit=2))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("分页", result.message)
        self.assertTrue(result.message.strip())
        self.assertLessEqual(len(self.calls), 2)

        # 正常翻页中的重复卡片只算一次；不足时继续读后续页面，不放大返回数量。
        pages = [card("synthetic-a"), card("synthetic-a"), card("synthetic-b"), card("synthetic-c")]
        streams = {
            0: (pages[0:2], 4), 2: (pages[2:4], 4),
        }

        def overlapping(url, params, headers):
            rows, total = streams[params["offset"]]
            return paged_response(rows, total=total, limit=2, offset=params["offset"])

        result = self.provider(overlapping).search(JobQuery(recruit_types=["intern"], limit=3))
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual([j.source_job_id for j in result.jobs],
                         ["synthetic-a", "synthetic-b", "synthetic-c"])

    def test_total_change_or_bad_metadata_or_empty_page_fails_not_empty(self):
        variants = [
            lambda params: paged_response([card("synthetic-a")], total=2, limit=2, offset=params["offset"]),
            lambda params: paged_response([], total=2, limit=2, offset=params["offset"]),
            lambda params: paged_response([card("synthetic-a")], total=2, limit=2, offset=params["offset"] + 1),
            lambda params: paged_response([card("synthetic-a")], total=True, limit=2, offset=params["offset"]),
            lambda params: paged_response([card("synthetic-a")], total=2, limit=0, offset=params["offset"]),
            lambda params: paged_response([card("synthetic-a")], total=2, limit=PAGE_LIMIT + 1, offset=params["offset"]),
            lambda params: paged_response([card("synthetic-a")], total=2, limit=2, offset=params["offset"]),
        ]
        for index, responder in enumerate(variants[:-1]):
            with self.subTest(index=index):
                self.calls.clear()
                result = self.provider(responder).search(self.query)
                self.assertEqual(result.status, JobSearchStatus.FAILED)
                self.assertEqual(result.jobs, [])
                self.assertTrue(result.message.strip())
        # 翻页期间 total 从 2 变 3。
        totals = iter([4, 5])

        def changes(url, params, headers):
            total = next(totals)
            offset = params["offset"]
            count = 2 if offset == 0 else 1
            rows = [card(f"synthetic-{offset}-{i}", employment_type=["正式"]) for i in range(count)]
            return paged_response(rows, total=total, limit=params["limit"], offset=offset)

        result = self.provider(changes).search(JobQuery(recruit_types=["intern"], limit=3))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertEqual(result.jobs, [])
        self.assertTrue(result.message.strip())
        # 第二轮 total 从 4 变 5，同时页大小不再满足声明的 limit，必须失败而非停在旧页。
        self.assertEqual(len(self.calls), 2)

    def test_max_request_and_scan_bounds_fail_without_partial_results(self):
        def never_enough(url, params, headers):
            start = params["offset"]
            rows = [card(f"synthetic-{start}-{i}", location="北京") for i in range(30)]
            return paged_response(rows, total=100, limit=30, offset=start)

        request_limited = self.provider(never_enough, max_requests=2, max_scan=200)
        result = request_limited.search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=5))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertEqual(result.jobs, [])
        self.assertIn("2 次请求", result.message)
        self.assertEqual(len(self.calls), 2)  # 不会触发第 3 次请求

        self.calls.clear()
        scan_limited = self.provider(never_enough, max_requests=10, max_scan=2)
        result = scan_limited.search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=5))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("2 条候选", result.message)
        self.assertEqual(len(self.calls), 1)

    def test_confirmed_no_match_is_empty_after_complete_pages(self):
        calls = 0

        def no_match(url, params, headers):
            nonlocal calls
            calls += 1
            return paged_response([card("synthetic-other-type", employment_type=["正式"])], total=1, limit=30)

        result = self.provider(no_match).search(self.query)
        self.assertEqual(result.status, JobSearchStatus.EMPTY)
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.message, "")
        self.assertEqual(calls, 1)
        self.assertEqual(self.calls[0]["params"]["q"], "合成关键词")

    def test_http_auth_rate_limit_server_and_network_errors_are_failed_without_retry(self):
        statuses = [(401, "invalid_api_key", None), (403, "scope_forbidden", None),
                    (429, "rate_limit_exceeded", {"Retry-After": "120", "RateLimit-Reset": "60"}),
                    (500, None, None), (503, None, None)]
        for status, code, headers in statuses:
            with self.subTest(status=status):
                self.calls.clear()
                def responder(url, params, headers, status=status, code=code, response_headers=headers):
                    payload = {"error": code, "hint": "合成错误提示包含原始数据 synthetic-raw-response"}
                    return FakeResponse(status=status, payload=payload, headers=response_headers)

                result = self.provider(responder).search(self.query)
                self.assertEqual(result.status, JobSearchStatus.FAILED)
                self.assertEqual(result.jobs, [])
                self.assertTrue(result.message.strip())
                self.assertEqual(len(self.calls), 1)
                self.assert_no_key_in_result(result)
                self.assertNotIn("synthetic-raw-response", result.message)
                if status == 401:
                    self.assertIn("OFFERDAO_API_KEY", result.message)
                if status == 403:
                    self.assertIn("权限", result.message)
                if status == 429:
                    self.assertIn("429", result.message)
                    self.assertIn("限流", result.message)
                if status >= 500:
                    self.assertIn(str(status), result.message)

    def test_exception_classes_timeouts_connect_and_bad_json_return_failed(self):
        for error, text in ((httpx.ReadTimeout("synthetic"), "超时"), (httpx.ConnectError("synthetic"), "连接失败")):
            with self.subTest(error=type(error).__name__):
                self.calls.clear()
                def raises(url, params, headers):
                    raise error

                result = self.provider(raises).search(self.query)
                self.assertEqual(result.status, JobSearchStatus.FAILED)
                self.assertEqual(result.jobs, [])
                self.assertEqual(len(self.calls), 1)
                self.assertIn(text, result.message)
                self.assertNotIn(SYNTHETIC_KEY, result.message)
                self.assertNotIn("synthetic", result.message.lower())

        for responder in (
            lambda url, params, headers: FakeResponse(status=200, bad_json=True),
            lambda url, params, headers: FakeResponse(status=200, payload=["synthetic not dict"]),
            lambda url, params, headers: FakeResponse(status=200, payload={"items": "not-list", "total": 0, "limit": 30, "offset": 0}),
            lambda url, params, headers: paged_response([card(positions=1)], total=1, limit=30),
            lambda url, params, headers: paged_response([card(published_at="synthetic invalid date")], total=1, limit=30),
        ):
            self.calls.clear()
            result = self.provider(responder).search(self.query)
            self.assertEqual(result.status, JobSearchStatus.FAILED)
            self.assertEqual(result.jobs, [])
            self.assertTrue(result.message.strip())
            self.assert_no_key_in_result(result)
            self.assertEqual(len(self.calls), 1)

    def test_offerdao_offset_too_large_is_reported_failed(self):
        result = self.provider(lambda u, p, h: FakeResponse(
            status=400, payload={"error": "offset_too_large", "hint": "合成原始提示"}, headers={},
        )).search(self.query)
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertIn("offset", result.message)
        self.assertEqual(self.calls[0]["params"]["offset"], 0)  # 本地统一窗口，官方从首批候选开始
        self.assertEqual(len(self.calls), 1)

    def test_http_error_on_later_page_does_not_return_partial_ok(self):
        pages = 0

        def second_fails(url, params, headers):
            nonlocal pages
            pages += 1
            if pages == 1:
                rows = [card("synthetic-a", employment_type=["正式"]), card("synthetic-b", employment_type=["正式"])]
                return paged_response(rows, total=4, limit=2, offset=0)
            return FakeResponse(status=503, payload={"error": "synthetic"})

        result = self.provider(second_fails, max_requests=4).search(
            JobQuery(cities=["成都"], recruit_types=["intern"], limit=5))
        self.assertEqual(result.status, JobSearchStatus.FAILED)
        self.assertEqual(result.jobs, [])
        self.assertEqual(len(self.calls), 2)
        self.assertIn("503", result.message)
        self.assert_no_key_in_result(result)


class ConfigurationAndValidationTests(unittest.TestCase):
    def test_key_absent_returns_unavailable_without_request(self):
        factory_called = False

        def factory(timeout):
            nonlocal factory_called
            factory_called = True
            raise AssertionError("未配置 Key 不应创建客户端或发送请求")

        with patch("config.settings", SimpleNamespace(offerdao_api_key=SecretStr(""))):
            provider = OfferDaoProvider(client_factory=factory)
        result = provider.search(JobQuery(cities=["成都"], recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.UNAVAILABLE)
        self.assertEqual(result.jobs, [])
        self.assertIn("OFFERDAO_API_KEY", result.message)
        self.assertFalse(factory_called)

    def test_key_is_read_from_secret_settings_and_whitespace_is_not_a_key(self):
        with patch("config.settings", SimpleNamespace(offerdao_api_key=SecretStr(f"  {SYNTHETIC_KEY}  "))):
            provider = OfferDaoProvider()
        self.assertNotIn(SYNTHETIC_KEY, repr(provider))
        self.assertNotIn(SYNTHETIC_KEY, str(provider))
        self.assertEqual(provider._api_key.get_secret_value(), SYNTHETIC_KEY)
        with patch("config.settings", SimpleNamespace(offerdao_api_key=SecretStr("   "))):
            self.assertIsNone(OfferDaoProvider()._api_key)

    def test_settings_field_uses_secretstr_and_env_example_is_blank(self):
        field = Settings.model_fields["offerdao_api_key"]
        self.assertIs(field.annotation, SecretStr)
        settings = Settings(_env_file=None, OFFERDAO_API_KEY=SYNTHETIC_KEY)
        self.assertIsInstance(settings.offerdao_api_key, SecretStr)
        self.assertEqual(settings.offerdao_api_key.get_secret_value(), SYNTHETIC_KEY)
        self.assertNotIn(SYNTHETIC_KEY, str(settings))
        self.assertNotIn(SYNTHETIC_KEY, repr(settings))
        from pathlib import Path
        example = Path(".env.example").read_text(encoding="utf-8")
        self.assertIn("OFFERDAO_API_KEY=\n", example)

    def test_query_and_configuration_limits_are_rejected_before_requests(self):
        for kwargs in ({"timeout": 0}, {"timeout": 61}, {"max_requests": 0}, {"max_requests": 13},
                       {"max_requests": True}, {"max_scan": 0}, {"max_scan": 361}, {"max_scan": True}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    OfferDaoProvider(api_key=SYNTHETIC_KEY, **kwargs)

    def test_invalid_query_values_rejected_by_unified_model_before_network(self):
        for kwargs in ({"limit": 0}, {"limit": 101}, {"limit": True}, {"offset": -1}, {"offset": True},
                       {"cities": [""]}, {"recruit_types": ["synthetic_unknown"]}, {"keyword": ""}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    JobQuery(**kwargs)

    def test_returned_result_has_unified_contract_and_does_not_leak_key(self):
        def responder(url, params, headers):
            return paged_response([card()])

        def factory(timeout):
            shared = {"calls": [], "closed": False}
            return FakeClient(responder, shared)

        result = OfferDaoProvider(api_key=SecretStr(SYNTHETIC_KEY), client_factory=factory).search(
            JobQuery(keyword="合成关键词", recruit_types=["intern"], limit=1))
        self.assertIsInstance(result, JobSearchResult)
        self.assertIsInstance(result.jobs[0], Job)
        self.assertEqual(result.jobs[0].source, "offerdao")
        self.assertNotIn(SYNTHETIC_KEY, result.model_dump_json())


class ActualHttpxMockTransportTests(unittest.TestCase):
    """使用真实 httpx.Client 编码参数与请求头，仅用 MockTransport 拦截传输。"""

    def test_real_http_client_sends_encoded_query_and_parses_success(self):
        captured = []

        def handler(request: httpx.Request):
            captured.append(request)
            return httpx.Response(200, json={"items": [card()], "total": 1, "limit": 30, "offset": 0})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        result = OfferDaoProvider(api_key=SecretStr(SYNTHETIC_KEY), client_factory=lambda timeout: client).search(
            JobQuery(keyword="合成 后端", cities=["成都"], recruit_types=["intern"], limit=1))
        self.assertEqual(result.status, JobSearchStatus.OK)
        self.assertEqual(len(captured), 1)
        request = captured[0]
        self.assertEqual(request.method, "GET")
        self.assertEqual(str(request.url).split("?")[0], "https://offerdao.ai/api/v1/postings/search")
        self.assertEqual(request.url.params["q"], "合成 后端")
        self.assertEqual(request.url.params["location"], "成都")
        self.assertEqual(request.url.params["limit"], "30")
        self.assertEqual(request.headers["authorization"], f"Bearer {SYNTHETIC_KEY}")
        self.assertEqual(request.headers["accept"], "application/json")
        self.assertTrue(client.is_closed)

    def test_real_httpx_timeout_and_connect_error_are_reported_without_leaking(self):
        for exc in (httpx.ReadTimeout("合成超时细节"), httpx.ConnectError("合成连接细节")):
            with self.subTest(error=type(exc).__name__):
                requests = []

                def handler(request):
                    requests.append(request)
                    raise exc

                client = httpx.Client(transport=httpx.MockTransport(handler))
                provider = OfferDaoProvider(api_key=SecretStr(SYNTHETIC_KEY), client_factory=lambda t: client)
                result = provider.search(JobQuery(recruit_types=["intern"], limit=1))
                self.assertEqual(result.status, JobSearchStatus.FAILED)
                self.assertEqual(result.jobs, [])
                self.assertEqual(len(requests), 1)
                self.assertNotIn(SYNTHETIC_KEY, result.message)
                self.assertNotIn("合成超时细节", result.message)
                self.assertNotIn("合成连接细节", result.message)
                self.assertTrue(client.is_closed)


if __name__ == "__main__":
    unittest.main()
