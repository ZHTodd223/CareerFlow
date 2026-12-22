"""PDF 解析策略，复用现有 pypdf 依赖。"""
from io import BytesIO

from pypdf import PdfReader

from career.parsers.base import ResumeParseError, ResumeParser

MAX_PDF_PAGES = 20


class PdfParser(ResumeParser):
    """逐页提取 PDF 文本，不做 OCR，也不清洗文本。"""

    def parse_pages(self, data: bytes) -> list[str]:
        """按真实页序返回文本；页数来自 PDF 文档本身，不估造坐标。"""
        if not isinstance(data, bytes):
            raise TypeError("PDF 解析器只接受 bytes 类型的数据")
        if not data:
            raise ResumeParseError("PDF 文件为空，无法解析。")
        if b"%PDF-" not in data[:1024]:
            raise ResumeParseError("文件内容不是有效的 PDF，无法解析。")

        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise ResumeParseError(
                    "PDF 已加密，暂不支持读取。请先解除密码保护后重新上传。"
                )
            if len(reader.pages) == 0:
                raise ResumeParseError("PDF 没有可读取的页面，无法解析。")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise ResumeParseError(
                    f"PDF 共 {len(reader.pages)} 页，超过 {MAX_PDF_PAGES} 页上限，"
                    "请确认上传的是简历后重试。"
                )

            page_texts = [page.extract_text() or "" for page in reader.pages]
        except ResumeParseError:
            raise
        except Exception as exc:
            raise ResumeParseError("PDF 文件无效或已损坏，无法读取。") from exc

        if not any(text.strip() for text in page_texts):
            raise ResumeParseError(
                "PDF 未提取到文本。若为扫描版或图片型 PDF，请先进行 OCR；"
                "本工具暂不支持 OCR。"
            )
        return page_texts

    def parse(self, data: bytes) -> str:
        return "\n".join(self.parse_pages(data))
