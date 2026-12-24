"""P6-A 合成演示专用 Streamlit 入口：在独立库里运行，隔离真实 IMAP/嵌入，启动时预载合成岗位。

使用方式（先在同一终端设置 CAREERFLOW_MYSQL_* 并完成 init）：
    uv run streamlit run demo/demo_app.py --server.address 127.0.0.1 --server.port 8531

本文件只是演示启动包装：
- 启动前除了要求演示库名/本地 seed.json，还只读查询目标 MySQL 数据库的 p6a_demo_seed_meta，
  校验 owner、status=complete、seed_version（以及 synthetic=1）；校验失败拒绝启动，
  不创建、不修改任何业务数据；
- 工作目录切到 .runtime/demo/<database>/run，SQLite 检查点只落在演示运行目录；
- 真实 IMAP 与 EMBEDDING 配置在导入项目 config 之前清空；OfferDao 与 JobRadar 按本机
  .env/进程环境照常启用（若已配置），结果来源明确标为真实来源，不是合成岗位；
- 对话历史改写到演示运行目录的 turns.jsonl，不复用也不修改真实用户的聊天历史；
- 每个新演示会话会把 5 条明确标记合成的已确认手动岗位写入 manual_job_store；与「导入岗位」
  页使用同一数据模型（manual source / ConfirmedImportJob / JobDraft），不调用模型、不写数据库。

注意：这里先设置环境变量，再导入任何会加载 config.settings 的项目模块；否则 pydantic
Settings 已在导入时固化 .env 的真实配置，清空环境变量也不会生效。
"""
from pathlib import Path
import json
import os
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
_DEMO_DB_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _fail(message: str) -> None:
    raise SystemExit("演示启动已取消：" + message)


def _check_database_name(database: str) -> str:
    lowered = database.lower()
    if (
        not database
        or not _DEMO_DB_RE.fullmatch(database)
        or not (lowered.startswith("demo_") or lowered.endswith("_demo"))
    ):
        _fail(
            "请先把 CAREERFLOW_MYSQL_DATABASE 设为经 init 初始化的演示库名"
            "（demo_ 开头或 _demo 结尾，例如 careerflow_demo）。"
        )
    return database


