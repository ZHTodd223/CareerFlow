"""MySQL 连接配置与最小事务边界。

不引入连接池框架：一次 Repository 操作打开一条连接，结束即提交或回滚并关闭。
PyMySQL 连接不是线程共享对象，这种形态避免在 Streamlit/测试线程间复用连接。
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from typing import Iterator, Mapping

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


class MySQLDatabase:
    """按配置打开 PyMySQL 连接；Repository 负责构造参数化 SQL。"""

    def __init__(self, config: MySQLConfig) -> None:
        self.config = config

    def connect(self) -> pymysql.connections.Connection:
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
        """进入事务并交出游标；正常提交，异常回滚，最后一定关闭连接。"""
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                yield cursor
            connection.commit()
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
            try:
                connection.close()
            except Exception:
                pass

    @staticmethod
    def _rollback_quietly(connection: pymysql.connections.Connection) -> None:
        try:
            connection.rollback()
        except Exception:
            pass


__all__ = ["MySQLConfig", "MySQLDatabase"]
