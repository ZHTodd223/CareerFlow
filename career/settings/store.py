"""本地设置文件：白名单字段、原子替换、进程内/跨进程锁。

默认路径 `.runtime/settings.json`（已 gitignore），可通过 CAREERFLOW_SETTINGS_FILE 覆盖。
文件只由后端写入；POSIX 下临时文件/设置文件/锁文件使用 0600，Windows 下通过 icacls
移除继承并仅授予当前用户 SID（os.chmod 在 Windows 不等同于 ACL 隔离）。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Iterator

from .paths import settings_file_path
from .permissions import secure_local_file

STORE_VERSION = 1


class SettingsFileError(RuntimeError):
    """本地设置文件损坏或不可读；必须显式报告而非静默回退到 .env。"""

# 持久化分组字段 → config.Settings / MailSettings 字段的白名单映射。
AI_SETTINGS_FIELDS = {
    "api_key": "chat_api_key",
    "base_url": "chat_base_url",
    "model_name": "chat_model_name",
}
EMBEDDING_SETTINGS_FIELDS = {
    "api_key": "embedding_api_key",
    "base_url": "embedding_base_url",
    "model_name": "embedding_model_name",
}
MAIL_SETTINGS_FIELDS = {
    "host": "mail_imap_host",
    "port": "mail_imap_port",
    "username": "mail_username",
    "mailbox": "mail_mailbox",
    "password": "mail_password",
    "account_id": "mail_account_id",
}
JOBRADAR_SETTINGS_FIELDS = {
    "home": "jobradar_home",
    "auto_update": "jobradar_auto_update",
    "hour": "jobradar_update_hour",
    "minute": "jobradar_update_minute",
}
OFFERDAO_SETTINGS_FIELDS = {"api_key": "offerdao_api_key"}
MEMORY_SETTINGS_FIELDS = {"long_term_memory_enabled": "long_term_memory_enabled"}
DATABASE_SETTINGS_FIELDS = {
    "storage_backend": "careerflow_storage_backend",
    "host": "careerflow_mysql_host",
    "port": "careerflow_mysql_port",
    "database": "careerflow_mysql_database",
    "user": "careerflow_mysql_user",
    "password": "careerflow_mysql_password",
}

# 每个分组允许落盘的字段。任何未列出的键都会被忽略或拒绝。
SECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "ai": ("api_key", "base_url", "model_name"),
    "mail": ("host", "port", "username", "mailbox", "password", "account_id"),
    "offerdao": ("api_key",),
    "jobradar": tuple(JOBRADAR_SETTINGS_FIELDS),
    "embedding": ("api_key", "base_url", "model_name"),
    "memory": ("long_term_memory_enabled",),
    "database": ("storage_backend", "host", "port", "database", "user", "password"),
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def empty_payload() -> dict[str, Any]:
    return {
        "version": STORE_VERSION,
        "revision": 0,
        "updated_at": None,
        "values": {},
        "mail_identities": {},
        "mail_generation": "",
    }


def _validated_payload(raw: object) -> dict[str, Any]:
    """只接受当前版本、白名单字段与合法基本类型；损坏时抛 ValueError。"""
    if not isinstance(raw, dict):
        raise ValueError("settings payload must be an object")
    if raw.get("version") != STORE_VERSION:
        raise ValueError("unsupported settings version")
    revision = raw.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("invalid revision")
    values = raw.get("values")
    if not isinstance(values, dict):
        raise ValueError("invalid values")
    cleaned: dict[str, dict[str, Any]] = {}
    for group, allowed in SECTION_FIELDS.items():
        section = values.get(group)
        if section is None:
            continue
        if not isinstance(section, dict):
            raise ValueError("invalid section")
        cleaned_section: dict[str, Any] = {}
        for key, value in section.items():
            if key not in allowed:
                raise ValueError("unknown settings field")
            if not isinstance(value, (str, int, bool)):
                raise ValueError("invalid field type")
            cleaned_section[key] = value
        cleaned[group] = cleaned_section
    identities = raw.get("mail_identities", {})
    if not isinstance(identities, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in identities.items()
    ):
        raise ValueError("invalid mail identities")
    updated_at = raw.get("updated_at")
    if updated_at is not None and not isinstance(updated_at, str):
        raise ValueError("invalid timestamp")
    mail_generation = raw.get("mail_generation", "")
    if not isinstance(mail_generation, str):
        raise ValueError("invalid mail generation")
    return {
        "version": STORE_VERSION,
        "revision": revision,
        "updated_at": updated_at,
        "values": cleaned,
        "mail_identities": dict(identities),
        "mail_generation": mail_generation,
    }


_CORRUPT_MESSAGE = (
    "本地设置文件损坏或不可读；原文件已保留且未被覆盖。"
    "为避免在未知状态下改用旧的环境变量/.env 配置，已停止加载设置。"
    "请修复或移走该设置文件后重启。"
)


def load_payload(path: Path | None = None) -> dict[str, Any]:
    """读取设置文件；正常不存在返回空 payload，损坏/不可读抛 SettingsFileError。"""
    target = settings_file_path() if path is None else Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return empty_payload()
    except (OSError, UnicodeError) as exc:
        raise SettingsFileError(_CORRUPT_MESSAGE) from exc
    if not text.strip():
        raise SettingsFileError(_CORRUPT_MESSAGE)
    try:
        parsed = json.loads(text)
        return _validated_payload(parsed)
    except (ValueError, TypeError) as exc:
        raise SettingsFileError(_CORRUPT_MESSAGE) from exc


def load_payload_for_source() -> dict[str, Any]:
    """Pydantic 设置源：损坏/不可读必须显式抛出，不能静默回退到旧环境配置。"""
    return load_payload()


def _flatten_section(values: dict[str, Any], group: str, mapping: dict[str, str]) -> dict[str, Any]:
    section = values.get(group)
    if not isinstance(section, dict):
        return {}
    return {target: section[source] for source, target in mapping.items() if source in section}


def persisted_settings_values() -> dict[str, Any]:
    """把已保存分组映射为 config.Settings 字段。只做白名单字段合并。"""
    values = load_payload_for_source().get("values", {})
    overrides: dict[str, Any] = {}
    overrides.update(_flatten_section(values, "ai", AI_SETTINGS_FIELDS))
    overrides.update(_flatten_section(values, "embedding", EMBEDDING_SETTINGS_FIELDS))
    overrides.update(_flatten_section(values, "offerdao", OFFERDAO_SETTINGS_FIELDS))
    overrides.update(_flatten_section(values, "jobradar", JOBRADAR_SETTINGS_FIELDS))
    overrides.update(_flatten_section(values, "memory", MEMORY_SETTINGS_FIELDS))
    overrides.update(_flatten_section(values, "database", DATABASE_SETTINGS_FIELDS))
    return overrides


def persisted_mail_values() -> dict[str, Any]:
    payload = load_payload_for_source()
    values = payload.get("values", {})
    flattened = _flatten_section(values, "mail", MAIL_SETTINGS_FIELDS)
    generation = payload.get("mail_generation", "")
    if generation:
        flattened["mail_source_generation"] = generation
    return flattened


def write_payload(path: Path, payload: dict[str, Any]) -> None:
    """临时文件 + fsync + os.replace 原子替换；写入密钥前先收紧临时文件权限。

    权限收紧失败时不写入内容也不替换旧文件；旧配置保持不变。"""
    target = Path(path)
    tmp_path: Path | None = None
    fd: int | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix="." + target.name + ".", suffix=".tmp", dir=str(target.parent)
        )
        tmp_path = Path(tmp_name)
        # 在写入任何密钥内容前收紧权限；失败则不写内容、不替换旧文件。
        secure_local_file(tmp_path)
        stream = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        fd = None
        with stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    except Exception as exc:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        raise OSError("settings write failed") from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


@contextmanager
def settings_file_lock(path: Path | None = None) -> Iterator[None]:
    """跨进程写入串行化：Windows msvcrt / POSIX fcntl，与进程内锁叠加使用。

    锁文件同样收紧权限（Windows ACL / POSIX 0600），且不写入任何密钥。"""
    target = settings_file_path() if path is None else Path(path)
    lock_path = target.with_name("." + target.name + ".lock")
    handle = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
        handle = os.fdopen(fd, "r+b")
        secure_local_file(lock_path)
    except OSError as exc:
        if handle is not None:
            handle.close()
        raise OSError("settings lock unavailable") from exc
    try:
        try:
            import msvcrt

            handle.seek(0)
            if handle.read(1) == b"":
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        except ImportError:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            try:
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except ImportError:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()

__all__ = [
    "STORE_VERSION",
    "SettingsFileError",
    "empty_payload",
    "load_payload",
    "load_payload_for_source",
    "persisted_settings_values",
    "persisted_mail_values",
    "write_payload",
    "settings_file_lock",
    "utc_now_iso",
    "SECTION_FIELDS",
]