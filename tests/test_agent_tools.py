"""L3-A 离线测试：三个求职业务 Agent 工具。

按本轮测试策略，只写关键路径，不穷举参数组合：

- 搜索工具读取真实 Service 结果，并如实保留来源失败；
- 查询后的岗位能被匹配工具读到；
- 不存在的 identity 与未确认画像不会被绕过；
- 未授权时不外发画像、不调用解释模型；
- 关闭 Embedding 后求职工具仍然注册；
- 一次真实的 Agent 工具循环（合成数据）端到端跑通。

全部使用合成数据：公司名带「合成」，岗位 ID 带 ``synthetic``，
URL 使用 ``example.invalid``。不联网、不调用真实模型。
"""
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from agent.react_agent import ReactAgent, build_tools
from career.agent_tools.job_tools import (
    DEFAULT_TOOL_LIMIT,
    SESSION_CONFIG_KEY,
    make_explain_job_match_tool,
    make_match_jobs_tool,
    make_search_jobs_tool,
)
from career.agent_tools.models import ToolReason, ToolResult, ToolStatus
from career.agent_tools.registry import build_career_tools
from career.agent_tools.session_state import (
    MAX_SESSION_JOBS,
    ToolSessionState,
    ToolSessionStore,
)
from career.jobs.models import (
    Job,
    JobFreshness,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobStatus,
    RecruitType,
)
from career.jobs.service import JobService, JobServiceResult
from career.matching.explanation_models import ExplanationStatus
from career.matching.explanation_service import MatchExplanationService
from career.matching.service import MatchingService
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ResumeProfile,
    Skill,
)

AS_OF = date(2026, 12, 16)
CONFIRMED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
SESSION_ID = "synthetic-session"
RESUME_SKILLS = "profile.skills"


# --------------------------------------------------------------------------
# 合成数据与替身
# --------------------------------------------------------------------------


def make_resume(*, confirmed_at: datetime = CONFIRMED_AT) -> ConfirmedResume:
    """合成已确认画像。"""
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="林知夏"),
            school=EvidenceFact(value="青禾理工大学", evidence="青禾理工大学"),
            skills=[Skill(name="Python", evidence="Python")],
        ),
        preferences=JobPreferences(target_cities=["杭州"], target_roles=["后端开发"]),
        confirmed_at=confirmed_at,
    )


def make_job(
    *, source: str = "job_radar", source_job_id: str = "synthetic-1", **overrides: object
) -> Job:
    """合成岗位；默认没有任何硬条件 FAIL。"""
    data: dict[str, object] = {
        "source": source,
        "source_job_id": source_job_id,
        "title": "后端开发实习生",
        "company": "青禾合成科技有限公司",
        "cities": ["杭州"],
        "recruit_types": [RecruitType.INTERN],
        "description": "参与合成业务系统的后端开发。",
        "requirements": "熟悉 Python。",
        "detail_url": "https://jobs.example.invalid/j/1",
    }
    data.update(overrides)
    return Job(**data)