def _bootstrap() -> Path:
    database = _check_database_name(os.environ.get("CAREERFLOW_MYSQL_DATABASE", "").strip())
    home = (ROOT / ".runtime" / "demo").resolve()
    runtime_dir = (home / database).resolve()
    if runtime_dir.parent != home or runtime_dir.name != database:
        _fail("演示运行目录超出 .runtime/demo 允许范围。")
    marker = runtime_dir / "seed.json"
    mail_db = runtime_dir / "mail.db"
    if not marker.is_file() or not mail_db.is_file():
        _fail(
            "找不到演示初始化标记或邮件库：" + str(runtime_dir)
            + "；请先运行 uv run python -m career.demo_seed init。"
        )
    try:
        marker_data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _fail("演示初始化标记无法读取；请重新运行 init（必要时加 --reset-demo）。")
    if marker_data.get("database") != database or marker_data.get("synthetic") is not True:
        _fail("本地演示初始化标记与当前启动不匹配；请确认演示库名，或重新运行 init。")

    run_dir = runtime_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)

    # 必须在导入 config.settings 之前完成以下隔离；否则 .env 的真实配置已经被加载。
    os.environ["CAREERFLOW_STORAGE_BACKEND"] = "mysql"
    os.environ["CAREERFLOW_MYSQL_DATABASE"] = database
    # 真实 IMAP 配置来自 .env；演示里一律清空，只读本地合成邮件，不连接真实邮箱。
    os.environ["MAIL_IMAP_HOST"] = ""
    os.environ["MAIL_USERNAME"] = ""
    os.environ["MAIL_PASSWORD"] = ""
    os.environ["MAIL_DB_PATH"] = str(mail_db)
    os.environ["MAIL_ACCOUNT_ID"] = "primary"
    os.environ["MAIL_MAILBOX"] = "INBOX"
    # 助手、简历、可信岗位、设置文件与工作流检查点全部落在独立演示目录；
    # 避免读取正式 .runtime 的用户数据，也防止持久化设置覆盖演示隔离配置。
    os.environ["CAREERFLOW_ASSISTANT_DB"] = str(run_dir / "assistant.db")
    os.environ["CAREERFLOW_RESUME_DB"] = str(run_dir / "resume.db")
    os.environ["CAREERFLOW_TRUSTED_JOBS_FILE"] = str(run_dir / "trusted_jobs.json")
    os.environ["CAREERFLOW_SETTINGS_FILE"] = str(run_dir / "settings.json")
    os.environ["CAREERFLOW_WORKFLOW_CHECKPOINT_FILE"] = str(
        run_dir / "workflows" / "checkpoint.db"
    )
    # 不触碰真实 .runtime/chroma；演示关闭向量能力，CHAT_* 仍可用于合成简历的模型提取。
    # OFFERDAO_API_KEY 与 JOBRADAR_HOME 不再清空：申请人明确要求演示也启用两种岗位搜索来源。
    os.environ["EMBEDDING_API_KEY"] = ""
    os.environ["EMBEDDING_BASE_URL"] = ""
    os.environ["EMBEDDING_MODEL_NAME"] = ""

    # 这里开始才导入会读取/固化 config.settings 的项目模块。
    from config import settings
    from career.db.session import MySQLConfig
    from career.demo_seed import DEMO_SEED_VERSION, verify_demo_database_meta

    if marker_data.get("seed_version") != DEMO_SEED_VERSION:
        _fail("本地演示初始化标记版本与当前启动器不匹配；请重新运行 init。")
    password = settings.careerflow_mysql_password
    if hasattr(password, "get_secret_value"):
        password = password.get_secret_value()
    config = MySQLConfig(
        host=settings.careerflow_mysql_host,
        port=settings.careerflow_mysql_port,
        user=settings.careerflow_mysql_user,
        password=str(password),
        database=database,
    )
    try:
        # 不只依赖库名与本地 seed.json：实际读取目标数据库的 p6a_demo_seed_meta。
        # verify_demo_database_meta 仅执行 SELECT，不写库、不建表。
        verify_demo_database_meta(config)
    except Exception as exc:
        _fail("目标 MySQL 演示库归属/初始化状态/版本校验失败，未启动：" + str(exc))

    os.chdir(run_dir)
    return runtime_dir


def _seed_demo_manual_jobs() -> None:
    """新会话预载 5 条合成手动岗位；若本会话已有 manual_job_store（含用户删除后的空库）不覆盖。"""
    import streamlit as st

    if "manual_job_store" in st.session_state:
        return
    from career.demo_jobs import build_demo_jobs
    from career.jobs.manual_job_models import ManualJobStore

    st.session_state["manual_job_store"] = ManualJobStore(build_demo_jobs())


def _isolate_conversation(runtime_dir: Path) -> None:
    """app.py 的 Conversation() 默认写项目根 .runtime/turns.jsonl；演示改到独立运行目录。"""
    import memory.conversation as conversation_module

    if getattr(conversation_module, "_p6a_demo_wrapped", False):
        return
    base = conversation_module.Conversation

    class DemoConversation(base):
        def __init__(self, path=None):
            super().__init__(Path(path) if path is not None else runtime_dir / "turns.jsonl")

    conversation_module.Conversation = DemoConversation
    conversation_module._p6a_demo_wrapped = True


def main() -> None:
    runtime_dir = _bootstrap()
    _seed_demo_manual_jobs()
    _isolate_conversation(runtime_dir)
    runpy.run_path(str(ROOT / "app.py"), run_name="__main__")


if __name__ == "__main__":
    main()
