"""B1 只读邮件接入与 B2 招聘事件识别的公共导出。"""
from career.mail.event_service import MailEventService
from career.mail.events import (
    JobMailEvent,
    MailEventError,
    MailEventExtractionError,
    MailEventStatus,
    MailEventStorageError,
    MailEventType,
)
from career.mail.models import (
    MailAuthError,
    MailCursorError,
    MailError,
    MailFetchError,
    MailFetchResult,
    MailMessage,
    MailParseError,
)
from career.mail.provider import MailProvider
from career.mail.sync import MailSyncService

__all__ = [
    "MailProvider",
    "MailMessage",
    "MailFetchResult",
    "MailSyncService",
    "JobMailEvent",
    "MailEventType",
    "MailEventStatus",
    "MailEventService",
    "MailError",
    "MailAuthError",
    "MailFetchError",
    "MailParseError",
    "MailCursorError",
    "MailEventError",
    "MailEventExtractionError",
    "MailEventStorageError",
]
