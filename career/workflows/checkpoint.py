"""审批工作流的检查点配置。

本模块只解决一件事：**把 LangGraph 的检查点放在哪里、连接怎么开怎么关**。
不实现序列化、不做数据库迁移、不包装成通用工作流引擎 —— 那些都由
``langgraph-checkpoint-sqlite`` 自己负责。

两种检查点：

| 用途 | 实现 | 位置 |
|---|---|---|
| 单测与简单演示 | ``InMemorySaver`` | 进程内存，退出即丢 |
| 跨进程恢复 | ``SqliteSaver`` | ``.runtime/workflows/checkpoint.db``（已 gitignore） |

**检查点不是业务数据。** 它保存的是"图执行到哪一步、下一步该进哪个节点、中断载荷
是什么"，不是任务、投递记录或回执。业务事实在 ``sqlite_stores`` 里，两者是独立的
数据库连接、独立的事务。这一点在 ``docs/ARCHITECTURE.md`` 有专门说明。
"""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver

# 检查点文件默认位置。``.runtime/`` 已在 .gitignore 里，不会误提交。
# 这是**正式任务**用的路径；演示用 ``demo/`` 子目录，见 ``DEMO_CHECKPOINT_PATH``。
DEFAULT_CHECKPOINT_PATH = Path(".runtime") / "workflows" / "checkpoint.db"

# 演示专用检查点。与正式任务分开，``cli reset`` 只清理这一个目录。
DEMO_CHECKPOINT_PATH = Path(".runtime") / "workflows" / "demo" / "checkpoint.db"


def default_checkpoint_path() -> Path:
    """解析检查点路径；CAREERFLOW_WORKFLOW_CHECKPOINT_FILE 可覆盖默认位置。"""
    raw = os.environ.get("CAREERFLOW_WORKFLOW_CHECKPOINT_FILE", "").strip()
    if not raw:
        try:
            from config import settings

            raw = str(getattr(settings, "careerflow_workflow_checkpoint_file", "") or "").strip()
        except Exception:
            raw = ""
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            from config import ROOT

            path = ROOT / path
        return path
    return DEFAULT_CHECKPOINT_PATH


def memory_checkpointer():
    """进程内检查点，用于离线测试与不需要跨进程的演示。

    每次调用都返回**新的**实例：多个 ``ApprovalWorkflow`` 共用同一个
    ``InMemorySaver`` 会让不同工作流的线程互相可见，测试里很难排查。
    """
    return InMemorySaver()


@contextmanager
def sqlite_checkpointer(path: str | Path | None = None):
    """打开一个 SQLite 检查点，退出时关闭连接。

    ``SqliteSaver`` 需要一个 ``sqlite3.Connection``，而连接的关闭必须由调用方负责
    —— 忘了关会留下未提交的 WAL 和文件句柄。因此这里用上下文管理器把
    "建目录 → 开连接 → 建表 → 交出 saver → 关闭" 收在一处。

    ``check_same_thread=False``：Streamlit 与部分测试会在不同线程里触发图执行。
    本阶段只要求单进程串行使用，这个参数只是避免"换个线程就报错"，
    **不是并发安全的保证**。

    用法::

        with sqlite_checkpointer() as saver:
            workflow = ApprovalWorkflow(stores, checkpointer=saver)
            ...
        # 离开 with 时连接已关闭
    """
    db_path = Path(path) if path is not None else default_checkpoint_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(str(db_path), check_same_thread=False)
    try:
        saver = SqliteSaver(connection)
        # 建表是幂等的：已存在就跳过，不构成"迁移框架"。
        saver.setup()
        yield saver
    finally:
        connection.close()
