"""离线测试环境隔离：必须在导入任何应用模块之前执行。

目的：
- 强制全部运行数据路径（设置、助手、简历、可信岗位、检查点、邮件库）指向隔离临时目录；
- 遮蔽本机环境变量与 ``.env`` 中的真实密钥/邮箱/外部服务配置，离线测试不发起真实调用；
- 默认强制 ``memory`` 仓储，避免误用正式 MySQL 业务库；隔离运行目录位于项目工作区下，
  不读写默认 ``.runtime`` 运行库，也不写入 C 盘临时目录。
- 继承既有 ``CAREERFLOW_TEST_RUNTIME_DIR``（如测试子进程）时仍校验目录安全并强制覆盖
  隔离配置；子进程不清理父进程拥有的运行目录。
"""
from __future__ import annotations

import atexit
import os
import re
import secrets
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_TEST_RUNTIME_ROOT = ROOT / ".test-runtime"
_MYSQL_DATABASE_ENV = "CAREERFLOW_MYSQL_DATABASE"
_MYSQL_DATABASE_AUTO_ENV = "CAREERFLOW_TEST_MYSQL_DATABASE_AUTO"
_RUNTIME_ENV = "CAREERFLOW_TEST_RUNTIME_DIR"

_configured_runtime: Path | None = None


