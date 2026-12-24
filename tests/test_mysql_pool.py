"""用独立的模拟连接检查事务边界，不访问业务库。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase
from unittest.mock import MagicMock, patch

import pymysql

from career.db.errors import RepositoryUnavailableError
from career.db.session import MySQLConfig, MySQLDatabase


class MySQLPoolTests(TestCase):
    def setUp(self):
        self.config = MySQLConfig(database=self._testMethodName)
        self.db = MySQLDatabase(self.config)
        factory = patch("career.db.session.pymysql.connect", side_effect=MagicMock)
        self.connect = factory.start()
        self.addCleanup(factory.stop)

    def test_shared_only_for_equal_configs_and_direct_connect_stays_independent(self):
        other = MySQLDatabase(MySQLConfig(database=self.config.database))
        with self.db.transaction() as first:
            pass
        with other.transaction() as second:
            self.assertIs(first, second)
        with MySQLDatabase(MySQLConfig(database="other")).transaction() as third:
            self.assertIsNot(first, third)
        self.db.connect().close()
        self.assertEqual(self.connect.call_count, 3)

    def test_expired_connection_replaced_before_transaction(self):
        stale, fresh = MagicMock(), MagicMock()
        self.connect.side_effect = [stale, fresh]
        with self.db.transaction():
            pass
        stale.ping.side_effect = pymysql.OperationalError(2006, "gone")
        with self.db.transaction():
            pass
        stale.ping.assert_called_once_with(reconnect=False)
        stale.close.assert_called_once()
        fresh.commit.assert_called_once()

    def test_rollback_failure_does_not_reuse_or_hide_original_error(self):
        bad, fresh = MagicMock(), MagicMock()
        self.connect.side_effect = [bad, fresh]
        bad.rollback.side_effect = pymysql.InterfaceError()
        with self.assertRaisesRegex(ValueError, "cancel"):
            with self.db.transaction():
                raise ValueError("cancel")
        bad.rollback.assert_called_once()
        bad.close.assert_called_once()
        with self.db.transaction():
            pass
        fresh.commit.assert_called_once()

    def test_failed_commit_never_replays_transaction(self):
        bad = MagicMock()
        self.connect.side_effect = [bad]
        bad.commit.side_effect = pymysql.OperationalError(2013, "lost")
        with self.assertRaises(RepositoryUnavailableError):
            with self.db.transaction() as cursor:
                cursor.execute("UPDATE example SET value = 1")
        cursor.execute.assert_called_once()
        self.connect.assert_called_once()
        bad.close.assert_called_once()

    def test_concurrent_transactions_are_exclusive_and_surplus_is_closed(self):
        connections = [MagicMock() for _ in range(6)]
        self.connect.side_effect = connections
        barrier = Barrier(6, timeout=10)

        def run(_):
            with self.db.transaction() as cursor:
                barrier.wait()
                return id(cursor)

        with ThreadPoolExecutor(max_workers=6) as executor:
            self.assertEqual(len(set(executor.map(run, range(6)))), 6)
        self.assertEqual(sum(c.close.call_count for c in connections), 2)
