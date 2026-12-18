"""邮件事件直接填入日程草稿的业务写入入口（不是 UI 禁用）。

同一邮件事件在直接日程与动态规划之间互斥：直接登记时检查规划任务/登记记录，
已有直接登记时禁止创建规划任务（由规划创建入口检查），也由本入口检查事件唯一约束。
"""
from __future__ import annotations

from career.schedule.mail_models import MailScheduleConflictError, ScheduleMailSource
from career.schedule.models import ScheduleItem
from career.schedule.repository import ScheduleRepository
from career.schedule.service import ScheduleService
from career.workflows.planning_ids import planning_task_id_for_parts


def create_mail_schedule(
    repository: ScheduleRepository,
    planning_store,
    item: ScheduleItem,
    source: ScheduleMailSource,
) -> ScheduleItem:
    """直接邮件草稿登记；业务写入层检查互斥与事件唯一约束，不只依赖 UI。"""
    if not isinstance(item, ScheduleItem):
        raise TypeError("item 必须是 ScheduleItem")
    if not isinstance(source, ScheduleMailSource):
        raise TypeError("source 必须是 ScheduleMailSource")
    if source.item_id != item.item_id:
        raise ValueError("来源事件关联的 item_id 与日程不一致")
    event_key = (source.account_id, source.mailbox, source.event_id)
    task_id = planning_task_id_for_parts(*event_key)
    existing_task_id = planning_store.find_task_by_event(*event_key)
    if existing_task_id is not None or planning_store.get_registration(task_id) is not None:
        raise MailScheduleConflictError("该邮件事件已有规划任务或规划登记记录，不能直接登记日程")
    existing_source = planning_store.get_direct_schedule_source(*event_key)
    if existing_source is not None:
        raise MailScheduleConflictError("该邮件事件已直接登记日程，不能重复登记")
    atomic = getattr(repository, "create_mail_schedule", None)
    if callable(atomic):
        return atomic(item, source)
    saved = ScheduleService(repository).create(item)
    try:
        planning_store.record_direct_schedule(source)
    except Exception:
        # 内存实现没有跨仓储事务；记录失败时尽力撤销刚写入的日程，避免孤立数据。
        try:
            repository.delete(item.item_id)
        except Exception:
            pass
        raise
    return saved


__all__ = ["create_mail_schedule"]
