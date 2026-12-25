"""OfferPilot 设置中心：读取、候选检测、保存、热更新与待重启状态。

优先级（启动时由 Pydantic 设置源实现）：页面持久化配置 > 环境变量 > .env > 默认值。
页面保存时先校验并写盘（原子替换 + 版本校验），再按分组决定立即热更新或标记待重启。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from importlib import import_module
import logging
import os
from pathlib import Path
import threading
from typing import Any, Callable
from uuid import uuid4

from pydantic import SecretStr

from career.mail.models import MailboxKey
from career.settings import probes
from career.settings.errors import (
    SettingsConnectionRejected,
    SettingsRevisionConflict,
    SettingsSecretTargetConfirmationRequired,
    SettingsStoreError,
    SettingsValidationError,
)
from career.settings.paths import display_path, settings_file_path
from career.settings.schemas import (
    AiCandidate,
    AiSave,
    DatabaseCandidate,
    DatabaseSave,
    EmbeddingCandidate,
    EmbeddingSave,
    JobRadarCandidate,
    JobRadarSave,
    KnowledgeIndexRequest,
    MailCandidate,
    MailSave,
    MemorySave,
    OfferDaoCandidate,
    OfferDaoSave,
)
from career.settings.store import (
    SettingsFileError,
    empty_payload,
    load_payload,
    settings_file_lock,
    utc_now_iso,
    write_payload,
)
from config import ROOT

log = logging.getLogger("careerflow")

GROUPS = ("ai", "mail", "offerdao", "jobradar", "embedding", "memory", "database")
_MAIL_UNSET = object()
CHROMA_DIRECTORY = ROOT / ".runtime" / "chroma"


def _secret_text(value: object) -> str:
    if hasattr(value, "get_secret_value"):
        return str(value.get_secret_value())
    return str(value or "")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _project_metadata() -> dict[str, str]:
    """版本来自真实 pyproject.toml；读取失败时明确写 unknown，不伪造版本。"""
    try:
        import tomllib

        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = data.get("project", {}) if isinstance(data, dict) else {}
        name = project.get("name")
        version = project.get("version")
        return {
            "name": name if isinstance(name, str) and name else "unknown",
            "version": version if isinstance(version, str) and version else "unknown",
            "source": "pyproject.toml",
        }
    except Exception:
        return {"name": "unknown", "version": "unknown", "source": "pyproject.toml"}


def _ai_fingerprint(base_url: str, model_name: str) -> str:
    normalized = (base_url or "").strip().rstrip("/")
    return sha256(f"{normalized}\n{(model_name or chr(32)).strip()}".encode("utf-8")).hexdigest()[:16]


def _validate_base_url(value: str) -> str:
    from career.settings.address import BaseUrlError, normalize_base_url

    try:
        return normalize_base_url(value)
    except BaseUrlError as exc:
        raise SettingsValidationError(str(exc)) from None


def _validate_embedding_complete(values: dict[str, Any]) -> None:
    fields = (bool(values.get("base_url")), bool(values.get("model_name")), bool(values.get("api_key")))
    if any(fields) and not all(fields):
        raise SettingsValidationError(
            "Embedding 三项需同时填写；如需停用，请同时清空 Base URL、模型名称并清除已保存的 API Key。"
        )


def _validate_chat_complete(values: dict[str, Any]) -> None:
    if not (values.get("base_url") and values.get("model_name") and values.get("api_key")):
        raise SettingsValidationError("AI 模型需要同时填写 API Base URL、API Key 与模型名称。")


class SettingsService:
    """设置读取/保存/检测服务；所有敏感值只在进程内与 0600 本地文件中保存。"""

    def __init__(
        self,
        *,
        path: str | Path | None = None,
        runtime_settings=None,
        mail_settings_factory=None,
        on_agent_configuration_changed: Callable[[], None] | None = None,
        on_mail_configuration_changed: Callable[[], None] | None = None,
        chroma_directory: str | Path | None = None,
    ) -> None:
        if runtime_settings is None:
            import config as config_module

            runtime_settings = config_module.settings
        if mail_settings_factory is None:
            from career.mail.settings import MailSettings

            mail_settings_factory = MailSettings
        self._store_path = Path(path) if path is not None else settings_file_path()
        if self._store_path.is_file():
            try:
                from career.settings.permissions import secure_local_file

                secure_local_file(self._store_path)
            except OSError as exc:
                log.warning("settings file permission hardening failed: %s", type(exc).__name__)
        self._settings = runtime_settings
        self._mail_factory = mail_settings_factory
        self._on_agent_changed = on_agent_configuration_changed
        self._on_mail_changed = on_mail_configuration_changed
        self._chroma_directory = Path(chroma_directory) if chroma_directory is not None else CHROMA_DIRECTORY
        self._lock = threading.RLock()
        self._index_lock = threading.Lock()
        self._scheduler = None
        self._schedule_active = False
        self._verifications: dict[str, dict[str, Any]] = {}
        self._apply_failures: set[str] = set()
        self._started_at = utc_now_iso()

    # ---- 读取与运行时快照 ------------------------------------------------

    def preload_vector_library(self) -> None:
        """已有本地索引时仅预加载依赖，不开库、不读取向量、不缓存配置。"""
        try:
            if (self._chroma_directory / "chroma.sqlite3").is_file():
                # 本地 PersistentClient 首次启动时还会延迟导入 Rust 后端。
                import_module("chromadb.api.rust")
        except Exception as exc:
            # 可选预加载失败时，仍由原有的状态查询按需重试。
            log.warning("Chroma preload failed: %s", type(exc).__name__)

    def _load_strict(self) -> dict[str, Any]:
        try:
            return load_payload(self._store_path)
        except (SettingsFileError, ValueError, OSError):
            raise SettingsStoreError("本地设置文件无法读取或已损坏；原文件保留。请修复或移走该文件后再保存。") from None

    def _read_mail_settings(self) -> Any:
        try:
            return self._mail_factory()
        except Exception:
            return None

    def _runtime_values(self, *, mail_settings: Any = _MAIL_UNSET) -> dict[str, dict[str, Any]]:
        s = self._settings
        try:
            mail = self._read_mail_settings() if mail_settings is _MAIL_UNSET else mail_settings
            mail_values = {
                "host": str(getattr(mail, "mail_imap_host", "") or ""),
                "port": int(getattr(mail, "mail_imap_port", 993) or 993),
                "username": str(getattr(mail, "mail_username", "") or ""),
                "mailbox": str(getattr(mail, "mail_mailbox", "INBOX") or "INBOX"),
                "password": _secret_text(getattr(mail, "mail_password", SecretStr(""))),
                "account_id": str(getattr(mail, "mail_account_id", "primary") or "primary"),
            }
        except Exception:
            mail_values = {
                "host": "",
                "port": 993,
                "username": "",
                "mailbox": "INBOX",
                "password": "",
                "account_id": "primary",
            }
        return {
            "ai": {
                "base_url": str(getattr(s, "chat_base_url", "") or "").strip(),
                "model_name": str(getattr(s, "chat_model_name", "") or "").strip(),
                "api_key": _secret_text(getattr(s, "chat_api_key", SecretStr(""))),
            },
            "mail": mail_values,
            "offerdao": {"api_key": _secret_text(getattr(s, "offerdao_api_key", SecretStr(""))) },
            "jobradar": {
                "home": str(getattr(s, "jobradar_home", "") or "").strip(),
                "auto_update": getattr(s, "jobradar_auto_update", False),
                "hour": getattr(s, "jobradar_update_hour", 6),
                "minute": getattr(s, "jobradar_update_minute", 0),
            },
            "embedding": {
                "base_url": str(getattr(s, "embedding_base_url", "") or "").strip(),
                "model_name": str(getattr(s, "embedding_model_name", "") or "").strip(),
                "api_key": _secret_text(getattr(s, "embedding_api_key", SecretStr(""))),
            },
            "memory": {
                "long_term_memory_enabled": bool(getattr(s, "long_term_memory_enabled", True)),
            },
            "database": {
                "storage_backend": str(getattr(s, "careerflow_storage_backend", "memory") or "memory").strip().lower(),
                "host": str(getattr(s, "careerflow_mysql_host", "") or ""),
                "port": int(getattr(s, "careerflow_mysql_port", 3306) or 3306),
                "database": str(getattr(s, "careerflow_mysql_database", "") or ""),
                "user": str(getattr(s, "careerflow_mysql_user", "") or ""),
                "password": _secret_text(getattr(s, "careerflow_mysql_password", SecretStr(""))),
            },
        }

    def _effective_saved(self, payload: dict[str, Any], runtime: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        values = payload.get("values", {})
        saved: dict[str, dict[str, Any]] = {}
        for group in GROUPS:
            merged = dict(runtime.get(group, {}))
            override = values.get(group)
            if isinstance(override, dict):
                merged.update(override)
            saved[group] = merged
        return saved

    @staticmethod
    def _public(group: str, values: dict[str, Any]) -> dict[str, Any]:
        if group == "ai":
            return {
                "configured": bool(values.get("base_url") and values.get("model_name") and values.get("api_key")),
                "base_url": values.get("base_url", ""),
                "model_name": values.get("model_name", ""),
                "api_key_configured": bool(values.get("api_key")),
            }
        if group == "embedding":
            return {
                "configured": bool(values.get("base_url") and values.get("model_name") and values.get("api_key")),
                "base_url": values.get("base_url", ""),
                "model_name": values.get("model_name", ""),
                "api_key_configured": bool(values.get("api_key")),
            }
        if group == "mail":
            port = values.get("port")
            return {
                "configured": bool(
                    values.get("host")
                    and values.get("username")
                    and values.get("password")
                    and values.get("mailbox")
                    and isinstance(port, int)
                    and 1 <= port <= 65535
                ),
                "username": values.get("username", ""),
                "host": values.get("host", ""),
                "port": port,
                "mailbox": values.get("mailbox", "INBOX"),
                "account_id": values.get("account_id", ""),
                "password_configured": bool(values.get("password")),
            }
        if group == "offerdao":
            return {
                "configured": bool(values.get("api_key")),
                "api_key_configured": bool(values.get("api_key")),
            }
        if group == "jobradar":
            return {
                "configured": bool(values.get("home")),
                "home": values.get("home", ""),
                "auto_update": values["auto_update"],
                "hour": values["hour"],
                "minute": values["minute"],
            }
        if group == "memory":
            return {"long_term_memory_enabled": bool(values.get("long_term_memory_enabled", True))}
        if group == "database":
            return {
                "configured": bool(values.get("host") and values.get("database") and values.get("user")),
                "storage_backend": values.get("storage_backend", "memory"),
                "host": values.get("host", ""),
                "port": values.get("port", 3306),
                "database": values.get("database", ""),
                "user": values.get("user", ""),
                "password_configured": bool(values.get("password")),
            }
        return {}

    def _sqlite_status(self, mail_settings: Any) -> list[dict[str, Any]]:
        s = self._settings
        entries: list[tuple[str, str, Path | None]] = []
        assistant_raw = str(getattr(s, "careerflow_assistant_db", "") or "").strip()
        resume_raw = str(getattr(s, "careerflow_resume_db", "") or "").strip()
        assistant_path = Path(assistant_raw).expanduser() if assistant_raw else ROOT / ".runtime" / "assistant.db"
        resume_path = Path(resume_raw).expanduser() if resume_raw else ROOT / ".runtime" / "resume.db"
        if not assistant_path.is_absolute():
            assistant_path = ROOT / assistant_path
        if not resume_path.is_absolute():
            resume_path = ROOT / resume_path
        entries.append(("assistant", "助手会话与授权", assistant_path))
        entries.append(("resume", "简历草稿与确认快照", resume_path))
        try:
            mail_path_raw = str(mail_settings.database_path)
            mail_path = None if mail_path_raw == ":memory:" else Path(mail_path_raw)
        except Exception:
            mail_path = None
        entries.append(("mail", "邮件与招聘事件", mail_path))
        trusted_raw = str(getattr(s, "careerflow_trusted_jobs_file", "") or "").strip()
        trusted_path = (
            Path(trusted_raw).expanduser()
            if trusted_raw
            else ROOT / ".runtime" / "job_exploration_trusted_jobs.json"
        )
        if not trusted_path.is_absolute():
            trusted_path = ROOT / trusted_path
        entries.append(("trusted_jobs", "可信岗位登记", trusted_path))
        from career.workflows.checkpoint import default_checkpoint_path

        entries.append(("workflow", "工作流检查点", default_checkpoint_path()))
        result: list[dict[str, Any]] = []
        for key, label, path in entries:
            exists = bool(path is not None and path.is_file())
            size_bytes = None
            if exists and path is not None:
                try:
                    size_bytes = path.stat().st_size
                except OSError:
                    size_bytes = None
            result.append({
                "key": key,
                "label": label,
                "path": ":memory:" if path is None else display_path(path),
                "exists": exists,
                "size_bytes": size_bytes,
            })
        return result

    def _embedding_identity(self, values: dict[str, Any]) -> dict[str, str] | None:
        from rag.vector_index import identity_from_values

        if not (values.get("base_url") and values.get("model_name") and values.get("api_key")):
            return None
        return identity_from_values(str(values.get("base_url", "")), str(values.get("model_name", "")))

    def _vector_status(self, runtime_embedding: dict[str, Any]) -> dict[str, Any]:
        from rag.vector_index import index_status

        return index_status(self._chroma_directory, self._embedding_identity(runtime_embedding))

    def _jobradar_status(self, home: str) -> dict[str, Any]:
        from career.jobs.job_radar import resolve_jobradar_home
        from career.jobs.snapshot_update import read_snapshot_status

        empty_snapshot = {
            "available": False,
            "active_version": None,
            "data_as_of": None,
            "message": "Job Radar 尚未配置数据目录。",
            "last_run_finished_at": None,
            "last_run_outcome": None,
        }
        result: dict[str, Any] = {
            "home": home,
            "resolved_path": None,
            "exists": False,
            "is_dir": False,
            "readable": False,
            "snapshot": dict(empty_snapshot),
        }
        if not home:
            return result
        try:
            resolved = resolve_jobradar_home(home)
        except Exception:
            resolved = None
        result["resolved_path"] = resolved
        if not resolved:
            return result
        path = Path(resolved)
        result["exists"] = path.exists()
        result["is_dir"] = path.is_dir()
        if result["is_dir"]:
            try:
                with os.scandir(path) as iterator:
                    next(iterator, None)
                result["readable"] = True
            except OSError:
                result["readable"] = False
        try:
            snapshot = read_snapshot_status(resolved)
            last_run = snapshot.last_run if isinstance(snapshot.last_run, dict) else {}
            result["snapshot"] = {
                "available": bool(snapshot.available),
                "active_version": snapshot.active_version,
                "data_as_of": snapshot.data_as_of,
                "message": snapshot.message,
                "last_run_finished_at": last_run.get("finished_at"),
                "last_run_outcome": last_run.get("outcome"),
            }
        except Exception:
            result["snapshot"]["message"] = "读取 Job Radar 快照状态失败。"
        return result

    def _capabilities(self, runtime_ai: dict[str, Any]) -> dict[str, Any]:
        configured = bool(runtime_ai.get("base_url") and runtime_ai.get("model_name") and runtime_ai.get("api_key"))
        fingerprint = _ai_fingerprint(runtime_ai.get("base_url", ""), runtime_ai.get("model_name", "")) if configured else None
        verification = self._verifications.get(fingerprint, {}) if fingerprint else {}
        text_verified = bool(verification.get("text_generation"))
        return {
            "text_generation": {
                "status": "verified" if text_verified else "unverified",
                "detail": "已通过一次真实文本补全连接测试。" if text_verified else "尚未通过真实文本补全检测。",
                "verified_at": verification.get("verified_at") if text_verified else None,
            },
            "tool_calling": {
                "status": "unverified",
                "detail": "需要实际工具调用检测；普通连接测试不代表工具调用已验证。",
                "verified_at": None,
            },
            "structured_output": {
                "status": "unverified",
                "detail": "尚未进行结构化输出检测。",
                "verified_at": None,
            },
            "vision": {
                "status": "unverified",
                "detail": "尚未进行视觉输入检测。",
                "verified_at": None,
            },
        }

    def overview(self) -> dict[str, Any]:
        with self._lock:
            store_error = ""
            try:
                payload = self._load_strict()
            except SettingsStoreError as exc:
                payload = empty_payload()
                store_error = str(exc)
            mail_settings = self._read_mail_settings()
            runtime = self._runtime_values(mail_settings=mail_settings)
            saved = self._effective_saved(payload, runtime)
            pending_groups = [
                group
                for group in GROUPS
                if group in self._apply_failures or saved.get(group) != runtime.get(group)
            ]
            embedding_vector = self._vector_status(runtime["embedding"])
            jobradar_directory = self._jobradar_status(str(runtime["jobradar"].get("home", "")))
            public_saved = {group: self._public(group, saved[group]) for group in GROUPS}
            public_runtime = {group: self._public(group, runtime[group]) for group in GROUPS}
            sections: dict[str, Any] = {}
            for group in GROUPS:
                section: dict[str, Any] = {
                    "saved": public_saved[group],
                    "runtime": public_runtime[group],
                    "pending_restart": group in pending_groups,
                }
                if group != "memory":
                    section["configured"] = bool(public_saved[group].get("configured", False))
                sections[group] = section
            capabilities = self._capabilities(runtime["ai"])
            ai_section = sections["ai"]
            ai_section["capabilities"] = capabilities
            mail_section = sections["mail"]
            mail_section["isolation"] = {
                "account_id": public_saved["mail"].get("account_id", ""),
                "mailbox": public_saved["mail"].get("mailbox", ""),
                "changes_account_identity": public_saved["mail"].get("account_id", "") != public_runtime["mail"].get("account_id", ""),
            }
            sections["offerdao"]["endpoint"] = "https://offerdao.ai"
            sections["jobradar"]["directory"] = jobradar_directory
            sections["embedding"]["vector"] = embedding_vector
            sections["memory"] = {
                "saved": {"long_term_memory_enabled": bool(saved["memory"].get("long_term_memory_enabled", True))},
                "runtime": {"long_term_memory_enabled": bool(runtime["memory"].get("long_term_memory_enabled", True))},
                "pending_restart": "memory" in pending_groups,
            }
            try:
                required_tables = list(probes.required_mysql_tables())
                schema_contract_error = ""
            except probes.SchemaContractError:
                required_tables = []
                schema_contract_error = "无法读取数据库结构约定文件，必要表结构检查不可用；请修复 DDL 文件后重试。"
            sections["database"]["required_tables"] = required_tables
            sections["database"]["schema_contract_error"] = schema_contract_error
            sections["database"]["write_permission_verified"] = False
            sections["database"]["note"] = (
                "切换或修改数据库配置不会自动迁移旧业务记录；保存后需重启后端生效。"
                "保存前只读检查连接、字段、主键/索引/外键约定；业务写入权限未验证。"
            )
            return {
                "revision": int(payload.get("revision", 0)),
                "saved_at": payload.get("updated_at"),
                "store_ok": not store_error,
                "store_message": store_error,
                "pending_restart": pending_groups,
                "runtime": {
                    "mode": "real",
                    "started_at": self._started_at,
                    "backend": {"status": "running"},
                    "project": _project_metadata(),
                    "storage": {
                        "backend": runtime["database"].get("storage_backend", "memory"),
                        "mysql": {
                            "host": runtime["database"].get("host", ""),
                            "port": runtime["database"].get("port", 3306),
                            "database": runtime["database"].get("database", ""),
                            "user": runtime["database"].get("user", ""),
                            "password_configured": bool(runtime["database"].get("password")),
                        },
                        "sqlite": self._sqlite_status(mail_settings),
                    },
                    "long_term_memory_enabled": bool(runtime["memory"].get("long_term_memory_enabled", True)),
                },
                **sections,
            }

    # ---- 候选解析与安全确认 ---------------------------------------------

    @staticmethod
    def _resolve_secret(new_secret: str, clear_secret: bool, saved_secret: str) -> tuple[str, bool]:
        """返回 (生效密钥, 是否沿用了已保存/运行时旧密钥)。留空=保留，明确清除=空。"""
        if clear_secret:
            return "", False
        value = (new_secret or "").strip()
        if value:
            return value, False
        return (saved_secret or ""), True

    def _require_revision(self, payload: dict[str, Any], expected_revision: int) -> None:
        current = int(payload.get("revision", 0))
        if expected_revision != current:
            raise SettingsRevisionConflict(
                f"配置已被其他页面或标签页更新（当前版本 {current}），请重新加载后再保存。"
            )

    def _check_secret_reuse(self, *, reused_old: bool, secret: str, target_changed: bool, confirmed: bool) -> None:
        if target_changed and reused_old and secret and not confirmed:
            raise SettingsSecretTargetConfirmationRequired(
                "服务地址或账户已变更。请确认是否将已保存的密钥发送到新目标，或填写新的密钥。"
            )

    def _ai_candidate(self, payload: dict[str, Any], runtime: dict[str, dict[str, Any]], candidate: AiCandidate) -> dict[str, Any]:
        saved = self._effective_saved(payload, runtime)["ai"]
        api_key, reused = self._resolve_secret(candidate.api_key, candidate.clear_secret, str(saved.get("api_key", "")))
        base_url = _validate_base_url(candidate.base_url)
        model_name = (candidate.model_name or "").strip()
        if not model_name:
            raise SettingsValidationError("请填写模型名称。")
        target_changed = base_url.rstrip("/") != str(saved.get("base_url", "")).strip().rstrip("/")
        self._check_secret_reuse(reused_old=reused, secret=api_key, target_changed=target_changed, confirmed=candidate.confirm_secret_reuse)
        values = {"api_key": api_key, "base_url": base_url, "model_name": model_name}
        _validate_chat_complete(values)
        return values

    def _embedding_candidate(self, payload: dict[str, Any], runtime: dict[str, dict[str, Any]], candidate: EmbeddingCandidate) -> dict[str, Any]:
        saved = self._effective_saved(payload, runtime)["embedding"]
        api_key, reused = self._resolve_secret(candidate.api_key, candidate.clear_secret, str(saved.get("api_key", "")))
        base_url, model_name = candidate.base_url.strip(), candidate.model_name.strip()
        if base_url:
            base_url = _validate_base_url(base_url)
        if any(value for value in (base_url, model_name, api_key)):
            if not all(value for value in (base_url, model_name, api_key)):
                raise SettingsValidationError(
                    "Embedding 三项需同时填写；如需停用，请同时清空 Base URL、模型名称并清除已保存的 API Key。"
                )
        target_changed = base_url.rstrip("/") != str(saved.get("base_url", "")).strip().rstrip("/")
        self._check_secret_reuse(reused_old=reused, secret=api_key, target_changed=target_changed, confirmed=candidate.confirm_secret_reuse)
        values = {"api_key": api_key, "base_url": base_url, "model_name": model_name}
        return values

    def _mail_candidate(self, payload: dict[str, Any], runtime: dict[str, dict[str, Any]], candidate: MailCandidate) -> tuple[dict[str, Any], dict[str, str]]:
        saved = self._effective_saved(payload, runtime)["mail"]
        password, reused = self._resolve_secret(candidate.password, candidate.clear_secret, str(saved.get("password", "")))
        username = candidate.username.strip()
        host = candidate.host.strip()
        mailbox = candidate.mailbox.strip() or "INBOX"
        if not username or any(char.isspace() or ord(char) < 0x20 for char in username):
            raise SettingsValidationError("请填写合法的邮箱地址或用户名。")
        if not host or any(char.isspace() for char in host) or "://" in host or "/" in host:
            raise SettingsValidationError("请填写合法的 IMAP 服务器地址（不要包含协议或路径）。")
        if not password:
            raise SettingsValidationError("请填写邮箱授权码或密码。")
        try:
            MailboxKey(account_id="settings-validation", mailbox=mailbox)
        except Exception:
            raise SettingsValidationError("同步文件夹名称不合法。") from None
        saved_target = (
            str(saved.get("host", "")).strip().lower(),
            int(saved.get("port", 993) or 993),
            str(saved.get("username", "")).strip(),
        )
        target_changed = saved_target != (host.lower(), int(candidate.port), username)
        self._check_secret_reuse(reused_old=reused, secret=password, target_changed=target_changed, confirmed=candidate.confirm_secret_reuse)
        identities = dict(payload.get("mail_identities") or {})
        saved_identity = self._mail_identity_key(str(saved.get("host", "")), str(saved.get("username", "")))
        saved_account_id = str(saved.get("account_id", ""))
        if saved_identity and saved_account_id:
            identities.setdefault(saved_identity, saved_account_id)
        identity = self._mail_identity_key(host, username)
        account_id = identities.get(identity)
        if not account_id:
            account_id = "mail-" + identity[:12]
            used = set(identities.values())
            if account_id in used:
                account_id = "mail-" + identity[:16]
            if account_id in used:
                raise SettingsValidationError("无法为邮箱账户生成唯一的同步隔离标识，请检查现有设置。")
            identities[identity] = account_id
        values = {
            "host": host,
            "port": int(candidate.port),
            "username": username,
            "mailbox": mailbox,
            "password": password,
            "account_id": account_id,
        }
        return values, identities

    def _offerdao_candidate(self, payload: dict[str, Any], runtime: dict[str, dict[str, Any]], candidate: OfferDaoCandidate) -> dict[str, Any]:
        saved = self._effective_saved(payload, runtime)["offerdao"]
        api_key, _ = self._resolve_secret(candidate.api_key, candidate.clear_secret, str(saved.get("api_key", "")))
        return {"api_key": api_key}

    def _database_candidate(self, payload: dict[str, Any], runtime: dict[str, dict[str, Any]], candidate: DatabaseCandidate) -> dict[str, Any]:
        saved = self._effective_saved(payload, runtime)["database"]
        password, reused = self._resolve_secret(candidate.password, candidate.clear_secret, str(saved.get("password", "")))
        host = candidate.host.strip()
        database = candidate.database.strip()
        user = candidate.user.strip()
        storage_backend = candidate.storage_backend or str(saved.get("storage_backend", "memory")).strip().lower()
        if storage_backend not in ("memory", "mysql"):
            raise SettingsValidationError("业务存储后端只能是 memory 或 mysql。")
        if not host or any(char.isspace() for char in host) or "://" in host or "/" in host:
            raise SettingsValidationError("请填写合法的 MySQL 主机地址。")
        if not database or len(database) > 64 or any(char.isspace() or ord(char) < 0x20 for char in database):
            raise SettingsValidationError("请填写合法的 MySQL 数据库名称。")
        if not user or any(ord(char) < 0x20 for char in user):
            raise SettingsValidationError("请填写 MySQL 用户名。")
        saved_target = (
            str(saved.get("host", "")).strip().lower(),
            int(saved.get("port", 3306) or 3306),
            str(saved.get("database", "")).strip(),
            str(saved.get("user", "")).strip(),
        )
        target_changed = saved_target != (host.lower(), int(candidate.port), database, user)
        self._check_secret_reuse(reused_old=reused, secret=password, target_changed=target_changed, confirmed=candidate.confirm_secret_reuse)
        return {
            "storage_backend": storage_backend,
            "host": host,
            "port": int(candidate.port),
            "database": database,
            "user": user,
            "password": password,
        }

    @staticmethod
    def _mail_identity_key(host: str, username: str) -> str:
        normalized_host = (host or "").strip().lower()
        normalized_user = (username or "").strip().lower()
        if not normalized_host or not normalized_user:
            return ""
        return sha256(f"{normalized_host}\n{normalized_user}".encode("utf-8")).hexdigest()[:16]

    # ---- 生效/通知 ------------------------------------------------------

    def _notify(self, group: str) -> None:
        callback = self._on_agent_changed if group in ("ai", "embedding", "memory") else self._on_mail_changed if group == "mail" else None
        if callback is None:
            self._apply_failures.discard(group)
            return
        try:
            callback()
            self._apply_failures.discard(group)
        except Exception as exc:
            self._apply_failures.add(group)
            log.warning("settings runtime apply failed for %s: %s", group, type(exc).__name__)

    def _save_response(self, group: str, message: str) -> dict[str, Any]:
        overview = self.overview()
        pending = group in overview["pending_restart"]
        return {
            "overview": overview,
            "result": {
                "ok": True,
                "group": group,
                "message": message,
                "restart_required": pending,
                "applied": not pending,
            },
        }

    def _write_values(self, payload: dict[str, Any], group: str, values: dict[str, Any], *, identities: dict[str, str] | None = None) -> dict[str, Any]:
        updated = deepcopy(payload)
        updated["values"][group] = values
        updated["revision"] = int(payload.get("revision", 0)) + 1
        updated["updated_at"] = utc_now_iso()
        if identities is not None:
            updated["mail_identities"] = dict(identities)
        if group == "mail":
            # 每次保存邮箱配置都产生不可复用的新代次，A→B→A 也不会回到旧版本。
            updated["mail_generation"] = uuid4().hex
        try:
            write_payload(self._store_path, updated)
        except OSError:
            raise SettingsStoreError("配置写入失败，原配置保持不变。") from None
        return updated

    # ---- 保存 -----------------------------------------------------------

    def save_ai(self, request: AiSave) -> dict[str, Any]:
        with self._lock:
            with settings_file_lock(self._store_path):
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                runtime = self._runtime_values()
                values = self._ai_candidate(payload, runtime, request)
                self._write_values(payload, "ai", values)
            try:
                self._settings.chat_base_url = values["base_url"]
                self._settings.chat_model_name = values["model_name"]
                self._settings.chat_api_key = SecretStr(values["api_key"])
                self._apply_failures.discard("ai")
            except Exception as exc:
                self._apply_failures.add("ai")
                log.warning("settings ai apply failed: %s", type(exc).__name__)
            self._notify("ai")
            message = "AI 模型配置已保存并生效：后续新请求使用新配置，正在执行的旧请求不受影响。"
            if "ai" in self._apply_failures:
                message = "AI 模型配置已保存，但运行中服务刷新失败；请重启后端后生效。"
            return self._save_response("ai", message)

    def save_mail(self, request: MailSave) -> dict[str, Any]:
        with self._lock:
            with settings_file_lock(self._store_path):
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                runtime = self._runtime_values()
                saved_public = self._public("mail", self._effective_saved(payload, runtime)["mail"])
                values, identities = self._mail_candidate(payload, runtime, request)
                self._write_values(payload, "mail", values, identities=identities)
            changed_account = saved_public.get("account_id", "") != values["account_id"]
            changed_mailbox = saved_public.get("mailbox", "") != values["mailbox"]
            self._apply_failures.discard("mail")
            self._notify("mail")
            if "mail" in self._apply_failures:
                message = "邮箱配置已保存，但运行中邮箱服务刷新失败；请重启后端后生效。"
            elif changed_account:
                message = f"邮箱配置已保存并生效。账户同步身份已切换为 {values["account_id"]}；旧账户的邮件、事件与游标保留，不会与新账户混用。"
            elif changed_mailbox:
                message = "邮箱配置已保存并生效。同步文件夹已切换；游标与邮件按账户+文件夹独立保存，旧文件夹数据保留。"
            else:
                message = "邮箱配置已保存并生效。同步服务已按新配置重建，只读边界不变。"
            return self._save_response("mail", message)

    def save_offerdao(self, request: OfferDaoSave) -> dict[str, Any]:
        with self._lock:
            with settings_file_lock(self._store_path):
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                runtime = self._runtime_values()
                values = self._offerdao_candidate(payload, runtime, request)
                self._write_values(payload, "offerdao", values)
            try:
                self._settings.offerdao_api_key = SecretStr(values["api_key"])
                self._apply_failures.discard("offerdao")
            except Exception as exc:
                self._apply_failures.add("offerdao")
                log.warning("settings offerdao apply failed: %s", type(exc).__name__)
            self._notify("offerdao")
            message = "OfferDao API Key 已保存并生效，后续岗位查询使用新 Key。" if values["api_key"] else "OfferDao API Key 已清除，岗位查询不会发送请求。"
            return self._save_response("offerdao", message)

    def start_jobradar_schedule(self) -> None:
        with self._lock:
            self._schedule_active = True
            try:
                self._sync_jobradar_schedule()
            except Exception as exc:
                self._apply_failures.add("jobradar")
                log.warning("Job Radar schedule failed: %s", type(exc).__name__)

    def stop_jobradar_schedule(self) -> None:
        with self._lock:
            self._schedule_active = False
            self._sync_jobradar_schedule()

    def _sync_jobradar_schedule(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
        if not self._schedule_active or not self._settings.jobradar_auto_update:
            return
        if not self._settings.jobradar_home:
            return
        from career.jobs.snapshot_schedule import build_scheduler
        from career.jobs.snapshot_update import SnapshotUpdateService

        scheduler = build_scheduler(
            hour=self._settings.jobradar_update_hour,
            minute=self._settings.jobradar_update_minute,
            service=SnapshotUpdateService(home=self._settings.jobradar_home, quiet=True),
        )
        scheduler.start()
        self._scheduler = scheduler

    def update_jobradar(self, expected_revision: int) -> dict[str, Any]:
        from career.jobs.snapshot_update import SnapshotUpdateService

        with self._lock:
            payload = self._load_strict()
            self._require_revision(payload, expected_revision)
            runtime = self._runtime_values()
            home = runtime["jobradar"]["home"]
            if home != self._effective_saved(payload, runtime)["jobradar"]["home"]:
                raise SettingsRevisionConflict("数据目录已更改，请刷新设置。")
            if not home:
                raise SettingsValidationError("请先保存数据目录。")
        result = SnapshotUpdateService(home=home, quiet=True).update_once()
        return {"outcome": result.outcome, "directory": self._jobradar_status(home)}

    def save_jobradar(self, request: JobRadarSave) -> dict[str, Any]:
        home = (request.home or "").strip()
        with self._lock:
            with settings_file_lock(self._store_path):
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                runtime = self._runtime_values()
                if home:
                    directory = self._jobradar_status(home)
                    if not (directory["exists"] and directory["is_dir"] and directory["readable"]):
                        raise SettingsValidationError("Job Radar 本地数据目录不存在或不可读，请先在服务器本机准备该目录。")
                values = {**runtime["jobradar"], **request.model_dump(exclude={"expected_revision"}, exclude_none=True)}
                values["home"] = home
                if values["auto_update"] and not home:
                    raise SettingsValidationError("开启自动更新前，请填写数据目录。")
                self._write_values(payload, "jobradar", values)
            try:
                self._settings.jobradar_home = home
                self._settings.jobradar_auto_update = values["auto_update"]
                self._settings.jobradar_update_hour = values["hour"]
                self._settings.jobradar_update_minute = values["minute"]
                self._sync_jobradar_schedule()
                self._apply_failures.discard("jobradar")
            except Exception as exc:
                self._apply_failures.add("jobradar")
                log.warning("settings jobradar apply failed: %s", type(exc).__name__)
            message = "Job Radar 设置已保存。" if "jobradar" not in self._apply_failures else "更新计划启动失败，请重启后端。"
            return self._save_response("jobradar", message)

    def index_knowledge(self, request: KnowledgeIndexRequest) -> dict[str, Any]:
        if request.consented is not True:
            raise SettingsValidationError("请确认将知识库资料发送到 Embedding 服务。")
        if not self._index_lock.acquire(blocking=False):
            raise SettingsConnectionRejected("知识库正在更新，请稍后刷新。")
        try:
            with self._lock:
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                runtime = self._runtime_values()
                values = runtime["embedding"]
                if values != self._effective_saved(payload, runtime)["embedding"]:
                    raise SettingsRevisionConflict("Embedding 配置已变更，请刷新设置。")
                _validate_embedding_complete(values)
                if not values["api_key"]:
                    raise SettingsValidationError("请先配置 Embedding 服务。")
                values["base_url"] = _validate_base_url(values["base_url"])
                check_length = self._settings.embedding_check_ctx_length

            from model.factory import build_embedding_model, build_http_client
            from rag.vector_store import index_documents, open_store

            folder = ROOT / "data" / "knowledge"
            try:
                if not folder.is_dir() or not any(
                    path.is_file() and path.suffix.lower() in {".txt", ".pdf"} for path in folder.iterdir()
                ):
                    raise SettingsValidationError("请将 TXT 或 PDF 文件放入 data/knowledge 后重试。")
                with build_http_client(30) as client:
                    embedding = build_embedding_model(
                        **values, check_embedding_ctx_length=check_length, http_client=client,
                    )
                    store = open_store("knowledge", embedding, self._chroma_directory)
                    count = index_documents(store, folder)
            except SettingsValidationError:
                raise
            except Exception:
                raise SettingsConnectionRejected("建库失败，请检查资料文本和 Embedding 连接后重试。") from None
            return {"count": count, "vector": self._vector_status(values)}
        finally:
            self._index_lock.release()

    def save_embedding(self, request: EmbeddingSave) -> dict[str, Any]:
        from rag.vector_index import identity_from_values, index_status, seal_legacy_collections

        with self._lock:
            with settings_file_lock(self._store_path):
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                runtime = self._runtime_values()
                values = self._embedding_candidate(payload, runtime, request)
                old_identity = self._embedding_identity(runtime["embedding"])
                new_identity = identity_from_values(values["base_url"], values["model_name"]) if values["api_key"] else None
                old_had_vectors = False
                if old_identity is not None and old_identity.get("fingerprint") != (new_identity or {}).get("fingerprint"):
                    seal_legacy_collections(self._chroma_directory, old_identity)
                    old_status = index_status(self._chroma_directory, old_identity)
                    old_had_vectors = any(
                        int(item.get("vector_count", 0)) > 0
                        for item in old_status.get("collections", {}).values()
                    )
                self._write_values(payload, "embedding", values)
            try:
                self._settings.embedding_base_url = values["base_url"]
                self._settings.embedding_model_name = values["model_name"]
                self._settings.embedding_api_key = SecretStr(values["api_key"])
                self._apply_failures.discard("embedding")
            except Exception as exc:
                self._apply_failures.add("embedding")
                log.warning("settings embedding apply failed: %s", type(exc).__name__)
            self._notify("embedding")
            identity_changed = old_identity is not None and old_identity.get("fingerprint") != (new_identity or {}).get("fingerprint")
            if "embedding" in self._apply_failures:
                message = "Embedding 配置已保存，但运行中 Agent 刷新失败；请重启后端后生效。"
            elif not values["api_key"]:
                message = "Embedding 配置已清空并生效；知识库与长期记忆停用，既有向量与索引保留，未删除。"
            elif identity_changed and old_had_vectors:
                message = "Embedding 已保存。请重建知识库并重新录入偏好，旧索引已保留。"
            elif identity_changed:
                message = "Embedding 配置已保存并生效；后续将使用与当前模型对应的独立索引，旧索引不会被删除。"
            else:
                message = "Embedding 配置已保存并生效，后续新请求使用新配置。"
            return self._save_response("embedding", message)

    def save_memory(self, request: MemorySave) -> dict[str, Any]:
        with self._lock:
            with settings_file_lock(self._store_path):
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                values = {"long_term_memory_enabled": bool(request.long_term_memory_enabled)}
                self._write_values(payload, "memory", values)
            try:
                self._settings.long_term_memory_enabled = values["long_term_memory_enabled"]
                self._apply_failures.discard("memory")
            except Exception as exc:
                self._apply_failures.add("memory")
                log.warning("settings memory apply failed: %s", type(exc).__name__)
            self._notify("memory")
            if "memory" in self._apply_failures:
                message = "长期记忆开关已保存，但运行中服务刷新失败；请重启后端后生效。"
            elif values["long_term_memory_enabled"]:
                message = "长期记忆已启用；后续新请求可使用记忆读写工具（仍需配置 Embedding）。"
            else:
                message = "长期记忆已停用；后续新请求不再读写偏好记忆。已有偏好向量和知识库保留，未删除。"
            return self._save_response("memory", message)

    def save_database(self, request: DatabaseSave) -> dict[str, Any]:
        with self._lock:
            with settings_file_lock(self._store_path):
                payload = self._load_strict()
                self._require_revision(payload, request.expected_revision)
                runtime = self._runtime_values()
                values = self._database_candidate(payload, runtime, request)
                if request.acknowledge_no_migration is not True:
                    raise SettingsValidationError("请先确认：切换或修改数据库不会自动迁移旧数据库中的业务记录。")
                probe = probes.probe_mysql(
                    values["host"],
                    values["port"],
                    values["user"],
                    values["password"],
                    values["database"],
                    check_schema=True,
                )
                if not probe.get("ok"):
                    raise SettingsConnectionRejected(
                        "未保存数据库配置：" + str(probe.get("message", "数据库连接或表结构检查未通过。"))
                    )
                self._write_values(payload, "database", values)
            # 数据库配置必须重启：不修改 self._settings，不替换共享 BusinessServices。
            self._apply_failures.discard("database")
            runtime_after = self._runtime_values()
            pending = values != runtime_after["database"]
            message = (
                "数据库配置已保存为待生效配置；请重启 FastAPI 后端后生效。旧数据库不会被自动迁移、覆盖或删除。"
                if pending
                else "数据库配置已保存，与当前运行配置一致，无需重启。"
            )
            return self._save_response("database", message)

    # ---- 候选连接检测（不保存、不修改正式配置） ---------------------------

    def _candidate_ai(self, candidate: AiCandidate) -> dict[str, Any]:
        with self._lock:
            payload = self._load_strict()
            runtime = self._runtime_values()
            values = self._ai_candidate(payload, runtime, candidate)
            temperature = float(getattr(self._settings, "chat_temperature", 0.3) or 0.3)
        return {**values, "temperature": temperature}

    def test_ai(self, candidate: AiCandidate) -> dict[str, Any]:
        values = self._candidate_ai(candidate)
        result = probes.probe_chat(values["base_url"], values["api_key"], values["model_name"], values["temperature"])
        details = dict(result.get("details") or {})
        if result.get("ok"):
            with self._lock:
                if details.get("text_generation_verified"):
                    self._verifications[_ai_fingerprint(values["base_url"], values["model_name"])] = {
                        "text_generation": True,
                        "verified_at": utc_now_iso(),
                    }
        return {
            "ok": bool(result.get("ok")),
            "message": str(result.get("message", "")),
            "target": values["base_url"],
            "details": details,
        }

    def list_ai_models(self, candidate: AiCandidate) -> dict[str, Any]:
        values = self._candidate_ai(candidate)
        result = probes.probe_models(values["base_url"], values["api_key"])
        return {
            "ok": bool(result.get("ok")),
            "message": str(result.get("message", "")),
            "target": values["base_url"],
            "models": list(result.get("models") or []),
        }

    def _candidate_embedding(self, candidate: EmbeddingCandidate) -> dict[str, Any]:
        with self._lock:
            payload = self._load_strict()
            runtime = self._runtime_values()
            values = self._embedding_candidate(payload, runtime, candidate)
            if not (values["base_url"] and values["model_name"] and values["api_key"]):
                raise SettingsValidationError("请先完整填写 Embedding Base URL、API Key 与模型名称。")
        return values

    def test_embedding(self, candidate: EmbeddingCandidate) -> dict[str, Any]:
        values = self._candidate_embedding(candidate)
        result = probes.probe_embedding(values["base_url"], values["api_key"], values["model_name"])
        return {
            "ok": bool(result.get("ok")),
            "message": str(result.get("message", "")),
            "target": values["base_url"],
            "details": dict(result.get("details") or {}),
        }

    def _candidate_mail(self, candidate: MailCandidate) -> dict[str, Any]:
        with self._lock:
            payload = self._load_strict()
            runtime = self._runtime_values()
            values, _ = self._mail_candidate(payload, runtime, candidate)
        return values

    def test_mail(self, candidate: MailCandidate) -> dict[str, Any]:
        values = self._candidate_mail(candidate)
        result = probes.probe_imap(
            values["host"], values["port"], values["username"], values["password"], values["mailbox"]
        )
        return {
            "ok": bool(result.get("ok")),
            "message": str(result.get("message", "")),
            "target": f"{values["host"]}:{values["port"]} · {values["mailbox"]}",
            "details": dict(result.get("details") or {}),
        }

    def test_offerdao(self, candidate: OfferDaoCandidate) -> dict[str, Any]:
        with self._lock:
            payload = self._load_strict()
            runtime = self._runtime_values()
            values = self._offerdao_candidate(payload, runtime, candidate)
        api_key = str(values.get("api_key", ""))
        if not api_key:
            return {
                "ok": False,
                "message": "OfferDao 尚未配置 API Key；没有发送请求。",
                "target": "https://offerdao.ai",
                "details": {},
            }
        result = probes.probe_offerdao(api_key)
        return {
            "ok": bool(result.get("ok")),
            "message": str(result.get("message", "")),
            "target": "https://offerdao.ai",
            "details": dict(result.get("details") or {}),
        }

    def test_jobradar(self, candidate: JobRadarCandidate) -> dict[str, Any]:
        directory = self._jobradar_status((candidate.home or "").strip())
        if not directory["home"]:
            return {
                "ok": False,
                "message": "请先填写 Job Radar 本地数据目录。",
                "target": "",
                "details": directory,
            }
        directory_ok = bool(directory["exists"] and directory["is_dir"] and directory["readable"])
        snapshot = directory.get("snapshot") or {}
        if not directory_ok:
            message = "目录不存在、不是目录或当前不可读（需在运行后端的服务器本机准备）。"
        elif snapshot.get("available"):
            message = f"目录可用；活动快照可读，数据截至 {snapshot.get("data_as_of") or "未知时间"}。"
        else:
            message = "未找到可读快照，请点击“立即更新”。"
        return {
            "ok": directory_ok,
            "message": message,
            "target": str(directory.get("resolved_path") or directory["home"]),
            "details": directory,
        }

    def _candidate_database(self, candidate: DatabaseCandidate) -> dict[str, Any]:
        with self._lock:
            payload = self._load_strict()
            runtime = self._runtime_values()
            values = self._database_candidate(payload, runtime, candidate)
        return values

    def _database_probe_result(self, values: dict[str, Any], *, check_schema: bool) -> dict[str, Any]:
        result = probes.probe_mysql(
            values["host"], values["port"], values["user"], values["password"], values["database"],
            check_schema=check_schema,
        )
        return {
            "ok": bool(result.get("ok")),
            "message": str(result.get("message", "")),
            "target": f"{values["host"]}:{values["port"]}/{values["database"]}",
            "details": dict(result.get("details") or {}),
        }

    def test_database(self, candidate: DatabaseCandidate) -> dict[str, Any]:
        return self._database_probe_result(self._candidate_database(candidate), check_schema=False)

    def check_database_schema(self, candidate: DatabaseCandidate) -> dict[str, Any]:
        return self._database_probe_result(self._candidate_database(candidate), check_schema=True)


__all__ = ["SettingsService", "GROUPS", "CHROMA_DIRECTORY"]
