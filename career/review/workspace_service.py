"""P6-C7 求职复盘工作区服务：真实概览、授权摘要与在途一致性校验。

复用 P6-B 的反馈读取、复盘服务、证据校验与统计规则；这里只负责：

1. 页面所需的只读概览（按投递记录创建时间筛选，状态为当前状态）。
2. 选中投递后，由服务端装载可信数据（含当前已确认简历）并给出授权摘要。
3. 授权请求的摘要必须与当前数据一致；复盘只对**同一份已授权输入**调用模型。
4. 模型返回后重新读取当前数据，任何记录或简历版本变化都标记为过期，
   不把旧结果包装成当前数据的分析结果。

服务不新增复盘持久化：沿用 P6-B 的语义（复盘结果只读，不修改投递/反馈/简历）。
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Protocol

from career.db.models import Application, ApplicationStatus
from career.db.repositories import ApplicationRepository
from career.feedback.models import ApplicationFeedback, FeedbackSource
from career.feedback.service import ApplicationFeedbackService
from career.resume_store import StoredResumeVersion
from career.review.models import (
    JobSearchReview,
    ReviewEvidenceRef,
    ReviewEvidenceSource,
    ReviewInputChangedError,
    ReviewInputError,
    ReviewConsentRequired,
    ReviewRunInProgressError,
)
from career.review.prompts import MAX_FEEDBACK_CHARS_IN_PROMPT
from career.review.rules import (
    JOB_EVIDENCE_FIELDS,
    RESUME_EVIDENCE_FIELDS,
    ReviewInput,
    application_note_reference,
    build_evidence_index,
    build_statistics,
    feedback_source_label,
    is_system_status_reason,
    job_reference,
    prompt_note_text,
    prompt_status_reason,
    status_label,
    status_reference,
)
from career.review.service import (
    INSUFFICIENT_MESSAGE,
    MIN_EVIDENCE_ITEMS,
    JobSearchReviewService,
    count_evidence,
)
from career.review.workspace_models import (
    ReviewApplicationOption,
    ReviewEvidenceDetail,
    ReviewFeedbackItem,
    ReviewOverview,
    ReviewOverviewStatistics,
    ReviewPreparation,
    ReviewRange,
    ReviewResumeSummary,
    ReviewRunResponse,
    ReviewSelectionItem,
)

# 概览读取上限，防止页面无边界地加载全部历史；到上限时显式 warning，不假装是全部。
OVERVIEW_APPLICATION_LIMIT = 500
FEEDBACK_LIST_LIMIT = 300

RANGE_DAYS: dict[str, int] = {"7d": 7, "30d": 30}

JOB_FIELD_LABELS = {
    "title": "岗位名称",
    "company": "公司",
    "cities": "工作城市",
    "description": "岗位描述",
    "requirements": "任职要求",
}
RESUME_FIELD_LABELS = {
    "profile.skills": "技能",
    "profile.projects": "项目经历",
    "profile.work_experience_years": "工作年限",
}


class ResumeVersionProvider(Protocol):
    """当前已确认简历版本的只读来源（默认由 ResumeWorkspaceService 提供）。"""

    def get_active_version(self) -> StoredResumeVersion | None: ...


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class _ReviewSnapshot:
    input_data: ReviewInput
    resume_version: StoredResumeVersion | None
    digest: str
    application_ids: list[str]


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _review_data_payload(input_data: ReviewInput) -> dict:
    """会发送给模型并影响证据核对的业务数据（不含简历内容）。"""
    return {
        "applications": [item.model_dump(mode="json") for item in input_data.applications],
        "status_history": {
            key: [event.model_dump(mode="json") for event in input_data.status_history.get(key, [])]
            for key in sorted(input_data.status_history)
        },
        "feedbacks": {
            key: [item.model_dump(mode="json") for item in input_data.feedbacks.get(key, [])]
            for key in sorted(input_data.feedbacks)
        },
        "resume_version_notes": list(input_data.resume_version_notes),
    }


def _review_resume_payload(
    input_data: ReviewInput, version: StoredResumeVersion | None
) -> dict:
    return {
        "resume": (
            input_data.resume.model_dump(mode="json")
            if input_data.resume is not None
            else None
        ),
        "resume_version": (
            {
                "version_id": version.version_id,
                "version_number": version.version_number,
                "content_fingerprint": version.content_fingerprint,
                "confirmed_at": version.snapshot.confirmed_at.isoformat(),
            }
            if version is not None
            else None
        ),
    }


def compute_review_digest(input_data: ReviewInput, version: StoredResumeVersion | None) -> str:
    """授权摘要：与本次选择、相关反馈/状态历史/岗位快照及当前已确认简历版本一一对应。"""
    payload = {
        "data": _review_data_payload(input_data),
        "resume": _review_resume_payload(input_data, version),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _resume_summary(version: StoredResumeVersion | None) -> ReviewResumeSummary | None:
    if version is None:
        return None
    return ReviewResumeSummary(
        version_id=version.version_id,
        version_number=version.version_number,
        filename=version.filename,
        confirmed_at=version.snapshot.confirmed_at,
        skill_count=len(version.snapshot.profile.skills),
        project_count=len(version.snapshot.profile.projects),
    )


class ReviewWorkspaceService:
    """求职复盘页面服务：概览 + 准备 + 受授权约束的复盘运行。"""

    def __init__(
        self,
        *,
        applications: ApplicationRepository,
        feedbacks: ApplicationFeedbackService,
        resume_provider: ResumeVersionProvider,
        reviewer: JobSearchReviewService,
        clock: Callable[[], datetime] | None = None,
        user_id: str = "local",
    ) -> None:
        self._applications = applications
        self._feedbacks = feedbacks
        self._resumes = resume_provider
        self._reviewer = reviewer
        self._clock = clock or _utc_now
        self._user_id = user_id
        # 最小运行中保护：本地单进程内同一时间只允许一轮复盘真正调用模型。
        # 这是成本/并发保护，不是任务系统；不持久化、不排队、不重试。
        self._run_lock = threading.Lock()

    # ---------- 概览 ----------

    def overview(self, range_key: ReviewRange = "7d") -> ReviewOverview:
        if range_key not in ("7d", "30d", "all"):
            raise ReviewInputError("不支持的统计时间范围。")
        now = self._clock()
        all_applications = self._applications.list_by_user(
            user_id=self._user_id, limit=OVERVIEW_APPLICATION_LIMIT + 1
        )
        warnings: list[str] = []
        applications_truncated = len(all_applications) > OVERVIEW_APPLICATION_LIMIT
        if applications_truncated:
            all_applications = all_applications[:OVERVIEW_APPLICATION_LIMIT]
            warnings.append(
                f"投递记录超过 {OVERVIEW_APPLICATION_LIMIT} 条：统计与列表仅基于最近更新的 "
                f"{OVERVIEW_APPLICATION_LIMIT} 条记录，未包含更早的记录。"
            )

        # 先确定统计范围：统计只基于 filtered，全部记录仅用于展示全部反馈与可选复盘记录。
        range_start: datetime | None = None
        if range_key in RANGE_DAYS:
            range_start = now - timedelta(days=RANGE_DAYS[range_key])
            filtered = [
                item
                for item in all_applications
                if range_start <= item.created_at <= now
            ]
        else:
            filtered = list(all_applications)

        # 批量读取（内存/MySQL 各一次查询），替代逐条读取造成的 N+1。
        application_ids = [item.application_id for item in all_applications]
        feedback_map = self._feedbacks.list_by_applications(
            application_ids, user_id=self._user_id
        )
        history_map = self._feedbacks.status_events_for_applications(
            application_ids, user_id=self._user_id
        )

        raw_stats = build_statistics(filtered, history_map, feedback_map)
        status_counts = {
            status.value: raw_stats.status_counts.get(status.value, 0)
            for status in ApplicationStatus
        }
        source_counts = {
            source.value: raw_stats.feedback_source_counts.get(source.value, 0)
            for source in FeedbackSource
        }
        statistics = ReviewOverviewStatistics(
            application_count=raw_stats.application_count,
            status_counts=status_counts,
            interviewing_count=status_counts.get(ApplicationStatus.INTERVIEWING.value, 0),
            offered_count=status_counts.get(ApplicationStatus.OFFERED.value, 0),
            feedback_count=raw_stats.feedback_count,
            recruiter_feedback_count=source_counts.get(FeedbackSource.RECRUITER.value, 0),
            feedback_source_counts=source_counts,
            applications_without_feedback=raw_stats.applications_without_feedback,
            status_change_count=raw_stats.status_change_count,
        )

        options: list[ReviewApplicationOption] = []
        for application in all_applications:
            rows = feedback_map.get(application.application_id, [])
            events = history_map.get(application.application_id, [])
            options.append(ReviewApplicationOption(
                application_id=application.application_id,
                job_title=application.job.title,
                company=application.job.company,
                cities=list(application.job.cities),
                status=application.status,
                created_at=application.created_at,
                updated_at=application.updated_at,
                resume_confirmed_at=application.resume_confirmed_at,
                note=application.note,
                feedback_count=len(rows),
                status_event_count=len(events),
                has_usable_evidence=_application_has_usable_evidence(application, rows, events),
            ))

        feedback_items: list[ReviewFeedbackItem] = []
        for application in all_applications:
            for row in feedback_map.get(application.application_id, []):
                feedback_items.append(ReviewFeedbackItem(
                    feedback_id=row.feedback_id,
                    application_id=row.application_id,
                    job_title=application.job.title,
                    company=application.job.company,
                    application_status=application.status,
                    source=row.source,
                    content=row.content,
                    related_status=row.related_status,
                    occurred_at=row.occurred_at,
                    created_at=row.created_at,
                ))
        feedback_items.sort(
            key=lambda item: (item.occurred_at, item.created_at, item.feedback_id),
            reverse=True,
        )
        feedbacks_truncated = len(feedback_items) > FEEDBACK_LIST_LIMIT
        if feedbacks_truncated:
            feedback_items = feedback_items[:FEEDBACK_LIST_LIMIT]
            warnings.append(
                f"反馈记录超过 {FEEDBACK_LIST_LIMIT} 条，列表仅展示最近 {FEEDBACK_LIST_LIMIT} 条。"
            )
        return ReviewOverview(
            range=range_key,
            range_start=range_start,
            range_end=now,
            generated_at=now,
            statistics=statistics,
            applications=options,
            feedbacks=feedback_items,
            active_resume=_resume_summary(self._resumes.get_active_version()),
            total_application_count=len(all_applications),
            warnings=warnings,
            applications_truncated=applications_truncated,
            feedbacks_truncated=feedbacks_truncated,
        )

    # ---------- 授权准备 ----------

    def prepare(self, application_ids: list[str]) -> ReviewPreparation:
        snapshot = self._load_snapshot(application_ids)
        input_data = snapshot.input_data
        items: list[ReviewSelectionItem] = []
        for application in input_data.applications:
            rows = input_data.feedbacks.get(application.application_id, [])
            events = input_data.status_history.get(application.application_id, [])
            items.append(ReviewSelectionItem(
                application_id=application.application_id,
                job_title=application.job.title,
                company=application.job.company,
                status=application.status,
                created_at=application.created_at,
                updated_at=application.updated_at,
                resume_confirmed_at=application.resume_confirmed_at,
                feedback_count=len(rows),
                status_event_count=len(events),
                has_usable_evidence=_application_has_usable_evidence(application, rows, events),
            ))
        usable = count_evidence(input_data)
        insufficient = usable < MIN_EVIDENCE_ITEMS
        return ReviewPreparation(
            application_ids=list(snapshot.application_ids),
            items=items,
            active_resume=_resume_summary(snapshot.resume_version),
            consent_digest=snapshot.digest,
            application_count=len(input_data.applications),
            feedback_count=sum(len(rows) for rows in input_data.feedbacks.values()),
            status_history_count=sum(len(rows) for rows in input_data.status_history.values()),
            note_count=sum(1 for app in input_data.applications if prompt_note_text(app.note)),
            usable_evidence_count=usable,
            insufficient_data=insufficient,
            insufficient_reason=INSUFFICIENT_MESSAGE if insufficient else None,
            generated_at=self._clock(),
        )

    # ---------- 复盘运行 ----------

    def run_review(
        self,
        application_ids: list[str],
        *,
        consented: bool,
        consent_digest: str,
    ) -> ReviewRunResponse:
        if consented is not True:
            raise ReviewConsentRequired(
                "请先明确授权，允许把所选投递记录、相关反馈、状态历史与当前已确认简历发送给外部模型。"
            )
        if not isinstance(consent_digest, str) or not consent_digest.strip():
            raise ReviewInputChangedError("缺少授权对应的数据摘要，请重新核对数据范围并重新授权。")
        if not self._run_lock.acquire(blocking=False):
            raise ReviewRunInProgressError(
                "已有一轮求职复盘正在进行，请等待本次复盘完成后再试。"
            )
        try:
            snapshot = self._load_snapshot(application_ids)
            if consent_digest != snapshot.digest:
                raise ReviewInputChangedError(
                    "授权后所选投递记录、相关反馈、状态历史或当前已确认简历已发生变化；"
                    "请刷新数据范围并重新授权，旧授权不会用于新数据。"
                )
            # 只用刚刚装载、并已通过摘要校验的这份输入调用模型；不在授权后重新装载。
            review = self._reviewer.review_input(snapshot.input_data, consented=True)
            stale_reasons = self._stale_reasons(snapshot)
            return ReviewRunResponse(
                review=review,
                consent_digest=snapshot.digest,
                resume=_resume_summary(snapshot.resume_version),
                is_current=not stale_reasons,
                stale_reasons=stale_reasons,
                evidence=self._evidence_details(snapshot, review),
                verified_at=self._clock(),
            )
        finally:
            self._run_lock.release()

    # ---------- 内部读取 ----------

    def _normalize_ids(self, application_ids: list[str]) -> list[str]:
        if not isinstance(application_ids, (list, tuple)) or not application_ids:
            raise ReviewInputError("请至少选择一条投递记录后再复盘。")
        normalized: list[str] = []
        for raw in application_ids:
            if not isinstance(raw, str) or not raw.strip():
                raise ReviewInputError("投递记录标识无效。")
            value = raw.strip()
            if value not in normalized:
                normalized.append(value)
        return normalized

    def _load_snapshot(self, application_ids: list[str]) -> _ReviewSnapshot:
        ids = self._normalize_ids(application_ids)
        version = self._resumes.get_active_version()
        resume = version.snapshot if version is not None else None
        input_data = self._reviewer.load_input(ids, resume=resume, user_id=self._user_id)
        return _ReviewSnapshot(
            input_data=input_data,
            resume_version=version,
            digest=compute_review_digest(input_data, version),
            application_ids=ids,
        )

    def _stale_reasons(self, snapshot: _ReviewSnapshot) -> list[str]:
        reasons: list[str] = []
        try:
            current_version = self._resumes.get_active_version()
        except Exception:
            return ["无法确认当前简历版本是否发生变化，请重新生成复盘。"]
        old_version_id = snapshot.resume_version.version_id if snapshot.resume_version else None
        new_version_id = current_version.version_id if current_version else None
        if old_version_id != new_version_id:
            old_label = (
                f"v{snapshot.resume_version.version_number}" if snapshot.resume_version else "未确认简历"
            )
            new_label = f"v{current_version.version_number}" if current_version else "未确认简历"
            reasons.append(
                f"当前已确认简历版本在分析期间发生变化（授权时 {old_label} → 当前 {new_label}）。"
            )
        try:
            current = self._load_snapshot(snapshot.application_ids)
        except Exception:
            reasons.append("所选投递记录在分析期间发生变化或已不存在，请重新核对后再生成。")
            return _dedupe(reasons)
        if _review_data_payload(snapshot.input_data) != _review_data_payload(current.input_data):
            reasons.append("所选投递记录、状态历史或反馈在分析期间发生了变化。")
        old_resume = _review_resume_payload(snapshot.input_data, snapshot.resume_version)
        new_resume = _review_resume_payload(current.input_data, current.resume_version)
        if old_resume != new_resume and not any("简历" in reason for reason in reasons):
            reasons.append("当前已确认简历内容或版本在分析期间发生变化。")
        if not reasons and current.digest != snapshot.digest:
            reasons.append("复盘输入在分析期间发生变化，请重新生成。")
        return _dedupe(reasons)

    def _evidence_details(
        self, snapshot: _ReviewSnapshot, review: JobSearchReview
    ) -> list[ReviewEvidenceDetail]:
        if review.analysis is None:
            return []
        display_index = self._display_index(snapshot)
        refs: list[ReviewEvidenceRef] = []
        for finding in review.analysis.findings:
            refs.extend(finding.evidence)
        for suggestion in review.analysis.search_suggestions:
            refs.extend(suggestion.evidence)
        details: list[ReviewEvidenceDetail] = []
        seen: set[tuple[ReviewEvidenceSource, str]] = set()
        for ref in refs:
            key = (ref.source, ref.reference.strip())
            if key in seen:
                continue
            seen.add(key)
            detail = display_index.get(key)
            if detail is None:
                # 通过校验的引用一定能找到；保留兜底时也只使用引用原文，不臆造来源。
                detail = ReviewEvidenceDetail(
                    source=ref.source,
                    reference=ref.reference.strip(),
                    source_label=_source_label(ref.source),
                    record_title="已核对引用",
                    original_text=ref.quote,
                )
            details.append(detail)
        return details

    def _display_index(
        self, snapshot: _ReviewSnapshot
    ) -> dict[tuple[ReviewEvidenceSource, str], ReviewEvidenceDetail]:
        input_data = snapshot.input_data
        version = snapshot.resume_version
        validation_index = build_evidence_index(input_data)
        result: dict[tuple[ReviewEvidenceSource, str], ReviewEvidenceDetail] = {}

        for application in input_data.applications:
            application_id = application.application_id
            context = f"{application.job.company} · {application.job.title}"
            for feedback in input_data.feedbacks.get(application_id, []):
                notes: list[str] = []
                if len(feedback.content) > MAX_FEEDBACK_CHARS_IN_PROMPT:
                    notes.append(
                        f"发送给模型时截取前 {MAX_FEEDBACK_CHARS_IN_PROMPT} 字符；此处显示完整原文。"
                    )
                if feedback.source is FeedbackSource.UNKNOWN:
                    notes.append("来源未确认：只能作为线索，不能当作招聘方明确结论。")
                elif feedback.source is FeedbackSource.SELF_REVIEW:
                    notes.append("这是个人复盘记录，不是招聘方结论。")
                if feedback.related_status is not None:
                    notes.append(f"关联状态：{status_label(feedback.related_status)}")
                result[(ReviewEvidenceSource.FEEDBACK, feedback.feedback_id)] = (
                    ReviewEvidenceDetail(
                        source=ReviewEvidenceSource.FEEDBACK,
                        reference=feedback.feedback_id,
                        source_label=feedback_source_label(feedback.source),
                        record_title="反馈记录",
                        original_text=feedback.content,
                        context_label=context,
                        occurred_at=feedback.occurred_at,
                        note="；".join(notes),
                    )
                )
            events = input_data.status_history.get(application_id, [])
            for position, event in enumerate(events):
                if is_system_status_reason(event.reason):
                    # 系统流程日志不是可引用依据，与 P6-B 证据索引保持一致。
                    continue
                from_label = status_label(event.from_status) if event.from_status else "初始"
                to_label = status_label(event.to_status)
                reference = status_reference(application_id, position)
                result[(ReviewEvidenceSource.STATUS_HISTORY, reference)] = ReviewEvidenceDetail(
                    source=ReviewEvidenceSource.STATUS_HISTORY,
                    reference=reference,
                    source_label="状态历史原因",
                    record_title=f"状态历史：{from_label} → {to_label}",
                    original_text=prompt_status_reason(event.reason),
                    context_label=context,
                    occurred_at=event.occurred_at,
                )
            for field_name in JOB_EVIDENCE_FIELDS:
                reference = job_reference(application_id, field_name)
                texts = validation_index[ReviewEvidenceSource.JOB].get(reference, [])
                if not texts:
                    continue
                result[(ReviewEvidenceSource.JOB, reference)] = ReviewEvidenceDetail(
                    source=ReviewEvidenceSource.JOB,
                    reference=reference,
                    source_label="投递时的岗位快照",
                    record_title=JOB_FIELD_LABELS.get(field_name, field_name),
                    original_text=texts[0],
                    context_label=context,
                    occurred_at=application.created_at,
                    note="岗位快照属于这条投递记录，不代表当前最新岗位信息。",
                )
            note = prompt_note_text(application.note)
            if note:
                reference = application_note_reference(application_id)
                result[(ReviewEvidenceSource.APPLICATION, reference)] = ReviewEvidenceDetail(
                    source=ReviewEvidenceSource.APPLICATION,
                    reference=reference,
                    source_label="投递备注",
                    record_title="投递记录备注",
                    original_text=note,
                    context_label=context,
                    occurred_at=application.created_at,
                )

        if input_data.resume is not None:
            resume_context = (
                f"当前已确认简历 v{version.version_number}" if version is not None else "当前已确认简历"
            )
            for field_name in RESUME_EVIDENCE_FIELDS:
                texts = validation_index[ReviewEvidenceSource.RESUME].get(field_name, [])
                if not texts or not texts[0].strip():
                    continue
                result[(ReviewEvidenceSource.RESUME, field_name)] = ReviewEvidenceDetail(
                    source=ReviewEvidenceSource.RESUME,
                    reference=field_name,
                    source_label="当前已确认简历",
                    record_title=RESUME_FIELD_LABELS.get(field_name, field_name),
                    original_text=texts[0],
                    context_label=resume_context,
                    occurred_at=input_data.resume.confirmed_at,
                    is_current_resume=True,
                    note="只代表当前已确认简历，不能当作历史投递时使用的简历版本。",
                )
        return result


def _application_has_usable_evidence(
    application: Application, feedbacks: list[ApplicationFeedback], events: list
) -> bool:
    input_data = ReviewInput(
        applications=[application],
        status_history={application.application_id: list(events)},
        feedbacks={application.application_id: list(feedbacks)},
    )
    return count_evidence(input_data) >= MIN_EVIDENCE_ITEMS


def _source_label(source: ReviewEvidenceSource) -> str:
    labels = {
        ReviewEvidenceSource.FEEDBACK: "反馈记录",
        ReviewEvidenceSource.STATUS_HISTORY: "状态历史原因",
        ReviewEvidenceSource.JOB: "投递时的岗位快照",
        ReviewEvidenceSource.RESUME: "当前已确认简历",
        ReviewEvidenceSource.APPLICATION: "投递备注",
    }
    return labels.get(source, str(source))


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


__all__ = [
    "FEEDBACK_LIST_LIMIT",
    "OVERVIEW_APPLICATION_LIMIT",
    "ResumeVersionProvider",
    "ReviewWorkspaceService",
    "compute_review_digest",
]
