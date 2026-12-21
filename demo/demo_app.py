"""P6-A 合成演示专用 Streamlit 入口：在独立库里运行，屏蔽真实 IMAP/嵌入/岗位配置。

使用方式（先在同一终端设置 CAREERFLOW_MYSQL_* 并完成 init）：
    uv run streamlit run demo/demo_app.py --server.address 127.0.0.1 --server.port 8531

本文件只是演示启动包装：
- MySQL 数据库必须是有演示标记的库，并已由 python -m career.demo_seed init 初始化；
- 工作目录切到 .runtime/demo/<database>/run，SQLite 检查点只落在演示运行目录；
- 真实 IMAP、EMBEDDING、JOBRADAR_HOME、OFFERDAO_API_KEY 在导入项目 config 之前清空，
  演示不碰真实邮箱、向量库或真实岗位源；CHAT_* 仍沿用本机 .env，用于合成简历的模型提取；
- 对话历史改写到演示运行目录的 turns.jsonl，不复用也不修改真实用户的聊天历史。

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
DEMO_SEED_VERSION = "p6a-demo-v1"
_DEMO_DB_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _fail(message: str) -> None:
    raise SystemExit("演示启动已取消：" + message)


def _bootstrap() -> Path:
    database = os.environ.get("CAREERFLOW_MYSQL_DATABASE", "").strip()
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
    if (
        marker_data.get("database") != database
        or marker_data.get("seed_version") != DEMO_SEED_VERSION
        or marker_data.get("synthetic") is not True
    ):
        _fail("演示初始化标记与当前启动不匹配；请确认演示库名，或重新运行 init。")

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
    # 不触碰真实 .runtime/chroma；演示关闭向量能力，CHAT_* 仍可用于合成简历的模型提取。
    os.environ["EMBEDDING_API_KEY"] = ""
    os.environ["EMBEDDING_BASE_URL"] = ""
    os.environ["EMBEDDING_MODEL_NAME"] = ""
    # 演示不依赖真实岗位快照或 OfferDao Key，避免演示数据看起来像真实招聘结果。
    os.environ["JOBRADAR_HOME"] = ""
    os.environ["OFFERDAO_API_KEY"] = ""

    run_dir = runtime_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    os.chdir(run_dir)
    return runtime_dir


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
    _isolate_conversation(runtime_dir)
    runpy.run_path(str(ROOT / "app.py"), run_name="__main__")


main()