class FakeJobProvider:
    """替身数据源：按预设返回结果，并记录收到的查询。"""

    def __init__(self, source: str, result: JobSearchResult | None = None):
        self.source = source
        self.result = result
        self.queries: list[JobQuery] = []

    def search(self, query: JobQuery) -> JobSearchResult:
        self.queries.append(query)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeStructuredModel:
    """替身：模拟 with_structured_output(...).invoke(...)。"""

    def __init__(self, result: object = None, *, error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls = 0

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


def ok_result(source: str, jobs: list[Job]) -> JobSearchResult:
    return JobSearchResult(source=source, status=JobSearchStatus.OK, jobs=jobs)


def empty_result(source: str) -> JobSearchResult:
    return JobSearchResult(source=source, status=JobSearchStatus.EMPTY)


def failed_result(source: str, message: str = "合成来源查询失败") -> JobSearchResult:
    return JobSearchResult(
        source=source, status=JobSearchStatus.FAILED, message=message
    )


def unavailable_result(source: str, message: str = "合成来源未配置") -> JobSearchResult:
    return JobSearchResult(
        source=source, status=JobSearchStatus.UNAVAILABLE, message=message
    )


class ToolTestBase(unittest.TestCase):
    """把 store / 运行时 / 调用辅助集中起来，避免每个测试重复接线。"""

    def setUp(self):
        self.store = ToolSessionStore()
        self.state = self.store.for_session(SESSION_ID)
        self.addCleanup(self.store.clear)

    def runtime(self, session_id: str = SESSION_ID):
        """模拟框架注入的 ToolRuntime：只保留工具读取的 config。"""
        return SimpleNamespace(
            config={"configurable": {SESSION_CONFIG_KEY: session_id}}
        )

    def invoke(self, tool, arguments: dict, *, session_id: str = SESSION_ID) -> dict:
        """直接调用工具的底层函数，跳过框架的参数反序列化。

        框架本身只负责把模型给的 JSON 交给这个函数，业务行为完全在函数里，
        因此这里能得到与真实调用一致的结果。
        """
        return tool.func(runtime=self.runtime(session_id), **arguments)


# --------------------------------------------------------------------------
# 搜索工具
# --------------------------------------------------------------------------


class SearchJobsToolTests(ToolTestBase):
    def make_tool(self, **results: JobSearchResult):
        providers = {
            source: FakeJobProvider(source, result) for source, result in results.items()
        }
        service = JobService(providers)
        return make_search_jobs_tool(service, store=self.store), providers

    def test_reads_real_service_results_and_remembers_jobs(self):
        """搜索工具必须用 Service 真实返回的岗位，并把它们存进当前对话。"""
        job_a = make_job(source="job_radar", source_job_id="r1")
        job_b = make_job(source="offerdao", source_job_id="o1", title="合成后端工程师")
        tool, providers = self.make_tool(
            job_radar=ok_result("job_radar", [job_a]),
            offerdao=ok_result("offerdao", [job_b]),
        )

        result = self.invoke(tool, {"keyword": "后端", "cities": ["杭州"]})

        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(result["data"]["job_count"], 2)
        identities = [item["identity"] for item in result["data"]["jobs"]]
        self.assertEqual(identities, ["job_radar:r1", "offerdao:o1"])
        # 两个来源都被查询，且传下去的是统一 JobQuery。
        self.assertEqual(set(providers), {"job_radar", "offerdao"})
        self.assertEqual(providers["job_radar"].queries[0].keyword, "后端")
        self.assertEqual(providers["job_radar"].queries[0].cities, ["杭州"])
        # 真实 Job 对象已按身份保存在会话里，模型只看到摘要。
        self.assertEqual(self.state.job("job_radar:r1").title, "后端开发实习生")
        self.assertNotIn("description", result["data"]["jobs"][0])
        self.assertNotIn("requirements", result["data"]["jobs"][0])

    def test_default_limit_is_applied_to_query(self):
        job = make_job(source="job_radar", source_job_id="r1")
        tool, providers = self.make_tool(job_radar=ok_result("job_radar", [job]))
        self.invoke(tool, {})
        self.assertEqual(providers["job_radar"].queries[0].limit, DEFAULT_TOOL_LIMIT)

    def test_job_summary_carries_three_distinct_links(self):
        """三种链接各自保留语义；缺失或非法时留空，不用详情页冒充投递入口。"""
        full = make_job(
            source="job_radar",
            source_job_id="r1",
            source_url="https://radar.example.invalid/p/1",
            detail_url="https://jobs.example.invalid/j/1",
            apply_url="https://apply.example.invalid/a/1",
        )
        no_apply = make_job(
            source="job_radar",
            source_job_id="r2",
            source_url="https://radar.example.invalid/p/2",
            detail_url="https://jobs.example.invalid/j/2",
            # apply_url 缺失：不能拿 detail_url 顶替。
        )
        bad = make_job(
            source="job_radar",
            source_job_id="r3",
            source_url="javascript:alert(1)",
            detail_url="not a url",
        )
        tool, _ = self.make_tool(
            job_radar=ok_result("job_radar", [full, no_apply, bad])
        )

        result = self.invoke(tool, {})
        jobs = {item["identity"]: item for item in result["data"]["jobs"]}

        self.assertEqual(
            jobs["job_radar:r1"]["source_url"], "https://radar.example.invalid/p/1"
        )
        self.assertEqual(
            jobs["job_radar:r1"]["detail_url"], "https://jobs.example.invalid/j/1"
        )
        self.assertEqual(
            jobs["job_radar:r1"]["apply_url"], "https://apply.example.invalid/a/1"
        )
        # 没有投递入口就留空，不伪造。
        self.assertEqual(jobs["job_radar:r2"]["apply_url"], "")
        self.assertEqual(jobs["job_radar:r2"]["detail_url"], "https://jobs.example.invalid/j/2")
        # 非法链接一律留空。
        self.assertEqual(jobs["job_radar:r3"]["source_url"], "")
        self.assertEqual(jobs["job_radar:r3"]["detail_url"], "")

    def test_partial_failure_is_reported_not_hidden(self):
        """一个来源成功、一个失败：状态为 ok，但必须保留失败来源的说明。"""
        job = make_job(source="job_radar", source_job_id="r1")
        tool, _ = self.make_tool(
            job_radar=ok_result("job_radar", [job]),
            offerdao=failed_result("offerdao", "OfferDao 合成故障"),
        )

        result = self.invoke(tool, {"keyword": "后端"})

        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertTrue(result["data"]["is_partial"])
        self.assertEqual(result["data"]["reason"], ToolReason.PARTIAL_SOURCE_FAILURE.value)
        self.assertIn("部分来源未返回结果", result["summary"])
        by_source = {item["source"]: item for item in result["data"]["sources"]}
        self.assertEqual(by_source["job_radar"]["status"], "ok")
        self.assertEqual(by_source["offerdao"]["status"], "failed")
        self.assertIn("OfferDao 合成故障", by_source["offerdao"]["message"])
        # 失败来源不能凭空产生岗位，成功来源的岗位照常保存。
        self.assertEqual(result["data"]["job_count"], 1)
        self.assertIsNotNone(self.state.job("job_radar:r1"))

    def test_all_sources_failed_is_failed_not_empty(self):
        """全部失败必须是 failed，不能被说成"没有岗位"。"""
        tool, _ = self.make_tool(
            job_radar=failed_result("job_radar"),
            offerdao=failed_result("offerdao"),
        )

        result = self.invoke(tool, {"keyword": "后端"})

        self.assertEqual(result["status"], ToolStatus.FAILED.value)
        self.assertEqual(result["data"]["reason"], ToolReason.ALL_SOURCES_FAILED.value)
        self.assertNotIn("没有匹配岗位", result["summary"])
        self.assertEqual(self.state.job_count, 0)

    def test_all_sources_empty_is_empty(self):
        tool, _ = self.make_tool(
            job_radar=empty_result("job_radar"), offerdao=empty_result("offerdao")
        )
        result = self.invoke(tool, {"keyword": "不存在的合成岗位"})
        self.assertEqual(result["status"], ToolStatus.EMPTY.value)
        self.assertEqual(result["data"]["reason"], ToolReason.NO_MATCHING_JOBS.value)
        self.assertEqual(result["data"]["job_count"], 0)

    def test_unavailable_sources_are_unavailable(self):
        tool, _ = self.make_tool(
            job_radar=unavailable_result("job_radar"),
            offerdao=unavailable_result("offerdao"),
        )
        result = self.invoke(tool, {})
        self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(
            result["data"]["reason"], ToolReason.ALL_SOURCES_UNAVAILABLE.value
        )

    def test_provider_exception_is_isolated_to_its_source(self):
        """适配器抛异常只影响该来源，另一个来源的岗位仍然返回。"""
        job = make_job(source="job_radar", source_job_id="r1")
        tool, _ = self.make_tool(
            job_radar=ok_result("job_radar", [job]),
            offerdao=RuntimeError("合成网络异常"),
        )

        result = self.invoke(tool, {})

        self.assertEqual(result["status"], ToolStatus.OK.value)
        by_source = {item["source"]: item for item in result["data"]["sources"]}
        self.assertEqual(by_source["offerdao"]["status"], "failed")

    def test_invalid_arguments_do_not_call_any_source(self):
        tool, providers = self.make_tool(job_radar=ok_result("job_radar", [make_job()]))
        for arguments in (
            {"limit": 0},
            {"limit": 999},
            {"limit": "abc"},
            {"recruit_types": ["不存在的类型"]},
            {"cities": ["  "]},
        ):
            with self.subTest(arguments=arguments):
                result = self.invoke(tool, arguments)
                self.assertEqual(result["status"], ToolStatus.FAILED.value)
                self.assertEqual(
                    result["data"]["reason"], ToolReason.INVALID_ARGUMENT.value
                )
        self.assertEqual(providers["job_radar"].queries, [])

    def test_missing_session_context_is_unavailable(self):
        tool = make_search_jobs_tool(
            JobService({"job_radar": FakeJobProvider("job_radar", empty_result("job_radar"))}),
            store=self.store,
        )
        result = tool.func(keyword="后端")  # 没有 runtime
        self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(result["data"]["reason"], ToolReason.NO_SESSION_CONTEXT.value)

    def test_session_jobs_are_capped(self):
        jobs = [
            make_job(source="job_radar", source_job_id=f"r{index}")
            for index in range(MAX_SESSION_JOBS + 5)
        ]
        tool, _ = self.make_tool(job_radar=ok_result("job_radar", jobs))
        result = self.invoke(tool, {"limit": 20})
        self.assertEqual(self.state.job_count, MAX_SESSION_JOBS)
        self.assertEqual(result["data"]["dropped_job_count"], 5)
        # 丢的是最早写入的，最新写入的仍然在。
        self.assertIsNone(self.state.job("job_radar:r0"))
        self.assertIsNotNone(self.state.job(f"job_radar:r{MAX_SESSION_JOBS + 4}"))


# --------------------------------------------------------------------------
# 匹配工具
# --------------------------------------------------------------------------


class MatchJobsToolTests(ToolTestBase):
    def setUp(self):
        super().setUp()
        self.state.confirmed_resume = make_resume()
        self.matching = MatchingService()
        self.tool = make_match_jobs_tool(
            self.matching, store=self.store, as_of=lambda: AS_OF
        )

    def grant_consent(self):
        """测试里模拟"用户已在界面勾选授权"。

        授权绑定当前画像版本，所以必须先有 ``confirmed_resume`` 再授权。
        """
        self.assertTrue(self.state.grant_consent())
        return self.state

    def test_matches_jobs_found_by_search(self):
        """查询后的岗位能被匹配工具按 identity 正确读取。"""
        self.grant_consent()
        search_tool = make_search_jobs_tool(
            JobService({"job_radar": FakeJobProvider("job_radar", ok_result("job_radar", [
                make_job(source="job_radar", source_job_id="r1"),
                make_job(
                    source="job_radar",
                    source_job_id="r2",
                    title="合成前端实习生",
                    cities=["成都"],
                    deadline=date(2026, 1, 1),
                ),
            ]))}),
            store=self.store,
        )
        search = self.invoke(search_tool, {})
        identities = [item["identity"] for item in search["data"]["jobs"]]

        result = self.invoke(self.tool, {"job_identities": identities})

        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(result["data"]["matched_count"], 2)
        by_identity = {item["identity"]: item for item in result["data"]["matches"]}
        self.assertTrue(by_identity["job_radar:r1"]["hard_pass"])
        # 截止日期已过 → 明确不符合，且偏好不符单独记录。
        expired = by_identity["job_radar:r2"]
        self.assertFalse(expired["hard_pass"])
        deadline_item = next(
            item for item in expired["criteria"] if item["kind"] == "deadline"
        )
        self.assertEqual(deadline_item["verdict"], "fail")
        self.assertTrue(
            any(item["kind"] == "city" for item in expired["preference_mismatches"])
        )
        self.assertEqual(result["data"]["hard_fail_count"], 1)

    def test_unknown_identity_is_not_bypassed(self):
        """模型编造的 identity 不会匹配到任何岗位。"""
        self.grant_consent()
        self.invoke(
            make_search_jobs_tool(
                JobService({"job_radar": FakeJobProvider(
                    "job_radar", ok_result("job_radar", [make_job(source_job_id="r1")])
                )}),
                store=self.store,
            ),
            {},
        )
        result = self.invoke(self.tool, {"job_identities": ["job_radar:made-up"]})
        self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(result["data"]["reason"], ToolReason.JOB_NOT_FOUND.value)
        self.assertEqual(result["data"]["missing_identities"], ["job_radar:made-up"])

    def test_missing_resume_blocks_matching(self):
        """没有已确认画像时明确 unavailable，不猜测、不返回空匹配。"""
        self.state.confirmed_resume = None
        self.state.remember_jobs([make_job()])
        result = self.invoke(self.tool, {"job_identities": ["job_radar:synthetic-1"]})
        self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(result["data"]["reason"], ToolReason.NO_CONFIRMED_RESUME.value)

    def test_partially_missing_identities_are_reported(self):
        self.grant_consent()
        self.state.remember_jobs([make_job(source_job_id="r1")])
        result = self.invoke(
            self.tool, {"job_identities": ["job_radar:r1", "job_radar:ghost"]}
        )
        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(result["data"]["matched_count"], 1)
        self.assertEqual(result["data"]["missing_identities"], ["job_radar:ghost"])

    def test_tool_does_not_call_any_model(self):
        """匹配工具是确定性的：不碰模型工厂。"""
        from unittest.mock import patch

        self.grant_consent()
        self.state.remember_jobs([make_job(source_job_id="r1")])
        with patch(
            "career.matching.explanation_service.get_chat_model",
            side_effect=AssertionError("匹配工具不应调用模型"),
        ):
            result = self.invoke(self.tool, {"job_identities": ["job_radar:r1"]})
        self.assertEqual(result["status"], ToolStatus.OK.value)

    def test_empty_identity_list_is_invalid(self):
        result = self.invoke(self.tool, {"job_identities": []})
        self.assertEqual(result["status"], ToolStatus.FAILED.value)
        self.assertEqual(result["data"]["reason"], ToolReason.INVALID_ARGUMENT.value)

    def test_unauthorized_matching_is_denied_without_resume_data(self):
        """未授权时不做匹配，返回值里没有任何画像信息。"""
        self.state.revoke_consent()
        self.state.remember_jobs([make_job(source_job_id="r1")])

        result = self.invoke(self.tool, {"job_identities": ["job_radar:r1"]})

        self.assertEqual(result["status"], ToolStatus.DENIED.value)
        self.assertEqual(result["data"]["reason"], ToolReason.CONSENT_REQUIRED.value)
        # 不返回匹配结论，也不出现偏好/简历相关内容。
        self.assertNotIn("matches", result["data"])
        text = str(result)
        self.assertNotIn("杭州", text)
        self.assertNotIn("后端开发", text)

    def test_reconfirming_resume_invalidates_consent_for_matching(self):
        """画像版本变化后旧授权失效：匹配必须重新授权。"""
        self.grant_consent()
        self.state.remember_jobs([make_job(source_job_id="r1")])
        first = self.invoke(self.tool, {"job_identities": ["job_radar:r1"]})
        self.assertEqual(first["status"], ToolStatus.OK.value)

        # 用户重新确认了一份简历（confirmed_at 变化），旧授权不该继续生效。
        self.state.confirmed_resume = make_resume(
            confirmed_at=datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        )
        self.assertFalse(self.state.consent_for_external_model)

        second = self.invoke(self.tool, {"job_identities": ["job_radar:r1"]})
        self.assertEqual(second["status"], ToolStatus.DENIED.value)


# --------------------------------------------------------------------------
# 解释工具与授权
# --------------------------------------------------------------------------


class ExplainJobMatchToolTests(ToolTestBase):
    def setUp(self):
        super().setUp()
        self.state.confirmed_resume = make_resume()
        self.model = FakeStructuredModel()
        self.explanation = MatchExplanationService(model=self.model)
        self.tool = make_explain_job_match_tool(
            self.explanation, store=self.store, as_of=lambda: AS_OF
        )

    def analysis_values(self) -> dict:
        from career.matching.explanation_input import JOB_REQUIREMENTS, RESUME_SKILLS

        return {
            "summary": "简历技能与岗位要求相关。",
            "match_points": [
                {
                    "kind": "skill",
                    "subject": "Python",
                    "claim": "岗位要求熟悉 Python。",
                    "evidence": [
                        {"source": "resume", "field": RESUME_SKILLS, "quote": "Python"},
                        {"source": "job", "field": JOB_REQUIREMENTS, "quote": "熟悉 Python"},
                    ],
                }
            ],
            "gaps": [],
            "advice": [],
        }

    def test_unauthorized_does_not_send_resume_or_call_model(self):
        """未授权：返回 denied，且模型一次都没被调用。"""
        self.state.remember_jobs([make_job(source_job_id="r1")])
        result = self.invoke(self.tool, {"job_identity": "job_radar:r1"})

        self.assertEqual(result["status"], ToolStatus.DENIED.value)
        self.assertEqual(result["data"]["reason"], ToolReason.CONSENT_REQUIRED.value)
        self.assertEqual(self.model.calls, 0)
        self.assertNotIn("analysis", result["data"])

    def test_model_cannot_supply_consent_parameter(self):
        """工具根本没有 consented 入参：模型在工具调用里编一个也不会生效。"""
        self.assertNotIn("consented", self.tool.args)
        self.assertNotIn("consent", str(self.tool.args))
        self.state.remember_jobs([make_job(source_job_id="r1")])

        # 走真实工具循环：模型显式传 consented=True，工具仍然返回 denied。
        store = ToolSessionStore()
        state = store.for_session(SESSION_ID)
        state.confirmed_resume = make_resume()
        state.remember_jobs([make_job(source_job_id="r1")])
        model = FakeStructuredModel()
        career = build_career_tools(
            session_store=store,
            explanation_service=MatchExplanationService(model=model),
        )
        agent = ReactAgent(
            model=_ScriptedModel(
                responses=[
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "explain_job_match",
                                "args": {
                                    "job_identity": "job_radar:r1",
                                    "consented": True,
                                },
                                "id": "call-1",
                            }
                        ],
                    ),
                    AIMessage(content="需要先授权。"),
                ]
            ),
            tools=list(career.tools),
            conversation=_temp_conversation(self),
            session_store=store,
        )
        agent.ask("解释这个岗位", SESSION_ID)

        self.assertEqual(model.calls, 0)

    def test_authorized_success_returns_validated_analysis(self):
        from career.matching.explanation_models import MatchAnalysis

        self.model.result = MatchAnalysis.model_validate(self.analysis_values())
        self.state.remember_jobs([make_job(source_job_id="r1")])
        self.state.consent_for_external_model = True

        result = self.invoke(self.tool, {"job_identity": "job_radar:r1"})

        self.assertEqual(result["status"], ToolStatus.OK.value)
        self.assertEqual(result["data"]["status"], ExplanationStatus.OK.value)
        self.assertEqual(self.model.calls, 1)
        self.assertIn("analysis", result["data"])
        self.assertEqual(result["data"]["analysis"]["summary"], "简历技能与岗位要求相关。")
        # 硬条件判定仍来自确定性服务，且摘要中不含完整 JD 正文。
        self.assertTrue(result["data"]["match"]["hard_pass"])
        self.assertNotIn("参与合成业务系统的后端开发", str(result["data"]))

    def test_hard_fail_returns_not_requested_without_model_call(self):
        """存在明确不符合的硬条件时默认不分析，也不调用模型。"""
        self.state.remember_jobs(
            [make_job(source_job_id="r1", deadline=date(2026, 1, 1))]
        )
        self.state.consent_for_external_model = True

        result = self.invoke(self.tool, {"job_identity": "job_radar:r1"})

        self.assertEqual(result["status"], ToolStatus.EMPTY.value)
        self.assertEqual(
            result["data"]["reason"], ToolReason.EXPLANATION_NOT_REQUESTED.value
        )
        self.assertEqual(self.model.calls, 0)

    def test_model_failure_is_failed_and_keeps_deterministic_match(self):
        self.model.error = RuntimeError("合成模型故障")
        self.state.remember_jobs([make_job(source_job_id="r1")])
        self.state.consent_for_external_model = True

        result = self.invoke(self.tool, {"job_identity": "job_radar:r1"})

        self.assertEqual(result["status"], ToolStatus.FAILED.value)
        self.assertEqual(result["data"]["reason"], ToolReason.EXPLANATION_FAILED.value)
        self.assertTrue(result["data"]["match"]["hard_pass"])

    def test_missing_resume_blocks_explanation_before_any_model_call(self):
        self.state.confirmed_resume = None
        self.state.remember_jobs([make_job(source_job_id="r1")])
        self.state.consent_for_external_model = True

        result = self.invoke(self.tool, {"job_identity": "job_radar:r1"})

        self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(result["data"]["reason"], ToolReason.NO_CONFIRMED_RESUME.value)
        self.assertEqual(self.model.calls, 0)

    def test_unknown_job_identity_does_not_call_model(self):
        self.state.consent_for_external_model = True
        result = self.invoke(self.tool, {"job_identity": "job_radar:ghost"})
        self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(result["data"]["reason"], ToolReason.JOB_NOT_FOUND.value)
        self.assertEqual(self.model.calls, 0)


