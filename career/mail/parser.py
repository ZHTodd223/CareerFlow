"""纯函数 MIME 解析：bytes → MailMessage，不联网、不读配置、不读取当前时间。

邮件是不可信数据：这里只提取文本，不执行脚本、不渲染 HTML、不打开链接，
也不解码或保存附件内容。
"""
from datetime import datetime, timezone
from email.message import Message
from email.parser import BytesParser
from email.policy import default
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

from pydantic import ValidationError

from career.mail.models import MailboxKey, MailMessage, MailParseError

MAX_BODY_CHARS = 50_000
_FALLBACK_RECEIVED_AT = datetime(1970, 1, 1, tzinfo=timezone.utc)
_HEADER_FALLBACK_ENCODINGS = ("utf-8", "gb18030", "latin-1")
_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
}
_HIDDEN_TAGS = {"head", "noscript", "script", "style", "template", "title"}
_HEAD_ALLOWED_TAGS = {
    "base",
    "head",
    "link",
    "meta",
    "noscript",
    "script",
    "style",
    "template",
    "title",
}


class _HTMLTextExtractor(HTMLParser):
    """只保留可见文本；脚本、样式、链接地址与追踪属性一律不进入正文。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._hidden_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if (
            self._hidden_stack
            and self._hidden_stack[-1] == "head"
            and tag not in _HEAD_ALLOWED_TAGS
        ):
            # HTML5 允许省略 </head>；遇到正文字段时由解析器隐式结束 head。
            while self._hidden_stack:
                removed = self._hidden_stack.pop()
                if removed == "head":
                    break
        if tag in _HIDDEN_TAGS:
            self._hidden_stack.append(tag)
        elif tag in _BLOCK_TAGS and not self._hidden_stack:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self._hidden_stack:
            while self._hidden_stack:
                removed = self._hidden_stack.pop()
                if removed == tag:
                    break
        elif tag in _BLOCK_TAGS and not self._hidden_stack:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden_stack:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts).replace("\xa0", " ").replace("\r", "\n")
        lines = [" ".join(line.split()) for line in raw.split("\n")]
        return "\n".join(line for line in lines if line).strip()


def _decode_bytes(data: bytes, charset: str | None) -> str:
    """按声明编码 → utf-8 → gb18030 → latin-1 解码；未知编码直接跳过。"""
    attempted: list[str] = []
    candidates: list[str] = []
    if charset:
        candidates.append(charset.strip().strip('"').strip("'").lower())
    candidates.extend(_HEADER_FALLBACK_ENCODINGS)
    for encoding in candidates:
        if not encoding or encoding in attempted:
            continue
        attempted.append(encoding)
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _decode_header(value: str | None) -> str:
    """email.policy.default 已按 RFC 2047 解码一次；这里只做字符串规整。"""
    if not value:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def _html_to_text(html: str) -> str:
    extractor = _HTMLTextExtractor()
    try:
        extractor.feed(html)
        extractor.close()
    except Exception as exc:
        raise MailParseError("HTML 正文解析失败") from exc
    return extractor.text()


def _part_bytes(part: Message) -> bytes:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw_payload = part.get_payload()
        if isinstance(raw_payload, str):
            return raw_payload.encode("utf-8", errors="replace")
        return b""
    if isinstance(payload, bytes):
        return payload
    return str(payload).encode("utf-8", errors="replace")


def _extract_body(message: Message) -> tuple[str, bool]:
    """返回 (纯文本正文, 是否有附件/内嵌媒体)；不保存附件字节。"""
    plain_parts: list[str] = []
    html_parts: list[str] = []
    has_attachments = False

    def walk(part: Message, *, is_root: bool = False) -> None:
        nonlocal has_attachments
        disposition = (part.get_content_disposition() or "").lower()
        filename = part.get_filename()
        content_type = part.get_content_type().lower()
        # 先判定附件：转发的 message/rfc822 自身也是 multipart，不得递归进正文。
        if (
            disposition == "attachment"
            or filename
            or (not is_root and content_type.startswith("message/"))
        ):
            has_attachments = True
            return
        if part.is_multipart():
            children = part.get_payload()
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, Message):
                        walk(child)
            return

        if content_type == "text/plain":
            decoded = _decode_bytes(_part_bytes(part), part.get_content_charset())
            text = decoded.replace("\r\n", "\n").replace("\r", "\n").strip()
            if text:
                plain_parts.append(text)
        elif content_type == "text/html":
            decoded = _decode_bytes(_part_bytes(part), part.get_content_charset())
            text = _html_to_text(decoded)
            if text:
                html_parts.append(text)
        else:
            # 内嵌图片、日历或其他非正文叶子一律视为附件，不解码内容。
            has_attachments = True

    walk(message, is_root=True)
    if plain_parts:
        return "\n\n".join(plain_parts), has_attachments
    if html_parts:
        return "\n\n".join(html_parts), has_attachments
    return "", has_attachments


def _parse_received_at(message: Message, fallback: datetime | None) -> datetime:
    raw_date = message.get("Date")
    if raw_date:
        try:
            parsed = parsedate_to_datetime(str(raw_date).strip())
        except (TypeError, ValueError, OverflowError):
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is not None and parsed.utcoffset() is not None:
                return parsed
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
    if (
        fallback is not None
        and fallback.tzinfo is not None
        and fallback.utcoffset() is not None
    ):
        return fallback
    return _FALLBACK_RECEIVED_AT


def parse_message(
    raw: bytes,
    *,
    account_id: str,
    mailbox: MailboxKey | None = None,
    uid: int = 1,
    uid_validity: int = 1,
    is_read: bool = True,
    fallback_received_at: datetime | None = None,
) -> MailMessage:
    """纯函数：RFC 822/MIME bytes → MailMessage。

    前三个必需输入与任务书一致；邮箱定位、UID、已读快照与接收时间兜底是
    IMAP Provider 附加的可选元数据。未提供时使用 INBOX、UID=1、UIDVALIDITY=1，
    缺失/非法 Date 头时回退到给定兜底时间或固定 epoch，绝不读取当前时间。
    """
    if not isinstance(raw, (bytes, bytearray)):
        raise MailParseError("邮件原文必须是 bytes")
    raw_bytes = bytes(raw)
    if not raw_bytes.strip():
        raise MailParseError("邮件原文为空")
    try:
        message = BytesParser(policy=default).parsebytes(raw_bytes)
    except Exception as exc:
        raise MailParseError("邮件 MIME 结构无法解析") from exc

    try:
        mail_key = mailbox or MailboxKey(account_id=account_id)
        body_text, has_attachments = _extract_body(message)
        warnings: list[str] = []
        if len(body_text) > MAX_BODY_CHARS:
            body_text = body_text[:MAX_BODY_CHARS]
            warnings.append(f"正文超过 {MAX_BODY_CHARS} 字符，已截断")

        message_id = _decode_header(message.get("Message-ID"))
        if not message_id:
            message_id = f"<{uid_validity}:{uid}>"
        subject = _decode_header(message.get("Subject"))
        from_header = message.get("From")
        sender = parseaddr(_decode_header(from_header))[1].strip()
        received_at = _parse_received_at(message, fallback_received_at)
        return MailMessage(
            mailbox=mail_key,
            message_id=message_id,
            uid=uid,
            uid_validity=uid_validity,
            subject=subject,
            sender=sender,
            received_at=received_at,
            body_text=body_text,
            has_attachments=has_attachments,
            is_read=is_read,
            warnings=warnings,
        )
    except MailParseError:
        raise
    except (ValidationError, TypeError, ValueError, LookupError) as exc:
        raise MailParseError("邮件字段校验失败") from exc
