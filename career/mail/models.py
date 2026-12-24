"""只读邮件接入的数据模型、结果与错误类型。

模型只描述邮箱、游标、扫描范围和已解析邮件，不包含任何登录凭据。
邮件正文是不可信数据；本模块不发送、删除或修改邮箱中的任何内容。
"""
from datetime import datetime
from enum import StrEnum

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class MailError(ValueError):
    """邮件模块可向调用方说明的错误基类。"""


class MailAuthError(MailError):
    """邮箱认证失败；授权码无效或已过期，不应自动重试。"""


class MailFetchError(MailError):
    """邮箱连接、协议或读取失败。"""


class MailParseError(MailError):
    """单封邮件的 MIME/字段解析失败。"""


class MailCursorError(MailError):
    """持久化的游标损坏或与当前账户/文件夹不匹配。"""


class MailFetchStatus(StrEnum):
    """一次读取的结果状态；PARTIAL 表示部分邮件成功、部分失败且已保留失败记录。"""

    OK = "ok"
    EMPTY = "empty"
    PARTIAL = "partial"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


class MailboxKey(BaseModel):
    """游标的作用域：同一账户的不同文件夹是不同的 UID 空间，不能混用。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    account_id: str = Field(min_length=1)
    mailbox: str = Field(
        default="INBOX", min_length=1, description="IMAP 文件夹名"
    )

    @field_validator("mailbox")
    @classmethod
    def _reject_mailbox_control_characters(cls, value: str) -> str:
        if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
            raise ValueError("mailbox 不能包含控制字符或换行")
        return value


class MailCursor(BaseModel):
    """增量游标：UIDVALIDITY 与 UID 必须成对出现。

    UIDVALIDITY 变化意味着该文件夹所有 UID 重新编号，旧 UID 不再可解释，
    因此二者不能分开存储或单独比较。
    """

    model_config = ConfigDict(extra="forbid")

    mailbox: MailboxKey
    uid_validity: int = Field(ge=1)
    last_uid: int = Field(ge=0, description="已确认安全落库的最大 UID；首次为 0")
    updated_at: AwareDatetime


class MailScanScope(BaseModel):
    """本次扫描的显式范围。UIDVALIDITY 变化时必须给出，避免重扫含义模糊。"""

    model_config = ConfigDict(extra="forbid")

    mailbox: MailboxKey
    uid_validity: int = Field(ge=1)
    from_uid: int = Field(ge=1, description="含")
    to_uid: int | None = Field(default=None, description="含；None 表示到当前最新")
    truncated: bool = Field(
        default=False,
        description="是否因单次扫描上限被截断；True 时下次继续，不视为已完成全量",
    )


class MailMessage(BaseModel):
    """一封已解析的邮件。正文是不可信数据，不代表可执行指令。"""

    model_config = ConfigDict(extra="forbid")

    mailbox: MailboxKey
    message_id: str = Field(description="优先用 Message-ID 头；缺失时用 <uidvalidity>:<uid>")
    uid: int = Field(ge=1, description="IMAP UID")
    uid_validity: int = Field(ge=1, description="该邮件所在文件夹的 UIDVALIDITY")
    subject: str = Field(default="")
    sender: str = Field(default="", description="发件人地址；不保存显示名中的敏感信息")
    received_at: AwareDatetime
    body_text: str = Field(default="", description="纯文本正文；已去除 HTML 标签")
    has_attachments: bool = Field(default=False, description="只记录是否有附件，不下载")
    is_read: bool = Field(default=True, description="读取时的已读状态；本模块从不改变它")
    warnings: list[str] = Field(
        default_factory=list,
        description="解析提示（如正文截断）；B1 的附加字段，不改变原有契约字段",
    )


class MailSyncFailure(BaseModel):
    """单封邮件解析失败的持久化记录；不阻塞游标，后续同步会按 UID 重试。"""

    model_config = ConfigDict(extra="forbid")

    mailbox: MailboxKey
    uid: int = Field(ge=1, description="解析失败的 IMAP UID")
    uid_validity: int = Field(ge=1, description="失败 UID 所属的 UIDVALIDITY")
    error: str = Field(default="邮件解析失败", description="最近一次失败原因摘要")
    attempts: int = Field(default=1, ge=1, description="已尝试失败次数")
    first_failed_at: AwareDatetime
    last_failed_at: AwareDatetime


class MailFetchResult(BaseModel):
    """一次拉取的结果。失败/无邮件时也必须回显本次观测到的 UIDVALIDITY。"""

    model_config = ConfigDict(extra="forbid")

    status: MailFetchStatus
    mailbox: MailboxKey
    uid_validity: int = Field(
        ge=1,
        description="本次观测到的 UIDVALIDITY；即使 status=empty 也必须给出",
    )
    messages: list[MailMessage] = Field(default_factory=list)
    message: str = Field(default="", description="failed/unavailable 时必须有可读原因")
    uid_validity_changed: bool = Field(
        default=False,
        description="本次观测到的 UIDVALIDITY 与请求携带的不一致；True 时旧游标作废",
    )
    scope: MailScanScope | None = Field(
        default=None,
        description="本次实际扫描范围；uid_validity_changed=True 时必须给出",
    )
    parse_failed_uids: list[int] = Field(
        default_factory=list,
        description=(
            "服务端已拉到但单封解析失败的 UID（B1 的附加字段）。"
            "成功解析的邮件仍放在 messages，Sync 据此在不跳过失败 UID 的前提下保存成功邮件。"
        ),
    )

    @field_validator("parse_failed_uids")
    @classmethod
    def _validate_failed_uids(cls, values: list[int]) -> list[int]:
        if any(isinstance(value, bool) or value < 1 for value in values):
            raise ValueError("parse_failed_uids 必须全部为正整数 UID")
        if len(set(values)) != len(values):
            raise ValueError("parse_failed_uids 不能重复")
        return values

    @model_validator(mode="after")
    def _check_result_shape(self):
        if self.status in (MailFetchStatus.FAILED, MailFetchStatus.UNAVAILABLE):
            if not self.message.strip():
                raise ValueError("failed/unavailable 必须给出可读原因")
        if self.uid_validity_changed and self.scope is None:
            raise ValueError("UIDVALIDITY 变化时必须给出显式重扫范围")
        if self.scope is not None:
            if self.scope.mailbox != self.mailbox:
                raise ValueError("扫描范围必须属于同一个账户与文件夹")
            if self.scope.uid_validity != self.uid_validity:
                raise ValueError("扫描范围的 UIDVALIDITY 必须与本次观测一致")
        return self


class MailAccountConfig(BaseModel):
    """邮箱连接配置。凭据不在此模型内，由本地环境或 SecretStr 配置提供。

    真实邮箱凭据只允许通过 SSL/TLS 加密连接发送，拒绝明文连接配置。
    """

    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1)
    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    use_ssl: bool = True
    mailbox: str = Field(default="INBOX")

    @model_validator(mode="after")
    def _require_encrypted_connection(self):
        if self.use_ssl is not True:
            raise ValueError("只允许通过 SSL/TLS 加密连接读取邮箱，禁止明文发送凭据")
        return self


class MailSyncResult(BaseModel):
    """一次增量同步的结果；计数与游标位置用于观测幂等和失败恢复。"""

    model_config = ConfigDict(extra="forbid")

    status: MailFetchStatus
    mailbox: MailboxKey
    uid_validity: int = Field(ge=1, description="本次观测到的 UIDVALIDITY")
    fetched: int = Field(ge=0, description="本次拉取的邮件数")
    new_messages: int = Field(ge=0, description="成功落库的新邮件数")
    duplicates: int = Field(ge=0, description="已存在而跳过的邮件数")
    parse_failed: int = Field(ge=0, description="解析失败的邮件数")
    cursor_advanced_to: int = Field(ge=0, description="本次结束后游标的 last_uid")
    cursor_blocked_by_uid: int | None = Field(
        default=None,
        description="兼容字段：解析失败不再阻塞游标，失败记录单独持久化重试；通常为 None",
    )
    rescan_triggered: bool = Field(default=False, description="本次是否因 UIDVALIDITY 变化触发重扫")
    message: str = Field(default="")