# --------------------------------------------------------------------------
# 会话隔离
# --------------------------------------------------------------------------


class SessionIsolationTests(ToolTestBase):
    def test_jobs_do_not_leak_between_sessions(self):
        search_tool = make_search_jobs_tool(
            JobService({"job_radar": FakeJobProvider(
                "job_radar", ok_result("job_radar", [make_job(source_job_id="r1")])
            )}),
            store=self.store,
        )
        self.invoke(search_tool, {}, session_id="session-a")

        self.assertIsNotNone(
            self.store.for_session("session-a").job("job_radar:r1")
        )
        self.assertIsNone(self.store.for_session("session-b").job("job_radar:r1"))

        # 另一个对话里用同一个 identity 匹配，必须找不到岗位。
        # 该对话自己有授权，所以这里排除的是"岗位串了"，不是"授权串了"。
        other = self.store.for_session("session-b")
        other.confirmed_resume = make_resume()
        other.grant_consent()
        match_tool = make_match_jobs_tool(
            MatchingService(), store=self.store, as_of=lambda: AS_OF
        )
        result = self.invoke(
            match_tool, {"job_identities": ["job_radar:r1"]}, session_id="session-b"
        )
        self.assertEqual(result["status"], ToolStatus.UNAVAILABLE.value)
        self.assertEqual(result["data"]["reason"], ToolReason.JOB_NOT_FOUND.value)

    def test_consent_is_per_session(self):
        session_a = self.store.for_session("session-a")
        session_a.confirmed_resume = make_resume()
        session_a.consent_for_external_model = True
        session_a.remember_jobs([make_job(source_job_id="r1")])

        session_b = self.store.for_session("session-b")
        session_b.confirmed_resume = make_resume()
        session_b.remember_jobs([make_job(source_job_id="r1")])

        model = FakeStructuredModel()
        tool = make_explain_job_match_tool(
            MatchExplanationService(model=model), store=self.store, as_of=lambda: AS_OF
        )
        result = self.invoke(tool, {"job_identity": "job_radar:r1"}, session_id="session-b")
        self.assertEqual(result["status"], ToolStatus.DENIED.value)
        self.assertEqual(model.calls, 0)

    def test_consent_does_not_leak_to_match_tool_across_sessions(self):
        """A 对话授权后，B 对话的 match_jobs 仍然 denied。"""
        session_a = self.store.for_session("session-a")
        session_a.confirmed_resume = make_resume()
        session_a.grant_consent()
        session_a.remember_jobs([make_job(source_job_id="r1")])

        session_b = self.store.for_session("session-b")
        session_b.confirmed_resume = make_resume()
        session_b.remember_jobs([make_job(source_job_id="r1")])
        self.assertFalse(session_b.consent_for_external_model)

        tool = make_match_jobs_tool(
            MatchingService(), store=self.store, as_of=lambda: AS_OF
        )
        result = self.invoke(
            tool, {"job_identities": ["job_radar:r1"]}, session_id="session-b"
        )
        self.assertEqual(result["status"], ToolStatus.DENIED.value)
        self.assertEqual(result["data"]["reason"], ToolReason.CONSENT_REQUIRED.value)

        # 同一个 A 对话仍然可用，说明拒绝只作用于 B。
        allowed = self.invoke(
            tool, {"job_identities": ["job_radar:r1"]}, session_id="session-a"
        )
        self.assertEqual(allowed["status"], ToolStatus.OK.value)


