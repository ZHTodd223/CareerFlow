"""离线测试环境隔离：必须在导入任何应用模块之前执行。

目的：
- 强制全部运行数据路径（设置、助手、简历、可信岗位、检查点、邮件库）指向隔离临时目录；
- 遮蔽本机环境变量与 ``.env`` 中的真实密钥/邮箱/外部服务配置，离线测试不发起真实调用；
- 默认强制 ``memory`` 仓储，避免误用正式 MySQL 业务库；隔离运行目录位于项目工作区下，
  不读写默认 ``.runtime`` 运行库，也不写入 C 盘临时目录。
"""
from __future__ import annotations

import atexit
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_TEST_RUNTIME_ROOT = ROOT / ".test-runtime"


def _cleanup(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def ensure_test_environment() -> Path:
    """设置隔离环境变量并返回本次测试运行目录；重复调用幂等。"""
    existing = os.environ.get("CAREERFLOW_TEST_RUNTIME_DIR", "").strip()
    if existing:
        runtime = Path(existing)
        runtime.mkdir(parents=True, exist_ok=True)
        return runtime
    runtime = _TEST_RUNTIME_ROOT / f"run-{os.getpid()}"
    runtime.mkdir(parents=True, exist_ok=True)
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
    # MySQL 集成测试需显式 opt-in；离线默认库名也不指向正式业务库。
    mysql_database = os.environ.get("CAREERFLOW_MYSQL_DATABASE", "").strip()
    if not mysql_database:
        os.environ["CAREERFLOW_MYSQL_DATABASE"] = "careerflow_test"
    os.environ["CAREERFLOW_TEST_RUNTIME_DIR"] = str(runtime)
    atexit.register(_cleanup, runtime)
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


ensure_test_environment()

# 测试夹具临时目录统一放在隔离运行目录内，不读写默认 .runtime。
TEST_TMP_ROOT = Path(os.environ["CAREERFLOW_TEST_RUNTIME_DIR"]) / "tmp"

__all__ = [
    "ROOT",
    "TEST_TMP_ROOT",
    "ensure_test_environment",
    "mark_submitted_for_test",
]
