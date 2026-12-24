"""B1 邮箱运行配置：只从本地环境变量或未提交的 .env 读取，不写入项目公共配置。

凭据字段使用 SecretStr，默认不会出现在模型 repr/日志中。公共 config.py 属负责人，
本模块不改它；变量名与任务书建议的 MAIL_* 名称一致。
"""
import secrets
import threading
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from career.mail.models import MailAccountConfig

_ROOT = Path(__file__).resolve().parents[2]


class MailSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        str_strip_whitespace=True,
    )

    mail_imap_host: str = ""
    mail_imap_port: int = Field(default=993, ge=1, le=65535)
    mail_use_ssl: bool = True
    mail_username: str = ""
    mail_password: SecretStr = SecretStr("")
    mail_account_id: str = Field(default="primary", min_length=1)
    mail_mailbox: str = Field(default="INBOX", min_length=1)
    mail_timeout_seconds: float = Field(default=30.0, gt=0)
    mail_poll_interval_seconds: int = Field(default=300, ge=1)
    mail_rescan_max_messages: int = Field(default=500, ge=1)
    mail_db_path: str = Field(default=".runtime/mail.db", min_length=1)
    mail_live_expected_subject: str = ""
    mail_live_expected_body_marker: str = ""
    # 每次保存邮箱配置时由设置存储层生成新的随机代次；不包含密码或其摘要。
    mail_source_generation: str = ""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """与 config.Settings 相同：页面保存的邮箱配置优先于环境变量与 .env。"""
        from career.settings.store import persisted_mail_values

        return (
            init_settings,
            persisted_mail_values,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    @field_validator("mail_use_ssl")
    @classmethod
    def _require_ssl(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("只允许通过 SSL/TLS 加密连接读取邮箱，禁止明文发送凭据")
        return value

    @property
    def is_configured(self) -> bool:
        return bool(
            self.mail_imap_host
            and self.mail_username
            and self.mail_password.get_secret_value()
        )

    @property
    def account_config(self) -> MailAccountConfig:
        return MailAccountConfig(
            account_id=self.mail_account_id,
            host=self.mail_imap_host,
            port=self.mail_imap_port,
            use_ssl=self.mail_use_ssl,
            mailbox=self.mail_mailbox,
        )

    @property
    def database_path(self) -> str:
        if self.mail_db_path == ":memory:":
            return self.mail_db_path
        path = Path(self.mail_db_path).expanduser()
        if not path.is_absolute():
            path = _ROOT / path
        return str(path)


_LOCAL_GENERATION_LOCK = threading.Lock()
_LOCAL_GENERATION_SIGNATURE: str | None = None
_LOCAL_GENERATION_VERSION: str = ""


def _local_source_generation(signature: str) -> str:
    """无持久化代次（测试替身/纯环境变量）时，为当前配置分配进程内随机代次。

    配置发生任何切换（包括 A→B→A）都会重新生成随机标识，旧代次永久失效；
    返回给前端的只是随机标识，不包含密码或其可离线校验的摘要。
    """
    global _LOCAL_GENERATION_SIGNATURE, _LOCAL_GENERATION_VERSION
    with _LOCAL_GENERATION_LOCK:
        if signature != _LOCAL_GENERATION_SIGNATURE:
            _LOCAL_GENERATION_SIGNATURE = signature
            _LOCAL_GENERATION_VERSION = secrets.token_hex(16)
        return _LOCAL_GENERATION_VERSION


def mail_source_version(
    settings: object,
    *,
    account_id: str | None = None,
    mailbox: str | None = None,
) -> str:
    """邮箱配置来源版本：不可复用的配置生效代次/随机标识。

    持久化设置每次保存邮箱配置都会生成新一代次；没有持久化代次的场景由进程内随机
    标识代替。账户、文件夹或连接/存储配置切换后旧授权与旧逐封提取请求永久失效，
    返回值不包含密码或任何可用于离线猜测密码的摘要。
    """
    resolved_account = (
        account_id
        if account_id is not None
        else str(getattr(settings, "mail_account_id", "") or "")
    )
    resolved_mailbox = (
        mailbox
        if mailbox is not None
        else str(getattr(settings, "mail_mailbox", "") or "")
    )
    host = str(getattr(settings, "mail_imap_host", "") or "")
    port = str(getattr(settings, "mail_imap_port", "") or "")
    username = str(getattr(settings, "mail_username", "") or "")
    database_path = str(getattr(settings, "database_path", "") or "")
    password = getattr(settings, "mail_password", "")
    if isinstance(password, SecretStr):
        password_text = password.get_secret_value()
    else:
        password_text = str(password or "")
    explicit_generation = str(getattr(settings, "mail_source_generation", "") or "").strip()
    if explicit_generation:
        return explicit_generation
    if not resolved_account and not resolved_mailbox and not host and not database_path:
        return ""
    # 仅用于进程内识别配置切换，不对外返回；真正返回的是随机代次。
    signature = tuple(
        [resolved_account, resolved_mailbox, host, port, username, database_path, password_text]
    ).__repr__()
    return _local_source_generation(signature)


def mail_source_scope(
    settings: object,
    *,
    account_id: str | None = None,
    mailbox: str | None = None,
) -> str:
    """邮件数据来源作用域标识：账户 + 文件夹 + 来源版本；未配置时返回空串。"""
    resolved_account = (
        account_id
        if account_id is not None
        else str(getattr(settings, "mail_account_id", "") or "")
    )
    resolved_mailbox = (
        mailbox
        if mailbox is not None
        else str(getattr(settings, "mail_mailbox", "") or "")
    )
    version = mail_source_version(
        settings, account_id=resolved_account, mailbox=resolved_mailbox
    )
    if not resolved_account or not resolved_mailbox or not version:
        return ""
    return f"{resolved_account}|{resolved_mailbox}|{version}"