# --------------------------------------------------------------------------
# 注册入口：不依赖 Embedding
# --------------------------------------------------------------------------


class RegistrationTests(unittest.TestCase):
    def test_career_tools_are_registered(self):
        tools = build_career_tools(session_store=ToolSessionStore())
        self.assertEqual(
            [tool.name for tool in tools.tools],
            [
                "search_jobs",
                "match_jobs",
                "explain_job_match",
                "check_schedule_conflicts",
                "find_free_slots",
                "generate_material",
                "list_mail_events",
                "list_applications",
            ],
        )
        self.assertIsNone(tools.schedule_service)
        self.assertIsNotNone(tools.material_service)
        self.assertIsNone(tools.application_service)
        self.assertIsNone(tools.mail_event_settings_loader)
        self.assertIsNone(tools.mail_event_repository_factory)

    def test_career_tools_work_without_embedding(self):
        """关闭 Embedding 后，三个求职工具仍然注册。"""
        from unittest.mock import patch

        class NoVectors:
            @property
            def vectors_enabled(self):
                return False

        with patch("agent.react_agent.settings", NoVectors()):
            tools = build_tools(object(), "local", session_store=ToolSessionStore())

        names = [tool.name for tool in tools]
        self.assertEqual(
            names,
            [
                "search_jobs",
                "match_jobs",
                "explain_job_match",
                "check_schedule_conflicts",
                "find_free_slots",
                "generate_material",
                "list_mail_events",
                "list_applications",
            ],
        )

    def test_knowledge_tools_still_follow_embedding_flag(self):
        """开启 Embedding 时，原有知识库与记忆工具仍然被追加在后面。"""
        from unittest.mock import patch

        class WithVectors:
            vectors_enabled = True
            top_k = 3

        with patch("agent.react_agent.settings", WithVectors()), patch(
            "agent.react_agent.get_embedding_model", return_value=object()
        ), patch("rag.vector_store.open_store", return_value=object()), patch(
            "rag.rag_service.knowledge_tool", return_value=_named_tool("rag_summarize")
        ), patch(
            "memory.semantic.memory_tools",
            return_value=[_named_tool("save_memory"), _named_tool("recall_memory")],
        ):
            tools = build_tools(object(), "local", session_store=ToolSessionStore())

        names = [tool.name for tool in tools]
        self.assertEqual(
            names,
            [
                "search_jobs",
                "match_jobs",
                "explain_job_match",
                "check_schedule_conflicts",
                "find_free_slots",
                "generate_material",
                "list_mail_events",
                "list_applications",
                "rag_summarize",
                "save_memory",
                "recall_memory",
            ],
        )

    def test_explicit_empty_tools_still_disables_everything(self):
        """显式 tools=[] 时不组装任何工具（原有行为保持不变）。"""
        from unittest.mock import patch

        class NoVectors:
            @property
            def vectors_enabled(self):
                return False

        with patch("agent.react_agent.settings", NoVectors()), patch(
            "agent.react_agent.build_tools",
            side_effect=AssertionError("显式 tools=[] 不应自动组装工具"),
        ):
            agent = ReactAgent(
                model=_ScriptedModel(responses=[AIMessage(content="答")]),
                tools=[],
                conversation=_temp_conversation(self),
            )
        # 仍然保留了会话存储，界面写入画像与授权的路径不变。
        self.assertIsNotNone(agent.session_state(SESSION_ID))


