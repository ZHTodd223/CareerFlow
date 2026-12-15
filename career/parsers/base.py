"""统一解析接口与解析错误。"""
from abc import ABC, abstractmethod


class ResumeParseError(ValueError):
    """文件无效、加密、无文本或提取失败。"""


class UnsupportedResumeTypeError(ValueError):
    """文件类型没有注册对应的解析策略。"""


class ResumeParser(ABC):
    """简历解析策略：接收文件二进制，返回提取出的原始文本。"""

    @abstractmethod
    def parse(self, data: bytes) -> str:
        """解析字节数据，不负责清洗文本，也不调用模型。"""
        raise NotImplementedError
