"""P6-C7 求职复盘 HTTP 验收：真实服务 + 内存仓储 + Fake 模型（不调用外部模型）。"""
from __future__ import annotations

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.business_services import build_business_services
from career.db.models import ApplicationStatus
from career.feedback.models import FeedbackSource
from career.jobs.models import Job, RecruitType
from career.mail.event_repository import MemoryMailEventRepository
from career.resume_store import StoredResumeVersion, confirmed_resume_fingerprint
from career.review.models import (
    ReviewAnalysis,
    ReviewEvidenceRef,
    ReviewEvidenceSource,
    ReviewFinding,
    ReviewHypothesis,
    ResumeAdvice,
    SearchSuggestion,
)
from career.review.service import JobSearchReviewService
from career.review.workspace_service import ReviewWorkspaceService
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ResumeProfile,
    Skill,
)
from tests._test_env import TEST_TMP_ROOT, mark_submitted_for_test

NOW = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)


def make_job(
    source_job_id: str,
    *,
    title: str = "后端开发实习生",
    company: str = "青禾合成科技有限公司",
) -> Job:
    return Job(
        source="job_radar",
        source_job_id=source_job_id,
        title=title,
        company=company,
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="合成岗位描述：维护后端接口与离线测试。",
        requirements="合成岗位要求：熟悉 Python 与 SQL。",
        source_url=f"https://example.invalid/p6c7/{source_job_id}",
    )


def make_confirmed_resume(
    *, confirmed_at: datetime, skill: str = "Python", label: str = "版本"
) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
            skills=[Skill(name=skill, evidence=f"技能：{skill}")],
            projects=[],
        ),
        preferences=JobPreferences(target_roles=["后端开发"], target_cities=["杭州"]),
        confirmed_at=confirmed_at,
    )


def make_version(
    version_number: int, *, confirmed_at: datetime, skill: str = "Python"
) -> StoredResumeVersion:
    snapshot = make_confirmed_resume(confirmed_at=confirmed_at, skill=skill)
    return StoredResumeVersion(
        version_id=f"resume-version-{version_number}",
        version_number=version_number,
        filename="synthetic-p6c7.pdf",
        snapshot=snapshot,
        source_revision=version_number,
        source_digest=f"source-digest-{version_number}",
        content_fingerprint=confirmed_resume_fingerprint(snapshot),
        page_count=1,
        confirmed_at=confirmed_at,
        created_at=confirmed_at,
    )


class MutableResumeProvider:
    def __init__(self, version: StoredResumeVersion | None) -> None:
        self.version = version

    def get_active_version(self) -> StoredResumeVersion | None:
        return self.version


class FakeReviewModel:
    """记录调用次数与消息的 Fake 结构化模型。"""

    def __init__(self) -> None:
        self.output = None
        self.raises: Exception | None = None
        self.on_invoke = None
        self.calls = 0
        self.messages: list = []

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        self.messages.append(messages)
        if self.on_invoke is not None:
            self.on_invoke()
        if self.raises is not None:
            raise self.raises
        return self.output


