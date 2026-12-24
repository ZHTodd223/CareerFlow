"""日程与规划邮件来源互斥共用的 MySQL 单行写锁。

所有相关写事务必须**先**调用 acquire_schedule_write_lock(cursor)，再检查互斥并写入；
锁名固定为 schedules，保持 create/update/delete/最终登记/规划邮件绑定同一加锁顺序。
"""
from career.db.errors import RepositoryError

SCHEDULE_WRITE_LOCK_NAME = "schedules"


def acquire_schedule_write_lock(cursor) -> None:
    """在当前事务内锁定 schedule_write_locks 的单例行；事务结束自动释放。

    使用 INSERT ... ON DUPLICATE KEY UPDATE 直接对单例行取排他锁，避免并发事务
    同时走 INSERT IGNORE（共享锁）再升级 FOR UPDATE 造成 InnoDB 死锁。
    """
    cursor.execute(
        "INSERT INTO schedule_write_locks (lock_name) VALUES (%s) "
        "ON DUPLICATE KEY UPDATE lock_name = %s",
        (SCHEDULE_WRITE_LOCK_NAME, SCHEDULE_WRITE_LOCK_NAME),
    )
    cursor.execute(
        "SELECT lock_name FROM schedule_write_locks WHERE lock_name = %s FOR UPDATE",
        (SCHEDULE_WRITE_LOCK_NAME,),
    )
    if cursor.fetchone() is None:
        raise RepositoryError("无法获取日程写入锁")
