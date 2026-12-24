"""B4 邮件识别授权门：把邮件内容交给 B2 提取前必须在服务层获得明确授权。

不修改已验收的 B2 ``MailEventService``；本类只做严格授权判定，然后原样委托现有
结构化识别、证据校验与幂等落库逻辑，不重复实现业务规则。
"""
from career.mail.event_service import MailEventService
from career.mail.events import JobMailEvent
from career.mail.models import MailMessage


class MailRecognitionConsentRequired(ValueError):
    """未获得用户明确授权时拒绝把邮件内容发送给外部模型。"""


class MailEventRecognitionService:
    """B4 页面调用的事件识别入口：先检查 consented，再委托 B2 服务。"""

    def __init__(self, event_service: MailEventService) -> None:
        if not isinstance(event_service, MailEventService):
            raise TypeError("event_service 必须是 MailEventService")
        self._event_service = event_service

    def extract(
        self, message: MailMessage, *, consented: bool = False
    ) -> list[JobMailEvent]:
        """只有严格布尔 True 的显式授权才会委托 B2 调用模型；否则不创建客户端。"""
        if consented is not True:
            raise MailRecognitionConsentRequired(
                "未获得用户明确授权，未将邮件内容发送给模型。"
            )
        return self._event_service.extract(message)
