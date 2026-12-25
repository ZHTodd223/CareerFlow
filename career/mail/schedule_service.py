"""智能日程页面的邮件事务视图：只读同步、授权识别与证据展示。"""
from __future__ import annotations

from datetime import datetime
import functools
from pathlib import Path
import threading

from pydantic import BaseModel, ConfigDict

from career.mail.cli import build_sync_service
from career.mail.event_repository import MailEventRepository, SqliteMailEventRepository
from career.mail.event_service import MailEventService
from career.mail.events import JobMailEvent
from career.mail.models import MailFetchStatus, MailboxKey, MailMessage, MailSyncResult
from career.mail.repository import MailRepository, SqliteMailRepository
from career.mail.settings import MailSettings, mail_source_version
from career.mail.recognition_service import MailEventRecognitionService, MailRecognitionConsentRequired


class MailNotConfiguredError(ValueError):
    """没有可用的只读邮箱配置，不能用演示数据代替真实同步。"""


class MailMessageNotFoundError(LookupError):
    """指定的已同步邮件不存在。"""


class MailSourceScopeConflictError(ValueError):
    """逐封邮件提取请求绑定的账户、文件夹或来源版本与当前配置不一致。"""


class MailMessageView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str
    subject: str
    sender: str
    received_at: datetime
    has_attachments: bool
    event_count: int = 0
    account_id: str = ""
    mailbox: str = ""
    source_version: str = ""


class MailStatusView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    configured: bool
    status: str
    account_id: str = ""
    mailbox: str = ""
    source_version: str = ""
    message_count: int = 0
    last_sync_at: datetime | None = None
    message: str = ""


class MailWorkspaceView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: MailStatusView
    messages: list[MailMessageView]
    events: list[JobMailEvent]