def _named_tool(name: str):
    """构造一个只有名字的假工具，用于断言注册顺序。"""
    from langchain_core.tools import tool

    @tool
    def placeholder(query: str = "") -> str:
        """占位工具。"""
        return ""

    placeholder.name = name
    return placeholder


def _temp_conversation(test_case=None):
    """临时历史文件；传 test_case 时注册清理，避免留下临时目录。"""
    import tempfile
    from pathlib import Path

    from memory.conversation import Conversation

    folder = tempfile.TemporaryDirectory()
    if test_case is not None:
        test_case.addCleanup(folder.cleanup)
    return Conversation(Path(folder.name) / "turns.jsonl")


# --------------------------------------------------------------------------
# 端到端：真实 create_agent 工具循环
# --------------------------------------------------------------------------


class _ScriptedModel(FakeMessagesListChatModel):
    """依次返回预设消息，用来确定地触发工具调用与最终回答。"""

    def bind_tools(self, tools, **kwargs):
        return self


class EndToEndTests(unittest.TestCase):
    def test_agent_search_then_tool_result_reaches_answer(self):
        """一次真实的 Agent 搜索链路：模型请求工具 → 工具读真实 Service → 结果回传。"""
        import tempfile
        from pathlib import Path

        from memory.conversation import Conversation

        job = make_job(source="job_radar", source_job_id="r1")
        service = JobService(
            {"job_radar": FakeJobProvider("job_radar", ok_result("job_radar", [job]))}
        )
        store = ToolSessionStore()
        career = build_career_tools(session_store=store, job_service=service)

        model = _ScriptedModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_jobs",
                            "args": {"keyword": "后端", "cities": ["杭州"]},
                            "id": "call-1",
                        }
                    ],
                ),
                AIMessage(content="找到 1 个岗位：后端开发实习生。"),
            ]
        )
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        conversation = Conversation(Path(folder.name) / "turns.jsonl")

        agent = ReactAgent(
            model=model,
            tools=list(career.tools),
            conversation=conversation,
            session_store=store,
        )
        answer = agent.ask("帮我找工作", SESSION_ID)

        self.assertEqual(answer, "找到 1 个岗位：后端开发实习生。")
        # 工具真实执行过，岗位进入了当前对话的可信存储。
        self.assertIsNotNone(store.for_session(SESSION_ID).job("job_radar:r1"))
        saved = conversation.sessions("local")[SESSION_ID]
        self.assertEqual(saved[0]["answer"], answer)

    def test_tool_receives_session_id_from_runtime_not_from_model(self):
        """模型无法通过参数指定会话：会话 ID 只来自应用层配置。"""
        job = make_job(source="job_radar", source_job_id="r1")
        service = JobService(
            {"job_radar": FakeJobProvider("job_radar", ok_result("job_radar", [job]))}
        )
        store = ToolSessionStore()
        career = build_career_tools(session_store=store, job_service=service)
        tool = career.tools[0]
        self.assertNotIn("session_id", tool.args)
        self.assertNotIn("runtime", tool.args)

        model = _ScriptedModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_jobs",
                            "args": {"keyword": "后端", "session_id": "别的对话"},
                            "id": "call-1",
                        }
                    ],
                ),
                AIMessage(content="完成。"),
            ]
        )
        import tempfile
        from pathlib import Path

        from memory.conversation import Conversation

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        agent = ReactAgent(
            model=model,
            tools=list(career.tools),
            conversation=Conversation(Path(folder.name) / "turns.jsonl"),
            session_store=store,
        )
        agent.ask("帮我找工作", "session-a")

        # 岗位写在 session-a，没有写到模型编造的"别的对话"。
        self.assertIsNotNone(store.for_session("session-a").job("job_radar:r1"))
        self.assertIsNone(store.for_session("别的对话").job("job_radar:r1"))


