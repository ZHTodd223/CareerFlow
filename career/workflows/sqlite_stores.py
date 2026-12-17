"""演示用的 SQLite 业务仓储：任务、投递记录与模拟回执。

**这是演示实现，不是正式业务仓储。** A2 的 MySQL ``ApplicationRepository`` 尚未
合并，但"跨进程恢复"必须有真实的业务事实可读 —— 只持久化 LangGraph 检查点只能
记住"图走到哪一步"，记不住"任务和材料版本现在是什么"。因此这里提供一份最小的
SQLite 实现，复用已有的三个协议：

- ``ApprovalTaskSource`` → ``SqliteApprovalTaskSource``
- ``ApplicationStore``   → ``SqliteApplicationStore``
- ``ReceiptStore``       → ``SqliteReceiptStore``

纪律：

- **与检查点完全分离**：独立数据库文件、独立连接、独立事务。不共享连接，
  也不把两者的提交当作一个事务。
- **参数化 SQL**：所有值走 ``?`` 占位符，不拼接字符串。
- **回执唯一约束**：``task_id`` 是主键，重复保存返回原记录，**不覆盖首次提交时间**。
- **不在正式环境静默使用**：``career/workflows/__init__.py`` 不导出本模块，
  演示入口会打印醒目提示。
"""
import sqlite3
from datetime import datetime
from pathlib import Path

from career.workflows.state import ApplicationState, ApprovalTask, SimulatedReceipt

DEFAULT_STORE_PATH = Path(".runtime") / "workflows" / "demo" / "business.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_tasks (
    task_id          TEXT PRIMARY KEY,
    application_id   TEXT NOT NULL,
    material_version INTEGER NOT NULL,
    action           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    application_id   TEXT PRIMARY KEY,
    status           TEXT NOT NULL,
    material_version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS simulated_receipts (
    task_id          TEXT PRIMARY KEY,
    application_id   TEXT NOT NULL,
    material_version INTEGER NOT NULL,
    channel          TEXT NOT NULL,
    submitted_at     TEXT NOT NULL,
    message          TEXT NOT NULL
);
"""


def connect(path: str | Path = DEFAULT_STORE_PATH) -> sqlite3.Connection:
    """打开业务库连接并建表。

    与检查点库用同一个函数形态但**不同的文件**，让"两个库、两个事务"在代码上
    看得见。建表用 ``IF NOT EXISTS``，重复调用安全。
    """
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path), check_same_thread=False)
    connection.executescript(SCHEMA)
    connection.commit()
    return connection


class SqliteApprovalTaskSource:
    """任务来源的 SQLite 实现。"""

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def add(self, task: ApprovalTask) -> ApprovalTask:
        """写入任务。同一 ``task_id`` 再次写入时更新（供演示改材料版本）。"""
        with self._connection:
            self._connection.execute(
                "INSERT INTO approval_tasks "
                "(task_id, application_id, material_version, action) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(task_id) DO UPDATE SET "
                "application_id = excluded.application_id, "
                "material_version = excluded.material_version, "
                "action = excluded.action",
                (
                    task.task_id,
                    task.application_id,
                    task.material_version,
                    task.action,
                ),
            )
        return task

    def get_task(self, task_id: str) -> ApprovalTask | None:
        row = self._connection.execute(
            "SELECT task_id, application_id, material_version, action "
            "FROM approval_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            return None
        return ApprovalTask(
            task_id=row[0],
            application_id=row[1],
            material_version=row[2],
            action=row[3],
        )

    def remove(self, task_id: str) -> None:
        with self._connection:
            self._connection.execute(
                "DELETE FROM approval_tasks WHERE task_id = ?", (task_id,)
            )


class SqliteApplicationStore:
    """投递记录读取端的 SQLite 实现。"""

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def add(self, application: ApplicationState) -> ApplicationState:
        with self._connection:
            self._connection.execute(
                "INSERT INTO applications "
                "(application_id, status, material_version) VALUES (?, ?, ?) "
                "ON CONFLICT(application_id) DO UPDATE SET "
                "status = excluded.status, "
                "material_version = excluded.material_version",
                (
                    application.application_id,
                    application.status,
                    application.material_version,
                ),
            )
        return application

    def get(self, application_id: str) -> ApplicationState | None:
        row = self._connection.execute(
            "SELECT application_id, status, material_version "
            "FROM applications WHERE application_id = ?",
            (application_id,),
        ).fetchone()
        if row is None:
            return None
        return ApplicationState(
            application_id=row[0], status=row[1], material_version=row[2]
        )

    def update(self, application: ApplicationState) -> None:
        self.add(application)


class SqliteReceiptStore:
    """模拟回执的 SQLite 实现。

    ``task_id`` 是主键，``save`` 用 ``INSERT ... ON CONFLICT DO NOTHING``：
    **已存在就什么都不做**，然后读回原记录返回。这样重复保存不会覆盖首次提交
    时间，对应真实实现里"唯一键冲突就返回既有记录"的做法。

    **这不是并发事务级幂等。** 两个进程同时进入时，SQLite 的写锁会让其中一个
    等待或失败，但本类没有重试逻辑，也没有和检查点事务对齐。真实实现需要
    "唯一动作键 + 数据库唯一约束 + 显式事务"，属 L4-C。
    """

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def save(self, receipt: SimulatedReceipt) -> SimulatedReceipt:
        with self._connection:
            self._connection.execute(
                "INSERT INTO simulated_receipts "
                "(task_id, application_id, material_version, channel, "
                " submitted_at, message) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(task_id) DO NOTHING",
                (
                    receipt.task_id,
                    receipt.application_id,
                    receipt.material_version,
                    receipt.channel,
                    receipt.submitted_at.isoformat(),
                    receipt.message,
                ),
            )
        existing = self.get(receipt.task_id)
        if existing is None:
            # 理论上不可达：插入成功就一定读得到。真发生说明库被外部改坏了。
            raise RuntimeError(
                f"回执 {receipt.task_id} 写入后读不回来，数据库状态异常。"
            )
        return existing

    def get(self, task_id: str) -> SimulatedReceipt | None:
        row = self._connection.execute(
            "SELECT task_id, application_id, material_version, channel, "
            "submitted_at, message FROM simulated_receipts WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            return None
        return SimulatedReceipt(
            task_id=row[0],
            application_id=row[1],
            material_version=row[2],
            channel=row[3],
            submitted_at=datetime.fromisoformat(row[4]),
            message=row[5],
        )

    def count(self) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) FROM simulated_receipts"
        ).fetchone()
        return int(row[0])
