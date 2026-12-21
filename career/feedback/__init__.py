"""P6-B1 投递反馈：模型、仓储与服务。"""
from career.feedback.models import (
    MAX_FEEDBACK_CONTENT_CHARS,
    ApplicationFeedback,
    FeedbackError,
    FeedbackSource,
    FeedbackValidationError,
)
from career.feedback.service import (
    ApplicationFeedbackService,
    TimelineEntry,
    TimelineKind,
)

__all__ = [
    "ApplicationFeedback",
    "ApplicationFeedbackService",
    "FeedbackError",
    "FeedbackSource",
    "FeedbackValidationError",
    "MAX_FEEDBACK_CONTENT_CHARS",
    "TimelineEntry",
    "TimelineKind",
]