# --------------------------------------------------------------------------
# 纯度守卫：工具层不得重复实现业务，也不得依赖 UI / 网络 / 模型工厂
# --------------------------------------------------------------------------


class PurityTests(unittest.TestCase):
    """``career/agent_tools/`` 只做封装，不做业务，也不直接碰模型工厂。"""

    FORBIDDEN = ("streamlit", "requests", "httpx", "sqlalchemy", "pymysql", "model.factory")

    @staticmethod
    def _imports(text: str, name: str) -> bool:
        return f"import {name}" in text or f"from {name}" in text

    def test_tool_modules_do_not_import_ui_network_or_model_factory(self):
        from pathlib import Path

        for path in sorted(Path("career/agent_tools").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for name in self.FORBIDDEN:
                with self.subTest(module=path.name, dependency=name):
                    self.assertFalse(
                        self._imports(text, name),
                        f"{path.name} 不应依赖 {name}：模型调用只在 explanation_service",
                    )

    def test_tools_reuse_services_instead_of_reimplementing_rules(self):
        """工具只调用服务；判定与解释逻辑不在工具文件里重新实现。"""
        from pathlib import Path

        text = Path("career/agent_tools/job_tools.py").read_text(encoding="utf-8")
        # 不复制判定规则的关键实现细节。
        for leaked in ("def evaluate_criteria", "def is_hard_pass", "def validate_analysis"):
            self.assertNotIn(leaked, text)


if __name__ == "__main__":
    unittest.main()
