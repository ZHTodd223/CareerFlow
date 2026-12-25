"""投递管理页的只读聚合与可信创建服务；复用现有投递、材料、审批、反馈与岗位服务。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Callable, Literal

from career.applications.contracts import (
    ApplicationActionResponse,
    ApplicationAssistantHandoffRequest,
    ApplicationAssistantHandoffResponse,
    ApplicationDetailResponse,
    ApplicationFeedbackResponse,
    ApplicationListItemResponse,
    ApplicationRecruitmentEventResponse,
    ApplicationResponse,
    ApplicationStatusEventResponse,
    ApplicationSummaryResponse,
    ApplicationTrustedCreateRequest,
    ApplicationTrustedJobReferenceResponse,
    ApplicationWorkspaceResponse,
    MaterialResponse,
)
from career.assistant.errors import AssistantApplicationBindingConflictError
from career.db.errors import ApplicationNotFoundError
from career.applications.rules import ALLOWED_TRANSITIONS
from career.db.models import Application, ApplicationStatus, JobSnapshot
from career.applications.service import ApplicationService
from career.materials.records import MaterialRecordService
from career.feedback.service import ApplicationFeedbackService
from career.jobs.exploration_errors import JobReferenceNotFoundError, JobSnapshotStaleError
from career.jobs.exploration_models import TrustedJobHandoffRequest, TrustedJobRecord
from career.jobs.exploration_service import JobExplorationService
from career.mail.event_repository import MailEventRepository
from career.mail.events import JobMailEvent, MailEventType
from career.schedule.models import ScheduleItem, TimeRange
from career.schedule.service import ScheduleService
from career.schemas import ConfirmedResume


ApplicationSort = Literal["updated_desc", "created_desc", "created_asc"]
# 同一进程内解析/复用/重建投递会话时串行化，配合存储层唯一约束避免并发重复创建。
_APPLICATION_HANDOFF_LOCK = RLock()
_SESSION_PURPOSE_LABELS = {
    "analysis": "投递分析",
    "materials": "投递材料",
    "approval": "投递审批",
}
ACTION_STATUSES = {"awaiting_decision", "approved_not_executed", "resumable"}
ACTIVE_MAIL_CANDIDATE_STATUSES = {"extracted", "needs_review"}
DIRECT_TRANSITION_ORDER = {
    ApplicationStatus.INTERVIEWING: 0,
    ApplicationStatus.OFFERED: 1,
    ApplicationStatus.REJECTED: 2,
    ApplicationStatus.CANCELLED: 3,
}
EVENT_TYPE_LABELS = {
    MailEventType.INTERVIEW: "面试安排",
    MailEventType.WRITTEN_TEST: "笔试安排",
    MailEventType.DEADLINE: "申请截止时间",
}
MATERIAL_TYPE_LABELS = {
    "resume_suggestion": "简历优化建议",
    "cover_letter": "求职信",
    "greeting": "打招呼话术",
    "application_email": "投递邮件",
    "self_intro": "自我介绍",
    "interview_prep": "面试准备建议",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _error_text(exc: Exception) -> str:
    message = str(exc).strip()
    return message or type(exc).__name__


def _job_key(company: str, position: str) -> tuple[str, str]:
    return company.strip().casefold(), position.strip().casefold()


def _action_sort_key(action: ApplicationActionResponse):
    due = (
        action.due_at.astimezone(timezone.utc)
        if action.due_at is not None
        else datetime.max.replace(tzinfo=timezone.utc)
    )
    return (due, action.kind, action.reference_id)


@dataclass
class _AuxiliaryContext:
    approvals: list[dict]
    approvals_by_application: dict[str, list[dict]]
    schedules_by_application: dict[str, list[ScheduleItem]]
    events_by_job: dict[tuple[str, str], list[JobMailEvent]]
    warnings: list[str]

    def events_for(self, application: Application) -> list[JobMailEvent]:
        return self.events_by_job.get(_job_key(application.job.company, application.job.title), [])


class ApplicationManagementService:
    """投递管理页的应用服务；读模型只聚合既有事实，不新建独立投递存储。"""

    def __init__(
        self,
        *,
        applications: ApplicationService,
        materials: MaterialRecordService,
        feedbacks: ApplicationFeedbackService | None,
        assistant_service,
        job_exploration_service: JobExplorationService,
        resume_provider: Callable[[], ConfirmedResume | None] | None = None,
        schedule_service: ScheduleService | None = None,
        mail_events: MailEventRepository | None = None,
        mail_events_reader: Callable[[], list[JobMailEvent]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._applications = applications
        self._materials = materials
        self._feedbacks = feedbacks
        self._assistant = assistant_service
        self._job_exploration = job_exploration_service
        self._resume_provider = resume_provider
        self._schedule = schedule_service
        self._mail_events = mail_events
        self._mail_events_reader = mail_events_reader
        self._clock = clock or _utc_now

    @property
    def trusted_registry(self):
        return self._job_exploration.registry

    def _now(self) -> datetime:
        return self._clock().astimezone(timezone.utc)

    def _list_all(self) -> list[Application]:
        """按仓储分页读取全部投递；只读循环，不新增任何存储。"""
        rows: list[Application] = []
        seen: set[str] = set()
        offset = 0
        page_size = 100
        while True:
            page = self._applications.list_by_user(limit=page_size, offset=offset)
            for application in page:
                if application.application_id not in seen:
                    seen.add(application.application_id)
                    rows.append(application)
            if len(page) < page_size:
                break
            offset += len(page)
        return rows

    def _require(self, application_id: str) -> Application:
        application = self._applications.get(application_id)
        if application is None:
            raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
        return application

    def _collect_auxiliary(
        self,
        *,
        now: datetime,
        application_id: str | None = None,
    ) -> _AuxiliaryContext:
        warnings: list[str] = []
        approvals: list[dict] = []
        schedules: list[ScheduleItem] = []
        mail_events: list[JobMailEvent] = []
        if self._assistant is not None:
            try:
                approvals = self._assistant.list_approvals(
                    application_id=application_id, limit=100
                )
            except Exception as exc:
                warnings.append(f"读取人工审批失败：{_error_text(exc)}")
        if self._schedule is not None:
            try:
                start = now.replace(microsecond=0)
                schedules = self._schedule.list_between(
                    TimeRange(start=start, end=start + timedelta(days=3650))
                )
            except Exception as exc:
                warnings.append(f"读取智能日程失败：{_error_text(exc)}")
        if self._mail_events is not None:
            try:
                mail_events = self._mail_events.list_events()
            except Exception as exc:
                warnings.append(f"读取招聘事件失败：{_error_text(exc)}")
        elif self._mail_events_reader is not None:
            try:
                mail_events = self._mail_events_reader()
            except Exception as exc:
                warnings.append(f"读取招聘事件失败：{_error_text(exc)}")
        approvals_by_application: dict[str, list[dict]] = {}
        schedules_by_application: dict[str, list[ScheduleItem]] = {}
        events_by_job: dict[tuple[str, str], list[JobMailEvent]] = {}
        for view in approvals:
            if application_key := view.get("applicationId"):
                approvals_by_application.setdefault(application_key, []).append(view)
        for item in schedules:
            if item.linked_application_id:
                schedules_by_application.setdefault(item.linked_application_id, []).append(item)
        for event in mail_events:
            # 公司和岗位都齐全才参与精确匹配，邮件只作为候选。
            key = _job_key(event.company, event.position)
            if all(key):
                events_by_job.setdefault(key, []).append(event)
        return _AuxiliaryContext(
            approvals=approvals,
            approvals_by_application=approvals_by_application,
            schedules_by_application=schedules_by_application,
            events_by_job=events_by_job,
            warnings=warnings,
        )

    @staticmethod
    def _approval_action(view: dict) -> ApplicationActionResponse | None:
        if view.get("staleReason") or view.get("checkpointError"):
            return None
        execution_status = str(view.get("executionStatus") or "")
        if execution_status not in ACTION_STATUSES:
            return None
        task_id = str(view.get("taskId") or "")
        if not task_id:
            return None
        material_version = view.get("materialVersion")
        material_type = str(view.get("materialType") or "已确认材料")
        material_label = MATERIAL_TYPE_LABELS.get(material_type, material_type)
        version_text = str(material_version) if material_version is not None else "未知"
        if execution_status == "awaiting_decision":
            title = "待你审批模拟投递"
            detail = f"审批绑定材料 v{version_text} · {material_label}；批准后只执行本地模拟提交。"
        elif execution_status == "resumable":
            title = "模拟投递执行中断，可恢复"
            detail = "已批准但执行未完成；当前没有有效回执，需由你在详情中受控恢复。"
        else:
            title = "审批已批准，等待执行完成"
            detail = "仅有人工批准决定，尚不能视为模拟投递已执行。"
        return ApplicationActionResponse(
            kind="approval",
            title=title,
            detail=detail,
            due_at=_parse_datetime(view.get("createdAt")),
            source="人工审批",
            reference_id=task_id,
        )

    @staticmethod
    def _schedule_action(item: ScheduleItem) -> ApplicationActionResponse:
        detail_parts: list[str] = []
        if item.location:
            detail_parts.append(f"地点：{item.location}")
        if item.note:
            detail_parts.append(item.note)
        return ApplicationActionResponse(
            kind="schedule",
            title=f"日程：{item.title}",
            detail=" · ".join(detail_parts) or "来自该投递已关联的智能日程",
            due_at=item.time_range.start,
            source="智能日程",
            reference_id=item.item_id,
        )

    @staticmethod
    def _mail_candidate_action(
        event: JobMailEvent, now: datetime
    ) -> ApplicationActionResponse | None:
        status_value = getattr(event.status, "value", str(event.status))
        if status_value not in ACTIVE_MAIL_CANDIDATE_STATUSES:
            return None
        if event.event_type in (MailEventType.INTERVIEW, MailEventType.WRITTEN_TEST):
            due = event.event_time
            if due is None or due <= now:
                return None
            title = f"{EVENT_TYPE_LABELS[event.event_type]}（待核对候选）"
            detail_parts = ["仅按公司与岗位名称精确匹配，未经人工确认"]
            if event.location:
                detail_parts.append(f"地点：{event.location}")
        elif event.event_type is MailEventType.DEADLINE:
            due = event.deadline
            if due is None or due <= now:
                return None
            title = "申请截止时间（待核对候选）"
            detail_parts = ["仅按公司与岗位名称精确匹配，未经人工确认"]
        else:
            return None
        if event.warnings:
            detail_parts.append("；".join(event.warnings[:2]))
        return ApplicationActionResponse(
            kind="mail_event",
            title=title,
            detail=" · ".join(detail_parts),
            due_at=due,
            source="招聘邮件事件候选（只读）",
            reference_id=event.event_id,
        )

    @classmethod
    def _actions_for(
        cls,
        application: Application,
        auxiliary: _AuxiliaryContext,
        now: datetime,
    ) -> list[ApplicationActionResponse]:
        actions: list[ApplicationActionResponse] = []
        for view in auxiliary.approvals_by_application.get(application.application_id, []):
            action = cls._approval_action(view)
            if action is not None:
                actions.append(action)
        for item in auxiliary.schedules_by_application.get(application.application_id, []):
            if item.time_range.end.astimezone(timezone.utc) <= now:
                continue
            actions.append(cls._schedule_action(item))
        actions.sort(key=_action_sort_key)
        return actions

    @classmethod
    def _recruitment_candidates_for(
        cls,
        application: Application,
        auxiliary: _AuxiliaryContext,
        now: datetime,
    ) -> list[ApplicationActionResponse]:
        candidates: list[ApplicationActionResponse] = []
        for event in auxiliary.events_for(application):
            action = cls._mail_candidate_action(event, now)
            if action is not None:
                candidates.append(action)
        candidates.sort(key=_action_sort_key)
        return candidates

    @staticmethod
    def _sort_applications(applications: list[Application], sort: ApplicationSort) -> list[Application]:
        if sort == "created_desc":
            key = lambda item: (item.created_at, item.application_id)
            return sorted(applications, key=key, reverse=True)
        if sort == "created_asc":
            return sorted(applications, key=lambda item: (item.created_at, item.application_id))
        key = lambda item: (item.updated_at, item.application_id)
        return sorted(applications, key=key, reverse=True)

    def workspace(
        self,
        *,
        keyword: str = "",
        status: ApplicationStatus | None = None,
        sort: ApplicationSort = "updated_desc",
    ) -> ApplicationWorkspaceResponse:
        if sort not in {"updated_desc", "created_desc", "created_asc"}:
            raise ValueError("不支持的排序方式")
        now = self._now()
        rows = self._list_all()
        counts = {item.value: 0 for item in ApplicationStatus}
        for application in rows:
            counts[application.status.value] += 1
        filtered = [
            item for item in rows if status is None or item.status is status
        ]
        needle = keyword.strip().casefold()
        if needle:
            filtered = [
                item for item in filtered
                if needle in item.job.title.casefold()
                or needle in item.job.company.casefold()
            ]
        ordered = self._sort_applications(filtered, sort)
        auxiliary = self._collect_auxiliary(now=now)
        items: list[ApplicationListItemResponse] = []
        for item in ordered:
            actions = self._actions_for(item, auxiliary, now)
            candidates = self._recruitment_candidates_for(item, auxiliary, now)
            items.append(ApplicationListItemResponse(
                application=ApplicationResponse.model_validate(item),
                next_action=actions[0] if actions else None,
                recruitment_candidate_count=len(candidates),
            ))
        return ApplicationWorkspaceResponse(
            summary=ApplicationSummaryResponse(total=len(rows), counts=counts),
            items=items,
            total_filtered=len(items),
            keyword=keyword.strip(),
            status=status,
            sort=sort,
            generated_at=now,
            warnings=list(auxiliary.warnings),
            existing_job_identities=[item.job.identity for item in rows],
        )

    def detail(self, application_id: str) -> ApplicationDetailResponse:
        now = self._now()
        application = self._require(application_id)
        auxiliary = self._collect_auxiliary(now=now, application_id=application_id)
        warnings = list(auxiliary.warnings)
        status_events: list[ApplicationStatusEventResponse] = []
        feedbacks: list[ApplicationFeedbackResponse] = []
        if self._feedbacks is not None:
            status_events = [
                ApplicationStatusEventResponse.model_validate(item)
                for item in self._feedbacks.status_events(application_id)
            ]
            feedbacks = [
                ApplicationFeedbackResponse.model_validate(item)
                for item in self._feedbacks.list_by_application(application_id)
            ]
        else:
            warnings.append("反馈服务未装配，无法读取招聘反馈与状态历史。")
        materials = [
            MaterialResponse.model_validate(item)
            for item in self._materials.list_by_application(application_id)
        ]
        related_events = list(auxiliary.events_for(application))
        related_events.sort(
            key=lambda item: (
                item.event_time or item.deadline or item.extracted_at,
                item.event_id,
            )
        )
        _record, trusted_job, handoff_available, handoff_reason = (
            self._trusted_job_context(application)
        )
        allowed = ALLOWED_TRANSITIONS.get(application.status, frozenset())
        direct = sorted(
            (item for item in allowed if item is not ApplicationStatus.SUBMITTED),
            key=lambda item: DIRECT_TRANSITION_ORDER.get(item, 99),
        )
        return ApplicationDetailResponse(
            application=ApplicationResponse.model_validate(application),
            next_actions=self._actions_for(application, auxiliary, now),
            status_events=status_events,
            materials=materials,
            approvals=auxiliary.approvals,
            feedbacks=feedbacks,
            recruitment_events=[
                ApplicationRecruitmentEventResponse(
                    event_id=event.event_id,
                    event_type=event.event_type,
                    status=event.status,
                    company=event.company,
                    position=event.position,
                    event_time=event.event_time,
                    location=event.location,
                    deadline=event.deadline,
                    warnings=list(event.warnings),
                    extracted_at=event.extracted_at,
                )
                for event in related_events
            ],
            recruitment_candidates=self._recruitment_candidates_for(application, auxiliary, now),
            direct_transitions=direct,
            requires_approval_to_submit=ApplicationStatus.SUBMITTED in allowed,
            trusted_job=trusted_job,
            assistant_handoff_available=handoff_available,
            assistant_handoff_reason=handoff_reason,
            warnings=warnings,
            generated_at=now,
        )

    def create_from_trusted_job(
        self, payload: ApplicationTrustedCreateRequest
    ) -> ApplicationResponse:
        """服务端按引用取可信岗位并绑定当前已确认简历时间；始终创建 draft。"""
        record = self.trusted_registry.require(payload.job_identity, payload.snapshot_hash)
        resume = self._resume_provider() if self._resume_provider is not None else None
        resume_confirmed_at = (
            resume.confirmed_at if isinstance(resume, ConfirmedResume) else None
        )
        application = self._applications.create(
            record.job,
            note=payload.note,
            resume_confirmed_at=resume_confirmed_at,
        )
        return ApplicationResponse.model_validate(application)

    def handoff_to_assistant(
        self,
        application_id: str,
        payload: ApplicationAssistantHandoffRequest,
    ) -> ApplicationAssistantHandoffResponse:
        """按投递 ID 与用途解析稳定会话并绑定可信岗位目标。

        会话身份只由服务端持久化的 application_id/purpose -> session_id 绑定决定，
        不复用也从不依赖会话标题；显式传入 session_id 时仅作为兼容入口并校验归属。
        """
        if self._assistant is None or self._job_exploration.assistant_service is None:
            raise RuntimeError("助手服务未装配，无法交接投递上下文。")
        application = self._require(application_id)
        record, _trusted_job, handoff_available, handoff_reason = (
            self._trusted_job_context(application)
        )
        if record is None:
            raise JobReferenceNotFoundError(handoff_reason)
        if not handoff_available:
            raise JobSnapshotStaleError(handoff_reason)
        purpose = payload.purpose
        with _APPLICATION_HANDOFF_LOCK:
            existing_binding = self._assistant.get_application_binding(application_id, purpose)
            chosen_session_id: str | None = None
            reused = False
            created_new = False
            if payload.session_id is not None:
                # 兼容显式传入会话：必须真实存在，且不能占用其他投递或其他用途的会话。
                self._assistant.get_session(payload.session_id)
                session_binding = self._assistant.get_session_application_binding(payload.session_id)
                if session_binding is not None and (
                    session_binding["application_id"] != application_id
                    or session_binding["purpose"] != purpose
                ):
                    raise AssistantApplicationBindingConflictError(
                        "该会话已绑定其他投递记录或用途，不能复用为当前投递的会话。"
                    )
                chosen_session_id = payload.session_id
            elif existing_binding is not None:
                existing_session = self._assistant.store.get_session(existing_binding["session_id"])
                same_snapshot = (
                    existing_binding["job_identity"] == record.identity
                    and existing_binding["snapshot_hash"] == record.snapshot_hash
                )
                if existing_session is not None and same_snapshot:
                    chosen_session_id = existing_binding["session_id"]
                    reused = True
            if chosen_session_id is None:
                label = _SESSION_PURPOSE_LABELS.get(purpose, "投递会话")
                title = f"{label} · {application.job.company} · {application.job.title}"[:40]
                created = self._assistant.create_session(title=title)
                chosen_session_id = created["id"]
                created_new = True
            try:
                result = self._job_exploration.handoff_job(TrustedJobHandoffRequest(
                    session_id=chosen_session_id,
                    job_identity=record.identity,
                    snapshot_hash=record.snapshot_hash,
                ))
                self._assistant.bind_application_session(
                    application_id=application_id,
                    purpose=purpose,
                    session_id=chosen_session_id,
                    job_identity=record.identity,
                    snapshot_hash=record.snapshot_hash,
                )
            except Exception:
                if created_new:
                    # 新建会话未能完成绑定/交接时清理，避免留下无归属的空会话。
                    try:
                        self._assistant.store.delete_session(chosen_session_id)
                        self._assistant.session_store.discard(chosen_session_id)
                    except Exception:
                        pass
                raise
        return ApplicationAssistantHandoffResponse(
            session_id=chosen_session_id,
            application_id=application.application_id,
            purpose=purpose,
            reused=reused,
            job_identity=record.identity,
            snapshot_hash=record.snapshot_hash,
            stored_count=result.stored_count,
            session_job_count=result.session_job_count,
            context_source="trusted_registry",
        )

    def _trusted_job_context(
        self, application: Application
    ) -> tuple[
        TrustedJobRecord | None,
        ApplicationTrustedJobReferenceResponse | None,
        bool,
        str,
    ]:
        """区分投递历史快照与当前可信快照；不匹配时不提供可交接目标。"""
        record = self.trusted_registry.get(application.job.identity)
        if record is None:
            return (
                None,
                None,
                False,
                "该投递没有当前服务端可信岗位记录，无法建立精确的 AI 目标。"
                "请先到岗位探索重新搜索并核验对应岗位；系统不会用投递快照伪造可信引用。",
            )
        current_snapshot = JobSnapshot.from_job(record.job)
        matches = current_snapshot == application.job
        reference = ApplicationTrustedJobReferenceResponse(
            job_identity=application.job.identity,
            snapshot_hash=record.snapshot_hash,
            source_label=record.source_label,
            origin=record.origin,
            snapshot_kind=record.snapshot_kind,
            recorded_at=record.recorded_at,
            current_snapshot=current_snapshot,
            matches_application_snapshot=matches,
        )
        if not matches:
            return (
                record,
                reference,
                False,
                "投递记录保存的是历史岗位快照，与当前可信岗位快照不一致；系统不会静默替换。"
                "请到岗位探索复核当前岗位后重新交接。",
            )
        return record, reference, True, ""


__all__ = ["ApplicationManagementService"]
