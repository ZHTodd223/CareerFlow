"""邮件事件与日程之间的结构化来源关联（不解析 note 文本）。"""
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from career.schedule.models import ScheduleError


class MailScheduleConflictError(ScheduleError):
    """邮件事件已直接登记或已进入规划，两个入口互斥。"""


class ScheduleMailSource(BaseModel):
    """直接填入日程草稿所创建日程的来源事件（item_id 唯一）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    item_id: str = Field(min_length=1)
    account_id: str = Field(min_length=1)
    mailbox: str = Field(min_length=1)
    event_id: str = Field(min_length=1)
    source_message_id: str = ""
    created_at: AwareDatetime