class P6C7ReviewApiTests(unittest.TestCase):
    def setUp(self) -> None:
        runtime = TEST_TMP_ROOT
        runtime.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="p6c7-", dir=runtime)
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.now = NOW
        self.clock = lambda: self.now
        self.model = FakeReviewModel()
        self.version1 = make_version(1, confirmed_at=NOW - timedelta(days=3))
        self.version2 = make_version(
            2, confirmed_at=NOW - timedelta(hours=1), skill="Python、SQL"
        )
        self.resumes = MutableResumeProvider(self.version1)
        self.services = build_business_services(
            storage_backend="memory",
            approval_checkpoint_path=self.tmp_path / "approval-checkpoint.db",
        )
        self.services.applications._clock = self.clock
        self.services.feedbacks._clock = self.clock
        self.reviewer = JobSearchReviewService(
            self.services.applications._repository,
            self.services.feedbacks._repository,
            model=self.model,
            clock=self.clock,
        )
        self.workspace = ReviewWorkspaceService(
            applications=self.services.applications._repository,
            feedbacks=self.services.feedbacks,
            resume_provider=self.resumes,
            reviewer=self.reviewer,
            clock=self.clock,
        )
        self.app = create_app(
            services=self.services,
            assistant_store_path=str(self.tmp_path / "assistant.db"),
            resume_store_path=str(self.tmp_path / "resume.db"),
            review_workspace=self.workspace,
            mail_event_repository=MemoryMailEventRepository(),
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    # ---------- 测试数据 ----------

    def seed_application(
        self,
        suffix: str,
        *,
        days_ago: int,
        transitions: list[tuple[str, str]] | None = None,
        note: str = "",
        title: str | None = None,
        company: str | None = None,
        resume_confirmed_at: datetime | None = None,
    ):
        created = NOW - timedelta(days=days_ago)
        self.now = created
        application = self.services.applications.create(
            make_job(
                f"p6c7-{suffix}",
                title=title or f"后端开发实习生-{suffix}",
                company=company or f"青禾合成公司-{suffix}",
            ),
            note=note,
            resume_confirmed_at=(
                resume_confirmed_at
                if resume_confirmed_at is not None
                else self.version1.snapshot.confirmed_at
            ),
        )
        elapsed = 0
        for to_status, reason in transitions or []:
            elapsed += 1
            self.now = created + timedelta(minutes=elapsed)
            if to_status == ApplicationStatus.SUBMITTED.value:
                application = mark_submitted_for_test(
                    self.services,
                    application.application_id,
                    reason=reason,
                    occurred_at=self.now,
                )
            else:
                application = self.services.applications.transition(
                    application.application_id,
                    ApplicationStatus(to_status),
                    reason=reason,
                )
        self.now = NOW
        return self.services.applications.get(application.application_id)

    def add_feedback(
        self, application_id: str, content: str, source: FeedbackSource
    ):
        return self.services.feedbacks.record(
            application_id, content=content, source=source, occurred_at=self.now
        )

    def prepare(self, ids: list[str]) -> dict:
        response = self.client.post("/api/review/prepare", json={"application_ids": ids})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def run_review(self, ids: list[str], digest: str, *, consented=True):
        return self.client.post(
            "/api/review/run",
            json={
                "application_ids": ids,
                "consented": consented,
                "consent_digest": digest,
            },
        )

    def seed_two_reviewable(self):
        first = self.seed_application(
            "a",
            days_ago=2,
            transitions=[
                ("submitted", "页面手动推进（本地模拟）"),
                ("interviewing", "招聘方邮件：安排一面"),
            ],
        )
        second = self.seed_application(
            "b",
            days_ago=4,
            transitions=[
                ("submitted", "页面手动推进（本地模拟）"),
                ("rejected", "招聘方邮件：岗位已招满"),
            ],
        )
        fb_a = self.add_feedback(
            first.application_id,
            "招聘方邮件：岗位已招满，感谢投递。",
            FeedbackSource.RECRUITER,
        )
        fb_b = self.add_feedback(
            second.application_id,
            "个人复盘：项目描述缺少量化结果。",
            FeedbackSource.SELF_REVIEW,
        )
        return first, second, fb_a, fb_b

    # ---------- 1. 统计与时间范围 ----------

    def test_overview_ranges_use_created_at_and_current_status(self):
        recent_interview = self.seed_application(
            "recent-interview",
            days_ago=2,
            transitions=[
                ("submitted", "页面手动推进（本地模拟）"),
                ("interviewing", "招聘方邮件：安排一面"),
            ],
        )
        recent_offer = self.seed_application(
            "recent-offer",
            days_ago=5,
            transitions=[
                ("submitted", "页面手动推进（本地模拟）"),
                ("interviewing", "招聘方邮件：进入面试"),
                ("offered", "招聘方邮件：发放 Offer"),
            ],
        )
        mid_reject = self.seed_application(
            "mid-reject",
            days_ago=20,
            transitions=[
                ("submitted", "页面手动推进（本地模拟）"),
                ("rejected", "招聘方邮件：岗位已招满"),
            ],
        )
        self.seed_application(
            "old-offer",
            days_ago=45,
            transitions=[
                ("submitted", "页面手动推进（本地模拟）"),
                ("interviewing", "招聘方邮件：面试通过"),
                ("offered", "招聘方邮件：发放 Offer"),
            ],
        )
        self.now = NOW
        # 为 7 天 / 30 天 / 全部记录添加不同来源反馈（按 occurred_at 落在 NOW）
        for application, content, source in (
            (recent_interview, "招聘方邮件：安排一面补充说明。", FeedbackSource.RECRUITER),
            (recent_offer, "我的总结：面试表达需要更简洁。", FeedbackSource.SELF_REVIEW),
            (mid_reject, "转述：听说岗位已招满。", FeedbackSource.UNKNOWN),
        ):
            self.add_feedback(application.application_id, content, source)

        seven = self.client.get("/api/review/overview?range=7d")
        self.assertEqual(seven.status_code, 200, seven.text)
        seven_body = seven.json()
        self.assertEqual(seven_body["range"], "7d")
        self.assertEqual(seven_body["statistics"]["application_count"], 2)
        self.assertEqual(seven_body["statistics"]["status_counts"], {
            "draft": 0,
            "submitted": 0,
            "interviewing": 1,
            "offered": 1,
            "rejected": 0,
            "cancelled": 0,
        })
        self.assertEqual(seven_body["statistics"]["interviewing_count"], 1)
        self.assertEqual(seven_body["statistics"]["offered_count"], 1)
        self.assertEqual(seven_body["statistics"]["feedback_count"], 2)
        self.assertEqual(seven_body["statistics"]["recruiter_feedback_count"], 1)
        self.assertEqual(seven_body["statistics"]["feedback_source_counts"]["unknown"], 0)
        self.assertEqual(seven_body["statistics"]["applications_without_feedback"], 0)
        self.assertEqual(seven_body["statistics"]["status_change_count"], 5)
        start7 = datetime.fromisoformat(seven_body["range_start"].replace("Z", "+00:00"))
        end7 = datetime.fromisoformat(seven_body["range_end"].replace("Z", "+00:00"))
        self.assertEqual(start7, NOW - timedelta(days=7))
        self.assertEqual(end7, NOW)
        # 选择列表不受统计范围过滤：45 天前的老记录也可被复盘。
        self.assertEqual(len(seven_body["applications"]), 4)
        self.assertEqual(len(seven_body["feedbacks"]), 3)
        self.assertEqual(seven_body["active_resume"]["version_id"], "resume-version-1")

        thirty = self.client.get("/api/review/overview?range=30d").json()
        self.assertEqual(thirty["statistics"]["application_count"], 3)
        self.assertEqual(thirty["statistics"]["status_counts"]["rejected"], 1)
        self.assertEqual(thirty["statistics"]["offered_count"], 1, "45 天前的 offer 不应计入近 30 天")
        self.assertEqual(thirty["statistics"]["feedback_count"], 3)
        self.assertEqual(thirty["statistics"]["feedback_source_counts"]["unknown"], 1)
        self.assertEqual(thirty["statistics"]["status_change_count"], 7)

        all_time = self.client.get("/api/review/overview?range=all").json()
        self.assertIsNone(all_time["range_start"])
        self.assertEqual(all_time["statistics"]["application_count"], 4)
        self.assertEqual(all_time["statistics"]["status_counts"]["offered"], 2)
        self.assertEqual(all_time["statistics"]["applications_without_feedback"], 1)
        self.assertEqual(all_time["statistics"]["status_change_count"], 10)
        self.assertEqual(all_time["total_application_count"], 4)

        # 非法 range 由 Query 校验拒绝，不能悄悄当成全部记录。
        bad = self.client.get("/api/review/overview?range=90d")
        self.assertEqual(bad.status_code, 422)

    # ---------- 2. 反馈持久化 ----------

    def test_feedback_sources_persist_without_touching_application(self):
        application = self.seed_application(
            "feedback",
            days_ago=1,
            transitions=[("submitted", "页面手动推进（本地模拟）")],
        )
        before = self.client.get(
            f"/api/applications/{application.application_id}/detail"
        ).json()
        self.assertEqual(before["application"]["status"], "submitted")
        event_count = len(before["status_events"])
        occurred = (NOW - timedelta(hours=2)).isoformat()
        payloads = [
            (FeedbackSource.RECRUITER, "招聘方邮件：岗位已招满，感谢投递。", None),
            (FeedbackSource.SELF_REVIEW, "我的复盘：项目描述缺少量化结果。", "submitted"),
            (FeedbackSource.UNKNOWN, "转述：听说团队调整了招聘计划。", None),
        ]
        for index, (source, content, related) in enumerate(payloads):
            response = self.client.post(
                f"/api/applications/{application.application_id}/feedback",
                json={
                    "content": content,
                    "source": source.value,
                    "related_status": related,
                    "occurred_at": (
                        datetime.fromisoformat(occurred) - timedelta(minutes=index)
                    ).isoformat(),
                },
            )
            self.assertEqual(response.status_code, 201, response.text)
            body = response.json()
            self.assertEqual(body["source"], source.value)
            self.assertEqual(body["content"], content)
            self.assertTrue(body["feedback_id"])

        after = self.client.get(
            f"/api/applications/{application.application_id}/detail"
        ).json()
        self.assertEqual(after["application"]["status"], "submitted")
        self.assertEqual(len(after["status_events"]), event_count)
        self.assertEqual(len(after["feedbacks"]), 3)
        self.assertEqual(
            sorted(item["source"] for item in after["feedbacks"]),
            ["recruiter", "self_review", "unknown"],
        )
        overview = self.client.get("/api/review/overview?range=all").json()
        self.assertEqual(overview["statistics"]["feedback_count"], 3)
        self.assertEqual(overview["statistics"]["recruiter_feedback_count"], 1)
        self.assertEqual(
            overview["statistics"]["feedback_source_counts"],
            {"recruiter": 1, "self_review": 1, "unknown": 1},
        )
        self.assertEqual(len(overview["feedbacks"]), 3)
        self.assertEqual(overview["feedbacks"][0]["company"], application.job.company)
        self.assertEqual(
            overview["feedbacks"][0]["application_id"], application.application_id
        )

        empty = self.client.post(
            f"/api/applications/{application.application_id}/feedback",
            json={"content": "  ", "source": "unknown"},
        )
        self.assertEqual(empty.status_code, 400, empty.text)
        self.assertEqual(empty.json()["detail"]["code"], "feedback_invalid")
        missing = self.client.post(
            "/api/applications/not-exist/feedback",
            json={"content": "合成反馈", "source": "recruiter"},
        )
        self.assertEqual(missing.status_code, 404)
        bad_source = self.client.post(
            f"/api/applications/{application.application_id}/feedback",
            json={"content": "合成反馈", "source": "other"},
        )
        self.assertEqual(bad_source.status_code, 422)
        self.assertEqual(
            len(self.services.feedbacks.list_by_application(application.application_id)), 3
        )

    # ---------- 3/4. 授权与摘要一致 ----------

    def full_analysis(self, fb_a, fb_b) -> ReviewAnalysis:
        return ReviewAnalysis(
            summary="招聘方反馈与个人复盘都提到岗位与项目描述，需要结合原文核对。",
            findings=[
                ReviewFinding(
                    statement="招聘方明确说明岗位已招满。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_a.feedback_id,
                            quote="岗位已招满",
                        )
                    ],
                ),
                ReviewFinding(
                    statement="个人复盘认为项目描述缺少量化结果。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_b.feedback_id,
                            quote="缺少量化结果",
                        )
                    ],
                ),
            ],
            hypotheses=[
                ReviewHypothesis(
                    statement="简历项目描述可能影响了招聘方判断。",
                    basis="个人复盘提到项目描述缺少量化结果。",
                    how_to_verify="与招聘方确认项目经历在筛选中的作用。",
                )
            ],
            resume_advice=[ResumeAdvice(advice="补充项目量化成果", reason="反馈提到缺少量化结果")],
            search_suggestions=[
                SearchSuggestion(
                    keyword="后端开发",
                    cities=["杭州"],
                    recruit_types=[RecruitType.INTERN],
                    rationale="与已投递岗位方向一致，仅做正向条件预填。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_a.feedback_id,
                            quote="岗位已招满",
                        )
                    ],
                )
            ],
            missing_information=["招聘方是否说明拒绝的具体原因尚未确认。"],
        )

    def test_prepare_consent_and_digest_binding(self):
        first, second, fb_a, fb_b = self.seed_two_reviewable()
        ids = [first.application_id, second.application_id]
        preparation = self.prepare(ids)
        digest = preparation["consent_digest"]
        self.assertEqual(len(digest), 64)
        self.assertEqual(preparation["application_ids"], ids)
        self.assertEqual(preparation["application_count"], 2)
        self.assertEqual(preparation["feedback_count"], 2)
        self.assertGreaterEqual(preparation["status_history_count"], 4)
        self.assertEqual(preparation["note_count"], 0)
        self.assertGreaterEqual(preparation["usable_evidence_count"], 4)
        self.assertFalse(preparation["insufficient_data"])
        self.assertEqual(preparation["active_resume"]["version_id"], "resume-version-1")
        self.assertEqual(preparation["items"][0]["application_id"], first.application_id)

        denied = self.run_review(ids, digest, consented=False)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["detail"]["code"], "review_consent_required")
        self.assertEqual(self.model.calls, 0)

        non_bool = self.client.post(
            "/api/review/run",
            json={"application_ids": ids, "consented": "yes", "consent_digest": digest},
        )
        self.assertEqual(non_bool.status_code, 422)
        self.assertEqual(self.model.calls, 0)

        wrong_digest = self.run_review(ids, "0" * 64)
        self.assertEqual(wrong_digest.status_code, 409, wrong_digest.text)
        self.assertEqual(wrong_digest.json()["detail"]["code"], "review_input_changed")
        self.assertEqual(self.model.calls, 0)

        # 修改选择后旧授权摘要不能用于新范围。
        subset = self.prepare([first.application_id])
        self.assertNotEqual(subset["consent_digest"], digest)
        changed_selection = self.run_review([first.application_id], digest)
        self.assertEqual(changed_selection.status_code, 409)
        self.assertEqual(changed_selection.json()["detail"]["code"], "review_input_changed")
        self.assertEqual(self.model.calls, 0)

        # 简历版本变化后旧授权摘要失效，重新准备后得到新摘要。
        self.resumes.version = self.version2
        resume_changed = self.run_review(ids, digest)
        self.assertEqual(resume_changed.status_code, 409)
        self.assertEqual(resume_changed.json()["detail"]["code"], "review_input_changed")
        self.assertEqual(self.model.calls, 0)
        new_prep = self.prepare(ids)
        self.assertNotEqual(new_prep["consent_digest"], digest)
        self.assertEqual(new_prep["active_resume"]["version_id"], "resume-version-2")

        self.model.output = self.full_analysis(fb_a, fb_b)
        ok = self.run_review(ids, new_prep["consent_digest"])
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.json()
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(body["review"]["status"], "ok")
        self.assertEqual(body["review"]["application_ids"], ids)
        self.assertEqual(body["review"]["resume_confirmed_at"], new_prep["active_resume"]["confirmed_at"])
        self.assertEqual(body["resume"]["version_id"], "resume-version-2")
        self.assertTrue(body["is_current"])
        self.assertEqual(body["stale_reasons"], [])
        self.assertEqual(len(body["evidence"]), 2)
        for detail in body["evidence"]:
            self.assertEqual(detail["source"], "feedback")
        # 证据详情来自服务端可信输入，并带所属投递上下文。
        details_by_ref = {item["reference"]: item for item in body["evidence"]}
        self.assertIn(fb_a.feedback_id, details_by_ref)
        self.assertIn(fb_b.feedback_id, details_by_ref)
        self.assertEqual(
            details_by_ref[fb_a.feedback_id]["original_text"],
            "招聘方邮件：岗位已招满，感谢投递。",
        )
        self.assertIn(first.job.company, details_by_ref[fb_a.feedback_id]["context_label"])
        self.assertIn(second.job.company, details_by_ref[fb_b.feedback_id]["context_label"])

    # ---------- 5/6/7. 证据隔离、在途变化、失败与数据不足 ----------

    def test_multi_application_evidence_isolation_and_filtering(self):
        first, second, fb_a, fb_b = self.seed_two_reviewable()
        unselected = self.seed_application("unselected", days_ago=1)
        self.add_feedback(
            unselected.application_id,
            "未选择投递的独特反馈：NEVER_SENT_P6C7。",
            FeedbackSource.RECRUITER,
        )
        ids = [first.application_id, second.application_id]
        preparation = self.prepare(ids)
        self.model.output = ReviewAnalysis(
            summary="模型原始总结：包含跨投递错误引用，本应被弃用。",
            findings=[
                ReviewFinding(
                    statement="有效发现一：招聘方明确岗位已招满。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_a.feedback_id,
                            quote="岗位已招满",
                        )
                    ],
                ),
                ReviewFinding(
                    statement="有效发现二：个人复盘认为项目描述缺少量化结果。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_b.feedback_id,
                            quote="缺少量化结果",
                        )
                    ],
                ),
                # 跨投递证据：引用 B 的反馈 ID，却引用 A 的原文，必须剔除。
                ReviewFinding(
                    statement="跨投递错误引用（应被剔除）。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_b.feedback_id,
                            quote="岗位已招满",
                        )
                    ],
                ),
                # 不同投递的同名字段：引用 B 的岗位名称，却引用 A 的岗位名称文本。
                ReviewFinding(
                    statement="跨投递岗位字段错误引用（应被剔除）。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.JOB,
                            reference=f"{second.application_id}#job.title",
                            quote=first.job.title,
                        )
                    ],
                ),
                ReviewFinding(
                    statement="有效发现三：当前简历明确列出 Python。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.RESUME,
                            reference="profile.skills",
                            quote="Python",
                        )
                    ],
                ),
            ],
            hypotheses=[
                ReviewHypothesis(
                    statement="项目描述可能影响筛选。",
                    basis="个人复盘提到项目描述缺少量化结果。",
                    how_to_verify="向招聘方确认筛选关注点。",
                )
            ],
            resume_advice=[ResumeAdvice(advice="补充量化项目成果", reason="来自个人复盘")],
            search_suggestions=[
                SearchSuggestion(
                    keyword="后端开发",
                    cities=["杭州"],
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_a.feedback_id,
                            quote="岗位已招满",
                        )
                    ],
                ),
                SearchSuggestion(
                    keyword="跨投递无效搜索建议",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.FEEDBACK,
                            reference=fb_b.feedback_id,
                            quote="岗位已招满",
                        )
                    ],
                ),
            ],
            missing_information=["招聘方未明确说明拒绝原因，需人工确认。"],
        )
        response = self.run_review(ids, preparation["consent_digest"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        review = body["review"]
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(review["status"], "needs_review")
        self.assertEqual(len(review["analysis"]["findings"]), 3)
        statements = [item["statement"] for item in review["analysis"]["findings"]]
        self.assertTrue(all("应被剔除" not in item for item in statements))
        self.assertIn("有效发现一：招聘方明确岗位已招满。", statements)
        self.assertIn("有效发现二：个人复盘认为项目描述缺少量化结果。", statements)
        self.assertIn("有效发现三：当前简历明确列出 Python。", statements)
        self.assertTrue(review["analysis"]["summary"].startswith("本次复盘有内容未通过依据核对"))
        self.assertNotIn("包含跨投递错误引用", review["analysis"]["summary"])
        self.assertIn("模型原始总结已弃用", review["analysis"]["summary"])
        self.assertEqual(len(review["analysis"]["search_suggestions"]), 1)
        self.assertEqual(
            review["analysis"]["search_suggestions"][0]["keyword"], "后端开发"
        )
        self.assertTrue(any("被剔除" in issue for issue in review["issues"]))
        self.assertTrue(any("已由程序重建" in issue for issue in review["issues"]))
        # 证据详情只包含通过核对且被保留的引用；跨投递引用不出现。
        refs = {item["reference"] for item in body["evidence"]}
        self.assertEqual(len(body["evidence"]), 3, body["evidence"])
        self.assertIn(fb_a.feedback_id, refs)
        self.assertIn(fb_b.feedback_id, refs)
        self.assertIn("profile.skills", refs)
        details = {item["reference"]: item for item in body["evidence"]}
        self.assertIn(first.job.company, details[fb_a.feedback_id]["context_label"])
        self.assertNotIn(first.job.company, details[fb_b.feedback_id]["context_label"])
        self.assertIn(second.job.company, details[fb_b.feedback_id]["context_label"])
        self.assertNotIn("岗位已招满", details[fb_b.feedback_id]["original_text"])
        self.assertTrue(details["profile.skills"]["is_current_resume"])
        self.assertEqual(details["profile.skills"]["original_text"], "Python")
        # 模型看到的输入只包含所选投递及当前简历，不包含未选择记录。
        messages = self.model.messages[0]
        human_payload = str(messages[1].content)
        self.assertIn(first.application_id, human_payload)
        self.assertIn(second.application_id, human_payload)
        self.assertNotIn(unselected.application_id, human_payload)
        self.assertNotIn("NEVER_SENT_P6C7", human_payload)
        self.assertIn("Python", human_payload)
        self.assertIn(self.version1.snapshot.confirmed_at.isoformat(), human_payload)

    def test_stale_when_records_change_during_model_call(self):
        first, second, fb_a, fb_b = self.seed_two_reviewable()
        ids = [first.application_id, second.application_id]
        preparation = self.prepare(ids)
        self.model.output = self.full_analysis(fb_a, fb_b)
        appended: list = []

        def mutate_during_call() -> None:
            appended.append(
                self.services.feedbacks.record(
                    first.application_id,
                    content="分析期间新增的反馈。",
                    source=FeedbackSource.RECRUITER,
                    occurred_at=self.now,
                )
            )

        self.model.on_invoke = mutate_during_call
        response = self.run_review(ids, preparation["consent_digest"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(self.model.calls, 1)
        self.assertFalse(body["is_current"])
        self.assertTrue(body["stale_reasons"])
        self.assertTrue(any("分析期间" in reason for reason in body["stale_reasons"]))
        # 返回的复盘针对授权时旧数据（旧反馈计数），不能标成当前数据结果。
        self.assertEqual(body["review"]["statistics"]["feedback_count"], 2)
        self.assertEqual(body["review"]["status"], "ok")
        self.assertTrue(all(item["original_text"] != "分析期间新增的反馈。" for item in body["evidence"]))
        # 当前数据确实已经变化。
        overview = self.client.get("/api/review/overview?range=all").json()
        self.assertEqual(overview["statistics"]["feedback_count"], 3)

    def test_stale_when_resume_changes_during_model_call(self):
        first, second, fb_a, fb_b = self.seed_two_reviewable()
        ids = [first.application_id, second.application_id]
        preparation = self.prepare(ids)
        self.model.output = self.full_analysis(fb_a, fb_b)

        def swap_resume() -> None:
            self.resumes.version = self.version2

        self.model.on_invoke = swap_resume
        response = self.run_review(ids, preparation["consent_digest"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["is_current"])
        self.assertTrue(any("简历" in reason for reason in body["stale_reasons"]))
        self.assertEqual(body["resume"]["version_id"], "resume-version-1")
        self.assertEqual(
            datetime.fromisoformat(
                body["review"]["resume_confirmed_at"].replace("Z", "+00:00")
            ),
            self.version1.snapshot.confirmed_at,
        )
        self.assertEqual(self.model.calls, 1)

    def test_model_failure_and_insufficient_data_never_fake_results(self):
        # 1) 数据不足：不调用模型，沿用 insufficient_data。
        empty = self.seed_application("empty", days_ago=1)
        prep = self.prepare([empty.application_id])
        self.assertTrue(prep["insufficient_data"])
        self.assertEqual(prep["usable_evidence_count"], 0)
        self.assertIsNotNone(prep["insufficient_reason"])
        insufficient = self.run_review([empty.application_id], prep["consent_digest"])
        self.assertEqual(insufficient.status_code, 200, insufficient.text)
        insufficient_body = insufficient.json()
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(insufficient_body["review"]["status"], "insufficient_data")
        self.assertIsNone(insufficient_body["review"]["analysis"])
        self.assertEqual(insufficient_body["evidence"], [])
        self.assertTrue(insufficient_body["is_current"])

        # 2) 模型失败：保留原记录，不用 Mock 或旧结果伪装成功。
        first, _, fb_a, fb_b = self.seed_two_reviewable()
        prep2 = self.prepare([first.application_id])
        self.model.raises = RuntimeError("合成模型失败")
        failed = self.run_review([first.application_id], prep2["consent_digest"])
        self.assertEqual(failed.status_code, 200, failed.text)
        failed_body = failed.json()
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(failed_body["review"]["status"], "failed")
        self.assertTrue(any("模型调用异常" in issue for issue in failed_body["review"]["issues"]))
        self.assertIsNone(failed_body["review"]["analysis"])
        # 原有反馈未受影响。
        self.assertEqual(
            len(self.services.feedbacks.list_by_application(first.application_id)), 1
        )
        # 接口返回异常状态不能伪装成成功。
        self.assertNotEqual(failed_body["review"]["status"], "ok")

    def test_historical_resume_version_is_not_confused_with_current(self):
        application = self.seed_application(
            "historical",
            days_ago=3,
            transitions=[("submitted", "招聘方邮件：收到投递")],
            resume_confirmed_at=NOW - timedelta(days=4),
        )
        preparation = self.prepare([application.application_id])
        self.model.output = ReviewAnalysis(
            summary="仅依据所选记录反馈与当前简历技能。",
            findings=[
                ReviewFinding(
                    statement="当前简历列出 Python。",
                    evidence=[
                        ReviewEvidenceRef(
                            source=ReviewEvidenceSource.RESUME,
                            reference="profile.skills",
                            quote="Python",
                        )
                    ],
                )
            ],
        )
        response = self.run_review(
            [application.application_id], preparation["consent_digest"]
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        notes = body["review"]["resume_version_notes"]
        self.assertTrue(any("两者不同" in note or "当前" in note for note in notes), notes)
        self.assertTrue(any("不能当作历史投递时使用的简历" in note for note in notes))
        self.assertTrue(body["evidence"][0]["is_current_resume"])
        self.assertIn("当前已确认简历", body["evidence"][0]["context_label"])

    def test_overview_uses_batch_feedback_and_status_reads(self):
        first, second, fb_a, fb_b = self.seed_two_reviewable()
        ids = [first.application_id, second.application_id]
        feedback_batch = self.services.feedbacks.list_by_applications(
            [*ids, "missing-application"]
        )
        self.assertEqual(
            [row.feedback_id for row in feedback_batch[first.application_id]],
            [fb_a.feedback_id],
        )
        self.assertEqual(
            [row.feedback_id for row in feedback_batch[second.application_id]],
            [fb_b.feedback_id],
        )
        self.assertEqual(feedback_batch["missing-application"], [])
        other_user_feedback = self.services.feedbacks.list_by_applications(
            ids, user_id="another-user"
        )
        self.assertEqual(other_user_feedback[first.application_id], [])

        history_batch = self.services.feedbacks.status_events_for_applications(
            [*ids, "missing-application"]
        )
        self.assertEqual([
            event.reason for event in history_batch[first.application_id]
        ], ["页面手动推进（本地模拟）", "招聘方邮件：安排一面"])
        self.assertEqual([
            event.reason for event in history_batch[second.application_id]
        ], ["页面手动推进（本地模拟）", "招聘方邮件：岗位已招满"])
        self.assertEqual(history_batch["missing-application"], [])
        other_user_history = self.services.feedbacks.status_events_for_applications(
            ids, user_id="another-user"
        )
        self.assertEqual(other_user_history[first.application_id], [])

        # overview 不能再逐条调用单投递读取接口；N+1 回归时这里会直接报错。
        with (
            patch.object(
                self.services.feedbacks._repository,
                "list_by_application",
                side_effect=AssertionError("overview 不得逐条读取反馈"),
            ) as feedback_single,
            patch.object(
                self.services.applications._repository,
                "list_status_events",
                side_effect=AssertionError("overview 不得逐条读取状态历史"),
            ) as history_single,
        ):
            response = self.client.get("/api/review/overview?range=7d")
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
        feedback_single.assert_not_called()
        history_single.assert_not_called()
        self.assertEqual(body["statistics"]["application_count"], 2)
        self.assertEqual(body["statistics"]["feedback_count"], 2)
        self.assertEqual(len(body["applications"]), 2)
        self.assertEqual(len(body["feedbacks"]), 2)

    def test_concurrent_review_run_does_not_duplicate_model_call(self):
        first, second, fb_a, fb_b = self.seed_two_reviewable()
        ids = [first.application_id, second.application_id]
        preparation = self.prepare(ids)
        self.model.output = self.full_analysis(fb_a, fb_b)
        started = threading.Event()
        release = threading.Event()

        def block_during_model_call() -> None:
            started.set()
            release.wait(5)

        self.model.on_invoke = block_during_model_call
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                self.workspace.run_review,
                ids,
                consented=True,
                consent_digest=preparation["consent_digest"],
            )
            self.assertTrue(started.wait(5), "第一次复盘应已进入模型调用")
            second_response = self.run_review(
                ids, preparation["consent_digest"]
            )
            self.assertEqual(second_response.status_code, 409, second_response.text)
            self.assertEqual(
                second_response.json()["detail"]["code"], "review_run_in_progress"
            )
            self.assertEqual(self.model.calls, 1)
            release.set()
            first_response = future.result(timeout=10)
        self.assertEqual(first_response.review.status.value, "ok")
        self.assertEqual(self.model.calls, 1)

        # 模型请求真正结束后释放保护，下一次请求可正常执行（仍是 Fake 模型）。
        self.model.on_invoke = None
        next_response = self.run_review(ids, preparation["consent_digest"])
        self.assertEqual(next_response.status_code, 200, next_response.text)
        self.assertEqual(self.model.calls, 2)


if __name__ == "__main__":
    unittest.main()