def _serialized(method):
    """同一实例的同步、读取与配置重载串行执行（RLock，允许内部重入）。"""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class MailScheduleService:
    """封装现有 IMAP 同步、SQLite 邮件/事件仓储与识别授权服务。"""

    def __init__(
        self,
        *,
        settings: MailSettings | None = None,
        sync_service=None,
        mailbox: MailboxKey | None = None,
        mail_repository: MailRepository | None = None,
        event_repository: MailEventRepository | None = None,
        recognition_service=None,
        event_service: MailEventService | None = None,
        model=None,
    ) -> None:
        self._settings = settings
        self._sync_service = sync_service
        self._mailbox = mailbox
        self._mail_repository = mail_repository
        self._event_repository = event_repository
        self._recognition_service = recognition_service
        self._event_service = event_service
        self._model = model
        self._last_result: MailSyncResult | None = None
        self._last_error = ""
        self._owns_mail_repository = False
        self._owns_event_repository = False
        self._closed = False
        self._lock = threading.RLock()
        self._injected = settings is not None or any(
            item is not None
            for item in (
                sync_service,
                mailbox,
                mail_repository,
                event_repository,
                recognition_service,
                event_service,
            )
        )

    @_serialized
    def _ensure(self) -> None:
        if self._settings is None:
            self._settings = MailSettings()
        if not self._settings.is_configured:
            return
        if self._mail_repository is None:
            self._mail_repository = SqliteMailRepository(self._settings.database_path)
            self._owns_mail_repository = True
        if self._event_repository is None:
            self._event_repository = SqliteMailEventRepository(self._settings.database_path)
            self._owns_event_repository = True
        if self._mailbox is None:
            account = self._settings.account_config
            self._mailbox = MailboxKey(account_id=account.account_id, mailbox=self._settings.mail_mailbox)
        if self._sync_service is None:
            from career.mail.imap_provider import ImapMailProvider
            from career.mail.sync import MailSyncService

            account = self._settings.account_config
            provider = ImapMailProvider(
                account,
                username=self._settings.mail_username,
                password=self._settings.mail_password,
                timeout=self._settings.mail_timeout_seconds,
            )
            self._sync_service = MailSyncService(
                provider,
                self._mail_repository,
                rescan_max_messages=self._settings.mail_rescan_max_messages,
            )
        if self._recognition_service is None and self._event_service is None:
            self._event_service = MailEventService(
                model=self._model, event_repository=self._event_repository
            )
        if self._recognition_service is None:
            self._recognition_service = MailEventRecognitionService(self._event_service)
        if self._event_repository is None and self._event_service is not None:
            self._event_repository = self._event_service._event_repository

    @_serialized
    def _ensure_event_repository(self) -> MailEventRepository | None:
        """只读本地事件库，不要求配置 IMAP；库文件尚不存在时返回 None 表示确实无记录。

        连接由创建它的本服务持有，并在 close() 时关闭。
        """
        if self._event_repository is not None:
            return self._event_repository
        if self._settings is None:
            self._settings = MailSettings()
        database_path = self._settings.database_path
        if database_path != ":memory:" and not Path(database_path).is_file():
            return None
        self._event_repository = SqliteMailEventRepository(database_path)
        self._owns_event_repository = True
        return self._event_repository

    def configure_sync(self, sync_service, mailbox: MailboxKey, mail_repository: MailRepository, event_repository: MailEventRepository) -> None:
        """测试/嵌入装配：注入仓储所有权归调用方，本服务 close() 不关闭注入对象。"""
        self._injected = True
        self._sync_service = sync_service
        self._mailbox = mailbox
        self._mail_repository = mail_repository
        self._event_repository = event_repository
        self._owns_mail_repository = False
        self._owns_event_repository = False

    @property
    @_serialized
    def mailbox(self) -> MailboxKey | None:
        self._ensure()
        return self._mailbox

    def _configured(self) -> bool:
        self._ensure()
        if self._sync_service is not None and self._mailbox is not None:
            return True
        return bool(self._settings and self._settings.is_configured)

    @_serialized
    def status(self) -> MailStatusView:
        return self._status()

    def _status(self, message_count: int | None = None) -> MailStatusView:
        self._ensure()
        settings = self._settings
        configured = self._configured()
        if not configured:
            return MailStatusView(
                configured=False,
                status="unconfigured",
                message="尚未配置只读邮箱。请在本地环境变量或未提交的 .env 中配置 MAIL_* 后重试。",
            )
        assert self._mailbox is not None
        if message_count is None:
            message_count = len(self._mail_repository.list_messages(self._mailbox)) if self._mail_repository is not None else 0
        cursor = None
        if self._mail_repository is not None:
            try:
                cursor = self._mail_repository.get_cursor(self._mailbox)
            except AttributeError:
                cursor = None
        if self._last_result is not None:
            status_value = {
                MailFetchStatus.OK: "ok",
                MailFetchStatus.EMPTY: "ok",
                MailFetchStatus.PARTIAL: "partial",
            }.get(self._last_result.status, "failed")
            message = self._last_result.message or "最近一次只读同步已完成。"
        elif self._last_error:
            status_value = "failed"
            message = self._last_error
        else:
            status_value = "ready"
            message = "邮箱已配置，可手动同步新邮件。"
        account_id, mailbox, source_version = self._source_binding()
        return MailStatusView(
            configured=True,
            status=status_value,
            account_id=self._mailbox.account_id,
            mailbox=self._mailbox.mailbox,
            source_version=source_version,
            message_count=message_count,
            last_sync_at=cursor.updated_at if cursor is not None else None,
            message=message,
        )

    def _source_binding(self) -> tuple[str, str, str]:
        """当前邮箱来源绑定：账户、文件夹与配置来源版本。"""
        self._ensure()
        settings = self._settings
        if settings is None:
            return "", "", ""
        account_id = (
            self._mailbox.account_id
            if self._mailbox is not None
            else str(getattr(settings, "mail_account_id", "") or "")
        )
        mailbox = (
            self._mailbox.mailbox
            if self._mailbox is not None
            else str(getattr(settings, "mail_mailbox", "") or "")
        )
        source_version = mail_source_version(
            settings, account_id=account_id, mailbox=mailbox
        )
        return account_id, mailbox, source_version

    @_serialized
    def list_messages(self) -> list[MailMessage]:
        self._ensure()
        if not self._configured():
            return []
        assert self._mailbox is not None and self._mail_repository is not None
        return self._mail_repository.list_messages(self._mailbox)

    @_serialized
    def list_events(self) -> list[JobMailEvent]:
        self._ensure()
        repository = self._event_repository or self._ensure_event_repository()
        if repository is None:
            return []
        return repository.list_events()

    @_serialized
    def event(self, event_id: str) -> JobMailEvent | None:
        for event in self.list_events():
            if event.event_id == event_id:
                return event
        return None

    @_serialized
    def workspace(self) -> MailWorkspaceView:
        messages = self.list_messages()
        events = self.list_events()
        counts: dict[tuple[str, str, str], int] = {}
        for event in events:
            key = (event.mailbox.account_id, event.mailbox.mailbox, event.source_message_id)
            counts[key] = counts.get(key, 0) + 1
        status = self._status(len(messages))
        views = [
            MailMessageView(
                message_id=message.message_id,
                subject=message.subject,
                sender=message.sender,
                received_at=message.received_at,
                has_attachments=message.has_attachments,
                event_count=counts.get((message.mailbox.account_id, message.mailbox.mailbox, message.message_id), 0),
                account_id=message.mailbox.account_id,
                mailbox=message.mailbox.mailbox,
                source_version=status.source_version,
            )
            for message in messages
        ]
        views.sort(key=lambda item: item.received_at, reverse=True)
        return MailWorkspaceView(status=status, messages=views, events=events)

    @_serialized
    def sync(self) -> MailSyncResult:
        self._ensure()
        if not self._configured():
            raise MailNotConfiguredError("尚未配置只读邮箱，无法同步。")
        assert self._sync_service is not None and self._mailbox is not None
        result = self._sync_service.sync_once(self._mailbox)
        self._last_result = result
        self._last_error = ""
        return result

    @_serialized
    def extract_events(
        self,
        message_id: str,
        *,
        consented: bool,
        account_id: str,
        mailbox: str,
        source_version: str,
    ) -> list[JobMailEvent]:
        if consented is not True:
            raise MailRecognitionConsentRequired("未获得用户明确授权，未将邮件正文发送给模型。")
        self._ensure()
        if not self._configured():
            raise MailNotConfiguredError("尚未配置只读邮箱，无法识别邮件。")
        current_account, current_mailbox, current_version = self._source_binding()
        if (
            account_id != current_account
            or mailbox != current_mailbox
            or source_version != current_version
        ):
            raise MailSourceScopeConflictError(
                "当前邮箱账户、文件夹或配置来源已变化，旧请求已失效；请刷新邮件列表后重新选择并授权。"
            )
        message = next(
            (
                item
                for item in self.list_messages()
                if item.message_id == message_id
                and item.mailbox.account_id == account_id
                and item.mailbox.mailbox == mailbox
            ),
            None,
        )
        if message is None:
            raise MailMessageNotFoundError("未找到已同步的邮件，请先同步邮箱。")
        if self._recognition_service is None:
            raise MailNotConfiguredError("邮件事件识别服务尚未配置。")
        return self._recognition_service.extract(message, consented=consented)

    @_serialized
    def reload_from_settings(self) -> None:
        """设置页保存邮箱配置后重建本实例缓存的 Provider、邮箱身份与仓储。

        未注入任何替身的真实服务才自动重载（测试注入场景不受影响）。旧仓库在
        当前已进入的调用结束后才关闭；新请求使用新的账户/文件夹/游标作用域。
        """
        if self._injected:
            return
        old_mail_repository = self._mail_repository if self._owns_mail_repository else None
        old_event_repository = self._event_repository if self._owns_event_repository else None
        self._settings = None
        self._sync_service = None
        self._mailbox = None
        self._mail_repository = None
        self._event_repository = None
        self._recognition_service = None
        self._event_service = None
        self._owns_mail_repository = False
        self._owns_event_repository = False
        self._closed = False
        self._last_result = None
        self._last_error = ""
        self._close_repositories((old_mail_repository, old_event_repository))

    @staticmethod
    def _close_repositories(repositories) -> None:
        """关闭同一批仓储时按对象身份去重，保证同一对象最多关闭一次。"""
        seen: set[int] = set()
        for repository in repositories:
            if repository is None or id(repository) in seen:
                continue
            seen.add(id(repository))
            close = getattr(repository, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    @_serialized
    def close(self) -> None:
        """只关闭本服务自建的仓储；外部注入仓储由调用方负责，重复调用幂等。"""
        if self._closed:
            return
        self._closed = True
        self._close_repositories((
            self._mail_repository if self._owns_mail_repository else None,
            self._event_repository if self._owns_event_repository else None,
        ))


__all__ = [
    "MailMessageNotFoundError",
    "MailMessageView",
    "MailNotConfiguredError",
    "MailScheduleService",
    "MailSourceScopeConflictError",
    "MailStatusView",
    "MailWorkspaceView",
]