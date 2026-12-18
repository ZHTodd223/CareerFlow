"""B1 只读邮件接入的公共导出；B2 的事件识别不在本阶段。"""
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
    "MailError",
    "MailAuthError",
    "MailFetchError",
    "MailParseError",
    "MailCursorError",
]
