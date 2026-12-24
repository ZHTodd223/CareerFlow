"""P6-C5 投递管理：可信创建、聚合读取、详情时间线、审批回执与助手交接回归。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.api.trusted_inputs import ToolSessionMaterialContextProvider
from career.agent_tools.job_tools import SESSION_CONFIG_KEY, make_match_jobs_tool
from career.applications.contracts import ApplicationAssistantHandoffRequest
from career.applications.workspace import ApplicationManagementService
from career.business_services import build_business_services
from career.db.errors import RepositoryUnavailableError
from career.db.models import ApplicationStatus
from career.feedback.models import FeedbackSource
from career.jobs.exploration_models import job_snapshot_hash
from career.jobs.exploration_service import JobExplorationService, TrustedJobRegistry
from career.jobs.models import Job, RecruitType
from career.mail.event_repository import MemoryMailEventRepository
from career.mail.events import JobMailEvent, MailEventStatus, MailEventType
from career.mail.models import MailboxKey, MailMessage
from career.materials.models import (
    GeneratedMaterialBlock,
    MaterialGenerationOutput,
    MaterialType,
)
from career.materials.service import MaterialService
from career.matching.service import MatchingService
from career.schedule.models import ScheduleItem, ScheduleKind, TimeRange
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile


class FakeMaterialModel:
    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        return MaterialGenerationOutput(
            blocks=[GeneratedMaterialBlock(text="您好！感谢您阅读这份合成材料。")]
        )


def make_resume(*, name: str = "林知夏", confirmed_at: datetime) -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value=name, evidence=f"姓名：{name}"),
        ),
        preferences=JobPreferences(target_cities=["杭州"]),
        confirmed_at=confirmed_at,
    )


def make_job(source_job_id: str, *, title: str, company: str) -> Job:
    return Job(
        source="job_radar",
        source_job_id=source_job_id,
        title=title,
        company=company,
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="合成岗位，仅用于投递管理测试，不指向真实招聘信息。",
        requirements="合成要求，不访问外部模型或招聘平台。",
        source_url=f"https://example.invalid/jobs/{source_job_id}",
    )


def iso_z(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class BrokenMailEvents:
    def list_events(self, *args, **kwargs):
        raise RuntimeError("合成招聘事件库不可用")


class ApplicationManagementApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.current_time = self.now - timedelta(days=10)
        self.current_resume = make_resume(confirmed_at=self.now - timedelta(days=5))
        self.mail_events = MemoryMailEventRepository()
        self.services = build_business_services(
            storage_backend="memory",
            material_service=MaterialService(model=FakeMaterialModel()),
            approval_checkpoint_path=Path(self.tmp.name) / "approval-checkpoint.db",
        )
        self.services.applications._clock = lambda: self.current_time
        self.app = create_app(
            services=self.services,
            storage_backend="memory",
            assistant_store_path=str(Path(self.tmp.name) / "assistant.db"),
            resume_store_path=str(Path(self.tmp.name) / "resume.db"),
            mail_event_repository=self.mail_events,
        )
        self.registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        self.job_exploration = JobExplorationService(
            favorite_service=self.services.favorites,
            assistant_service=self.app.state.assistant_service,
            confirmed_resume_provider=lambda: self.current_resume,
            registry=self.registry,
        )
        self.app.state.job_exploration_service = self.job_exploration
        self.management = ApplicationManagementService(
            applications=self.services.applications,
            materials=self.services.materials,
            feedbacks=self.services.feedbacks,
            assistant_service=self.app.state.assistant_service,
            job_exploration_service=self.job_exploration,
            resume_provider=lambda: self.current_resume,
            schedule_service=self.app.state.schedule_service,
            mail_events=self.mail_events,
            clock=lambda: self.now,
        )
        self.app.state.application_management_service = self.management
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.client.close()
        self.tmp.cleanup()

    def register(self, *jobs: Job):
        return self.registry.record_jobs(
            list(jobs),
            origin="search",
            source_label="Job Radar",
            snapshot_kind="historical_snapshot",
        )

    def create_from_ref(self, item, *, note: str = "合成备注"):
        return self.client.post(
            "/api/applications/from-trusted-job",
            json={
                "job_identity": item.job.identity,
                "snapshot_hash": item.snapshot_hash,
                "note": note,
            },
        )

    def create_application(self, job: Job, *, note: str = "合成备注") -> dict:
        item = self.register(job)[0]
        response = self.create_from_ref(item, note=note)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def add_confirmed_material(self, application_id: str, job: Job):
        generated = self.services.materials.generate(
            application_id,
            self.current_resume,
            job,
            MaterialType.COVER_LETTER,
            consented=True,
        )
        return self.services.materials.confirm(
            generated.material_id,
            acknowledged=True,
            expected_revision=generated.revision,
            expected_confirmed_at=None,
        )

    def new_session(self, title: str = "投递分析") -> str:
        response = self.client.post("/api/assistant/sessions", json={"title": title})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def add_mail_event(
        self,
        *,
        job: Job,
        event_type: MailEventType = MailEventType.INTERVIEW,
        event_time: datetime | None = None,
        deadline: datetime | None = None,
        status: MailEventStatus = MailEventStatus.NEEDS_REVIEW,
        message_key: str | None = None,
    ) -> JobMailEvent:
        mailbox = MailboxKey(account_id="synthetic-account", mailbox="INBOX")
        key = message_key or event_type.value
        message = MailMessage(
            mailbox=mailbox,
            message_id=f"synthetic-{job.source_job_id}-{key}",
            uid=1,
            uid_validity=1,
            subject="合成招聘事件测试邮件",
            received_at=self.now,
            body_text="合成招聘事件测试正文。",
        )
        event = JobMailEvent(
            event_id=f"event-{job.source_job_id}-{key}",
            mailbox=mailbox,
            source_message_id=message.message_id,
            event_index=0,
            event_type=event_type,
            status=status,
            company=job.company,
            position=job.title,
            event_time=event_time,
            deadline=deadline,
            location="线上" if event_time is not None else "",
            warnings=["合成提示：请核对邮件原文"],
            extracted_at=self.now,
        )
        self.mail_events.save_extraction(message, [event])
        return event

    def test_trusted_creation_listing_stale_reference_and_duplicate_rejection(self):
        first = make_job("c5-job-1", title="后端开发实习生", company="青禾合成科技")
        second = make_job("c5-job-2", title="平台开发实习生", company="远山合成网络")
        items = self.register(first, second)
        trusted = self.client.get("/api/jobs/trusted", params={"limit": 1})
        self.assertEqual(trusted.status_code, 200, trusted.text)
        self.assertEqual(len(trusted.json()), 1)
        self.assertIn(trusted.json()[0]["job"]["source_job_id"], {"c5-job-1", "c5-job-2"})

        stale = self.client.post(
            "/api/applications/from-trusted-job",
            json={"job_identity": first.identity, "snapshot_hash": "0" * 64},
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"]["code"], "job_snapshot_stale")
        missing = self.client.post(
            "/api/applications/from-trusted-job",
            json={"job_identity": "job_radar:missing", "snapshot_hash": "0" * 64},
        )
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(missing.json()["detail"]["code"], "job_reference_not_found")
        # 浏览器不能提交完整 Job、简历时间或自造状态。
        for extra in (
            {"job": first.model_dump(mode="json")},
            {"resume_confirmed_at": self.now.isoformat()},
            {"status": "submitted"},
            {"source": "external"},
        ):
            payload = {
                "job_identity": first.identity,
                "snapshot_hash": items[0].snapshot_hash,
                **extra,
            }
            self.assertEqual(
                self.client.post("/api/applications/from-trusted-job", json=payload).status_code,
                422,
            )

        created = self.create_from_ref(items[0], note="合成可信创建")
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual(body["status"], "draft")
        self.assertEqual(body["source"], "manual")
        self.assertEqual(body["note"], "合成可信创建")
        self.assertEqual(body["job"]["title"], first.title)
        self.assertEqual(body["job"]["company"], first.company)
        self.assertEqual(body["resume_confirmed_at"], iso_z(self.current_resume.confirmed_at))
        self.assertNotIn("user_id", body)

        duplicate = self.create_from_ref(items[0])
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        self.assertEqual(duplicate.json()["detail"]["code"], "application_duplicate")
        self.assertEqual(self.management.workspace().summary.total, 1)

        # 没有已确认简历时只记录空关联，不拿草稿版本冒充当已确认简历。
        self.current_resume = None
        no_resume = self.client.post(
            "/api/applications/from-trusted-job",
            json={
                "job_identity": second.identity,
                "snapshot_hash": items[1].snapshot_hash,
                "note": "尚未确认简历",
            },
        )
        self.assertEqual(no_resume.status_code, 201, no_resume.text)
        self.assertIsNone(no_resume.json()["resume_confirmed_at"])

    def test_workspace_counts_filters_sorting_and_no_fabricated_next_action(self):
        first = make_job("c5-ws-1", title="Java 后端实习生", company="星河合成")
        second = make_job("c5-ws-2", title="AI 应用实习生", company="远山智能合成")
        third = make_job("c5-ws-3", title="数据平台实习生", company="青禾合成")
        first_app = self.create_application(first)
        self.current_time += timedelta(minutes=1)
        second_app = self.create_application(second)
        self.current_time += timedelta(minutes=1)
        third_app = self.create_application(third)

        self.current_time += timedelta(minutes=1)
        self.services.applications.transition(first_app["application_id"], ApplicationStatus.CANCELLED, reason="合成取消")
        self.current_time += timedelta(minutes=1)
        self.services.applications._repository.update_status(
            second_app["application_id"], ApplicationStatus.SUBMITTED,
            reason="合成测试前置", occurred_at=self.current_time,
        )
        self.current_time += timedelta(minutes=1)
        self.services.applications.transition(second_app["application_id"], ApplicationStatus.INTERVIEWING, reason="合成面试")

        response = self.client.get("/api/applications/workspace")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["summary"]["total"], 3)
        self.assertEqual(body["summary"]["counts"]["draft"], 1)
        self.assertEqual(body["summary"]["counts"]["interviewing"], 1)
        self.assertEqual(body["summary"]["counts"]["cancelled"], 1)
        self.assertEqual(body["summary"]["counts"]["offered"], 0)
        self.assertEqual(body["total_filtered"], 3)
        self.assertEqual(
            [item["application"]["application_id"] for item in body["items"]],
            [second_app["application_id"], first_app["application_id"], third_app["application_id"]],
        )
        self.assertTrue(all(item["next_action"] is None for item in body["items"]))
        self.assertNotIn("user_id", str(body))

        by_keyword = self.client.get(
            "/api/applications/workspace", params={"keyword": "星河"}
        ).json()
        self.assertEqual([item["application"]["application_id"] for item in by_keyword["items"]], [first_app["application_id"]])
        self.assertEqual(by_keyword["summary"]["total"], 3)
        self.assertEqual(by_keyword["total_filtered"], 1)
        by_title = self.client.get(
            "/api/applications/workspace", params={"keyword": "ai 应用"}
        ).json()
        self.assertEqual([item["application"]["application_id"] for item in by_title["items"]], [second_app["application_id"]])
        by_status = self.client.get(
            "/api/applications/workspace", params={"status": "draft"}
        ).json()
        self.assertEqual([item["application"]["application_id"] for item in by_status["items"]], [third_app["application_id"]])
        empty = self.client.get(
            "/api/applications/workspace", params={"keyword": "不存在的公司"}
        ).json()
        self.assertEqual(empty["items"], [])
        self.assertEqual(empty["total_filtered"], 0)
        self.assertEqual(empty["summary"]["total"], 3)

        created_desc = self.client.get(
            "/api/applications/workspace", params={"sort": "created_desc"}
        ).json()
        self.assertEqual(
            [item["application"]["application_id"] for item in created_desc["items"]],
            [third_app["application_id"], second_app["application_id"], first_app["application_id"]],
        )
        created_asc = self.client.get(
            "/api/applications/workspace", params={"sort": "created_asc"}
        ).json()
        self.assertEqual(
            [item["application"]["application_id"] for item in created_asc["items"]],
            [first_app["application_id"], second_app["application_id"], third_app["application_id"]],
        )
        self.assertEqual(
            self.client.get("/api/applications/workspace", params={"sort": "unknown"}).status_code,
            422,
        )
        self.assertEqual(
            self.client.get("/api/applications/workspace", params={"keyword": "x" * 101}).status_code,
            422,
        )

    def test_detail_materials_feedback_events_real_timeline_and_approval_receipt(self):
        job = make_job("c5-detail-1", title="Java 后端开发实习生", company="云帆合成网络")
        created = self.create_application(job, note="合成详情备注")
        application_id = created["application_id"]
        original_confirmed_at = self.current_resume.confirmed_at

        detail = self.client.get(f"/api/applications/{application_id}/detail")
        self.assertEqual(detail.status_code, 200, detail.text)
        body = detail.json()
        self.assertEqual(body["status_events"], [])
        self.assertEqual(body["materials"], [])
        self.assertEqual(body["feedbacks"], [])
        self.assertEqual(body["approvals"], [])
        self.assertEqual(body["recruitment_events"], [])
        self.assertEqual(body["next_actions"], [])
        self.assertEqual(body["direct_transitions"], ["cancelled"])
        self.assertTrue(body["requires_approval_to_submit"])
        self.assertIsNotNone(body["trusted_job"])

        material = self.add_confirmed_material(application_id, job)
        confirmed_at = material.confirmed.confirmed_at.isoformat()
        detail_after_material = self.client.get(
            f"/api/applications/{application_id}/detail"
        ).json()
        self.assertEqual(len(detail_after_material["materials"]), 1)
        self.assertEqual(detail_after_material["materials"][0]["material_id"], material.material_id)
        self.assertEqual(detail_after_material["materials"][0]["confirmed"]["resume_confirmed_at"], iso_z(original_confirmed_at))
        self.assertIsNotNone(detail_after_material["materials"][0]["draft"])
        self.assertEqual(detail_after_material["status_events"], [])

        # 新简历确认不能覆盖历史投递/历史材料绑定的简历时间。
        self.current_resume = make_resume(
            name="周予安", confirmed_at=original_confirmed_at + timedelta(days=1)
        )
        detail_after_resume = self.client.get(
            f"/api/applications/{application_id}/detail"
        ).json()
        self.assertEqual(detail_after_resume["application"]["resume_confirmed_at"], iso_z(original_confirmed_at))
        self.assertEqual(
            detail_after_resume["materials"][0]["confirmed"]["resume_confirmed_at"],
            iso_z(original_confirmed_at),
        )

        feedback = self.services.feedbacks.record(
            application_id,
            content="招聘方确认收到合成材料，待安排面试。",
            source=FeedbackSource.RECRUITER,
            related_status=ApplicationStatus.DRAFT,
            occurred_at=self.now - timedelta(hours=2),
        )
        self.assertIsNotNone(feedback.feedback_id)

        # 关联日程与招聘事件才进入下一步行动；错配公司不进入。
        future_schedule_start = self.now + timedelta(days=2)
        schedule_service = self.app.state.schedule_service
        schedule_service.create(ScheduleItem(
            item_id="c5-schedule-1",
            title="合成技术面试",
            kind=ScheduleKind.INTERVIEW,
            time_range=TimeRange(
                start=future_schedule_start,
                end=future_schedule_start + timedelta(hours=1),
            ),
            location="线上会议",
            linked_application_id=application_id,
            created_at=self.now,
            updated_at=self.now,
        ))
        interview_at = self.now + timedelta(days=1)
        interview_event = self.add_mail_event(job=job, event_type=MailEventType.INTERVIEW, event_time=interview_at)
        wrong_company = make_job("c5-wrong", title=job.title, company="不匹配合成公司")
        self.add_mail_event(
            job=wrong_company,
            event_type=MailEventType.WRITTEN_TEST,
            event_time=self.now + timedelta(hours=6),
        )
        detail_actions = self.client.get(
            f"/api/applications/{application_id}/detail"
        ).json()
        # 只有明确关联到该投递的日程进入行动；精确名称匹配但未确认的邮件事件仅作为候选。
        self.assertEqual([item["kind"] for item in detail_actions["next_actions"]], ["schedule"])
        self.assertEqual(len(detail_actions["recruitment_candidates"]), 1)
        candidate = detail_actions["recruitment_candidates"][0]
        self.assertEqual(candidate["kind"], "mail_event")
        self.assertEqual(candidate["reference_id"], interview_event.event_id)
        self.assertIn("待核对候选", candidate["title"])
        self.assertIn("未经人工确认", candidate["detail"])
        self.assertEqual(len(detail_actions["recruitment_events"]), 1)
        self.assertEqual(detail_actions["recruitment_events"][0]["event_type"], "interview")
        self.assertEqual(len(detail_actions["feedbacks"]), 1)
        self.assertEqual(detail_actions["feedbacks"][0]["source"], "recruiter")
        self.assertNotIn("mailbox", detail_actions["recruitment_events"][0])
        workspace_actions = self.client.get("/api/applications/workspace").json()
        workspace_item = next(
            item for item in workspace_actions["items"]
            if item["application"]["application_id"] == application_id
        )
        self.assertEqual(workspace_item["next_action"]["kind"], "schedule")
        self.assertEqual(workspace_item["recruitment_candidate_count"], 1)
        # 反馈只是反馈，不伪造状态变更。
        self.assertEqual(detail_actions["status_events"], [])

        session_id = self.new_session()
        handoff = self.client.post(
            f"/api/applications/{application_id}/assistant-handoff",
            json={"session_id": session_id, "purpose": "approval"},
        )
        self.assertEqual(handoff.status_code, 200, handoff.text)
        approval_response = self.client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material.material_id},
        )
        self.assertEqual(approval_response.status_code, 200, approval_response.text)
        self.assertTrue(approval_response.json()["created"])
        task_id = approval_response.json()["approval"]["taskId"]
        reused = self.client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material.material_id},
        )
        self.assertEqual(reused.status_code, 200, reused.text)
        self.assertFalse(reused.json()["created"])
        self.assertEqual(reused.json()["approval"]["taskId"], task_id)

        pending_detail = self.client.get(
            f"/api/applications/{application_id}/detail"
        ).json()
        self.assertEqual(pending_detail["application"]["status"], "draft")
        self.assertEqual(len(pending_detail["approvals"]), 1)
        self.assertEqual(pending_detail["approvals"][0]["executionStatus"], "awaiting_decision")
        self.assertTrue(pending_detail["approvals"][0]["receiptValid"] is False)
        self.assertIn("approval", [item["kind"] for item in pending_detail["next_actions"]])

        approved = self.client.post(
            f"/api/approvals/{task_id}/decision", json={"decision": "approved"}
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        approved_body = approved.json()
        self.assertEqual(approved_body["executionStatus"], "executed")
        self.assertTrue(approved_body["receiptValid"])
        self.assertEqual(approved_body["receipt"]["channel"], "simulated")
        original_submitted_at = approved_body["receipt"]["submitted_at"]

        after_execute = self.client.get(
            f"/api/applications/{application_id}/detail"
        ).json()
        self.assertEqual(after_execute["application"]["status"], "submitted")
        self.assertEqual(len(after_execute["status_events"]), 1)
        self.assertEqual(after_execute["status_events"][0]["from_status"], "draft")
        self.assertEqual(after_execute["status_events"][0]["to_status"], "submitted")
        self.assertIn(task_id, after_execute["status_events"][0]["reason"])
        self.assertEqual(after_execute["direct_transitions"], ["interviewing", "rejected", "cancelled"])
        self.assertFalse(after_execute["requires_approval_to_submit"])
        self.assertNotIn("approval", [item["kind"] for item in after_execute["next_actions"]])
        self.assertEqual(after_execute["approvals"][0]["receipt"]["channel"], "simulated")
        # 审批/状态变化不改写历史材料快照。
        self.assertEqual(after_execute["materials"][0]["confirmed"]["content"], detail_after_resume["materials"][0]["confirmed"]["content"])
        self.assertEqual(approved_body["receipt"]["submitted_at"], original_submitted_at)

        duplicate_decision = self.client.post(
            f"/api/approvals/{task_id}/decision", json={"decision": "rejected"}
        )
        self.assertEqual(duplicate_decision.status_code, 200, duplicate_decision.text)
        self.assertEqual(duplicate_decision.json()["decision"], "approved")
        self.assertEqual(duplicate_decision.json()["executionStatus"], "executed")
        self.assertEqual(duplicate_decision.json()["receipt"]["submitted_at"], original_submitted_at)
        still_once = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual(still_once["application"]["status"], "submitted")
        self.assertEqual(len(still_once["status_events"]), 1)

        illegal = self.client.patch(
            f"/api/applications/{application_id}/status", json={"status": "offered"}
        )
        self.assertEqual(illegal.status_code, 400, illegal.text)
        self.assertEqual(illegal.json()["detail"]["code"], "invalid_application_transition")
        submitted_at = datetime.fromisoformat(
            after_execute["status_events"][0]["occurred_at"].replace("Z", "+00:00")
        )
        self.current_time = submitted_at + timedelta(minutes=1)
        interview = self.client.patch(
            f"/api/applications/{application_id}/status",
            json={"status": "interviewing", "reason": "招聘方确认面试"},
        )
        self.assertEqual(interview.status_code, 200, interview.text)
        self.current_time += timedelta(minutes=1)
        offered = self.client.patch(
            f"/api/applications/{application_id}/status",
            json={"status": "offered", "reason": "收到合成 Offer"},
        )
        self.assertEqual(offered.status_code, 200, offered.text)
        final_detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual([event["to_status"] for event in final_detail["status_events"]], ["submitted", "interviewing", "offered"])
        self.assertEqual(final_detail["direct_transitions"], [])
        final_workspace = self.client.get("/api/applications/workspace").json()
        self.assertEqual(final_workspace["summary"]["counts"]["offered"], 1)
        self.assertEqual(final_workspace["summary"]["total"], 1)
        self.assertEqual(
            final_workspace["items"][0]["application"]["status"], "offered"
        )

    def test_web_material_workflow_from_handoff_to_single_simulated_submission(self):
        """A2 Web 主线：可信岗位交接→授权生成→编辑核验→人工确认→选材审批→一次模拟提交。"""
        job = make_job("c5-web-loop-1", title="Web 材料闭环实习生", company="闭环合成科技")
        application = self.create_application(job)
        application_id = application["application_id"]
        # Web 端可信材料 provider 与本测试的已确认简历和共享会话存储一致。
        self.app.state.trusted_material_provider = ToolSessionMaterialContextProvider(
            self.app.state.assistant_service.session_store,
            confirmed_resume_provider=lambda: self.current_resume,
        )
        session_id = self.new_session("投递材料工作区")

        # 未交接受信岗位时，生成材料被拒且不落任何记录（无同步、无伪造）。
        denied_context = self.client.post(
            "/api/materials/generate",
            json={
                "session_id": session_id,
                "application_id": application_id,
                "material_type": "cover_letter",
                "consented": True,
                "expected_resume_confirmed_at": iso_z(self.current_resume.confirmed_at),
                "expected_job_snapshot_hash": job_snapshot_hash(job),
            },
        )
        self.assertEqual(denied_context.status_code, 409, denied_context.text)
        self.assertEqual(denied_context.json()["detail"]["code"], "trusted_material_context_missing")
        handoff = self.client.post(
            f"/api/applications/{application_id}/assistant-handoff",
            json={"session_id": session_id},
        )
        self.assertEqual(handoff.status_code, 200, handoff.text)

        # 显式授权缺失时拒绝生成，模型不被调用。
        no_consent = self.client.post(
            "/api/materials/generate",
            json={
                "session_id": session_id,
                "application_id": application_id,
                "material_type": "cover_letter",
                "consented": False,
                "expected_resume_confirmed_at": iso_z(self.current_resume.confirmed_at),
                "expected_job_snapshot_hash": job_snapshot_hash(job),
            },
        )
        self.assertEqual(no_consent.status_code, 403, no_consent.text)
        self.assertEqual(self.client.get(f"/api/applications/{application_id}/detail").json()["materials"], [])

        generated = self.client.post(
            "/api/materials/generate",
            json={
                "session_id": session_id,
                "application_id": application_id,
                "material_type": "cover_letter",
                "consented": True,
                "expected_resume_confirmed_at": iso_z(self.current_resume.confirmed_at),
                "expected_job_snapshot_hash": job_snapshot_hash(job),
            },
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        generated_body = generated.json()
        material_id = generated_body["material_id"]
        self.assertEqual(generated_body["revision"], 0)
        self.assertIsNone(generated_body["confirmed"])
        self.assertEqual(
            generated_body["draft"]["resume_confirmed_at"],
            iso_z(self.current_resume.confirmed_at),
        )

        edited = self.client.patch(
            f"/api/materials/{material_id}/draft",
            json={
                "session_id": session_id,
                "expected_revision": 0,
                "expected_confirmed_at": None,
                "content": "您好！\n\n这是经我修改并重新核验的合成求职信。",
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["revision"], 1)
        self.assertIn("经我修改", edited.json()["draft"]["content"])
        stale_edit = self.client.patch(
            f"/api/materials/{material_id}/draft",
            json={
                "session_id": session_id,
                "expected_revision": 0,
                "expected_confirmed_at": None,
                "content": "旧窗口覆盖正文",
            },
        )
        self.assertEqual(stale_edit.status_code, 409, stale_edit.text)
        self.assertEqual(stale_edit.json()["detail"]["code"], "material_conflict")
        self.assertIn("经我修改", self.client.get(f"/api/materials/{material_id}").json()["draft"]["content"])

        confirmed = self.client.post(
            f"/api/materials/{material_id}/confirm",
            json={
                "acknowledged": True,
                "expected_revision": 1,
                "expected_confirmed_at": None,
            },
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        confirmed_at = confirmed.json()["confirmed"]["confirmed_at"]
        repeated_confirm = self.client.post(
            f"/api/materials/{material_id}/confirm",
            json={
                "acknowledged": True,
                "expected_revision": 1,
                "expected_confirmed_at": None,
            },
        )
        self.assertEqual(repeated_confirm.status_code, 200, repeated_confirm.text)
        self.assertEqual(repeated_confirm.json()["confirmed"]["confirmed_at"], confirmed_at)

        approval = self.client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material_id},
        )
        self.assertEqual(approval.status_code, 200, approval.text)
        task_id = approval.json()["approval"]["taskId"]
        waiting = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual(waiting["application"]["status"], "draft")
        self.assertEqual(waiting["status_events"], [])
        self.assertEqual(len(waiting["approvals"]), 1)
        self.assertEqual(waiting["approvals"][0]["executionStatus"], "awaiting_decision")
        self.assertIsNone(waiting["approvals"][0].get("receipt"))

        approved = self.client.post(f"/api/approvals/{task_id}/decision", json={"decision": "approved"})
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["executionStatus"], "executed")
        self.assertEqual(approved.json()["receipt"]["channel"], "simulated")
        submitted_at = approved.json()["receipt"]["submitted_at"]
        repeated_decision = self.client.post(
            f"/api/approvals/{task_id}/decision", json={"decision": "approved"}
        )
        self.assertEqual(repeated_decision.status_code, 200, repeated_decision.text)
        self.assertEqual(repeated_decision.json()["receipt"]["submitted_at"], submitted_at)
        reloaded = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual(reloaded["application"]["status"], "submitted")
        self.assertEqual(len(reloaded["status_events"]), 1)
        self.assertEqual(reloaded["status_events"][0]["to_status"], "submitted")
        self.assertEqual(len(reloaded["approvals"]), 1)
        self.assertEqual(reloaded["approvals"][0]["receipt"]["channel"], "simulated")

    def test_resume_version_switch_keeps_history_and_rejects_stale_draft_edit(self):
        """切换已确认简历后：旧草稿编辑由后端拒绝，历史确认快照保留，新生成绑定新简历版本。"""
        job = make_job("c5-resume-switch-1", title="简历版本切换实习生", company="版本合成科技")
        application = self.create_application(job)
        application_id = application["application_id"]
        self.app.state.trusted_material_provider = ToolSessionMaterialContextProvider(
            self.app.state.assistant_service.session_store,
            confirmed_resume_provider=lambda: self.current_resume,
        )
        session_id = self.new_session("简历版本切换")
        handoff = self.client.post(
            f"/api/applications/{application_id}/assistant-handoff",
            json={"session_id": session_id},
        )
        self.assertEqual(handoff.status_code, 200, handoff.text)

        old_resume_at = iso_z(self.current_resume.confirmed_at)
        generated = self.client.post(
            "/api/materials/generate",
            json={
                "session_id": session_id,
                "application_id": application_id,
                "material_type": "cover_letter",
                "consented": True,
                "expected_resume_confirmed_at": old_resume_at,
                "expected_job_snapshot_hash": job_snapshot_hash(job),
            },
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        confirmed = self.client.post(
            f"/api/materials/{generated.json()['material_id']}/confirm",
            json={"acknowledged": True, "expected_revision": 0, "expected_confirmed_at": None},
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        old_snapshot_at = confirmed.json()["confirmed"]["confirmed_at"]
        greeting = self.client.post(
            "/api/materials/generate",
            json={
                "session_id": session_id,
                "application_id": application_id,
                "material_type": "greeting",
                "consented": True,
                "expected_resume_confirmed_at": old_resume_at,
                "expected_job_snapshot_hash": job_snapshot_hash(job),
            },
        )
        self.assertEqual(greeting.status_code, 201, greeting.text)
        greeting_id = greeting.json()["material_id"]
        self.assertEqual(greeting.json()["draft"]["resume_confirmed_at"], old_resume_at)

        self.current_resume = make_resume(
            name="林知夏（V2）",
            confirmed_at=self.now - timedelta(days=1),
        )
        new_resume_at = iso_z(self.current_resume.confirmed_at)
        stale_edit = self.client.patch(
            f"/api/materials/{greeting_id}/draft",
            json={
                "session_id": session_id,
                "expected_revision": 0,
                "expected_confirmed_at": None,
                "content": "旧简历草稿不应被新版本保存。",
            },
        )
        self.assertEqual(stale_edit.status_code, 400, stale_edit.text)
        self.assertEqual(stale_edit.json()["detail"]["code"], "material_input_invalid")

        detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        cover = next(item for item in detail["materials"] if item["material_type"] == "cover_letter")
        self.assertEqual(cover["confirmed"]["confirmed_at"], old_snapshot_at)
        self.assertEqual(cover["confirmed"]["resume_confirmed_at"], old_resume_at)
        self.assertEqual(cover["draft"]["content"], "您好！感谢您阅读这份合成材料。")
        old_greeting = next(item for item in detail["materials"] if item["material_id"] == greeting_id)
        self.assertEqual(old_greeting["draft"]["content"], "您好！感谢您阅读这份合成材料。")

        regenerated = self.client.post(
            "/api/materials/generate",
            json={
                "session_id": session_id,
                "application_id": application_id,
                "material_type": "greeting",
                "consented": True,
                "expected_resume_confirmed_at": new_resume_at,
                "expected_job_snapshot_hash": job_snapshot_hash(job),
            },
        )
        self.assertEqual(regenerated.status_code, 201, regenerated.text)
        self.assertEqual(regenerated.json()["draft"]["resume_confirmed_at"], new_resume_at)
        self.assertNotEqual(regenerated.json()["material_id"], greeting_id)

    def test_rejected_approval_does_not_change_application_or_fake_a_receipt(self):
        job = make_job("c5-reject-1", title="测试开发实习生", company="拒绝合成公司")
        application = self.create_application(job)
        application_id = application["application_id"]
        material = self.add_confirmed_material(application_id, job)
        session_id = self.new_session("审批拒绝")
        handoff = self.client.post(
            f"/api/applications/{application_id}/assistant-handoff",
            json={"session_id": session_id, "purpose": "approval"},
        )
        self.assertEqual(handoff.status_code, 200, handoff.text)
        created = self.client.post(
            f"/api/assistant/sessions/{session_id}/approvals",
            json={"application_id": application_id, "material_id": material.material_id},
        )
        self.assertEqual(created.status_code, 200, created.text)
        task_id = created.json()["approval"]["taskId"]
        rejected = self.client.post(
            f"/api/approvals/{task_id}/decision", json={"decision": "rejected"}
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        rejected_body = rejected.json()
        self.assertEqual(rejected_body["decision"], "rejected")
        self.assertEqual(rejected_body["executionStatus"], "rejected")
        self.assertFalse(rejected_body["receiptValid"])
        self.assertIsNone(rejected_body["receipt"])
        detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual(detail["application"]["status"], "draft")
        self.assertEqual(detail["status_events"], [])
        self.assertEqual(detail["approvals"][0]["executionStatus"], "rejected")
        self.assertFalse(detail["approvals"][0]["receiptValid"])
        self.assertEqual(detail["direct_transitions"], ["cancelled"])
        self.assertTrue(detail["requires_approval_to_submit"])

    def test_assistant_handoff_is_explicit_context_only_and_uses_server_truth(self):
        job = make_job("c5-handoff-1", title="后端平台实习生", company="交接合成公司")
        application = self.create_application(job)
        application_id = application["application_id"]
        record_before = self.registry.get(job.identity)
        self.assertIsNotNone(record_before)
        detail_before = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertTrue(detail_before["assistant_handoff_available"])
        self.assertEqual(detail_before["assistant_handoff_reason"], "")
        self.assertTrue(detail_before["trusted_job"]["matches_application_snapshot"])
        self.assertEqual(detail_before["trusted_job"]["current_snapshot"]["title"], job.title)
        session_id = self.new_session("投递分析")
        baseline_session = self.client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(len(baseline_session.get("messages", [])), 0)
        with patch.object(
            self.app.state.assistant_service,
            "_ensure_agent",
            side_effect=AssertionError("交接不应创建 Agent"),
        ) as ensure_agent:
            handoff = self.client.post(
                f"/api/applications/{application_id}/assistant-handoff",
                json={"session_id": session_id},
            )
            ensure_agent.assert_not_called()
        self.assertEqual(handoff.status_code, 200, handoff.text)
        body = handoff.json()
        self.assertEqual(body["context_source"], "trusted_registry")
        self.assertTrue(body["stored_count"] >= 1)
        self.assertEqual(body["job_identity"], job.identity)
        after = self.client.get(f"/api/assistant/sessions/{session_id}").json()
        self.assertEqual(len(after.get("messages", [])), 0)
        self.assertEqual(self.client.get("/api/approvals").json(), [])
        trusted_state = self.app.state.assistant_service.session_store.for_session(session_id)
        self.assertEqual([item.identity for item in trusted_state.jobs()], [job.identity])
        self.assertIsNotNone(trusted_state.handoff_target)
        self.assertEqual(trusted_state.handoff_target.identity, job.identity)
        self.assertEqual(trusted_state.handoff_target.snapshot_hash, record_before.snapshot_hash)
        self.assertTrue(trusted_state.handoff_target_is_current())
        self.assertFalse(trusted_state.application_consent_for_external_model)
        self.assertFalse(trusted_state.consent_for_external_model)
        target = self.registry.session_target(session_id)
        self.assertEqual(target["job_identity"], job.identity)
        self.assertEqual(target["snapshot_hash"], record_before.snapshot_hash)
        self.assertTrue(target["is_current"])

        # C4 的无 identity 工具调用仍直接使用刚绑定的目标，不触发重新搜索或其他岗位。
        trusted_state.confirmed_resume = self.current_resume
        self.assertTrue(trusted_state.grant_consent())
        match_tool = make_match_jobs_tool(
            MatchingService(),
            store=self.app.state.assistant_service.session_store,
            as_of=lambda: self.now.date(),
        )
        runtime = SimpleNamespace(config={"configurable": {SESSION_CONFIG_KEY: session_id}})
        matched = match_tool.func(runtime=runtime)
        self.assertEqual(matched["status"], "ok")
        self.assertEqual(matched["data"]["matched_count"], 1)
        self.assertEqual(matched["data"]["matches"][0]["identity"], job.identity)
        self.assertFalse(trusted_state.application_consent_for_external_model)

        missing_session = self.client.post(
            f"/api/applications/{application_id}/assistant-handoff",
            json={"session_id": "missing-assistant-session"},
        )
        self.assertEqual(missing_session.status_code, 404, missing_session.text)
        missing_application = self.client.post(
            "/api/applications/missing/assistant-handoff",
            json={"session_id": session_id},
        )
        self.assertEqual(missing_application.status_code, 404, missing_application.text)
        self.assertEqual(
            self.client.post(
                f"/api/applications/{application_id}/assistant-handoff",
                json={"session_id": session_id, "job": job.model_dump(mode="json")},
            ).status_code,
            422,
        )

        # 旧记录没有可信登记时明确拒绝，不能把投递快照伪造成可信引用或静默换岗位。
        legacy_job = make_job("c5-handoff-legacy", title="旧接口岗位", company="旧记录合成公司")
        legacy = self.client.post(
            "/api/applications",
            json={"job": legacy_job.model_dump(mode="json"), "note": "旧接口"},
        )
        self.assertEqual(legacy.status_code, 201, legacy.text)
        legacy_application_id = legacy.json()["application_id"]
        legacy_detail = self.client.get(f"/api/applications/{legacy_application_id}/detail").json()
        self.assertFalse(legacy_detail["assistant_handoff_available"])
        self.assertIsNone(legacy_detail["trusted_job"])
        self.assertIn("无法建立精确", legacy_detail["assistant_handoff_reason"])
        legacy_handoff = self.client.post(
            f"/api/applications/{legacy_application_id}/assistant-handoff",
            json={"session_id": session_id},
        )
        self.assertEqual(legacy_handoff.status_code, 404, legacy_handoff.text)
        self.assertEqual(legacy_handoff.json()["detail"]["code"], "job_reference_not_found")
        self.assertEqual([item.identity for item in trusted_state.jobs()], [job.identity])

        # 搜索/重新登记带来的新摘要不能覆盖已绑定快照，也不能绕过目标失效校验。
        changed = make_job("c5-handoff-1", title=job.title, company=job.company)
        changed = changed.model_copy(update={"description": "重新搜索得到的更新正文（不得覆盖已绑定快照）"})
        trusted_state.remember_jobs([changed])
        self.assertEqual(trusted_state.job(job.identity).description, job.description)
        self.assertEqual(trusted_state.handoff_snapshot_preserved, 1)
        self.assertTrue(trusted_state.handoff_target_is_current())
        self.register(changed)
        self.assertFalse(trusted_state.handoff_target_is_current())
        self.assertEqual(trusted_state.job(job.identity).description, job.description)

    def test_handoff_refuses_changed_snapshot_without_silent_replacement(self):
        job = make_job("c5-mismatch-1", title="历史岗位名", company="快照合成公司")
        item = self.register(job)[0]
        created = self.create_from_ref(item)
        self.assertEqual(created.status_code, 201, created.text)
        application_id = created.json()["application_id"]
        changed = job.model_copy(update={"title": "当前岗位名", "requirements": "更新后的当前要求"})
        self.register(changed)

        detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual(detail["application"]["job"]["title"], "历史岗位名")
        self.assertEqual(detail["trusted_job"]["current_snapshot"]["title"], "当前岗位名")
        self.assertFalse(detail["trusted_job"]["matches_application_snapshot"])
        self.assertFalse(detail["assistant_handoff_available"])
        self.assertIn("历史岗位快照", detail["assistant_handoff_reason"])
        self.assertIn("不会静默替换", detail["assistant_handoff_reason"])
        self.assertEqual(detail["next_actions"], [])

        session_id = self.new_session("快照冲突")
        response = self.client.post(
            f"/api/applications/{application_id}/assistant-handoff",
            json={"session_id": session_id},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "job_snapshot_stale")
        state = self.app.state.assistant_service.session_store.for_session(session_id)
        self.assertEqual(state.jobs(), [])
        self.assertIsNone(state.handoff_target)
        self.assertFalse(state.application_consent_for_external_model)
        self.assertEqual(
            self.client.get(f"/api/assistant/sessions/{session_id}").json()["messages"],
            [],
        )

    def _handoff(self, client: TestClient, application_id: str, payload: dict | None = None):
        return client.post(
            f"/api/applications/{application_id}/assistant-handoff",
            json=payload or {},
        )

    def test_application_session_binding_survives_rename_collision_delete_and_bad_binding(self):
        job1 = make_job("bind-job-1", title="同名后端岗位", company="同名合成公司")
        job2 = make_job("bind-job-2", title="同名后端岗位", company="同名合成公司")
        application1 = self.create_application(job1)
        application2 = self.create_application(job2)
        app1 = application1["application_id"]
        app2 = application2["application_id"]

        first = self._handoff(self.client, app1, {})
        self.assertEqual(first.status_code, 200, first.text)
        first_body = first.json()
        self.assertFalse(first_body["reused"])
        self.assertEqual(first_body["purpose"], "analysis")
        session1 = first_body["session_id"]
        session1_title = self.client.get(f"/api/assistant/sessions/{session1}").json()["title"]

        # 手动创建一个与会话 1 同标题但无绑定的会话，制造标题碰撞。
        collision_session = self.new_session(title=session1_title)
        renamed = self.client.patch(
            f"/api/assistant/sessions/{session1}",
            json={"title": "用户重命名后的投递会话"},
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)

        # 重命名后重复进入仍按投递 ID + 用途复用原会话，不依赖标题。
        repeat = self._handoff(self.client, app1, {})
        self.assertEqual(repeat.status_code, 200, repeat.text)
        self.assertEqual(repeat.json()["session_id"], session1)
        self.assertTrue(repeat.json()["reused"])

        # 另一投递即使标题完全相同，也不会复用会话 1 或同标题无绑定会话。
        second = self._handoff(self.client, app2, {})
        self.assertEqual(second.status_code, 200, second.text)
        session2 = second.json()["session_id"]
        self.assertNotIn(session2, {session1, collision_session})
        self.assertFalse(second.json()["reused"])
        self.assertEqual(
            self.client.get(f"/api/assistant/sessions/{session2}").json()["title"],
            session1_title,
        )

        # 不同用途独立绑定，重复进入复用各自会话；交替操作互不串用。
        material_handoff = self._handoff(self.client, app2, {"purpose": "materials"})
        self.assertEqual(material_handoff.status_code, 200, material_handoff.text)
        material_session = material_handoff.json()["session_id"]
        self.assertNotEqual(material_session, session2)
        self.assertFalse(material_handoff.json()["reused"])
        repeated_material = self._handoff(self.client, app2, {"purpose": "materials"})
        self.assertEqual(repeated_material.json()["session_id"], material_session)
        self.assertTrue(repeated_material.json()["reused"])
        self.assertEqual(self._handoff(self.client, app2, {}).json()["session_id"], session2)
        self.assertEqual(self._handoff(self.client, app1, {}).json()["session_id"], session1)
        self.assertEqual(self._handoff(self.client, app2, {}).json()["session_id"], session2)

        # 不能把其他投递的会话显式交给当前投递复用。
        foreign = self._handoff(self.client, app1, {"session_id": material_session})
        self.assertEqual(foreign.status_code, 409, foreign.text)
        self.assertEqual(foreign.json()["detail"]["code"], "assistant_application_binding_conflict")

        # 绑定的会话被删除后，下一次进入安全重建新会话并更新绑定。
        deleted = self.client.delete(f"/api/assistant/sessions/{session2}")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertIsNone(
            self.app.state.assistant_service.get_session_application_binding(session2)
        )
        recovered = self._handoff(self.client, app2, {})
        self.assertEqual(recovered.status_code, 200, recovered.text)
        session3 = recovered.json()["session_id"]
        self.assertNotEqual(session3, session2)
        self.assertFalse(recovered.json()["reused"])
        self.assertEqual(
            self.app.state.assistant_service.get_application_binding(app2, "analysis")["session_id"],
            session3,
        )

        # 绑定记录的岗位身份/快照异常时，复用前验证失败并安全重建，而非沿用错误会话。
        spare = self.new_session(title="异常绑定候选")
        self.assertIsNotNone(
            self.app.state.assistant_service.store.bind_application_session(
                application_id=app1,
                purpose="analysis",
                session_id=spare,
                job_identity="job_radar:other",
                snapshot_hash="0" * 64,
            )
        )
        rebuilt = self._handoff(self.client, app1, {})
        self.assertEqual(rebuilt.status_code, 200, rebuilt.text)
        rebuilt_session = rebuilt.json()["session_id"]
        self.assertNotEqual(rebuilt_session, spare)
        self.assertFalse(rebuilt.json()["reused"])
        self.assertEqual(rebuilt.json()["job_identity"], job1.identity)
        self.assertEqual(
            self.app.state.assistant_service.get_application_binding(app1, "analysis")["session_id"],
            rebuilt_session,
        )

    def test_material_and_approval_reject_unbound_or_other_application_sessions(self):
        job1 = make_job("scope-job-1", title="范围岗位甲", company="范围合成公司")
        job2 = make_job("scope-job-2", title="范围岗位乙", company="范围合成公司")
        app1 = self.create_application(job1)["application_id"]
        app2 = self.create_application(job2)["application_id"]
        self.app.state.trusted_material_provider = ToolSessionMaterialContextProvider(
            self.app.state.assistant_service.session_store,
            confirmed_resume_provider=lambda: self.current_resume,
        )
        material1 = self.add_confirmed_material(app1, job1)
        material2 = self.add_confirmed_material(app2, job2)

        handoff1 = self._handoff(self.client, app1, {"purpose": "materials"})
        handoff2 = self._handoff(self.client, app2, {"purpose": "materials"})
        self.assertEqual(handoff1.status_code, 200, handoff1.text)
        self.assertEqual(handoff2.status_code, 200, handoff2.text)
        session1 = handoff1.json()["session_id"]
        session2 = handoff2.json()["session_id"]
        self.assertNotEqual(session1, session2)

        # 即使会话里有岗位乙的可信上下文，绑定属于投递甲也不能用于修改投递乙的材料。
        state1 = self.app.state.assistant_service.session_store.for_session(session1)
        state1.confirmed_resume = self.current_resume
        state1.remember_jobs([job1, job2])
        cross_edit = self.client.patch(
            f"/api/materials/{material2.material_id}/draft",
            json={
                "session_id": session1,
                "expected_revision": 0,
                "expected_confirmed_at": None,
                "content": "跨投递修改合成内容",
            },
        )
        self.assertEqual(cross_edit.status_code, 409, cross_edit.text)
        self.assertEqual(cross_edit.json()["detail"]["code"], "assistant_application_binding_conflict")
        cross_generate = self.client.post(
            "/api/materials/generate",
            json={
                "session_id": session1,
                "application_id": app2,
                "material_type": "cover_letter",
                "consented": True,
                "expected_resume_confirmed_at": iso_z(self.current_resume.confirmed_at),
                "expected_job_snapshot_hash": job_snapshot_hash(job2),
            },
        )
        self.assertEqual(cross_generate.status_code, 409, cross_generate.text)
        self.assertEqual(cross_generate.json()["detail"]["code"], "assistant_application_binding_conflict")

        # 审批不能仅凭会话存在或会话属于其他投递就通过。
        unbound_session = self.new_session("无绑定审批会话")
        for session_id in (unbound_session, session2):
            rejected = self.client.post(
                f"/api/assistant/sessions/{session_id}/approvals",
                json={"application_id": app1, "material_id": material1.material_id},
            )
            self.assertEqual(rejected.status_code, 409, rejected.text)
            self.assertEqual(
                rejected.json()["detail"]["code"],
                "assistant_application_binding_conflict",
            )
        wrong_material = self.client.post(
            f"/api/assistant/sessions/{session1}/approvals",
            json={"application_id": app1, "material_id": material2.material_id},
        )
        self.assertEqual(wrong_material.status_code, 409, wrong_material.text)
        self.assertEqual(
            wrong_material.json()["detail"]["code"],
            "assistant_application_binding_conflict",
        )

        # 正常流程使用服务端按投递 ID + purpose=approval 解析的绑定会话。
        approval_handoff = self._handoff(self.client, app1, {"purpose": "approval"})
        self.assertEqual(approval_handoff.status_code, 200, approval_handoff.text)
        approval_session = approval_handoff.json()["session_id"]
        self.assertNotEqual(approval_session, session1)
        created = self.client.post(
            f"/api/assistant/sessions/{approval_session}/approvals",
            json={"application_id": app1, "material_id": material1.material_id},
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertTrue(created.json()["created"])

        renamed = self.client.patch(
            f"/api/assistant/sessions/{approval_session}",
            json={"title": "改名后的审批会话"},
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)
        repeated_handoff = self._handoff(self.client, app1, {"purpose": "approval"})
        self.assertEqual(repeated_handoff.json()["session_id"], approval_session)
        self.assertTrue(repeated_handoff.json()["reused"])
        repeated_approval = self.client.post(
            f"/api/assistant/sessions/{approval_session}/approvals",
            json={"application_id": app1, "material_id": material1.material_id},
        )
        self.assertEqual(repeated_approval.status_code, 200, repeated_approval.text)
        self.assertFalse(repeated_approval.json()["created"])

        # 可信岗位快照更新后，旧绑定会话不能仅因仍存在就继续发起审批。
        changed_job = job1.model_copy(update={"requirements": "快照更新后的合成要求"})
        self.register(changed_job)
        stale_approval = self.client.post(
            f"/api/assistant/sessions/{approval_session}/approvals",
            json={"application_id": app1, "material_id": material1.material_id},
        )
        self.assertEqual(stale_approval.status_code, 409, stale_approval.text)
        self.assertEqual(
            stale_approval.json()["detail"]["code"],
            "assistant_application_binding_conflict",
        )

    def test_handoff_concurrent_creation_and_restart_reuses_persisted_binding(self):
        job = make_job("bind-restart-1", title="重启绑定岗位", company="重启合成公司")
        app = self.create_application(job)["application_id"]
        sessions_before = len(self.client.get("/api/assistant/sessions").json())
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(
                lambda _index: self.management.handoff_to_assistant(
                    app,
                    ApplicationAssistantHandoffRequest(purpose="analysis"),
                ),
                range(6),
            ))
        session_ids = {result.session_id for result in results}
        self.assertEqual(len(session_ids), 1)
        session_id = next(iter(session_ids))
        self.assertEqual(sum(1 for result in results if result.reused), 5)
        sessions_after = len(self.client.get("/api/assistant/sessions").json())
        self.assertEqual(sessions_after, sessions_before + 1)
        binding = self.app.state.assistant_service.get_application_binding(app, "analysis")
        self.assertEqual(binding["session_id"], session_id)
        self.assertEqual(binding["job_identity"], job.identity)
        self.assertEqual(binding["snapshot_hash"], job_snapshot_hash(job))

        # 模拟服务重启：新的 AssistantStore / ToolSessionStore / Registry 实例共享同一持久化文件。
        restarted_app = create_app(
            services=self.services,
            storage_backend="memory",
            assistant_store_path=str(Path(self.tmp.name) / "assistant.db"),
            resume_store_path=str(Path(self.tmp.name) / "resume.db"),
            mail_event_repository=self.mail_events,
        )
        restarted_registry = TrustedJobRegistry(Path(self.tmp.name) / "trusted.json")
        restarted_job_exploration = JobExplorationService(
            favorite_service=self.services.favorites,
            assistant_service=restarted_app.state.assistant_service,
            confirmed_resume_provider=lambda: self.current_resume,
            registry=restarted_registry,
        )
        restarted_app.state.job_exploration_service = restarted_job_exploration
        restarted_management = ApplicationManagementService(
            applications=self.services.applications,
            materials=self.services.materials,
            feedbacks=self.services.feedbacks,
            assistant_service=restarted_app.state.assistant_service,
            job_exploration_service=restarted_job_exploration,
            resume_provider=lambda: self.current_resume,
            schedule_service=restarted_app.state.schedule_service,
            mail_events=self.mail_events,
            clock=lambda: self.now,
        )
        restarted_app.state.application_management_service = restarted_management
        restarted_client = TestClient(restarted_app)
        try:
            restarted = self._handoff(restarted_client, app, {})
            self.assertEqual(restarted.status_code, 200, restarted.text)
            self.assertEqual(restarted.json()["session_id"], session_id)
            self.assertTrue(restarted.json()["reused"])
            restored_state = restarted_app.state.assistant_service.session_store.for_session(session_id)
            self.assertEqual([item.identity for item in restored_state.jobs()], [job.identity])
            self.assertIsNotNone(restored_state.handoff_target)
            self.assertEqual(restored_state.handoff_target.identity, job.identity)
            self.assertEqual(restored_state.handoff_target.snapshot_hash, job_snapshot_hash(job))
            self.assertTrue(restored_state.handoff_target_is_current())
        finally:
            restarted_client.close()

    def test_exact_name_matches_are_candidates_not_actions_and_inactive_events_excluded(self):
        job = make_job("c5-candidate-1", title="节奏分析师", company="候选合成公司")
        created = self.create_application(job)
        application_id = created["application_id"]
        interview = self.add_mail_event(
            job=job,
            event_type=MailEventType.INTERVIEW,
            event_time=self.now + timedelta(days=2),
        )
        detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual(detail["next_actions"], [])
        self.assertEqual(len(detail["recruitment_candidates"]), 1)
        self.assertEqual(detail["recruitment_candidates"][0]["reference_id"], interview.event_id)
        self.assertIn("未经人工确认", detail["recruitment_candidates"][0]["detail"])
        workspace = self.client.get("/api/applications/workspace").json()
        item = next(
            item for item in workspace["items"]
            if item["application"]["application_id"] == application_id
        )
        self.assertIsNone(item["next_action"])
        self.assertEqual(item["recruitment_candidate_count"], 1)

        # linked 表示已进入后续流程，不能再次作为待处理候选；原始事件仍保留只读审计。
        self.add_mail_event(
            job=job,
            event_type=MailEventType.INTERVIEW,
            event_time=self.now + timedelta(days=3),
            status=MailEventStatus.LINKED,
            message_key="linked",
        )
        self.add_mail_event(
            job=job,
            event_type=MailEventType.WRITTEN_TEST,
            event_time=self.now + timedelta(days=1),
            status=MailEventStatus.EXTRACTED,
            message_key="extracted",
        )
        self.add_mail_event(
            job=job,
            event_type=MailEventType.DEADLINE,
            deadline=self.now - timedelta(hours=1),
            message_key="past",
        )
        wrong_position = job.model_copy(update={"title": "另一个岗位"})
        self.add_mail_event(
            job=wrong_position,
            event_type=MailEventType.INTERVIEW,
            event_time=self.now + timedelta(hours=4),
            message_key="wrong-position",
        )
        detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual(detail["next_actions"], [])
        self.assertEqual(len(detail["recruitment_candidates"]), 2)
        self.assertEqual(
            [candidate["reference_id"] for candidate in detail["recruitment_candidates"]],
            ["event-c5-candidate-1-extracted", interview.event_id],
        )
        self.assertEqual(len(detail["recruitment_events"]), 4)
        self.assertTrue(any(event["status"] == "linked" for event in detail["recruitment_events"]))

        # 只有显式 linked_application_id 的日程才提升为下一步行动；候选不参与下一步行动。
        future_start = self.now + timedelta(days=2)
        self.app.state.schedule_service.create(ScheduleItem(
            item_id="c5-candidate-schedule",
            title="合成联系确认",
            kind=ScheduleKind.INTERVIEW,
            time_range=TimeRange(start=future_start, end=future_start + timedelta(hours=1)),
            linked_application_id=application_id,
            created_at=self.now,
            updated_at=self.now,
        ))
        detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertEqual([action["kind"] for action in detail["next_actions"]], ["schedule"])
        self.assertEqual(len(detail["recruitment_candidates"]), 2)
        workspace = self.client.get("/api/applications/workspace").json()
        item = next(
            item for item in workspace["items"]
            if item["application"]["application_id"] == application_id
        )
        self.assertEqual(item["next_action"]["kind"], "schedule")
        self.assertEqual(item["recruitment_candidate_count"], 2)

    def test_invalid_or_stale_approval_states_never_become_next_actions(self):
        base = {
            "taskId": "task-x",
            "createdAt": self.now.isoformat(),
            "materialVersion": 1,
            "materialType": "cover_letter",
            "executionStatus": "awaiting_decision",
        }
        self.assertIsNotNone(self.management._approval_action(base))
        for field_name, value in (
            ("staleReason", "材料或岗位已变更"),
            ("checkpointError", "检查点不可读"),
            ("executionStatus", "invalid"),
            ("executionStatus", "rejected"),
            ("executionStatus", "unknown"),
        ):
            case = {**base, field_name: value}
            self.assertIsNone(self.management._approval_action(case))

    def test_auxiliary_failures_are_visible_and_primary_db_failure_is_not_mocked(self):
        job = make_job("c5-failure-1", title="稳定性实习生", company="错误合成公司")
        application = self.create_application(job)
        application_id = application["application_id"]
        self.management._mail_events = BrokenMailEvents()
        workspace = self.client.get("/api/applications/workspace")
        self.assertEqual(workspace.status_code, 200, workspace.text)
        workspace_body = workspace.json()
        self.assertTrue(any("读取招聘事件失败" in warning for warning in workspace_body["warnings"]))
        self.assertTrue(any("合成招聘事件库不可用" in warning for warning in workspace_body["warnings"]))
        detail = self.client.get(f"/api/applications/{application_id}/detail").json()
        self.assertTrue(any("读取招聘事件失败" in warning for warning in detail["warnings"]))
        self.assertEqual(detail["next_actions"], [])

        with patch.object(
            self.services.applications,
            "list_by_user",
            side_effect=RepositoryUnavailableError("合成 MySQL 连接失败"),
        ):
            failed = self.client.get("/api/applications/workspace")
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertEqual(failed.json()["detail"]["code"], "repository_unavailable")
        self.assertNotIn("summary", failed.json())


if __name__ == "__main__":
    unittest.main()