def _cleanup(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _resolve_owned_runtime_dir(raw: str) -> Path:
    """校验预设运行目录必须位于工作区 .test-runtime 下的独立子目录。"""
    if not raw or "\x00" in raw:
        raise RuntimeError("测试运行目录不安全：路径为空或包含非法字符。")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise RuntimeError("测试运行目录不安全：CAREERFLOW_TEST_RUNTIME_DIR 必须是绝对路径。")
    if _TEST_RUNTIME_ROOT.is_symlink():
        raise RuntimeError("测试运行目录不安全：.test-runtime 不能是符号链接。")
    root = _TEST_RUNTIME_ROOT.resolve()
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise RuntimeError("测试运行目录不安全：路径无法解析。") from exc
    if resolved == root or root not in resolved.parents:
        raise RuntimeError(
            "测试运行目录不安全：CAREERFLOW_TEST_RUNTIME_DIR 必须位于项目 .test-runtime 的独立子目录内。"
        )
    if os.name == "nt":
        if resolved.drive.lower() != ROOT.drive.lower() or resolved.drive.lower() == "c:":
            raise RuntimeError("测试运行目录不安全：禁止使用 C 盘或跨盘符目录。")
    current = root
    for part in resolved.relative_to(root).parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError("测试运行目录不安全：路径不能包含符号链接。")
    if resolved.exists() and not resolved.is_dir():
        raise RuntimeError("测试运行目录不安全：路径已存在但不是目录。")
    return resolved


def _formal_mysql_database_names() -> set[str]:
    """正式业务库名称：来自 .env 与持久化设置（若存在），始终包含默认正式库名。"""
    names: set[str] = {"careerflow"}
    env_path = ROOT / ".env"
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() == _MYSQL_DATABASE_ENV:
            cleaned = value.strip().strip("\"'")
            if cleaned:
                names.add(cleaned)
    settings_path = os.environ.get("CAREERFLOW_SETTINGS_FILE", "").strip()
    if settings_path:
        try:
            import json

            payload = json.loads(Path(settings_path).read_text(encoding="utf-8"))
            database_value = payload.get("values", {}).get("database", {}).get("database")
            if isinstance(database_value, str) and database_value.strip():
                names.add(database_value.strip())
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    return names


def require_mysql_test_database(config_or_database: object) -> str:
    """所有 MySQL 集成测试入口统一校验：必须显式指向独立 *_test 测试库。

    不能仅依赖默认测试库名称：必须显式设置 CAREERFLOW_MYSQL_DATABASE、
    数据库名以 _test 结尾且不等于任何正式业务库名称。
    """
    if os.environ.get("RUN_MYSQL_TESTS") != "1":
        raise RuntimeError("MySQL 集成测试必须显式设置 RUN_MYSQL_TESTS=1。")
    if os.environ.get(_MYSQL_DATABASE_AUTO_ENV) == "1":
        raise RuntimeError(
            "拒绝使用默认测试库名称运行 MySQL 集成测试：必须显式设置 CAREERFLOW_MYSQL_DATABASE 指向独立 *_test 测试库。"
        )
    configured = os.environ.get(_MYSQL_DATABASE_ENV, "").strip()
    database = getattr(config_or_database, "database", config_or_database)
    database = str(database or "").strip()
    if not configured or not database:
        raise RuntimeError("MySQL 集成测试拒绝运行：缺少显式 CAREERFLOW_MYSQL_DATABASE 配置。")
    if database != configured:
        raise RuntimeError("MySQL 集成测试拒绝运行：连接配置与显式测试库环境变量不一致。")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", database):
        raise RuntimeError("MySQL 集成测试拒绝运行：测试库名称不合法。")
    if not database.endswith("_test") or database in {"_test", "test"} or len(database) <= 5:
        raise RuntimeError("MySQL 集成测试拒绝运行：数据库名必须以 _test 结尾。")
    if database in _formal_mysql_database_names():
        raise RuntimeError("MySQL 集成测试拒绝运行：目标数据库是正式业务库，禁止连接。")
    return database


def ensure_test_environment() -> Path:
    """设置隔离环境变量并返回本次测试运行目录；重复调用幂等。"""
    global _configured_runtime
    if _configured_runtime is not None:
        return _configured_runtime

    existing = os.environ.get(_RUNTIME_ENV, "").strip()
    if existing:
        runtime = _resolve_owned_runtime_dir(existing)
        runtime.mkdir(parents=True, exist_ok=True)
        inherited = True
    else:
        runtime = _TEST_RUNTIME_ROOT / f"run-{os.getpid()}-{secrets.token_hex(4)}"
        runtime = _resolve_owned_runtime_dir(str(runtime))
        runtime.mkdir(parents=True, exist_ok=True)
        inherited = False

    forced = {
        "CAREERFLOW_STORAGE_BACKEND": "memory",
        "CAREERFLOW_SETTINGS_FILE": str(runtime / "settings.json"),
        "CAREERFLOW_ASSISTANT_DB": str(runtime / "assistant.db"),
        "CAREERFLOW_RESUME_DB": str(runtime / "resume.db"),
        "CAREERFLOW_TRUSTED_JOBS_FILE": str(runtime / "trusted_jobs.json"),
        "CAREERFLOW_WORKFLOW_CHECKPOINT_FILE": str(
            runtime / "workflows" / "checkpoint.db"
        ),
        "MAIL_DB_PATH": str(runtime / "mail.db"),
        # 不读取或复用本机 .env 中的真实模型/邮箱/外部服务配置。
        "CHAT_API_KEY": "",
        "CHAT_BASE_URL": "",
        "CHAT_MODEL_NAME": "",
        "EMBEDDING_API_KEY": "",
        "EMBEDDING_BASE_URL": "",
        "EMBEDDING_MODEL_NAME": "",
        "OFFERDAO_API_KEY": "",
        "JOBRADAR_HOME": "",
        "MAIL_IMAP_HOST": "",
        "MAIL_USERNAME": "",
        "MAIL_PASSWORD": "",
        "CAREERFLOW_HOST_TOKEN": "",
    }
    for key, value in forced.items():
        os.environ[key] = value
    # MySQL 集成测试需显式 opt-in 且显式指定测试库；离线默认值也标记为自动值，
    # 确保测试入口不会误把默认测试库名称当成显式隔离数据库。
    # 未显式开启 MySQL 集成测试时，强制遮蔽预设的正式库名称。
    mysql_database = os.environ.get(_MYSQL_DATABASE_ENV, "").strip()
    if os.environ.get("RUN_MYSQL_TESTS") == "1":
        if not mysql_database:
            os.environ[_MYSQL_DATABASE_ENV] = "careerflow_test"
            os.environ[_MYSQL_DATABASE_AUTO_ENV] = "1"
        else:
            os.environ.pop(_MYSQL_DATABASE_AUTO_ENV, None)
    else:
        os.environ[_MYSQL_DATABASE_ENV] = "careerflow_test"
        os.environ[_MYSQL_DATABASE_AUTO_ENV] = "1"
    os.environ[_RUNTIME_ENV] = str(runtime)
    if not inherited:
        os.environ["CAREERFLOW_TEST_RUNTIME_OWNER_PID"] = str(os.getpid())
        atexit.register(_cleanup, runtime)
    _configured_runtime = runtime
    return runtime


ensure_test_environment()


def mark_submitted_for_test(
    services,
    application_id: str,
    *,
    reason: str = "测试前置：模拟审批事务写入 submitted",
    occurred_at=None,
):
    """测试前置：直接经仓储写入 submitted，等价于正式审批执行事务写入的状态。

    普通业务 transition/submit 已禁止进入 submitted；测试需要已投递前置数据时
    只能走审批事务等价的仓储写入，不能借此绕过生产入口。
    """
    from datetime import datetime, timezone

    from career.db.models import ApplicationStatus

    repository = getattr(services, "application_repository", None)
    if repository is None:
        applications = getattr(services, "applications", services)
        repository = applications._repository
    return repository.update_status(
        application_id,
        ApplicationStatus.SUBMITTED,
        reason=reason,
        occurred_at=occurred_at or datetime.now(timezone.utc),
    )


# 测试夹具临时目录统一放在隔离运行目录内，不读写默认 .runtime。
TEST_TMP_ROOT = Path(os.environ["CAREERFLOW_TEST_RUNTIME_DIR"]) / "tmp"

__all__ = [
    "ROOT",
    "TEST_TMP_ROOT",
    "ensure_test_environment",
    "mark_submitted_for_test",
    "require_mysql_test_database",
]
