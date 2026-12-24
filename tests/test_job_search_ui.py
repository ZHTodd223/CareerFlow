"""P2-02-D 页面回归：Streamlit AppTest 驱动真实页面脚本，仅使用合成数据。"""
import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from career.jobs import (
    Job,
    JobFreshness,
    JobProvider,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobService,
    JobStatus,
    RecruitType,
)
from career.jobs.snapshot_update import SnapshotStatus, UpdateResult
from career.pages.job_search import SubmittedJobSearch, parse_cities

PAGE_SCRIPT = (
    "import streamlit as st\n"
    "from career.pages.job_search import render_job_search_page\n"
    "render_job_search_page()\n"
)


def job(source, job_id, **updates):
    fields = {
        "source": source,
        "source_job_id": job_id,
        "title": f"合成 {source} 开发实习生",
        "company": "合成青禾科技有限公司",
        "cities": ["成都", "上海"],
        "recruit_types": [RecruitType.INTERN],
        "recruit_labels": ["intern" if source == "job_radar" else "实习"],
        "description": "合成职责原文：维护离线页面测试，不调用真实接口。",
        "requirements": "合成任职要求原文：理解 Python，能够阅读测试。",
        "published_at": None,
        "deadline": None,
        "validity_note": None,
        "source_url": None,
        "detail_url": None,
        "apply_url": None,
    }
    fields.update(updates)
    return Job(**fields)


def radar_job(job_id="synthetic-radar-1", **updates):
    fields = {
        "title": "合成雷达后端实习生",
        "degree_min": "本科",
        "published_at": "2026-12-01",
        "deadline": "2026-12-31",
        "observed_at": "2026-12-15T01:02:03+00:00",
        "freshness": JobFreshness.RECENT,
        "status": JobStatus.LISTED,
        "source_url": "https://jobs.example.invalid/radar/source",
        "detail_url": None,
        "apply_url": None,
    }
    fields.update(updates)
    return job("job_radar", job_id, **fields)


def offer_job(job_id="synthetic-card#0", **updates):
    fields = {
        "title": "合成 OfferDao 智能体实习生",
        "detail_url": "https://offerdao.ai/j/synthetic-card",
        "source_url": "https://jobs.example.invalid/offerdao/source",
        "freshness": JobFreshness.UNKNOWN,
        "status": JobStatus.UNKNOWN,
        "recruit_labels": ["正式", "实习"],
        "recruit_types": [RecruitType.FULL_TIME, RecruitType.INTERN],
        "published_at": "2026-12-02",
        "validity_note": "招满即止",
    }
    fields.update(updates)
    return job("offerdao", job_id, **fields)


