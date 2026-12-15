"""简单的解析器工厂：用字典把文件后缀映射到解析策略。"""
from pathlib import Path

from career.parsers.base import ResumeParser, UnsupportedResumeTypeError
from career.parsers.pdf import PdfParser


class ParserFactory:
    """根据文件名后缀创建解析器。新增格式只需实现策略并调用 register。"""

    _parsers: dict[str, type[ResumeParser]] = {}

    @classmethod
    def register(cls, suffix: str, parser_cls: type[ResumeParser]) -> None:
        """注册或替换某个后缀的解析器类，实际解析时再创建实例。"""
        normalized = suffix.strip().lower()
        if not normalized:
            raise ValueError("文件后缀不能为空")
        if not normalized.startswith("."):
            normalized = "." + normalized
        if not isinstance(parser_cls, type) or not issubclass(parser_cls, ResumeParser):
            raise TypeError("解析器必须是 ResumeParser 的子类")
        cls._parsers[normalized] = parser_cls

    @classmethod
    def create(cls, filename: str) -> ResumeParser:
        """按文件类型选择策略；未注册的类型明确报错。"""
        suffix = Path(filename).suffix.lower()
        parser_cls = cls._parsers.get(suffix)
        if parser_cls is None:
            supported = "、".join(cls.supported_types()) or "无"
            suffix_label = suffix or "无后缀"
            raise UnsupportedResumeTypeError(
                f"不支持的文件类型（{suffix_label}）。当前仅支持：{supported}。"
            )
        return parser_cls()

    @classmethod
    def supported_types(cls) -> tuple[str, ...]:
        """返回已注册的后缀，供界面和错误提示使用。"""
        return tuple(sorted(cls._parsers))


# 本次只注册 PDF。纯文本通过 ResumeService.import_text 直接输入，不注册为文件格式。
ParserFactory.register(".pdf", PdfParser)
