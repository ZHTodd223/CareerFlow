"""规划任务的稳定身份与检查点线程命名空间。"""


def planning_task_id_for_parts(account_id: str, mailbox: str, event_id: str) -> str:
    return f"mailplan:{account_id}:{mailbox}:{event_id}"


def planning_task_id_for_event(event) -> str:
    """确定性任务 ID：包含邮箱范围（账户/文件夹）与来源事件 ID。"""
    mailbox = event.mailbox
    return planning_task_id_for_parts(
        mailbox.account_id, mailbox.mailbox, event.event_id
    )