def button(at, label):
    matches = [item for item in at.button if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一按钮 {label!r}，实际为 {[b.label for b in at.button]}")
    return matches[0]


def multiselect(at, label):
    matches = [item for item in at.multiselect if item.label == label]
    if len(matches) != 1:
        raise AssertionError(f"未找到唯一多选框 {label!r}")
    return matches[0]


def texts(at):
    parts = []
    for attr in ("caption", "markdown", "text", "info", "warning", "error", "success", "header", "subheader"):
        values = getattr(at, attr, [])
        for item in values:
            parts.append(str(getattr(item, "value", "")))
    return "\n".join(parts)


class FakeSearchSource(JobProvider):
    def __init__(self, source):
        self.source = source
        self.calls = []
        self.fail = None
        self.on_search = None

    def page(self, query):
        return [radar_job()] if self.source == "job_radar" else [offer_job()]

    def search(self, query):
        self.calls.append(query)
        if self.on_search is not None:
            self.on_search(query)
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail is not None:
            return self.fail
        jobs = self.page(query)
        if not jobs:
            return JobSearchResult(source=self.source, status=JobSearchStatus.EMPTY)
        return JobSearchResult(source=self.source, status=JobSearchStatus.OK, jobs=jobs)


class PagedRadarSource(FakeSearchSource):
    def __init__(self):
        super().__init__("job_radar")
        self.all_jobs = [radar_job(f"synthetic-radar-{i}", title=f"合成雷达岗位{i}") for i in range(5)]

    def page(self, query):
        return self.all_jobs[query.offset:query.offset + query.limit]


class PagedOfferSource(FakeSearchSource):
    def __init__(self):
        super().__init__("offerdao")
        self.all_jobs = [offer_job(f"synthetic-offer-{i}", title=f"合成 OfferDao 岗位{i}") for i in range(5)]

    def page(self, query):
        return self.all_jobs[query.offset:query.offset + query.limit]


class JobSearchPageTests(unittest.TestCase):
    def status(self, **updates):
        fields = {
            "home": "synthetic-home",
            "available": True,
            "active_version": "a" * 32,
            "data_as_of": "2026-12-15T10:00:00Z",
            "message": "活动快照可读。",
            "last_run": None,
        }
        fields.update(updates)
        return SnapshotStatus(**fields)

    def last_run(self, outcome, message="合成更新结果"):
        return UpdateResult(
            outcome, message, "2026-12-16T00:00:00Z", "2026-12-16T00:00:05Z",
            "a" * 32, "2026-12-15T10:00:00Z", "b" * 32, "c" * 20,
        )

    def rendered_status(self, status):
        # 与 read_state 返回的本地 JSON last_run 形状一致（而非 dataclass）。
        return {
            "outcome": status.outcome, "message": status.message,
            "started_at": status.started_at, "finished_at": status.finished_at,
            "active_version": status.active_version, "data_as_of": status.data_as_of,
            "previous_version": status.previous_version, "remote_version": status.remote_version,
        }

    def setUp(self):
        self.radar = PagedRadarSource()
        self.offer = PagedOfferSource()
        patcher = patch(
            "career.pages.job_search.JobService",
            side_effect=lambda: JobService({"job_radar": self.radar, "offerdao": self.offer}),
        )
        self.patcher = patcher.start()
        self.addCleanup(patcher.stop)
        # 既有 D 页面回归不依赖机器上的 .env / JOBRADAR_HOME 或真实快照。
        status_patch = patch(
            "career.pages.job_search.read_snapshot_status",
            return_value=self.status(),
        )
        self.status_reader = status_patch.start()
        self.addCleanup(status_patch.stop)
        self.at = AppTest.from_string(PAGE_SCRIPT).run(timeout=20)
        self.assertEqual(list(self.at.exception), [])

    def submit(self, *, keyword="", cities="", types=None, sources=None, limit=2, expect_error=False):
        self.at.text_input[0].set_value(keyword)
        self.at.text_input[1].set_value(cities)
        if types is not None:
            multiselect(self.at, "招聘类型").set_value(types)
        if sources is not None:
            multiselect(self.at, "数据源").set_value(sources)
        self.at.number_input[0].set_value(limit)
        button(self.at, "搜索").click().run()
        self.assertEqual(list(self.at.exception), [])
        if not expect_error:
            self.assertEqual(list(self.at.error), [])

    def rerun(self):
        self.at.run()
        self.assertEqual(list(self.at.exception), [])

    def test_initial_page_has_search_form_defaults_and_no_source_calls(self):
        text = texts(self.at)
        self.assertIn("岗位搜索", text)
        self.assertEqual(self.at.text_input[0].label, "岗位关键词")
        self.assertEqual(self.at.text_input[1].label, "城市")
        self.assertEqual(self.at.text_input[0].value, "")
        self.assertEqual(self.at.text_input[1].value, "")
        self.assertEqual(multiselect(self.at, "招聘类型").value, ["intern"])
        self.assertEqual(multiselect(self.at, "数据源").value, ["job_radar", "offerdao"])
        self.assertEqual(self.at.number_input[0].value, 20)
        self.assertIn("每源 20 条时合计最多 40 条", text)
        self.assertEqual(self.radar.calls, [])
        self.assertEqual(self.offer.calls, [])
        self.assertEqual(self.at.session_state["job_search_state"], None)

    def test_submit_searches_both_sources_once_then_rerun_and_expander_do_not_repeat(self):
        self.submit(keyword="AI Agent", cities="成都、重庆", limit=2)
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)
        for source in (self.radar, self.offer):
            query = source.calls[0]
            self.assertEqual(query.keyword, "AI Agent")
            self.assertEqual(query.cities, ["成都", "重庆"])
            self.assertEqual(query.recruit_types, [RecruitType.INTERN])
            self.assertEqual(query.limit, 2)
            self.assertEqual(query.offset, 0)
        text = texts(self.at)
        self.assertIn("合成雷达岗位0", text)
        self.assertIn("合成 OfferDao 岗位0", text)
        self.assertIn(":blue-badge[Job Radar]", text)
        self.assertIn(":green-badge[OfferDao]", text)
        # 普通 rerun 不重查；结果、来源和每源/合计数量提示保留。
        self.rerun()
        self.rerun()
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)
        self.assertIn("当前页合计最多 4 条；当前显示 4 条", texts(self.at))
        # 展开职责/要求只是读取已保存的 Job。
        expanders = [x for x in self.at.expander if x.label == "查看完整职责与任职要求"]
        self.assertEqual(len(expanders), 4)
        expanders[0].run()
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)
        self.assertIn("合成职责原文", texts(self.at))
        self.assertIn("合成任职要求原文", texts(self.at))

    def test_edit_unsubmitted_fields_keeps_old_results_and_does_not_query_until_submit(self):
        self.submit(keyword="旧查询", cities="成都", limit=2)
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)
        self.at.text_input[0].set_value("尚未提交的新关键词").run()
        self.at.text_input[1].set_value("北京、上海").run()
        multiselect(self.at, "招聘类型").set_value(["campus"]).run()
        multiselect(self.at, "数据源").set_value(["job_radar"]).run()
        self.at.number_input[0].set_value(3).run()
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)
        text = texts(self.at)
        self.assertIn("已提交条件：关键词 「旧查询」", text)
        self.assertIn("合成雷达岗位0", text)
        self.assertEqual(self.at.session_state["job_search_state"].query.keyword, "旧查询")
        self.assertEqual(self.at.session_state["job_search_state"].sources, ("job_radar", "offerdao"))

    def test_resubmit_refreshes_both_sources_and_resets_offset(self):
        self.submit(keyword="第一次", limit=2)
        close_button = [b for b in self.at.button if b.label == "下一页"][0]
        close_button.click().run()
        self.assertEqual(self.at.session_state["job_search_state"].offsets["job_radar"], 2)
        radar_calls_before = len(self.radar.calls)
        offer_calls_before = len(self.offer.calls)
        # 重新提交同条件也应重新查询，并回到首页。
        self.submit(keyword="第一次", limit=2)
        self.assertEqual(len(self.radar.calls), radar_calls_before + 1)
        self.assertEqual(len(self.offer.calls), offer_calls_before + 1)
        self.assertEqual(self.at.session_state["job_search_state"].offsets, {"job_radar": 0, "offerdao": 0})

    def test_multi_city_limit_and_type_conversion(self):
        self.submit(keyword="", cities="成都、 重庆，成都;上海\n北京", types=[], sources=["job_radar"], limit=3)
        self.assertEqual(len(self.offer.calls), 0)
        self.assertEqual(len(self.radar.calls), 1)
        query = self.radar.calls[0]
        self.assertEqual(query.keyword, None)
        self.assertEqual(query.cities, ["成都", "重庆", "上海", "北京"])
        self.assertEqual(query.recruit_types, [])
        self.assertEqual(query.limit, 3)
        self.assertEqual(parse_cities(""), [])
        text = texts(self.at)
        self.assertIn("每源最多 3 条", text)
        self.assertIn("已提交条件：关键词 不限", text)

    def test_query_text_is_escaped_in_submitted_summary(self):
        self.submit(keyword="**加粗** [链接](https://bad.invalid)", cities="**成都**、[上海]", limit=2)
        self.assertIn(r"已提交条件：关键词 「\*\*加粗\*\* \[链接\]\(https://bad\.invalid\)」", texts(self.at))
        self.assertIn(r"城市：\*\*成都\*\*、\[上海\]", texts(self.at))

    def test_source_city_labels_are_escaped_in_job_cards(self):
        self.radar.all_jobs = [radar_job(cities=["**合成城市**", "[链接](https://bad.invalid)"])]
        self.offer.all_jobs = []
        self.submit(keyword="AI Agent", limit=1)
        self.assertTrue(any(
            r"城市：\*\*合成城市\*\*、\[链接\]\(https://bad\.invalid\)" in str(getattr(m, "value", ""))
            for m in self.at.markdown
        ) or r"城市：\*\*合成城市\*\*、\[链接\]\(https://bad\.invalid\)" in texts(self.at))

    def test_no_selected_source_shows_error_without_calling_any_source(self):
        self.submit(sources=[], expect_error=True)
        self.assertEqual(len(self.radar.calls), 0)
        self.assertEqual(len(self.offer.calls), 0)
        self.assertIn("请至少选择一个数据源", " ".join(x.value for x in self.at.error))
        self.assertIsNone(self.at.session_state["job_search_state"])

    def test_single_source_offerdao_can_run_alone(self):
        self.submit(keyword="AI Agent", sources=["offerdao"], limit=2)
        self.assertEqual(self.radar.calls, [])
        self.assertEqual(len(self.offer.calls), 1)
        text = texts(self.at)
        self.assertIn("合成 OfferDao 岗位0", text)
        self.assertNotIn("合成雷达岗位0", text)
        self.assertIn(":green-badge[OfferDao]", text)

    def test_offerdao_unconfigured_does_not_hide_jobradar_result(self):
        self.offer.fail = JobSearchResult(
            source="offerdao", status=JobSearchStatus.UNAVAILABLE,
            message="合成：OfferDao 尚未配置 OFFERDAO_API_KEY，未发送请求。",
        )
        self.submit(keyword="AI Agent", limit=2)
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)
        text = texts(self.at)
        self.assertIn("合成雷达岗位0", text)
        self.assertIn("OfferDao 尚未配置", " ".join(x.value for x in self.at.warning))
        self.assertNotIn("合成 OfferDao 岗位0", text)

    def test_provider_exception_isolated_and_reported_in_offerdao_panel(self):
        self.offer.fail = RuntimeError("synthetic secret not for result")
        self.submit(keyword="AI Agent", limit=2, expect_error=True)
        text = texts(self.at)
        self.assertIn("合成雷达岗位0", text)
        self.assertIn("RuntimeError", " ".join(x.value for x in self.at.error))
        self.assertNotIn("synthetic secret not for result", text)
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)

    def test_both_empty_shows_independent_empty_statuses_no_error(self):
        self.radar.fail = JobSearchResult(source="job_radar", status="empty")
        self.offer.fail = JobSearchResult(source="offerdao", status="empty")
        self.submit(keyword="不存在", limit=2)
        text = texts(self.at)
        self.assertEqual(text.count("无匹配岗位（empty）"), 2)
        self.assertIn("该来源没有返回匹配岗位", text)
        self.assertEqual(list(self.at.error), [])

    def test_independent_next_previous_only_calls_one_source_and_keeps_other_page(self):
        self.submit(keyword="AI Agent", limit=2)
        # 双源各在第 0 页；只点击 Job Radar 下一页。
        next_buttons = [b for b in self.at.button if b.label == "下一页"]
        self.assertEqual(len(next_buttons), 2)
        next_buttons[0].click().run()
        self.assertEqual(len(self.radar.calls), 2)
        self.assertEqual(len(self.offer.calls), 1)
        self.assertEqual(self.radar.calls[1].offset, 2)
        self.assertEqual(self.offer.calls[0].offset, 0)
        state = self.at.session_state["job_search_state"]
        self.assertEqual(state.offsets, {"job_radar": 2, "offerdao": 0})
        text = texts(self.at)
        self.assertIn("合成雷达岗位2", text)
        self.assertIn("合成 OfferDao 岗位0", text)
        # 点击 OfferDao 下一页只读 OfferDao，不重复读 Job Radar 的第 2 页。
        next_buttons = [b for b in self.at.button if b.label == "下一页"]
        self.assertEqual(len(next_buttons), 2)
        next_buttons[1].click().run()
        self.assertEqual(len(self.radar.calls), 2)
        self.assertEqual(len(self.offer.calls), 2)
        self.assertEqual(self.offer.calls[1].offset, 2)
        text = texts(self.at)
        self.assertIn("合成雷达岗位2", text)
        self.assertIn("合成 OfferDao 岗位2", text)
        # 上一页只重新读取该来源，offset 归零。
        previous_buttons = [b for b in self.at.button if b.label == "上一页"]
        self.assertEqual(len(previous_buttons), 2)
        previous_buttons[0].click().run()
        self.assertEqual(len(self.radar.calls), 3)
        self.assertEqual(len(self.offer.calls), 2)
        self.assertEqual(self.at.session_state["job_search_state"].offsets, {"job_radar": 0, "offerdao": 2})

    def test_page_that_reaches_end_has_no_next_and_empty_next_page_keeps_previous(self):
        self.radar.all_jobs = [radar_job("synthetic-radar-0")]
        self.submit(keyword="AI Agent", limit=2)
        next_buttons = [b for b in self.at.button if b.label == "下一页"]
        self.assertEqual(len(next_buttons), 1)  # 仅 OfferDao 还有下一页
        # 模拟已到末页后的翻页动作：OfferDao 下一页为空，Job Radar 结果仍保留。
        self.offer.all_jobs = []
        next_buttons[0].click().run()
        text = texts(self.at)
        self.assertIn("合成雷达后端实习生", text)
        self.assertIn("无匹配岗位（empty）", text)
        self.assertEqual(self.at.session_state["job_search_state"].offsets["offerdao"], 2)

    def test_failed_next_page_preserves_old_results_and_shows_error(self):
        self.submit(keyword="AI Agent", limit=2)
        # 先成功翻到第二页，再模拟下一页请求失败。旧页必须保留，offset 不能前移。
        next_buttons = [b for b in self.at.button if b.label == "下一页"]
        next_buttons[0].click().run()
        self.assertEqual(self.at.session_state["job_search_state"].offsets["job_radar"], 2)
        self.assertIn("合成雷达岗位2", texts(self.at))
        self.radar.fail = JobSearchResult(source="job_radar", status="failed", message="合成：下一页请求失败")
        next_buttons = [b for b in self.at.button if b.label == "下一页"]
        next_buttons[0].click().run()
        text = texts(self.at)
        self.assertIn("合成雷达岗位2", text)  # 旧页保留
        self.assertNotIn("合成雷达岗位4", text)
        self.assertIn("合成：下一页请求失败", " ".join(x.value for x in self.at.error))
        # OfferDao 未受影响，仍在第 0 页。
        self.assertEqual(len(self.offer.calls), 1)
        self.assertIn("合成 OfferDao 岗位0", text)
        self.assertEqual(self.at.session_state["job_search_state"].offsets["job_radar"], 2)
        self.assertEqual(len(self.radar.calls), 3)
        # 失败的后移位置不替换当前已有页；用户仍能返回上一页。
        previous_buttons = [b for b in self.at.button if b.label == "上一页"]
        self.assertEqual(len(previous_buttons), 1)
        # 上一页按钮同样需要来源请求；仍处于失败状态时旧页和 offset 必须保留。
        previous_buttons[0].click().run()
        self.assertEqual(self.at.session_state["job_search_state"].offsets["job_radar"], 2)
        self.assertIn("合成雷达岗位2", texts(self.at))
        # 来源恢复后，再点上一页应成功回到 offset=0。
        self.radar.fail = None
        self.radar.all_jobs = [radar_job(f"synthetic-radar-{i}", title=f"合成雷达岗位{i}") for i in range(5)]
        previous_buttons = [b for b in self.at.button if b.label == "上一页"]
        previous_buttons[0].click().run()
        self.assertEqual(self.at.session_state["job_search_state"].offsets["job_radar"], 0)
        self.assertIn("合成雷达岗位0", texts(self.at))

    def test_unknown_fields_links_and_safe_raw_text_rendering(self):
        self.radar.fail = None
        self.offer.fail = None
        self.radar.all_jobs = [radar_job(
            cities=[], recruit_types=[], recruit_labels=[],
            description=None, requirements=None, degree_min=None, grad_year=None,
            published_at=None, deadline=None, observed_at=None,
            freshness=JobFreshness.UNKNOWN, status=JobStatus.UNKNOWN,
            source_url="javascript:alert(1)", detail_url="https://", apply_url=None,
            title="合成 **加粗** [链接](https://bad.invalid) <脚本>",
        )]
        self.offer.all_jobs = [offer_job()]
        self.submit(keyword="AI <b>", limit=2)
        text = texts(self.at)
        self.assertIn("发布日期：未提供 ｜ 截止日期：未注明", text)
        self.assertIn("来源链接：未提供", text)
        self.assertIn("平台详情：未提供", text)
        self.assertIn("投递入口：未确认", text)
        self.assertIn("时效未知", text)
        self.assertIn("状态未知", text)
        self.assertIn("来源未提供岗位职责正文", text)
        self.assertIn("来源未提供任职要求正文", text)
        self.assertIn("薪资：未提供", text)
        self.assertIn("来源有效期说明：招满即止", text)
        self.assertIn("截止日期：未注明", text)
        # 原始标题的 Markdown 语法被转义为普通字符，不能成为可点击链接或粗体指令。
        self.assertTrue(any(r"\*\*加粗\*\*" in str(getattr(m, "value", "")) for m in self.at.markdown))
        self.assertTrue(any(r"\[链接\]" in str(getattr(m, "value", "")) for m in self.at.markdown))
        # 只有两个合法 HTTP(S) 按钮（OfferDao 的来源与平台详情），非法地址不产生链接按钮。
        links = {x.test_url if hasattr(x, "test_url") else getattr(x, "proto", None).url for x in self.at.get("link_button")}
        self.assertIn("https://offerdao.ai/j/synthetic-card", links)
        self.assertIn("https://jobs.example.invalid/offerdao/source", links)
        self.assertNotIn("javascript:alert(1)", links)
        self.assertNotIn("https://", links)

    def test_known_links_and_dates_display_clearly(self):
        self.submit(keyword="AI Agent", limit=2)
        text = texts(self.at)
        self.assertIn("发布日期：2026-12-01 ｜ 截止日期：2026-12-31", text)
        self.assertIn("发布日期：2026-12-02 ｜ 截止日期：未注明", text)
        self.assertIn("最低学历：本科", text)
        self.assertIn("最低学历：未提供", text)
        self.assertIn("原始标签：正式 / 实习", text)
        self.assertIn("近期观测（recent）", text)
        self.assertIn("来源未标关闭或过期（listed）", text)
        self.assertIn("时效：时效未知", text)
        links = [getattr(x, "proto", None).url for x in self.at.get("link_button")]
        self.assertIn("https://jobs.example.invalid/radar/source", links)
        self.assertIn("https://jobs.example.invalid/offerdao/source", links)
        self.assertIn("https://offerdao.ai/j/synthetic-card", links)
        self.assertNotIn("投递入口", " ".join(links))

    def test_apply_link_is_only_rendered_when_explicitly_provided(self):
        self.radar.all_jobs = [radar_job(apply_url="https://jobs.example.invalid/radar/apply")]
        self.submit(keyword="AI Agent", limit=1)
        links = [getattr(x, "proto", None).url for x in self.at.get("link_button")]
        self.assertIn("https://jobs.example.invalid/radar/apply", links)
        self.assertIn("投递入口", [x.label for x in self.at.get("link_button")])
        # OfferDao 测试卡没有 apply_url；不出现其投递链接，只显示未确认提示。
        self.assertNotIn("https://offerdao.ai/j/synthetic-card/apply", links)

    def test_request_factory_failure_shows_readable_error_not_raw_exception(self):
        self.submit(keyword="旧查询", limit=2)
        with patch("career.pages.job_search.JobService", side_effect=RuntimeError("synthetic factory detail")):
            self.at.text_input[0].set_value("新查询")
            self.at.number_input[0].set_value(2)
            button(self.at, "搜索").click().run()
        self.assertEqual(list(self.at.exception), [])
        text = " ".join(x.value for x in self.at.error)
        self.assertIn("无法初始化岗位搜索服务", text)
        self.assertNotIn("synthetic factory detail", text)
        # 此前已保存结果不因初始化失败被清空；但页面无法继续查询，不能伪装成有效刷新。
        self.assertIsNotNone(self.at.session_state["job_search_state"])

    def test_session_state_survives_widget_interaction_and_no_results_without_submit(self):
        self.submit(keyword="会话查询", limit=1)
        state = self.at.session_state["job_search_state"]
        self.assertEqual(state.query.keyword, "会话查询")
        self.assertEqual(state.sources, ("job_radar", "offerdao"))
        self.assertEqual(len(state.results["job_radar"].jobs), 1)
        self.assertEqual(len(state.results["offerdao"].jobs), 1)
        # 调整数字输入但不提交，保留已提交条件和上一结果。
        self.at.number_input[0].set_value(5).run()
        self.assertEqual(self.at.session_state["job_search_state"].query.limit, 1)
        self.assertEqual(len(self.radar.calls), 1)
        self.assertEqual(len(self.offer.calls), 1)

    def test_status_area_shows_data_as_of_and_success_without_calling_sources(self):
        run = self.rendered_status(self.last_run("success", "快照完整性已校验并激活。"))
        self.status_reader.return_value = self.status(
            active_version="d" * 32, data_as_of="2026-12-15T12:34:56Z", last_run=run,
        )
        self.rerun()
        text = texts(self.at)
        self.assertIn("Job Radar 本地快照", text)
        self.assertIn("数据截至（UTC）：2026-12-15T12:34:56Z", text)
        self.assertIn("活动版本：" + "d" * 32, text)
        self.assertIn("最近更新：更新成功（success）", text)
        self.assertIn("结束于 2026-12-16T00:00:05Z UTC", text)
        self.assertIn("快照完整性已校验并激活。", text)
        self.assertIn("页面只读取本地快照与更新记录，不检查远端、不下载", text)
        self.assertEqual(self.radar.calls, [])
        self.assertEqual(self.offer.calls, [])
        # 页面说明中允许提“Job Radar 本地快照”；状态区域标题唯一。
        self.assertEqual(text.count("### Job Radar 本地快照"), 1)
        self.assertGreaterEqual(self.status_reader.call_count, 2)

    def test_status_area_renders_no_update_and_no_record_states(self):
        run = self.rendered_status(self.last_run("no_update", "远端摘要与活动快照一致。"))
        self.status_reader.return_value = self.status(last_run=run)
        self.rerun()
        text = texts(self.at)
        self.assertIn("最近更新：无需更新（no_update）", text)
        self.assertIn("远端摘要与活动快照一致。", text)
        self.assertEqual(list(self.at.warning), [])
        self.status_reader.return_value = self.status(last_run=None)
        self.rerun()
        self.assertIn("最近更新：暂无记录", texts(self.at))
        self.assertIn("定时更新由独立进程执行", texts(self.at))

    def test_status_area_failure_is_readable_and_keeps_search_and_old_snapshot_status(self):
        run = self.rendered_status(self.last_run("failed", "下载失败（TimeoutError）；保留原活动快照。"))
        self.status_reader.return_value = self.status(last_run=run)
        self.rerun()
        warnings = " ".join(x.value for x in self.at.warning)
        self.assertIn("最近更新：更新失败（failed）", warnings)
        self.assertIn("下载失败（TimeoutError）；保留原活动快照。", warnings)
        self.assertIn("数据截至（UTC）：2026-12-15T10:00:00Z", texts(self.at))
        self.assertEqual(list(self.at.error), [])
        self.submit(keyword="仍可搜索", limit=1)
        self.assertEqual(len(self.radar.calls), 1)
        self.assertIn("合成雷达岗位0", texts(self.at))

    def test_status_area_shows_unavailable_snapshot_without_using_search_as_recovery(self):
        for run, expected in (
            (None, "最近更新：暂无记录"),
            (self.rendered_status(self.last_run("failed", "候选库校验失败；保留原活动快照。")),
             "最近更新：更新失败（failed）"),
        ):
            with self.subTest(has_run=run is not None):
                self.status_reader.return_value = SnapshotStatus(
                    "synthetic-home", False, None, None, "Job Radar 活动快照不可用（合成测试）。", run,
                )
                self.rerun()
                text = texts(self.at)
                warnings = " ".join(x.value for x in self.at.warning)
                self.assertIn("Job Radar 活动快照不可用（合成测试）。", warnings)
                self.assertIn(expected, text)
                if run:
                    self.assertIn("候选库校验失败；保留原活动快照。", warnings)
                    self.assertIn("快照当前不可用；请查看本地更新记录并手动处理。", warnings)
                self.assertEqual(list(self.at.error), [])
                self.assertEqual(self.radar.calls, [])
                self.assertEqual(self.offer.calls, [])

    def test_status_area_reader_exception_shows_safe_warning_and_keeps_form(self):
        self.status_reader.side_effect = RuntimeError("synthetic private-state path detail")
        self.rerun()
        warnings = " ".join(x.value for x in self.at.warning)
        self.assertIn("无法读取 Job Radar 快照状态（RuntimeError）", warnings)
        self.assertNotIn("synthetic private-state path detail", warnings)
        self.assertIn("岗位搜索", texts(self.at))
        self.assertEqual(list(self.at.error), [])
        self.submit(keyword="异常仍可查", limit=1)
        self.assertEqual(len(self.radar.calls), 1)

    def test_actual_status_reader_does_not_query_remote_update_or_activate(self):
        import tempfile
        from pathlib import Path
        from career.jobs import snapshot_update
        from tests.test_job_radar_update import _build_home

        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            _build_home(home)
            read = lambda: snapshot_update.read_snapshot_status(home)
            self.status_reader.side_effect = read
            with patch("jobradar.local.remote_digests",
                       side_effect=AssertionError("页面不得检查远端版本")), \
                 patch("jobradar.local.activate",
                       side_effect=AssertionError("页面不得激活快照")):
                self.rerun()
            text = texts(self.at)
            self.assertIn("数据截至（UTC）：2026-12-14T10:07:01Z", text)
            self.assertIn("活动版本：" + "1" * 32, text)
            self.assertIn("最近更新：暂无记录", text)
            self.assertEqual(list(self.at.exception), [])
            self.assertEqual(list(self.at.error), [])
            self.assertFalse((home / "job_radar_update_state.json").exists())
            self.assertEqual(self.radar.calls, [])
            self.assertEqual(self.offer.calls, [])
            self.status_reader.side_effect = None

    def test_navigation_defines_existing_pages_plus_job_search_without_breaking_chat_or_resume(self):
        # 不完整执行 app.py（会启动聊天模型、读取本地记忆），只核对新增 st.Page 注册。
        from pathlib import Path
        script = Path("app.py").read_text(encoding="utf-8")
        self.assertIn('st.Page(chat_page, title="对话", icon=":material/chat:", default=True)', script)
        self.assertIn('st.Page(render_job_search_page, title="岗位搜索", icon=":material/search:")', script)
        self.assertIn('st.Page(render_resume_page, title="简历管理", icon=":material/description:")', script)


if __name__ == "__main__":
    unittest.main()
