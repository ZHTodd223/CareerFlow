"""B1 邮箱运行配置：只从本地环境变量或未提交的 .env 读取，不写入项目公共配置。

凭据字段使用 SecretStr，默认不会出现在模型 repr/日志中。公共 config.py 属负责人，
本模块不改它；变量名与任务书建议的 MAIL_* 名称一致。
"""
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