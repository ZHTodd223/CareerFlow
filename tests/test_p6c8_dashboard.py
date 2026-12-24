"""P6-C8 求职工作台真实聚合：服务、API、异常隔离与跨模块一致性。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from career.api.app import create_app
from career.business_services import build_business_services
from career.db.models import ApplicationStatus
from career.db.planning_repository import MemoryPlanningStore
from career.jobs.models import Job, RecruitType
from career.mail.event_repository import MemoryMailEventRepository
from career.mail.events import JobMailEvent, MailEventStatus, MailEventType
from career.mail.models import MailboxKey, MailMessage
from career.mail.schedule_service import MailScheduleService
from career.mail.settings import MailSettings
from career.materials.models import (
    GeneratedMaterialBlock,
    MaterialGenerationOutput,
    MaterialType,
)
from career.materials.service import MaterialService
from career.schedule.course_repository import MemoryCourseStore
from career.schedule.course_service import CourseScheduleService
from career.schedule.models import (
    ScheduleFlexibility,
    ScheduleItem,
    ScheduleKind,
    TimeRange,
)
from career.schedule.planning_workspace_service import SchedulePlanningWorkspaceService
from career.schedule.repository import MemoryScheduleRepository
from career.schedule.service import ScheduleService
from career.schedule.workspace_service import ScheduleWorkspaceService
from career.schemas import ConfirmedResume, EvidenceFact, JobPreferences, ResumeProfile
from career.workflows.state import ApprovalDecision
from tests._test_env import TEST_TMP_ROOT, mark_submitted_for_test

BEIJING = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 23, 9, 0, tzinfo=BEIJING)
ROOT = Path(__file__).resolve().parents[1]
RUNTIME = TEST_TMP_ROOT


class Clock:
    def __init__(self, value: datetime = NOW.astimezone(timezone.utc)) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


class FakeMaterialModel:
    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        return MaterialGenerationOutput(
            blocks=[GeneratedMaterialBlock(text="您好！这是一份合成测试材料草稿。")]
        )


def make_job(source_job_id: str = "p6c8-job-1", *, title: str = "后端开发实习生") -> Job:
    return Job(
        source="job_radar",
        source_job_id=source_job_id,
        title=title,
        company="青禾合成科技有限公司",
        cities=["杭州"],
        recruit_types=[RecruitType.INTERN],
        description="P6-C8 合成测试岗位，不指向真实招聘信息。",
        source_url=f"https://example.invalid/jobs/{source_job_id}",
    )


def job_payload(job: Job) -> dict:
    return job.model_dump(mode="json")


def make_resume() -> ConfirmedResume:
    return ConfirmedResume(
        profile=ResumeProfile(
            name=EvidenceFact(value="林知夏", evidence="姓名：林知夏"),
        ),
        preferences=JobPreferences(target_cities=["杭州"]),
        confirmed_at=NOW,
    )


def make_message() -> MailMessage:
    return MailMessage(
        mailbox=MailboxKey(account_id="p6c8-synthetic", mailbox="INBOX"),
        message_id="<p6c8-synthetic@example.invalid>",
        uid=1,
        uid_validity=1,
        subject="合成面试邀请",
        sender="recruiter@example.invalid",
        received_at=NOW,
        body_text="合成测试邮件正文，不连接真实邮箱。",
    )


def make_event(
    message: MailMessage,
    *,
    event_id: str,
    event_index: int,
    event_type: MailEventType = MailEventType.INTERVIEW,
    event_time: datetime,
    status: MailEventStatus = MailEventStatus.EXTRACTED,
    warnings: list[str] | None = None,
) -> JobMailEvent:
    return JobMailEvent(
        event_id=event_id,
        mailbox=message.mailbox,
        source_message_id=message.message_id,
        event_index=event_index,
        event_type=event_type,
        status=status,
        company="合成招聘公司",
        position="后端实习生",
        event_time=event_time,
        deadline=event_time,
        location="线上会议",
        warnings=warnings or ["合成测试事件，非真实招聘邮件"],
        extracted_at=NOW,
    )


class DashboardHarness:
    def __init__(self) -> None:
        RUNTIME.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=RUNTIME)
        self.clock = Clock()
        self.services = build_business_services(
            storage_backend="memory",
            material_service=MaterialService(model=FakeMaterialModel()),
            approval_checkpoint_path=Path(self.tmp.name) / "approval-checkpoint.db",
        )
        self.schedule_repository = MemoryScheduleRepository()
        self.schedule_service = ScheduleService(self.schedule_repository, clock=self.clock)
        self.course_service = CourseScheduleService(
            MemoryCourseStore(self.schedule_repository), self.schedule_repository, clock=self.clock
        )
        self.mail_event_repository = MemoryMailEventRepository()
        self.message = make_message()
        self.mail_service = MailScheduleService(
            settings=MailSettings(
                _env_file=None,
                mail_imap_host="",
                mail_username="",
                mail_password="",
                mail_db_path=":memory:",
            ),
            event_repository=self.mail_event_repository,
        )
        self.planning_store = MemoryPlanningStore()
        self.planning_service = SchedulePlanningWorkspaceService(
            self.planning_store,
            self.schedule_repository,
            mail_service=self.mail_service,
            clock=self.clock,
        )
        self.workspace = ScheduleWorkspaceService(
            self.schedule_service,
            self.course_service,
            self.mail_service,
            self.planning_service,
            clock=self.clock,
        )
        self.app = create_app(
            services=self.services,
            schedule_workspace=self.workspace,
            assistant_store_path=str(Path(self.tmp.name) / "assistant.db"),
            resume_store_path=str(Path(self.tmp.name) / "resume.db"),
        )
        self.client = TestClient(self.app)
        self.client.__enter__()

    def close(self) -> None:
        self.client.__exit__(None, None, None)
        self.mail_service.close()
        self.tmp.cleanup()

    def overview(self, *, month: str = "2026-12", tz: str = "Asia/Shanghai") -> dict:
        response = self.client.get("/api/dashboard/overview", params={"month": month, "tz": tz})
        assert response.status_code == 200, response.text
        return response.json()

    def add_schedule(
        self,
        item_id: str,
        title: str,
        kind: ScheduleKind,
        start: datetime,
        end: datetime,
        *,
        location: str = "",
    ) -> ScheduleItem:
        item = ScheduleItem(
            item_id=item_id,
            title=title,
            kind=kind,
            flexibility=ScheduleFlexibility.FIXED,
            time_range=TimeRange(start=start, end=end),
            location=location,
            created_at=self.clock(),
            updated_at=self.clock(),
        )
        return self.schedule_service.create(item)

    def create_approval(self, job: Job | None = None) -> tuple[dict, object]:
        job = job or make_job("p6c8-approval-job", title="待审批岗位")
        response = self.client.post("/api/applications", json={"job": job_payload(job)})
        assert response.status_code == 201, response.text
        application = response.json()
        material = self.services.materials.generate(
            application["application_id"],
            make_resume(),
            job,
            MaterialType.COVER_LETTER,
            consented=True,
        )
        confirmed = self.services.materials.confirm(
            material.material_id,
            acknowledged=True,
            expected_revision=material.revision,
            expected_confirmed_at=None,
        )
        assert confirmed.confirmed is not None
        view = self.services.approvals.create_and_start_task(
            application_id=application["application_id"],
            material_id=material.material_id,
        )
        return application, view


class DashboardOverviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = DashboardHarness()
        self.addCleanup(self.h.close)

    def metrics(self, body: dict) -> dict[str, dict]:
        return {metric["id"]: metric for metric in body["metrics"]}

    def test_empty_database_is_real_zero_and_not_mock(self) -> None:
        body = self.h.overview()
        self.assertEqual(body["month"], "2026-12")
        metrics = self.metrics(body)
        self.assertEqual(set(metrics), {"applications", "interviewing", "favorites", "pending"})
        for metric in metrics.values():
            self.assertTrue(metric["available"], metric)
            self.assertEqual(metric["value"], 0, metric)
            self.assertFalse(metric["incomplete"], metric)
        self.assertEqual(body["progress"]["available"], True)
        self.assertEqual(body["progress"]["total"], 0)
        self.assertFalse(body["progress"]["truncated"])
        self.assertEqual(len(body["progress"]["segments"]), 6)
        self.assertTrue(all(segment["count"] == 0 for segment in body["progress"]["segments"]))
        self.assertEqual(body["schedule"]["available"], True)
        self.assertEqual(body["schedule"]["items"], [])
        self.assertEqual(body["schedule"]["month"], "2026-12")
        self.assertEqual(body["pending"]["items"], [])
        self.assertEqual(body["pending"]["available"], True)
        self.assertFalse(body["pending"]["incomplete"])
        self.assertEqual(body["warnings"], [])
        # 真实空库不会泄漏旧 Mock 示例的 12/3/8 等数字。
        self.assertEqual(metrics["applications"]["value"], 0)
        self.assertEqual(metrics["favorites"]["value"], 0)

    def test_applications_progress_and_favorites_track_business_state(self) -> None:
        job1 = make_job("p6c8-job-1")
        created = self.h.client.post("/api/applications", json={"job": job_payload(job1)})
        self.assertEqual(created.status_code, 201, created.text)
        application_id = created.json()["application_id"]

        workspace = self.h.client.get("/api/applications/workspace").json()
        body = self.h.overview()
        metrics = self.metrics(body)
        self.assertEqual(metrics["applications"]["value"], 0)
        self.assertIn("草稿 1 条", metrics["applications"]["description"])
        self.assertEqual(body["progress"]["total"], workspace["summary"]["total"])
        self.assertEqual(
            {segment["status"]: segment["count"] for segment in body["progress"]["segments"]},
            workspace["summary"]["counts"],
        )
        review = self.h.client.get("/api/review/overview", params={"range": "all"}).json()
        self.assertEqual(
            review["statistics"]["status_counts"],
            workspace["summary"]["counts"],
        )
        self.assertEqual(review["statistics"]["application_count"], 1)

        # 同一真实状态机推进：草稿 → 已投递（测试前置经仓储等价审批事务写入）→ 面试中。
        mark_submitted_for_test(self.h.services, application_id)
        second = self.h.overview()
        self.assertEqual(self.metrics(second)["applications"]["value"], 1)
        self.assertEqual(self.metrics(second)["interviewing"]["value"], 0)
        self.h.services.applications.transition(application_id, ApplicationStatus.INTERVIEWING)

        body = self.h.overview()
        metrics = self.metrics(body)
        self.assertEqual(metrics["applications"]["value"], 1)
        self.assertEqual(metrics["interviewing"]["value"], 1)
        self.assertIn("非面试日程", metrics["interviewing"]["description"])
        workspace = self.h.client.get("/api/applications/workspace").json()
        review = self.h.client.get("/api/review/overview", params={"range": "all"}).json()
        self.assertEqual(workspace["summary"]["counts"]["interviewing"], 1)
        self.assertEqual(review["statistics"]["status_counts"]["interviewing"], 1)
        self.assertEqual(body["progress"]["total"], 1)
        self.assertEqual(
            {segment["status"]: segment["count"] for segment in body["progress"]["segments"]},
            review["statistics"]["status_counts"],
        )

        # 新草稿计入进度/记录，但不计入“累计投递（已提交过）”口径。
        job2 = make_job("p6c8-job-2", title="另一个合成岗位")
        self.assertEqual(
            self.h.client.post("/api/applications", json={"job": job_payload(job2)}).status_code, 201
        )
        body = self.h.overview()
        self.assertEqual(self.metrics(body)["applications"]["value"], 1)
        self.assertIn("草稿 1 条", self.metrics(body)["applications"]["description"])
        self.assertEqual(body["progress"]["total"], 2)
        counts = {segment["status"]: segment["count"] for segment in body["progress"]["segments"]}
        self.assertEqual(counts["draft"], 1)
        self.assertEqual(counts["interviewing"], 1)

        # 草稿直接撤回仍不是已提交投递。
        job3 = make_job("p6c8-job-3", title="撤回合成岗位")
        third = self.h.client.post("/api/applications", json={"job": job_payload(job3)}).json()
        self.h.services.applications.transition(third["application_id"], ApplicationStatus.CANCELLED)
        body = self.h.overview()
        self.assertEqual(self.metrics(body)["applications"]["value"], 1)
        counts = {segment["status"]: segment["count"] for segment in body["progress"]["segments"]}
        self.assertEqual(counts["cancelled"], 1)
        self.assertEqual(body["progress"]["total"], 3)

        # 收藏与取消收藏立即反映真实仓储。
        added = self.h.client.post("/api/favorites", json={"job": job_payload(job1)})
        self.assertEqual(added.status_code, 201, added.text)
        self.assertEqual(len(self.h.client.get("/api/favorites").json()), 1)
        self.assertEqual(self.metrics(self.h.overview())["favorites"]["value"], 1)
        removed = self.h.client.delete("/api/favorites/job_radar:p6c8-job-1")
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(len(self.h.client.get("/api/favorites").json()), 0)
        self.assertEqual(self.metrics(self.h.overview())["favorites"]["value"], 0)

    def test_month_calendar_reuses_schedule_repository_and_handles_boundaries(self) -> None:
        # 2026-12 的月历网格（周一起）是 2026-11-30 至 2027-01-03；查询右边界为 01-04 00:00。
        self.h.add_schedule(
            "sched-course", "合成课程", ScheduleKind.COURSE,
            datetime(2026, 11, 30, 23, 30, tzinfo=BEIJING),
            datetime(2026, 12, 1, 0, 45, tzinfo=BEIJING),
        )
        self.h.add_schedule(
            "sched-interview", "合成面试", ScheduleKind.INTERVIEW,
            datetime(2026, 12, 1, 0, 30, tzinfo=BEIJING),
            datetime(2026, 12, 1, 1, 30, tzinfo=BEIJING),
        )
        self.h.add_schedule(
            "sched-exam", "合成笔试", ScheduleKind.EXAM,
            datetime(2026, 12, 31, 23, 0, tzinfo=BEIJING),
            datetime(2027, 1, 1, 2, 0, tzinfo=BEIJING),
        )
        self.h.add_schedule(
            "sched-personal", "合成个人安排", ScheduleKind.PERSONAL,
            datetime(2027, 1, 1, 0, 15, tzinfo=BEIJING),
            datetime(2027, 1, 1, 1, 0, tzinfo=BEIJING),
        )
        self.h.add_schedule(
            "sched-prev", "合成上月跨界", ScheduleKind.OTHER,
            datetime(2026, 11, 29, 23, 0, tzinfo=BEIJING),
            datetime(2026, 11, 30, 1, 0, tzinfo=BEIJING),
        )
        self.h.add_schedule(
            "sched-outside", "合成界外", ScheduleKind.OTHER,
            datetime(2027, 1, 5, 0, 0, tzinfo=BEIJING),
            datetime(2027, 1, 5, 1, 0, tzinfo=BEIJING),
        )

        body = self.h.overview()
        schedule = body["schedule"]
        self.assertTrue(schedule["available"], schedule)
        self.assertEqual(schedule["timezone"], "Asia/Shanghai")
        self.assertEqual(schedule["range_start"], "2026-11-30T00:00:00+08:00")
        self.assertEqual(schedule["range_end"], "2027-01-04T00:00:00+08:00")
        ids = {item["item_id"] for item in schedule["items"]}
        self.assertEqual(
            ids,
            {"sched-course", "sched-interview", "sched-exam", "sched-personal", "sched-prev"},
        )
        self.assertNotIn("sched-outside", ids)
        by_id = {item["item_id"]: item for item in schedule["items"]}
        self.assertEqual(by_id["sched-exam"]["start"], "2026-12-31T23:00:00+08:00")
        self.assertEqual(by_id["sched-exam"]["end"], "2027-01-01T02:00:00+08:00")
        self.assertEqual(by_id["sched-course"]["kind"], "course")
        self.assertEqual(by_id["sched-interview"]["kind"], "interview")
        for item in schedule["items"]:
            self.assertEqual(set(item), {"item_id", "title", "kind", "start", "end", "location", "linked_application_id"})

        # 与智能日程同一统一仓储/同一查询窗口的结果一致。
        workspace = self.h.client.get(
            "/api/schedule/workspace",
            params={
                "start": schedule["range_start"],
                "end": schedule["range_end"],
                "tz": "Asia/Shanghai",
            },
        )
        self.assertEqual(workspace.status_code, 200, workspace.text)
        self.assertEqual({item["item_id"] for item in workspace.json()["items"]}, ids)

        # 时区参数改变统计窗口的本地边界；同一时刻仍按带时区 ISO 返回。
        utc_body = self.h.overview(tz="UTC")
        self.assertEqual(utc_body["schedule"]["timezone"], "UTC")
        utc_start = datetime.fromisoformat(utc_body["schedule"]["range_start"].replace("Z", "+00:00"))
        utc_end = datetime.fromisoformat(utc_body["schedule"]["range_end"].replace("Z", "+00:00"))
        self.assertEqual(utc_start, datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(utc_end, datetime(2027, 1, 4, 0, 0, tzinfo=timezone.utc))

        self.assertEqual(
            self.h.client.get("/api/dashboard/overview", params={"month": "2026-13"}).status_code,
            422,
        )
        self.assertEqual(
            self.h.client.get(
                "/api/dashboard/overview", params={"month": "2026-12", "tz": "Not/AZone"}
            ).status_code,
            422,
        )

    def test_real_course_import_interview_and_personal_all_reach_home_calendar(self) -> None:
        draft_response = self.h.client.post(
            "/api/schedule/course-import/manual",
            json={
                "term_name": "P6-C8 合成课程表",
                "first_week_start": "2026-11-30",
                "entries": [
                    {
                        "course_name": "P6-C8 合成课程",
                        "weekday": 3,
                        "start_time": "08:00",
                        "end_time": "09:40",
                        "location": "线上教室",
                        "start_week": 1,
                        "end_week": 1,
                        "week_pattern": "all",
                    }
                ],
            },
        )
        self.assertEqual(draft_response.status_code, 201, draft_response.text)
        draft = draft_response.json()
        confirmed = self.h.client.post(
            f"/api/schedule/course-import/{draft['draft_id']}/confirm",
            json={"expected_revision": draft["revision"], "acknowledged": True},
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        interview_response = self.h.client.post(
            "/api/schedule/items",
            json={
                "title": "P6-C8 合成面试",
                "kind": "interview",
                "start": "2026-12-03T14:00:00+08:00",
                "end": "2026-12-03T15:00:00+08:00",
            },
        )
        self.assertEqual(interview_response.status_code, 201, interview_response.text)
        personal_response = self.h.client.post(
            "/api/schedule/items",
            json={
                "title": "P6-C8 合成个人日程",
                "kind": "personal",
                "start": "2026-12-04T19:00:00+08:00",
                "end": "2026-12-04T20:00:00+08:00",
            },
        )
        self.assertEqual(personal_response.status_code, 201, personal_response.text)

        body = self.h.overview()
        items = body["schedule"]["items"]
        titles = {item["title"] for item in items}
        self.assertIn("P6-C8 合成课程", titles)
        self.assertIn("P6-C8 合成面试", titles)
        self.assertIn("P6-C8 合成个人日程", titles)
        self.assertTrue(any(item["kind"] == "course" for item in items))
        workspace = self.h.client.get(
            "/api/schedule/workspace",
            params={
                "start": body["schedule"]["range_start"],
                "end": body["schedule"]["range_end"],
                "tz": "Asia/Shanghai",
            },
        ).json()
        self.assertEqual(
            {item["item_id"] for item in body["schedule"]["items"]},
            {item["item_id"] for item in workspace["items"]},
        )

    def test_pending_reuses_reminders_and_dedupes_linked_mail_events(self) -> None:
        upcoming_start = NOW + timedelta(hours=2)
        self.h.add_schedule(
            "upcoming-interview", "合成近期待面试", ScheduleKind.INTERVIEW,
            upcoming_start, upcoming_start + timedelta(hours=1),
        )
        application, approval_view = self.h.create_approval()
        self.assertEqual(approval_view.run.stage.value, "awaiting_approval")
        self.assertFalse(approval_view.stale_reason)

        target_start = NOW + timedelta(days=3)
        target_start = target_start.replace(hour=14, minute=0)
        target_end = target_start + timedelta(hours=1)
        window = TimeRange(
            start=target_start.replace(hour=9, minute=0),
            end=target_start.replace(hour=12, minute=0),
        )
        events = [
            make_event(
                self.h.message, event_id="evt-plan", event_index=0,
                event_type=MailEventType.INTERVIEW, event_time=target_start,
            ),
            make_event(
                self.h.message, event_id="evt-mail", event_index=1,
                event_type=MailEventType.WRITTEN_TEST,
                event_time=target_start + timedelta(days=1),
                status=MailEventStatus.NEEDS_REVIEW,
            ),
            make_event(
                self.h.message, event_id="evt-expired", event_index=2,
                event_type=MailEventType.INTERVIEW,
                event_time=NOW - timedelta(hours=2),
                status=MailEventStatus.NEEDS_REVIEW,
            ),
            make_event(
                self.h.message, event_id="evt-linked", event_index=3,
                event_type=MailEventType.INTERVIEW,
                event_time=target_start + timedelta(days=2),
                status=MailEventStatus.LINKED,
            ),
            make_event(
                self.h.message, event_id="evt-finished", event_index=4,
                event_type=MailEventType.INTERVIEW,
                event_time=NOW + timedelta(days=5),
            ),
        ]
        self.h.mail_event_repository.save_extraction(self.h.message, events)
        planning = self.h.planning_service.create_from_event(
            event_id="evt-plan",
            title="合成规划面试",
            start=target_start,
            end=target_end,
            candidate_windows=[window],
            confirmed=True,
        )
        self.assertEqual(planning.run.waiting_type.value, "registration_confirmation")

        finished_start = (NOW + timedelta(days=5)).replace(hour=14, minute=0)
        finished = self.h.planning_service.create_from_event(
            event_id="evt-finished",
            title="已完成的合成规划面试",
            start=finished_start,
            end=finished_start + timedelta(hours=1),
            candidate_windows=[
                TimeRange(
                    start=finished_start.replace(hour=9, minute=0),
                    end=finished_start.replace(hour=12, minute=0),
                )
            ],
            confirmed=True,
        )
        registered = self.h.planning_service.decide_registration(
            finished.task_id,
            plan_version=finished.run.plan_version,
            decision="approved",
            acknowledged=True,
        )
        self.assertEqual(registered.run.outcome.value, "registered")

        before = {
            "applications": len(self.h.services.applications.list_by_user(limit=100)),
            "schedules": len(self.h.schedule_repository.list_all()),
            "tasks": len(self.h.planning_store.list_task_records(limit=100)),
            "events": len(self.h.mail_event_repository.list_events()),
            "status": self.h.services.applications.get(application["application_id"]).status,
        }
        body = self.h.overview()
        self.assertTrue(body["pending"]["available"], body["pending"])
        self.assertEqual(body["pending"]["items"], self.h.overview()["pending"]["items"])
        items = body["pending"]["items"]
        kinds = {(item["kind"], item["reference_id"]) for item in items}
        expected_approval = ("pending_approval", approval_view.task.task_id)
        expected_planning = ("planning_confirmation", planning.task_id)
        self.assertIn(("upcoming_interview", "upcoming-interview"), kinds)
        self.assertIn(expected_approval, kinds)
        self.assertIn(expected_planning, kinds)
        self.assertIn(("mail_event", "evt-mail"), kinds)
        # 已关联规划任务的邮件事件不再作为 mail_event 重复计入；过期/已关联事件不显示。
        self.assertNotIn(("mail_event", "evt-plan"), kinds)
        self.assertNotIn(("mail_event", "evt-expired"), kinds)
        self.assertNotIn(("mail_event", "evt-linked"), kinds)
        self.assertNotIn(("mail_event", "evt-finished"), kinds)
        self.assertNotIn(("planning_confirmation", finished.task_id), kinds)
        self.assertEqual(len(items), 4)
        self.assertEqual(self.metrics(body)["pending"]["value"], 4)
        # 每条待办都有可信页面目标，且不含宿主令牌/完整对象。
        for item in items:
            self.assertTrue(item["target"].startswith(("/applications?", "/schedule?")), item)
            self.assertNotIn("token", item["target"].lower())
        approval_item = next(item for item in items if item["kind"] == "pending_approval")
        approval_query = parse_qs(urlparse(approval_item["target"]).query)
        self.assertEqual(approval_query.get("approval_task_id"), [approval_view.task.task_id])
        planning_item = next(item for item in items if item["kind"] == "planning_confirmation")
        planning_query = parse_qs(urlparse(planning_item["target"]).query)
        self.assertEqual(planning_query.get("planning_task_id"), [planning.task_id])

        # 首页默认展示面向用户的文案；内部 ID 仅保留在深链目标，不额外下发审计明细。
        self.assertEqual(
            approval_item["title"],
            "待审批的模拟投递：青禾合成科技有限公司 · 待审批岗位",
        )
        self.assertEqual(approval_item["detail"], "请确认投递材料后完成审批。")
        self.assertNotIn("audit_detail", approval_item)
        for item in items:
            self.assertNotIn("audit_detail", item)
            self.assertNotIn("Service", item["source"])
            self.assertNotIn("PlanningStore", item["source"])
        self.assertIn(approval_view.task.task_id, approval_item["target"])

        self.assertEqual(planning_item["title"], "待确认的日程规划：合成规划面试")
        self.assertIn("12月26日 14:00–15:00", planning_item["detail"])
        self.assertIn("请确认最终登记安排。", planning_item["detail"])

        upcoming_item = next(
            item for item in items if item["reference_id"] == "upcoming-interview"
        )
        self.assertEqual(upcoming_item["title"], "即将开始的面试：合成近期待面试")
        self.assertEqual(
            upcoming_item["detail"], "今天 11:00–12:00 · 请提前准备并按时参加。"
        )

        mail_item = next(item for item in items if item["reference_id"] == "evt-mail")
        self.assertEqual(mail_item["title"], "笔试通知：合成招聘公司 · 后端实习生")
        self.assertIn("12月27日 14:00", mail_item["detail"])
        self.assertIn("请核对原文证据并确认招聘事件。", mail_item["detail"])

        visible_copy = "\n".join(
            f"{item['title']} {item['detail']} {item['status_label']}" for item in items
        )
        for internal in (
            "submit_application",
            "registration_confirmation",
            approval_view.task.task_id,
            application["application_id"],
            planning.task_id,
            "中国标准时间",
        ):
            self.assertNotIn(internal, visible_copy)

        # 首页只读，不创建审批/规划任务，不改变状态。
        after = {
            "applications": len(self.h.services.applications.list_by_user(limit=100)),
            "schedules": len(self.h.schedule_repository.list_all()),
            "tasks": len(self.h.planning_store.list_task_records(limit=100)),
            "events": len(self.h.mail_event_repository.list_events()),
            "status": self.h.services.applications.get(application["application_id"]).status,
        }
        self.assertEqual(before, after)

        # 拒绝（取消）审批任务与规划登记后，对应待办不再显示。
        rejected = self.h.services.approvals.decide_task(
            approval_view.task.task_id, ApprovalDecision.REJECTED
        )
        self.assertEqual(rejected.stage.value, "finished")
        refused = self.h.planning_service.decide_registration(
            planning.task_id,
            plan_version=planning.run.plan_version,
            decision="rejected",
            acknowledged=True,
        )
        self.assertEqual(refused.run.outcome.value, "rejected")
        refreshed = self.h.overview()
        kinds_after = {(item["kind"], item["reference_id"]) for item in refreshed["pending"]["items"]}
        self.assertNotIn(expected_approval, kinds_after)
        self.assertNotIn(expected_planning, kinds_after)
        self.assertNotIn(("mail_event", "evt-plan"), kinds_after)
        self.assertIn(("mail_event", "evt-mail"), kinds_after)
        self.assertIn(("upcoming_interview", "upcoming-interview"), kinds_after)
        self.assertEqual(len(refreshed["pending"]["items"]), 2)
        self.assertEqual(self.metrics(refreshed)["pending"]["value"], 2)

    def test_failure_isolation_and_truncation_warning(self) -> None:
        self.h.add_schedule(
            "cancel-target", "合成普通安排", ScheduleKind.OTHER,
            NOW + timedelta(days=1), NOW + timedelta(days=1, hours=1),
        )
        favorite = self.h.client.post(
            "/api/favorites", json={"job": job_payload(make_job("p6c8-fav-1"))}
        )
        self.assertEqual(favorite.status_code, 201, favorite.text)

        original_apps = self.h.services.applications.list_by_user

        def failing_apps(**kwargs):
            raise RuntimeError("synthetic applications read failure")

        self.h.services.applications.list_by_user = failing_apps
        try:
            with self.assertLogs("careerflow", level="WARNING") as logs:
                body = self.h.overview()
        finally:
            self.h.services.applications.list_by_user = original_apps
        metrics = self.metrics(body)
        self.assertFalse(metrics["applications"]["available"])
        self.assertIsNone(metrics["applications"]["value"])
        self.assertFalse(metrics["interviewing"]["available"])
        self.assertIsNone(metrics["interviewing"]["value"])
        self.assertFalse(body["progress"]["available"])
        self.assertIn("投递数据暂不可用", body["progress"]["message"])
        self.assertNotIn("synthetic applications read failure", str(body))
        self.assertIn("synthetic applications read failure", "\n".join(logs.output))
        # 其他独立区域仍正常。
        self.assertTrue(metrics["favorites"]["available"])
        self.assertEqual(metrics["favorites"]["value"], 1)
        self.assertTrue(body["schedule"]["available"])
        self.assertIn("cancel-target", {item["item_id"] for item in body["schedule"]["items"]})

        original_schedule = self.h.schedule_service.list_between

        def failing_schedule(window):
            raise RuntimeError("synthetic schedule read failure")

        self.h.schedule_service.list_between = failing_schedule
        try:
            with self.assertLogs("careerflow", level="WARNING") as logs:
                body = self.h.overview()
        finally:
            self.h.schedule_service.list_between = original_schedule
        metrics = self.metrics(body)
        self.assertFalse(body["schedule"]["available"])
        self.assertIn("日程数据暂不可用", body["schedule"]["message"])
        self.assertNotIn("synthetic schedule read failure", str(body))
        self.assertIn("synthetic schedule read failure", "\n".join(logs.output))
        self.assertFalse(body["pending"]["available"])
        self.assertIsNone(metrics["pending"]["value"])
        upcoming = next(
            source for source in body["pending"]["sources"] if source["kind"] == "upcoming_interview"
        )
        self.assertFalse(upcoming["available"])
        self.assertIn("暂时无法读取", upcoming["message"])
        self.assertTrue(metrics["favorites"]["available"])
        self.assertEqual(metrics["favorites"]["value"], 1)
        self.assertTrue(body["progress"]["available"])

        # 命中读取上限时必须明确给出截断警告和范围，而不是静默当成全部。
        self.assertEqual(
            self.h.client.post("/api/favorites", json={"job": job_payload(make_job("p6c8-fav-2"))}).status_code,
            201,
        )
        with patch("career.dashboard.service.FAVORITE_SCAN_LIMIT", 1):
            body = self.h.overview()
        self.assertEqual(self.metrics(body)["favorites"]["value"], 1)
        self.assertTrue(self.metrics(body)["favorites"]["incomplete"])
        self.assertTrue(any("收藏岗位超过 1 个" in warning for warning in body["warnings"]), body["warnings"])

    def test_scan_limits_mark_cards_schedule_and_mail_pending_incomplete(self) -> None:
        self.h.services.applications.create(make_job("limit-job-a", title="上限岗位 A"))
        self.h.services.applications.create(make_job("limit-job-b", title="上限岗位 B"))

        with patch("career.dashboard.service.APPLICATION_SCAN_LIMIT", 1):
            body = self.h.overview()
        metrics = self.metrics(body)
        self.assertTrue(metrics["applications"]["incomplete"])
        self.assertTrue(metrics["interviewing"]["incomplete"])
        self.assertTrue(body["progress"]["truncated"])
        self.assertIn("可能不完整", body["progress"]["message"])
        self.assertTrue(any("投递记录超过 1 条" in warning for warning in body["warnings"]))

        self.h.add_schedule(
            "limit-schedule-a", "上限日程 A", ScheduleKind.OTHER,
            NOW + timedelta(days=4), NOW + timedelta(days=4, hours=1),
        )
        self.h.add_schedule(
            "limit-schedule-b", "上限日程 B", ScheduleKind.PERSONAL,
            NOW + timedelta(days=4, hours=2), NOW + timedelta(days=4, hours=3),
        )
        with patch("career.dashboard.service.SCHEDULE_SCAN_LIMIT", 1):
            body = self.h.overview()
        self.assertTrue(body["schedule"]["truncated"])
        self.assertIn("可能不完整", body["schedule"]["message"])
        self.assertIn("月历窗口内日程超过 1 条", " ".join(body["warnings"]))

        # 两个待核对招聘事件，达到上限后只返回一个，但待办卡与列表都必须标记可能不完整。
        events = [
            make_event(
                self.h.message, event_id="limit-mail-a", event_index=0,
                event_type=MailEventType.WRITTEN_TEST,
                event_time=NOW + timedelta(days=2),
                status=MailEventStatus.NEEDS_REVIEW,
            ),
            make_event(
                self.h.message, event_id="limit-mail-b", event_index=1,
                event_type=MailEventType.WRITTEN_TEST,
                event_time=NOW + timedelta(days=2, hours=1),
                status=MailEventStatus.NEEDS_REVIEW,
            ),
        ]
        self.h.mail_event_repository.save_extraction(self.h.message, events)
        with patch("career.dashboard.service.MAIL_EVENT_SCAN_LIMIT", 1):
            body = self.h.overview()
        self.assertTrue(body["pending"]["available"])
        self.assertTrue(body["pending"]["incomplete"])
        self.assertTrue(self.metrics(body)["pending"]["incomplete"])
        mail_source = next(
            source for source in body["pending"]["sources"] if source["kind"] == "mail_event"
        )
        self.assertTrue(mail_source["incomplete"])
        self.assertIn("可能不完整", body["pending"]["message"])
        self.assertTrue(
            any("招聘事件超过 1 条" in warning for warning in body["warnings"]),
            body["warnings"],
        )
        self.assertEqual(
            [item["reference_id"] for item in body["pending"]["items"] if item["kind"] == "mail_event"],
            ["limit-mail-a"],
        )

    def test_reminder_scan_limit_marks_pending_card_incomplete(self) -> None:
        self.h.create_approval()
        with patch("career.reminders.service.APPROVAL_SCAN_LIMIT", 1):
            body = self.h.overview()
        self.assertTrue(body["pending"]["available"])
        self.assertTrue(body["pending"]["incomplete"])
        self.assertTrue(self.metrics(body)["pending"]["incomplete"])
        source = next(
            item for item in body["pending"]["sources"] if item["kind"] == "pending_approval"
        )
        self.assertTrue(source["incomplete"])
        self.assertIn("可能不完整", body["pending"]["message"])
        self.assertTrue(any("可能不完整" in warning for warning in body["warnings"]))


if __name__ == "__main__":
    unittest.main()
