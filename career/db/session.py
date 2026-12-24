"""MySQL 连接配置与事务边界。每笔事务独占连接，仅复用已成功提交的连接。"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from queue import Empty, Full, LifoQueue
from threading import Lock
from typing import Iterator, Mapping
from weakref import WeakValueDictionary, finalize

import pymysql

from career.db.errors import RepositoryError, RepositoryUnavailableError


@dataclass(frozen=True)
class MySQLConfig:
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = field(default="", repr=False)
    database: str = "careerflow"
    connect_timeout: int = 5
    read_timeout: int = 10
    write_timeout: int = 10

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "MySQLConfig":
        source = os.environ if env is None else env
        return cls(
            host=source.get("CAREERFLOW_MYSQL_HOST", "127.0.0.1"),
            port=int(source.get("CAREERFLOW_MYSQL_PORT", "3306")),
            user=source.get("CAREERFLOW_MYSQL_USER", "root"),
            password=source.get("CAREERFLOW_MYSQL_PASSWORD", ""),
            database=source.get("CAREERFLOW_MYSQL_DATABASE", "careerflow"),
        )


def _close(connection: pymysql.connections.Connection) -> None:
    try:
        connection.close()
    except Exception:
        pass


def _drain(idle: LifoQueue[pymysql.connections.Connection]) -> None:
    while True:
        try:
            _close(idle.get_nowait())
        except Empty:
            return


class _Pool:
    def __init__(self) -> None:
        # 只限制空闲数。并发或嵌套事务不等待其他事务归还连接。
        self.idle: LifoQueue[pymysql.connections.Connection] = LifoQueue(maxsize=4)
        finalize(self, _drain, self.idle)

    def take(self) -> pymysql.connections.Connection | None:
        try:
            connection = self.idle.get_nowait()
        except Empty:
            return None
        try:
            connection.ping(reconnect=False)
        except (pymysql.Error, OSError):
            _close(connection)
            return None
        return connection

    def release(self, connection: pymysql.connections.Connection) -> None:
        try:
            self.idle.put_nowait(connection)
        except Full:
            _close(connection)


# 相同配置的仓储共享空闲连接。最后一个仓储释放后，连接池也随之释放。
_pools: WeakValueDictionary[MySQLConfig, _Pool] = WeakValueDictionary()
_pool_lock = Lock()


class MySQLDatabase:
    """按配置打开 PyMySQL 连接；Repository 负责构造参数化 SQL。"""

    def __init__(self, config: MySQLConfig) -> None:
        self.config = config
        with _pool_lock:
            pool = _pools.get(config)
            if pool is None:
                pool = _pools[config] = _Pool()
            self._pool = pool

    def connect(self) -> pymysql.connections.Connection:
        """直接调用时仍返回独立的新连接，由调用方关闭。"""
        cfg = self.config
        try:
            return pymysql.connect(
                host=cfg.host,
                port=cfg.port,
                user=cfg.user,
                password=cfg.password,
                database=cfg.database,
                charset="utf8mb4",
                autocommit=False,
                cursorclass=pymysql.cursors.DictCursor,
                connect_timeout=cfg.connect_timeout,
                read_timeout=cfg.read_timeout,
                write_timeout=cfg.write_timeout,
                init_command="SET time_zone = '+00:00'",
            )
        except pymysql.MySQLError as exc:
            raise RepositoryUnavailableError(
                "无法连接 MySQL；请检查 CAREERFLOW_MYSQL_* 配置与数据库状态"
            ) from exc

    @contextmanager
    def transaction(self) -> Iterator[pymysql.cursors.DictCursor]:
        """只在开始事务前检查连接，执行或提交失败时绝不重放写操作。"""
        connection = self._pool.take() or self.connect()
        committed = False
        try:
            with connection.cursor() as cursor:
                yield cursor
            connection.commit()
            committed = True
        except (
            pymysql.err.OperationalError,
            pymysql.err.InterfaceError,
        ) as exc:
            self._rollback_quietly(connection)
            raise RepositoryUnavailableError("MySQL 连接或事务执行失败") from exc
        except pymysql.MySQLError as exc:
            self._rollback_quietly(connection)
            raise RepositoryError("MySQL 操作失败，事务已回滚") from exc
        except Exception:
            self._rollback_quietly(connection)
            raise
        finally:
            if committed:
                self._pool.release(connection)
            else:
                _close(connection)

    @staticmethod
    def _rollback_quietly(connection: pymysql.connections.Connection) -> None:
        try:
            connection.rollback()
        except Exception:
            pass


__all__ = ["MySQLConfig", "MySQLDatabase"]
