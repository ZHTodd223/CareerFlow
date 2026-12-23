"""P6-B1 投递反馈业务服务：记录反馈、读取状态历史与反馈时间线。

职责边界（刻意保持窄）：

- **不推进状态**：本服务没有 transition/submit 方法。推进状态仍只能调用
  ``ApplicationService.transition``（或正式模拟投递审批），状态机、事务与幂等
  边界完全不变。
- **不写状态事件**：状态历史只从 ``ApplicationRepository`` 读取。为了让页面能
  同时展示"状态变化 + 反馈"，本服务把两者按时间合并成只读的 ``TimelineEntry``。
- **允许终态后补充反馈**：``record`` 不检查投递状态，终态（offered/rejected/
  cancelled）同样可以追加真实反馈，不需要为了补反馈而重新推进状态。

"补反馈"与"推进状态"是两条独立路径，这是本阶段最重要的边界。
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict

from career.db.errors import ApplicationNotFoundError
from career.feedback.repository import FeedbackRepository, build_feedback_id
from career.db.models import Application, ApplicationStatus, ApplicationStatusEvent
from career.db.repositories import ApplicationRepository
from career.feedback.models import (
    ApplicationFeedback,
    FeedbackSource,
    FeedbackValidationError,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TimelineKind(StrEnum):
    """时间线条目类型。状态变化与反馈必须能分开看。"""

    STATUS_CHANGE = "status_change"
    FEEDBACK = "feedback"


class TimelineEntry(BaseModel):
    """只读时间线条目：一条状态变化，或一条反馈。"""

    model_config = ConfigDict(extra="forbid")

    kind: TimelineKind
    occurred_at: AwareDatetime
    from_status: ApplicationStatus | None = None
    to_status: ApplicationStatus | None = None
    reason: str = ""
    feedback_id: str | None = None
    feedback_source: FeedbackSource | None = None
    feedback_content: str = ""


class ApplicationFeedbackService:
    """记录与读取投递反馈；不改变任何投递状态或状态历史。"""

    def __init__(
        self,
        repository: FeedbackRepository,
        application_repository: ApplicationRepository,
        *,
        clock=None,
    ) -> None:
        self._repository = repository
        self._applications = application_repository
        self._clock = clock or _utc_now

    def record(
        self,
        application_id: str,
        *,
        content: str,
        source: FeedbackSource = FeedbackSource.UNKNOWN,
        related_status: ApplicationStatus | None = None,
        occurred_at: datetime | None = None,
        user_id: str = "local",
    ) -> ApplicationFeedback:
        """追加一条反馈。投递记录必须存在，但**不要求**它处于任何特定状态。

        没有真实反馈时不要调用本方法：空内容直接拒绝，不生成占位记录。
        """
        if not isinstance(source, FeedbackSource):
            raise FeedbackValidationError("反馈来源必须是 FeedbackSource。")
        if not isinstance(content, str) or not content.strip():
            raise FeedbackValidationError(
                "反馈内容不能为空；没有反馈时请留空，不要编造原因。"
            )
        application = self._applications.get(application_id, user_id=user_id)
        if application is None:
            raise ApplicationNotFoundError(f"投递记录不存在：{application_id}")
        if related_status is not None and not isinstance(
            related_status, ApplicationStatus
        ):
            raise FeedbackValidationError("关联状态必须是 ApplicationStatus 或 None。")

        now = self._clock()
        if occurred_at is not None and not isinstance(occurred_at, datetime):
            raise FeedbackValidationError("反馈时间必须是 datetime 或 None。")
        feedback = ApplicationFeedback(
            feedback_id=build_feedback_id(),
            application_id=application_id,
            user_id=user_id,
            source=source,
            content=content.strip(),
            related_status=related_status,
            occurred_at=occurred_at if occurred_at is not None else now,
            created_at=now,
        )
        return self._repository.add(feedback)

    def list_by_application(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationFeedback]:
        """按发生时间升序读取该投递的全部反馈。"""
        return self._repository.list_by_application(application_id, user_id=user_id)

    def list_by_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationFeedback]]:
        """批量读取多条投递的反馈；供复盘概览一次取齐，避免 N+1。"""
        return self._repository.list_by_applications(
            application_ids, user_id=user_id
        )

    def status_events_for_applications(
        self, application_ids: list[str], *, user_id: str = "local"
    ) -> dict[str, list[ApplicationStatusEvent]]:
        """批量读取多条投递的状态历史；不存在的记录返回空列表。"""
        return self._applications.list_status_events_for_applications(
            application_ids, user_id=user_id
        )

    def status_events(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[ApplicationStatusEvent]:
        """只读状态历史；不存在或不属于该用户时返回空列表。"""
        application = self._applications.get(application_id, user_id=user_id)
        if application is None:
            return []
        return self._applications.list_status_events(
            application_id, user_id=user_id
        )

    def list_applications(
        self,
        *,
        user_id: str = "local",
        limit: int = 100,
    ) -> list[Application]:
        """只读投递列表；复盘页用它让用户选择要分析的那一条。"""
        return self._applications.list_by_user(user_id=user_id, limit=limit)

    def timeline(
        self, application_id: str, *, user_id: str = "local"
    ) -> list[TimelineEntry]:
        """把状态变化与反馈按时间合并成一条只读时间线。

        合并只影响展示顺序，**不产生**任何新的业务事实：状态变化仍然只来自
        状态事件，反馈仍然只来自反馈记录。
        """
        entries: list[TimelineEntry] = []
        # 同一时刻的多条记录按各自仓储的稳定顺序排列（状态事件按写入顺序，
        # 反馈按 occurred_at/created_at/feedback_id），不做二次随机排序。
        for event in self.status_events(application_id, user_id=user_id):
            entries.append(
                TimelineEntry(
                    kind=TimelineKind.STATUS_CHANGE,
                    occurred_at=event.occurred_at,
                    from_status=event.from_status,
                    to_status=event.to_status,
                    reason=event.reason,
                )
            )
        for feedback in self.list_by_application(application_id, user_id=user_id):
            entries.append(
                TimelineEntry(
                    kind=TimelineKind.FEEDBACK,
                    occurred_at=feedback.occurred_at,
                    feedback_id=feedback.feedback_id,
                    feedback_source=feedback.source,
                    feedback_content=feedback.content,
                )
            )
        # 稳定排序：只按时间排，同一时刻保持"状态变化在前、反馈在后"的构造顺序。
        entries.sort(key=_timeline_key)
        return entries

    def get_application(
        self, application_id: str, *, user_id: str = "local"
    ) -> Application | None:
        """只读投递记录；供页面展示当前状态，不修改它。"""
        return self._applications.get(application_id, user_id=user_id)


def _timeline_key(entry: TimelineEntry) -> tuple[datetime, int, int]:
    """同一条状态变化与反馈落在同一秒时，先展示状态变化，再展示反馈。"""
    kind_rank = 0 if entry.kind is TimelineKind.STATUS_CHANGE else 1
    # 第三位固定为 0：只按时间与类型排序，其余交给 Python 的稳定排序，
    # 从而保留各自仓储给出的原始顺序（不按 UUID 重新打乱）。
    return (entry.occurred_at, kind_rank, 0)


__all__ = [
    "ApplicationFeedbackService",
    "TimelineEntry",
    "TimelineKind",
]
