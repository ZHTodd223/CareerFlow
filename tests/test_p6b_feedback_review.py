"""P6-B 关键验收测试：反馈、复盘、搜索建议预填与只读提醒。

只覆盖本阶段的核心业务边界，不重复已有的状态机、审批、冲突与规划测试：

1. 反馈正确保存、读取、区分来源，且不改变投递状态与状态历史；
2. 未授权复盘时模型调用次数为零；
3. AI 复盘区分事实、假设与缺失信息，并剔除无依据的"发现"；
4. 采纳搜索建议后表单预填一次，且不自动查询；
5. 提醒读取真实业务状态且不修改记录；
6. 复盘失败不破坏原有投递记录。

全部使用合成数据与 Fake Model，不调用真实模型、邮箱或招聘平台。
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from career.business_services import build_business_services
from career.business_state import BUSINESS_SERVICES_KEY
from career.db.memory_repository import ALLOWED_TRANSITIONS
from career.db.models import ApplicationStatus
from career.feedback.models import FeedbackSource, FeedbackValidationError
from career.jobs.models import (
    Job,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    RecruitType,
)
from career.jobs.service import JobServiceResult
from career.reminders.models import ReminderKind
from career.reminders.service import ReminderService
from career.review.models import (
    ReviewAnalysis,
    ReviewConsentRequired,
    ReviewEvidenceRef,
    ReviewEvidenceSource,
    ReviewFinding,
    ReviewHypothesis,
    ReviewInputError,
    ReviewStatus,
    ResumeAdvice,
    SearchSuggestion,
)
from career.review.search_prefill import (
    JOB_SEARCH_PREFILL_KEY,
    SearchPrefillError,
    build_prefill,
    prefill_payload,
)
from career.review.service import JobSearchReviewService
from career.schedule.models import ScheduleFlexibility, ScheduleItem, ScheduleKind, TimeRange
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile

NOW = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)
BEIJING_OFFSET = timedelta(hours=8)


def make_job(job_id: str = "p6b-job-1") -> Job:
    return Job(
        source="job_radar",
        source_job_id=job_id,
        title="后端开发实习生",
        company="青禾合成科技有限公司",
        cities=["杭州", "上海"],
        recruit_types=[RecruitType.INTERN],
        description="合成职责：维护后端接口与离线测试。",
        requirements="合成要求：熟悉 Python，能够阅读测试。",
        source_url="https://example.invalid/p6b/job",
    )


def make_resume(confirmed_at: datetime = NOW) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
            school=EvidenceFact(value="青禾理工大学", evidence="教育背景：青禾理工大学"),
            skills=[],
            projects=[],
        ),
        preferences=JobPreferences(target_roles=["后端开发"], target_cities=["杭州"]),
        confirmed_at=confirmed_at,
    )


class FakeReviewModel:
    """记录调用次数的最小结构化模型替身。"""

    def __init__(self, output=None, *, raises: Exception | None = None) -> None:
        self.output = output
        self.raises = raises
        self.calls = 0

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        return self.output


def seeded_services(*, resume_confirmed_at: datetime | None = None):
    """一份共享内存业务服务 + 一条已推进到 rejected 的合成投递。"""
    services = build_business_services()
    job = make_job()
    application = services.applications.create(
        job,
        note="合成备注：投递前已核对 JD",
        resume_confirmed_at=resume_confirmed_at or NOW,
    )
    services.applications.transition(
        application.application_id,
        ApplicationStatus.SUBMITTED,
        reason="通过模拟投递审批提交",
    )
    services.applications.transition(
        application.application_id,
        ApplicationStatus.REJECTED,
        reason="招聘方邮件：岗位已招满",
    )
    return services, application


def review_service(services, model) -> JobSearchReviewService:
    return JobSearchReviewService(
        services.applications._repository,
        services.feedbacks._repository,
        model=model,
        clock=lambda: NOW,
    )


def full_analysis(feedback_id: str) -> ReviewAnalysis:
    return ReviewAnalysis(
        summary="一次本地模拟投递，招聘方说明岗位已招满。",
        findings=[
            ReviewFinding(
                statement="招聘方明确说明岗位已招满",
                evidence=[
                    ReviewEvidenceRef(
                        source=ReviewEvidenceSource.FEEDBACK,
                        reference=feedback_id,
                        quote="岗位已招满",
                    )
                ],
            )
        ],
        hypotheses=[
            ReviewHypothesis(
                statement="投递时机可能偏晚",
                basis="招聘方说明岗位已招满，说明招聘可能已接近尾声",
                how_to_verify="向招聘方确认该岗位的开放起止时间",
            )
        ],
        resume_advice=[ResumeAdvice(advice="在项目描述中补充可核对的量化结果")],
        search_suggestions=[
            SearchSuggestion(
                keyword="后端开发",
                cities=["杭州"],
                recruit_types=[RecruitType.INTERN],
                rationale="与该投递方向一致，可继续关注同类岗位",
            )
        ],
        missing_information=["投递时的具体日期", "是否参加过笔试"],
    )


class FeedbackRecordTests(unittest.TestCase):
    """验收 1：反馈保存、读取、来源区分，且不影响状态机。"""

    def test_feedback_is_recorded_and_never_touches_status_or_history(self) -> None:
        services, application = seeded_services()
        before = services.applications.get(application.application_id)
        events_before = services.feedbacks.status_events(application.application_id)
        self.assertEqual(before.status, ApplicationStatus.REJECTED)
        self.assertEqual(len(events_before), 2)

        # 终态之后补充两条不同来源的反馈：不需要、也不允许重新推进状态。
        recruiter = services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满，未安排面试",
            source=FeedbackSource.RECRUITER,
            related_status=ApplicationStatus.REJECTED,
        )
        self_review = services.feedbacks.record(
            application.application_id,
            content="复盘：投递时间偏晚，下次提前关注开放时间",
            source=FeedbackSource.SELF_REVIEW,
        )
        unknown = services.feedbacks.record(
            application.application_id,
            content="记不清是谁说的，只知道流程结束了",
            source=FeedbackSource.UNKNOWN,
        )

        rows = services.feedbacks.list_by_application(application.application_id)
        self.assertEqual([row.feedback_id for row in rows], [
            recruiter.feedback_id, self_review.feedback_id, unknown.feedback_id,
        ])
        self.assertEqual(
            [row.source for row in rows],
            [FeedbackSource.RECRUITER, FeedbackSource.SELF_REVIEW, FeedbackSource.UNKNOWN],
        )

        # 状态机、状态历史、更新时间和状态转移表都不受影响。
        after = services.applications.get(application.application_id)
        self.assertEqual(after.status, before.status)
        self.assertEqual(after.updated_at, before.updated_at)
        events_after = services.feedbacks.status_events(application.application_id)
        self.assertEqual(events_after, events_before)
        self.assertEqual(
            ALLOWED_TRANSITIONS[ApplicationStatus.REJECTED], frozenset()
        )

        # 时间线把两类事实分开，且不产生新的状态变化。
        timeline = services.feedbacks.timeline(application.application_id)
        kinds = [entry.kind.value for entry in timeline]
        self.assertEqual(kinds.count("status_change"), 2)
        self.assertEqual(kinds.count("feedback"), 3)

        # 空反馈被拒绝：没有真实反馈时不要求用户编造。
        with self.assertRaises(FeedbackValidationError):
            services.feedbacks.record(application.application_id, content="   ")


class ReviewConsentTests(unittest.TestCase):
    """验收 2：未授权复盘时模型调用次数为零。"""

    def test_review_without_consent_makes_zero_model_calls(self) -> None:
        services, application = seeded_services()
        services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满",
            source=FeedbackSource.RECRUITER,
        )
        model = FakeReviewModel(ReviewAnalysis(summary="不应被调用"))
        service = review_service(services, model)

        for value in (False, None, 1, "yes"):
            with self.subTest(consented=value):
                with self.assertRaises(ReviewConsentRequired):
                    service.review(
                        [application.application_id],
                        resume=make_resume(),
                        consented=value,  # type: ignore[arg-type]
                    )
                self.assertEqual(model.calls, 0)

        # 未授权时也不会创建模型客户端：工厂被替换成会失败的对象。
        with patch(
            "career.review.service.get_chat_model",
            side_effect=AssertionError("未授权不得创建模型客户端"),
        ):
            with self.assertRaises(ReviewConsentRequired):
                JobSearchReviewService(
                    services.applications._repository,
                    services.feedbacks._repository,
                ).review(
                    [application.application_id],
                    resume=make_resume(),
                    consented=False,
                )


class ReviewAnalysisTests(unittest.TestCase):
    """验收 3：事实、假设与缺失信息分开；无依据的发现被剔除。"""

    def test_review_separates_facts_hypotheses_and_drops_unsupported_findings(self) -> None:
        services, application = seeded_services()
        feedback = services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满，未安排面试",
            source=FeedbackSource.RECRUITER,
        )
        analysis = full_analysis(feedback.feedback_id)
        analysis.findings.append(
            ReviewFinding(
                statement="你的技术能力不足",
                evidence=[
                    ReviewEvidenceRef(
                        source=ReviewEvidenceSource.FEEDBACK,
                        reference=feedback.feedback_id,
                        quote="这条引用在反馈里根本不存在",
                    )
                ],
            )
        )
        model = FakeReviewModel(analysis)
        result = review_service(services, model).review(
            [application.application_id], resume=make_resume(), consented=True
        )

        self.assertEqual(model.calls, 1)
        self.assertEqual(result.status, ReviewStatus.NEEDS_REVIEW)
        checked = result.analysis
        self.assertIsNotNone(checked)
        # 无依据的"能力不足"被剔除，只有有依据的那条留下。
        self.assertEqual(
            [finding.statement for finding in checked.findings],
            ["招聘方明确说明岗位已招满"],
        )
        self.assertTrue(any("依据无法核对" in issue for issue in result.issues))
        # 假设与事实分区存放：假设不带 evidence 字段。
        self.assertEqual(len(checked.hypotheses), 1)
        self.assertNotIn("evidence", ReviewHypothesis.model_fields)
        self.assertIn("投递时的具体日期", checked.missing_information)

        # 客观统计由程序计算，且与模型输出无关。
        self.assertEqual(result.statistics.application_count, 1)
        self.assertEqual(result.statistics.status_change_count, 2)
        self.assertEqual(result.statistics.feedback_count, 1)
        self.assertEqual(result.statistics.feedback_source_counts, {"recruiter": 1})

    def test_review_without_confirmed_resume_does_not_fake_a_version(self) -> None:
        """没有已确认简历时不编造版本时间戳，也不影响复盘本身。"""
        services, application = seeded_services()
        feedback = services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满",
            source=FeedbackSource.RECRUITER,
        )
        model = FakeReviewModel(full_analysis(feedback.feedback_id))
        result = review_service(services, model).review(
            [application.application_id], resume=None, consented=True
        )
        self.assertEqual(model.calls, 1)
        # 简历缺失不影响复盘本身：证据齐全时仍是通过状态。
        self.assertEqual(result.status, ReviewStatus.OK)
        # 没有简历就没有版本时间戳；页面会说明"未使用任何已确认简历"。
        self.assertIsNone(result.resume_confirmed_at)
        self.assertTrue(
            any("当前没有已确认简历" in note for note in result.resume_version_notes)
        )

    def test_insufficient_data_skips_model_and_explains_why(self) -> None:
        services = build_business_services()
        application = services.applications.create(make_job("p6b-empty"))
        model = FakeReviewModel(full_analysis("unused"))
        result = review_service(services, model).review(
            [application.application_id], resume=make_resume(), consented=True
        )
        self.assertEqual(model.calls, 0)
        self.assertEqual(result.status, ReviewStatus.INSUFFICIENT_DATA)
        self.assertTrue(result.issues)


class MultiApplicationEvidenceTests(unittest.TestCase):
    """验收 1：多条投递的证据必须各自独立核对，不能跨记录错误引用。"""

    def test_two_applications_have_distinct_evidence_records(self) -> None:
        from career.review.rules import (
            ReviewInput,
            build_evidence_index,
            validate_evidence_ref,
        )
        from career.review.models import ReviewEvidenceRef, ReviewEvidenceSource

        services = build_business_services()
        first_job = make_job("p6b-multi-1")
        second_job = make_job("p6b-multi-2").model_copy(
            update={"title": "数据分析实习生", "company": "远山数据科技"}
        )
        first = services.applications.create(first_job, note="备注一：已核对 JD 要求")
        second = services.applications.create(second_job, note="备注二：通过内推渠道")
        for application, reason in (
            (first, "招聘方邮件：岗位已招满"),
            (second, "面试反馈：更看重统计背景"),
        ):
            services.applications.transition(
                application.application_id,
                ApplicationStatus.SUBMITTED,
                reason=reason,
            )
            services.applications.transition(
                application.application_id,
                ApplicationStatus.REJECTED,
                reason=reason,
            )

        applications = [
            services.applications.get(first.application_id),
            services.applications.get(second.application_id),
        ]
        input_data = ReviewInput(
            applications=applications,
            status_history={
                item.application_id: services.feedbacks.status_events(
                    item.application_id
                )
                for item in applications
            },
            feedbacks={},
        )
        index = build_evidence_index(input_data)

        # 同一来源下的引用键必须全局唯一：以前两条投递都用 "0"/"note"/"title"，
        # 后一条会覆盖前一条。
        for source in (
            ReviewEvidenceSource.STATUS_HISTORY,
            ReviewEvidenceSource.JOB,
            ReviewEvidenceSource.APPLICATION,
        ):
            keys = list(index[source])
            self.assertEqual(len(keys), len(set(keys)), source)

        first_id = first.application_id
        second_id = second.application_id

        # 两条投递的岗位字段各自指向自己的文本，不会串到对方。
        self.assertEqual(
            index[ReviewEvidenceSource.JOB][f"{first_id}#job.title"],
            [first_job.title],
        )
        self.assertEqual(
            index[ReviewEvidenceSource.JOB][f"{second_id}#job.title"],
            [second_job.title],
        )
        self.assertEqual(
            index[ReviewEvidenceSource.APPLICATION][f"{first_id}#note"],
            ["备注一：已核对 JD 要求"],
        )
        self.assertEqual(
            index[ReviewEvidenceSource.APPLICATION][f"{second_id}#note"],
            ["备注二：通过内推渠道"],
        )

        def check(source, reference, quote):
            return validate_evidence_ref(
                ReviewEvidenceRef(
                    source=source, reference=reference, quote=quote
                ),
                index,
            )

        # 各自的记录都能独立核对通过。
        self.assertEqual(
            check(ReviewEvidenceSource.JOB, f"{first_id}#job.title", first_job.title),
            "",
        )
        self.assertEqual(
            check(
                ReviewEvidenceSource.JOB,
                f"{second_id}#job.title",
                second_job.title,
            ),
            "",
        )
        self.assertEqual(
            check(
                ReviewEvidenceSource.APPLICATION,
                f"{first_id}#note",
                "已核对 JD",
            ),
            "",
        )
        # 跨记录错误引用被拒绝：第二条的备注不能挂到第一条上。
        self.assertNotEqual(
            check(
                ReviewEvidenceSource.APPLICATION,
                f"{first_id}#note",
                "通过内推渠道",
            ),
            "",
        )
        self.assertNotEqual(
            check(ReviewEvidenceSource.JOB, f"{second_id}#job.title", first_job.title),
            "",
        )
        # 旧的裸键不再被接受：避免"看起来能过、实际指向别人的记录"。
        self.assertNotEqual(
            check(ReviewEvidenceSource.APPLICATION, "note", "已核对 JD"), ""
        )
        self.assertNotEqual(check(ReviewEvidenceSource.JOB, "title", first_job.title), "")

        # 状态历史同理：同一下标在两条投递里是不同记录。
        self.assertEqual(
            check(
                ReviewEvidenceSource.STATUS_HISTORY,
                f"{first_id}#status-0",
                "岗位已招满",
            ),
            "",
        )
        self.assertNotEqual(
            check(
                ReviewEvidenceSource.STATUS_HISTORY,
                f"{first_id}#status-0",
                "更看重统计背景",
            ),
            "",
        )

    def test_evidence_index_matches_what_the_model_actually_sees(self) -> None:
        """截断之后模型看不到的尾部，不能通过核对。"""
        from career.review.prompts import (
            MAX_FEEDBACK_CHARS_IN_PROMPT,
            TRUNCATION_MARK,
        )
        from career.review.rules import (
            ReviewInput,
            build_evidence_index,
            prompt_feedback_text,
            validate_evidence_ref,
        )

        services = build_business_services()
        application = services.applications.create(make_job("p6b-truncate"))
        head = "A" * (MAX_FEEDBACK_CHARS_IN_PROMPT - 5)
        tail = "TAIL_MARKER_XYZ"
        feedback = services.feedbacks.record(
            application.application_id,
            content=head + tail,
            source=FeedbackSource.RECRUITER,
        )
        input_data = ReviewInput(
            applications=[services.applications.get(application.application_id)],
            status_history={},
            feedbacks={application.application_id: [feedback]},
        )
        index = build_evidence_index(input_data)
        indexed = index[ReviewEvidenceSource.FEEDBACK][feedback.feedback_id][0]

        # 索引内容 == 实际发送给模型的内容（含截断标记）。
        self.assertEqual(indexed, prompt_feedback_text(feedback.content))
        self.assertIn(TRUNCATION_MARK, indexed)
        self.assertLess(len(indexed), len(feedback.content))
        # 原记录未被截断。
        self.assertEqual(len(feedback.content), len(head + tail))

        def check(quote):
            return validate_evidence_ref(
                ReviewEvidenceRef(
                    source=ReviewEvidenceSource.FEEDBACK,
                    reference=feedback.feedback_id,
                    quote=quote,
                ),
                index,
            )

        self.assertEqual(check("AAAA"), "")
        # 模型没看到的部分（原记录的尾部）不能作为依据。
        self.assertNotEqual(check(tail), "")


class SummaryRebuildTests(unittest.TestCase):
    """验收 2：摘要不能绕过依据校验。"""

    def test_summary_is_rebuilt_when_findings_are_dropped(self) -> None:
        from career.review.rules import (
            ReviewInput,
            build_evidence_index,
            has_usable_content,
            validate_analysis,
        )

        services, application = seeded_services()
        feedback = services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满",
            source=FeedbackSource.RECRUITER,
        )
        input_data = ReviewInput(
            applications=[services.applications.get(application.application_id)],
            status_history={
                application.application_id: services.feedbacks.status_events(
                    application.application_id
                )
            },
            feedbacks={application.application_id: [feedback]},
        )
        index = build_evidence_index(input_data)
        analysis = ReviewAnalysis(
            summary="模型原始总结，引用了被剔除的虚构结论",
            findings=[
                ReviewFinding(
                    statement="你的技术能力不足",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=feedback.feedback_id,
                            quote="这条引用在反馈里根本不存在",
                        )
                    ],
                )
            ],
            missing_information=["投递时的具体日期"],
        )
        checked = validate_analysis(analysis, index)

        # 发生剔除后不再采用模型原始总结，改由程序重建。
        self.assertNotEqual(checked.analysis.summary, analysis.summary)
        self.assertIn("由程序按核对结果生成", checked.analysis.summary)
        self.assertTrue(
            any("模型总结可能引用被剔除的内容" in issue for issue in checked.issues)
        )
        # 只剩 missing_information 时不算"有有效内容"：摘要不能单独撑起一次复盘。
        self.assertFalse(has_usable_content(checked.analysis))

    def test_review_fails_when_only_summary_survives(self) -> None:
        """模型只给摘要（外加一条被剔除的发现）时必须返回 failed。"""
        services, application = seeded_services()
        feedback = services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满",
            source=FeedbackSource.RECRUITER,
        )
        analysis = ReviewAnalysis(
            summary="这段过程看起来还不错，建议继续努力。",
            findings=[
                ReviewFinding(
                    statement="招聘方认为你不够主动",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=feedback.feedback_id,
                            quote="数据里没有这句话",
                        )
                    ],
                )
            ],
        )
        model = FakeReviewModel(analysis)
        result = review_service(services, model).review(
            [application.application_id], resume=make_resume(), consented=True
        )
        self.assertEqual(model.calls, 1)
        self.assertEqual(result.status, ReviewStatus.FAILED)
        self.assertIsNone(result.analysis)
        self.assertTrue(result.issues)


class SystemReasonTests(unittest.TestCase):
    """验收 3：系统流程日志不算真实反馈，不能撑起一次复盘。"""

    def test_only_system_reasons_returns_insufficient_data_without_model(self) -> None:
        services = build_business_services()
        application = services.applications.create(make_job("p6b-system-only"))
        # 完全复刻页面按钮与审批服务写入的原因。
        services.applications.transition(
            application.application_id,
            ApplicationStatus.SUBMITTED,
            reason="本地模拟投递审批通过（task_id=p6b-task-1）",
        )
        services.applications.transition(
            application.application_id,
            ApplicationStatus.INTERVIEWING,
            reason="页面手动推进（本地模拟）",
        )
        model = FakeReviewModel(ReviewAnalysis(summary="不应被调用"))
        result = review_service(services, model).review(
            [application.application_id], resume=make_resume(), consented=True
        )

        self.assertEqual(model.calls, 0)
        self.assertEqual(result.status, ReviewStatus.INSUFFICIENT_DATA)
        self.assertIn("系统自动写入的流程记录", result.message)
        # 状态历史仍然进入确定性统计与展示，只是不作为分析素材。
        self.assertEqual(result.statistics.status_change_count, 2)
        self.assertEqual(result.statistics.status_counts, {"interviewing": 1})

        # 补一条真实反馈后就能复盘：判断的是"有没有真实素材"，不是"有没有记录"。
        services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满",
            source=FeedbackSource.RECRUITER,
        )
        self.assertGreater(
            review_service(services, FakeReviewModel(full_analysis("x"))).review(
                [application.application_id], consented=True
            ).statistics.feedback_count,
            0,
        )


class ReviewFailureTests(unittest.TestCase):
    """验收 6：复盘失败不破坏原有投递记录与反馈。"""

    def test_model_failure_keeps_application_and_feedback_untouched(self) -> None:
        services, application = seeded_services()
        feedback = services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满",
            source=FeedbackSource.RECRUITER,
        )
        before_app = services.applications.get(application.application_id)
        before_events = services.feedbacks.status_events(application.application_id)
        before_feedback = services.feedbacks.list_by_application(
            application.application_id
        )

        model = FakeReviewModel(raises=RuntimeError("synthetic model failure"))
        result = review_service(services, model).review(
            [application.application_id], resume=make_resume(), consented=True
        )
        self.assertEqual(model.calls, 1)
        self.assertEqual(result.status, ReviewStatus.FAILED)
        self.assertTrue(result.issues)
        # 统计仍然给出（失败也能看到客观事实）。
        self.assertEqual(result.statistics.feedback_count, 1)

        self.assertEqual(
            services.applications.get(application.application_id), before_app
        )
        self.assertEqual(
            services.feedbacks.status_events(application.application_id),
            before_events,
        )
        self.assertEqual(
            services.feedbacks.list_by_application(application.application_id),
            before_feedback,
        )
        self.assertEqual(
            services.feedbacks.list_by_application(application.application_id)[0].feedback_id,
            feedback.feedback_id,
        )


class SearchPrefillTests(unittest.TestCase):
    """验收 4：采纳建议只预填表单，不自动查询。"""

    def test_partial_adoption_builds_valid_query_without_searching(self) -> None:
        suggestion = SearchSuggestion(
            suggestion_id="suggestion-1",
            keyword="后端开发",
            cities=["杭州", "上海"],
            recruit_types=[RecruitType.INTERN],
            rationale="与历史投递方向一致",
        )
        # 只采纳城市：关键词与招聘类型不带上。
        partial = build_prefill(
            suggestion, adopt_keyword=False, adopt_recruit_types=False
        )
        self.assertEqual(partial.keyword, "")
        self.assertEqual(partial.cities_text, "杭州、上海")
        self.assertEqual(partial.recruit_types, ())
        query = partial.as_query()
        self.assertIsInstance(query, JobQuery)
        self.assertEqual(query.cities, ["杭州", "上海"])
        self.assertIsNone(query.keyword)
        self.assertEqual(query.recruit_types, [])

        # 一个都不采纳 → 明确报错，而不是悄悄带入全部参数。
        with self.assertRaises(SearchPrefillError):
            build_prefill(
                suggestion,
                adopt_keyword=False,
                adopt_cities=False,
                adopt_recruit_types=False,
            )

    def test_job_search_page_prefills_once_and_never_auto_searches(self) -> None:
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)

        calls: list[JobQuery] = []

        class FakeJobService:
            """真实页面会调用构造函数与 search；这里只记录查询，不发请求。"""

            def __init__(self) -> None:
                self.calls = calls

            def search(self, query, sources=None):
                self.calls.append(query)
                return JobServiceResult(
                    results={
                        source: JobSearchResult(
                            source=source,
                            status=JobSearchStatus.EMPTY,
                            message="合成空结果：预填后没有自动查询",
                        )
                        for source in sources
                    }
                )

        prefill = prefill_payload(
            build_prefill(
                SearchSuggestion(
                    suggestion_id="suggestion-2",
                    keyword="后端开发",
                    cities=["杭州"],
                    recruit_types=[RecruitType.INTERN],
                )
            )
        )
        # 只在首次运行前写入待应用参数，模拟"在复盘页点了一次采纳"。
        script = (
            "import streamlit as st\n"
            "if not st.session_state.get('_p6b_prefill_seeded'):\n"
            f"    st.session_state[{JOB_SEARCH_PREFILL_KEY!r}] = {prefill!r}\n"
            "    st.session_state['_p6b_prefill_seeded'] = True\n"
            "from career.job_search_page import render_job_search_page\n"
            "render_job_search_page()\n"
        )
        with patch("career.job_search_page.JobService", side_effect=FakeJobService):
            at = AppTest.from_string(script).run(timeout=30)
            self.assertEqual(list(at.exception), [])
            # 预填生效，且没有发起任何查询。
            self.assertEqual(at.session_state["job_keyword_input"], "后端开发")
            self.assertEqual(at.session_state["job_cities_input"], "杭州")
            self.assertEqual(at.session_state["job_types_input"], ["intern"])
            self.assertEqual(calls, [])
            self.assertIn("未自动搜索", "\n".join(str(item.value) for item in at.info))
            # 待应用参数已被消费。
            self.assertNotIn(JOB_SEARCH_PREFILL_KEY, at.session_state)

            # 普通 rerun 不会再次应用旧参数，也不会重复提示。
            at.run(timeout=30)
            self.assertEqual(list(at.exception), [])
            self.assertEqual(calls, [])
            # 第二次 rerun 不会再弹一次预填提示，也不会覆盖用户已改的表单值。
            notice_text = "\n".join(str(item.value) for item in at.info)
            self.assertEqual(notice_text.count("未自动搜索"), 0)
            self.assertEqual(
                [item for item in at.text_input if item.label == "岗位关键词"][0].value,
                "后端开发",
            )

            # 用户改写表单后手动点击“搜索”才查询，且用的是用户改后的值。
            keyword_input = [
                item for item in at.text_input if item.label == "岗位关键词"
            ][0]
            keyword_input.set_value("数据分析")
            [item for item in at.button if item.label == "搜索"][0].click().run(
                timeout=30
            )
            self.assertEqual(list(at.exception), [])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0].keyword, "数据分析")
            self.assertEqual(calls[0].cities, ["杭州"])


class FeedbackPageTests(unittest.TestCase):
    """验收 1（页面侧）：终态投递可在页面上补充反馈，且状态不变。"""

    def test_application_page_records_feedback_without_advancing_status(self) -> None:
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        checkpoint = Path(folder.name) / "feedback-checkpoint.db"
        script = (
            "from tests.test_application_page import seed_application_scene\n"
            f"seed_application_scene(approval_checkpoint_path={str(checkpoint)!r})\n"
            "from career.application_page import render_application_page\n"
            "render_application_page()\n"
        )
        at = AppTest.from_string(script).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        services = at.session_state[BUSINESS_SERVICES_KEY]

        # 先创建一条草稿投递，再由服务推进到终态 rejected（模拟真实审批/状态推进）。
        job_ids = list(at.session_state["_a4_application_job_ids"])
        [
            item for item in at.selectbox
            if item.label == "选择岗位（来自导入岗位库或搜索结果）"
        ][0].select(job_ids[0]).run(timeout=30)
        [item for item in at.button if item.label == "创建投递记录（本地模拟）"][0].click().run(
            timeout=30
        )
        self.assertEqual(list(at.exception), [])
        application = services.applications.list_by_user()[0]
        services.applications.transition(
            application.application_id,
            ApplicationStatus.SUBMITTED,
            reason="通过模拟投递审批提交",
        )
        services.applications.transition(
            application.application_id,
            ApplicationStatus.REJECTED,
            reason="招聘方邮件：岗位已招满",
        )
        before = services.applications.get(application.application_id)
        at.run(timeout=30)
        self.assertEqual(list(at.exception), [])

        # 状态历史与反馈表单都出现在页面上。
        labels = "\n".join(str(item.label) for item in at.expander)
        self.assertIn("投递状态历史", labels)
        self.assertIn("补充反馈（不改变投递状态）", labels)
        self.assertIn("已记录的反馈", labels)

        content_area = [
            item for item in at.text_area if item.label == "反馈内容"
        ][0]
        content_area.set_value("招聘方邮件说明岗位已招满，未安排面试")
        [
            item for item in at.button
            if item.label == "保存反馈（不改变投递状态）"
        ][0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(list(at.error), [])

        rows = services.feedbacks.list_by_application(application.application_id)
        self.assertEqual(len(rows), 1)
        # 表单默认来源是"招聘方反馈"（页面第一个选项），与测试输入一致。
        self.assertEqual(rows[0].source, FeedbackSource.RECRUITER)
        self.assertEqual(rows[0].content, "招聘方邮件说明岗位已招满，未安排面试")
        # 终态投递的状态与更新时间都没有因为补反馈而改变。
        after = services.applications.get(application.application_id)
        self.assertEqual(after.status, ApplicationStatus.REJECTED)
        self.assertEqual(after.updated_at, before.updated_at)

        # 空内容保存被拒绝，页面给出错误且不新增记录。
        [
            item for item in at.button
            if item.label == "保存反馈（不改变投递状态）"
        ][0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertTrue(any("保存反馈失败" in str(item.value) for item in at.error))
        self.assertEqual(
            len(services.feedbacks.list_by_application(application.application_id)), 1
        )


class ReviewPageTests(unittest.TestCase):
    """验收 2/3（页面侧）：未授权按钮不可用；结果分区展示事实与假设。"""

    def test_review_page_requires_consent_and_renders_separated_sections(self) -> None:
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=runtime)
        self.addCleanup(folder.cleanup)
        checkpoint = Path(folder.name) / "review-checkpoint.db"
        script = (
            "from tests.test_application_page import seed_application_scene\n"
            f"seed_application_scene(approval_checkpoint_path={str(checkpoint)!r})\n"
            "from career.review_page import render_review_page\n"
            "render_review_page()\n"
        )
        at = AppTest.from_string(script).run(timeout=30)
        self.assertEqual(list(at.exception), [])
        services = at.session_state[BUSINESS_SERVICES_KEY]

        # 没有投递记录时明确提示，而不是给出空复盘。
        self.assertTrue(
            any("还没有投递记录" in str(item.value) for item in at.info)
        )

        job_ids = list(at.session_state["_a4_application_job_ids"])
        from career.jobs.models import Job

        library = at.session_state["manual_job_store"]
        job = next(item for item in library.jobs if item.identity == job_ids[0])
        application = services.applications.create(job)
        services.applications.transition(
            application.application_id,
            ApplicationStatus.SUBMITTED,
            reason="通过模拟投递审批提交",
        )
        services.applications.transition(
            application.application_id,
            ApplicationStatus.REJECTED,
            reason="招聘方邮件：岗位已招满",
        )
        feedback = services.feedbacks.record(
            application.application_id,
            content="招聘方邮件说明岗位已招满，未安排面试",
            source=FeedbackSource.RECRUITER,
        )

        # 未勾选授权时按钮不可用；勾选后才可用。
        at.run(timeout=30)
        self.assertEqual(list(at.exception), [])
        consent = [
            item for item in at.checkbox
            if item.label.startswith("我已知悉并同意")
        ][0]
        self.assertTrue(
            [item for item in at.button if item.label == "开始 AI 复盘"][0].disabled
        )
        consent.check().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertFalse(
            [item for item in at.button if item.label == "开始 AI 复盘"][0].disabled
        )

        # 用 Fake Model 走完整链路：事实区、假设区、缺失信息、搜索建议分区渲染。
        model = FakeReviewModel(full_analysis(feedback.feedback_id))
        from career.review.service import JobSearchReviewService as Service

        original_review = Service.review

        def patched_review(self, application_ids, **kwargs):
            kwargs["consented"] = True
            return original_review(
                Service(
                    self._applications, self._feedbacks, model=model,
                    clock=lambda: NOW,
                ),
                application_ids,
                **kwargs,
            )

        with patch.object(Service, "review", patched_review):
            [
                item for item in at.multiselect
                if item.label == "选择要复盘的投递记录（可多选）"
            ][0].set_value([application.application_id]).run(timeout=30)
            self.assertEqual(list(at.exception), [])
            [
                item for item in at.button if item.label == "开始 AI 复盘"
            ][0].click().run(timeout=30)
        self.assertEqual(list(at.exception), [])
        self.assertEqual(model.calls, 1)
        rendered = "\n".join(
            str(item.value) for item in at.markdown
        ) + "\n".join(str(item.value) for item in at.caption)
        self.assertIn("有依据的问题与发现", rendered)
        self.assertIn("尚未证实的可能原因", rendered)
        self.assertIn("需要进一步补充的信息", rendered)
        self.assertIn("客观统计（由程序计算，不来自模型）", rendered)
        # 复盘不改动投递记录。
        self.assertEqual(
            services.applications.get(application.application_id).status,
            ApplicationStatus.REJECTED,
        )


class ReminderTests(unittest.TestCase):
    """验收 5：提醒读取真实业务状态，且不修改任何记录。"""

    def test_reminders_read_live_state_without_writing(self) -> None:
        now = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)
        repository = MemoryScheduleRepository()
        schedule = ScheduleService(repository)
        for item_id, title, kind, offset_hours in (
            ("p6b-interview-soon", "A 公司技术面试", ScheduleKind.INTERVIEW, 5),
            ("p6b-exam-later", "B 公司笔试", ScheduleKind.EXAM, 30),
            ("p6b-course", "数据库系统（必修课）", ScheduleKind.COURSE, 2),
        ):
            start = now + timedelta(hours=offset_hours)
            schedule.create(
                ScheduleItem(
                    item_id=item_id,
                    title=title,
                    kind=kind,
                    flexibility=ScheduleFlexibility.FIXED,
                    time_range=TimeRange(start=start, end=start + timedelta(hours=1)),
                    created_at=now,
                    updated_at=now,
                )
            )
        before = [item.model_copy(deep=True) for item in repository.list_all()]

        summary = ReminderService(
            schedule_service=schedule, clock=lambda: now
        ).summarize()

        groups = {group.kind: group for group in summary.groups}
        interviews = groups[ReminderKind.UPCOMING_INTERVIEW]
        self.assertTrue(interviews.available)
        # 只有 24 小时内的面试与笔试；课程与 30 小时后的笔试不出现。
        self.assertEqual(
            [item.reference_id for item in interviews.items], ["p6b-interview-soon"]
        )
        # 未接入的数据源明确标记不可用，而不是显示成"没有待办"。
        self.assertFalse(groups[ReminderKind.PENDING_APPROVAL].available)
        self.assertFalse(groups[ReminderKind.PLANNING_CONFIRMATION].available)
        self.assertIn(
            ReminderKind.PENDING_APPROVAL, summary.unavailable_kinds
        )
        # 只读：日程仓储内容完全没变。
        self.assertEqual(repository.list_all(), before)

    def test_reminders_read_pending_approvals_and_planning_tasks(self) -> None:
        """审批与规划两类提醒读取真实业务状态；已决定/已登记的不再提醒。"""
        from career.workflows.planning_state import (
            PlanningOutcome,
            PlanningRun,
            PlanningTask,
            PlanningTaskRecord,
            TargetSchedule,
            WaitingType,
        )

        class FakePlanningStore:
            def __init__(self, records):
                self.records = records

            def list_task_records(self, *, limit=50):
                return self.records[:limit]

        class FakePlanningWorkflow:
            def __init__(self, runs):
                self.runs = runs

            def inspect(self, task_id):
                return self.runs[task_id]

        def record(task_id: str, title: str) -> PlanningTaskRecord:
            now = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)
            target_range = TimeRange(
                start=now + timedelta(hours=30), end=now + timedelta(hours=31)
            )
            task = PlanningTask(
                task_id=task_id,
                target=TargetSchedule(title=title, time_range=target_range),
                candidate_windows=[target_range],
            )
            return PlanningTaskRecord(task=task, created_at=now, updated_at=now)

        runs = {
            "task-confirm": PlanningRun(
                task_id="task-confirm",
                waiting_type=WaitingType.CANDIDATE_SELECTION,
                plan_version=1,
            ),
            "task-reply": PlanningRun(
                task_id="task-reply",
                waiting_type=WaitingType.RECRUITER_REPLY,
                plan_version=2,
            ),
            "task-manual": PlanningRun(
                task_id="task-manual",
                outcome=PlanningOutcome.MANUAL_REVIEW,
                manual_reasons=["两个方案都被拒绝"],
            ),
            "task-registered": PlanningRun(
                task_id="task-registered",
                outcome=PlanningOutcome.REGISTERED,
                plan_version=3,
            ),
        }
        store = FakePlanningStore(
            [
                record("task-confirm", "A 公司面试改期"),
                record("task-reply", "B 公司一面"),
                record("task-manual", "C 公司终面"),
                record("task-registered", "D 公司笔试"),
            ]
        )
        summary = ReminderService(
            planning_store=store,
            planning_workflow=FakePlanningWorkflow(runs),
            clock=lambda: datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc),
        ).summarize()
        groups = {group.kind: group for group in summary.groups}

        confirmation = groups[ReminderKind.PLANNING_CONFIRMATION]
        self.assertTrue(confirmation.available)
        self.assertEqual(
            [item.reference_id for item in confirmation.items], ["task-confirm"]
        )
        self.assertEqual(
            [item.reference_id for item in groups[ReminderKind.RECRUITER_REPLY].items],
            ["task-reply"],
        )
        manual = groups[ReminderKind.PLANNING_MANUAL]
        self.assertEqual([item.reference_id for item in manual.items], ["task-manual"])
        self.assertIn("两个方案都被拒绝", manual.items[0].detail)
        # 已登记的任务不再出现在任何一类提醒里。
        all_ids = {
            item.reference_id
            for group in summary.groups
            for item in group.items
        }
        self.assertNotIn("task-registered", all_ids)

    def test_reminders_list_only_undecided_approval_tasks(self) -> None:
        """已批准/已拒绝的审批任务不再算"等待人工审批"。"""
        from types import SimpleNamespace

        from career.workflows.state import (
            ApprovalDecision,
            ApprovalTask,
            ApprovalTaskRecord,
            RunStage,
        )

        def view(task_id: str, stage: RunStage, decision=None):
            task = ApprovalTask(
                task_id=task_id,
                application_id="app-1",
                material_version=1,
                material_id="mat-1",
                action="submit_application",
            )
            record = ApprovalTaskRecord(
                task=task, decision=decision, created_at=NOW
            )
            return SimpleNamespace(
                task=task,
                record=record,
                run=SimpleNamespace(stage=stage),
                receipt=None,
                stale_reason="",
            )

        class FakeApprovalService:
            def __init__(self, views):
                self.views = views

            def list_task_views(self, *, limit=50):
                return self.views[:limit]

        # 一条仍在等待、一条已批准、一条已拒绝。
        service = FakeApprovalService(
            [
                view("task-pending", RunStage.AWAITING_APPROVAL),
                view("task-approved", RunStage.FINISHED, ApprovalDecision.APPROVED),
                view("task-rejected", RunStage.FINISHED, ApprovalDecision.REJECTED),
            ]
        )
        group = next(
            item
            for item in ReminderService(
                approval_service=service, clock=lambda: NOW
            ).summarize().groups
            if item.kind is ReminderKind.PENDING_APPROVAL
        )
        self.assertTrue(group.available)
        self.assertEqual(
            [item.reference_id for item in group.items], ["task-pending"]
        )
        # 提醒只读：审批服务没有被要求做任何决定。
        self.assertEqual(len(service.views), 3)


    def test_planning_reminders_prefer_current_target_and_flag_scan_limits(self) -> None:
        """重规划后使用 run.target；命中扫描上限或部分失败时明确说明。"""
        from types import SimpleNamespace

        from career.reminders.service import PLANNING_SCAN_LIMIT
        from career.workflows.planning_state import (
            PlanningOutcome,
            PlanningRun,
            PlanningTask,
            PlanningTaskRecord,
            TargetSchedule,
            WaitingType,
        )

        now = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)

        def record(task_id: str, title: str) -> PlanningTaskRecord:
            original = TimeRange(
                start=now + timedelta(hours=30), end=now + timedelta(hours=31)
            )
            task = PlanningTask(
                task_id=task_id,
                target=TargetSchedule(title=title, time_range=original),
                candidate_windows=[original],
            )
            return PlanningTaskRecord(task=task, created_at=now, updated_at=now)

        # 重规划后 run.target 与原始任务目标不同：提醒必须用新的那个。
        moved_range = TimeRange(
            start=now + timedelta(hours=48), end=now + timedelta(hours=49)
        )
        runs = {
            "task-moved": PlanningRun(
                task_id="task-moved",
                waiting_type=WaitingType.CANDIDATE_SELECTION,
                plan_version=2,
                target=TargetSchedule(title="A 公司面试（已改期）", time_range=moved_range),
            ),
            # 没有 run.target 时回退到原始任务目标。
            "task-fallback": PlanningRun(
                task_id="task-fallback",
                waiting_type=WaitingType.RECRUITER_REPLY,
                plan_version=1,
            ),
        }

        class Store:
            def __init__(self, records):
                self.records = records

            def list_task_records(self, *, limit=50):
                return self.records[:limit]

        class Workflow:
            def __init__(self, runs, failing=()):
                self.runs = runs
                self.failing = set(failing)

            def inspect(self, task_id):
                if task_id in self.failing:
                    raise RuntimeError("synthetic inspect failure")
                return self.runs[task_id]

        records = [record("task-moved", "A 公司面试"), record("task-fallback", "B 公司一面")]
        summary = ReminderService(
            planning_store=Store(records),
            planning_workflow=Workflow(runs),
            clock=lambda: now,
        ).summarize()
        groups = {group.kind: group for group in summary.groups}

        confirmation = groups[ReminderKind.PLANNING_CONFIRMATION]
        self.assertTrue(confirmation.available)
        self.assertEqual(len(confirmation.items), 1)
        self.assertIn("已改期", confirmation.items[0].title)
        self.assertEqual(confirmation.items[0].due_at, moved_range.start)

        reply = groups[ReminderKind.RECRUITER_REPLY]
        self.assertEqual(len(reply.items), 1)
        # 回退到原始任务目标（30 小时后）。
        self.assertEqual(reply.items[0].due_at, now + timedelta(hours=30))

        # 命中扫描上限：必须说明"只扫描了最近 N 条、可能不完整"。
        many = [record(f"task-{index}", f"任务 {index}") for index in range(PLANNING_SCAN_LIMIT)]
        many_runs = {
            item.task.task_id: PlanningRun(
                task_id=item.task.task_id,
                waiting_type=WaitingType.CANDIDATE_SELECTION,
                plan_version=1,
            )
            for item in many
        }
        capped = ReminderService(
            planning_store=Store(many),
            planning_workflow=Workflow(many_runs),
            clock=lambda: now,
        ).summarize()
        capped_group = next(
            group
            for group in capped.groups
            if group.kind is ReminderKind.PLANNING_CONFIRMATION
        )
        self.assertIn(f"最近 {PLANNING_SCAN_LIMIT} 条", capped_group.message)
        self.assertIn("可能不完整", capped_group.message)
        self.assertTrue(capped_group.truncated)

        # 部分失败：已读取的条目照常展示，同时标记部分不可用并说明条数。
        partial = ReminderService(
            planning_store=Store(records),
            planning_workflow=Workflow(runs, failing={"task-fallback"}),
            clock=lambda: now,
        ).summarize()
        partial_confirmation = next(
            group
            for group in partial.groups
            if group.kind is ReminderKind.PLANNING_CONFIRMATION
        )
        self.assertFalse(partial_confirmation.available)
        self.assertEqual(len(partial_confirmation.items), 1)
        self.assertIn("读取进度失败", partial_confirmation.message)

    def test_reminder_failure_is_reported_not_hidden(self) -> None:
        class BrokenSchedule:
            def list_between(self, window):
                raise RuntimeError("synthetic schedule failure")

        with self.assertLogs("careerflow", level="WARNING") as captured:
            summary = ReminderService(
                schedule_service=BrokenSchedule(),
                clock=lambda: datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc),
            ).summarize()
        group = next(
            item
            for item in summary.groups
            if item.kind is ReminderKind.UPCOMING_INTERVIEW
        )
        self.assertFalse(group.available)
        self.assertIn("暂时无法读取", group.message)
        self.assertNotIn("synthetic schedule failure", group.message)
        self.assertIn("synthetic schedule failure", "\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()
