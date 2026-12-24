"""课程表截图识别的能力边界与受控模型调用。

只使用当前配置的聊天模型：若模型不在已知视觉模型范围，明确拒绝，不更换模型、
不伪造识别结果。真实调用必须同时满足“当前模型支持视觉输入”和用户严格授权。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import base64
import json
import re

from pydantic import BaseModel, ConfigDict, Field

from career.schedule.course_models import (
    CourseEntryDraft,
    CourseFileError,
    CourseScreenshotConsentRequiredError,
    CourseScreenshotUnavailableError,
    PeriodTime,
    WeekPattern,
)
from career.schedule.course_parser import ParsedCourseFile

MAX_SCREENSHOT_BYTES = 10 * 1024 * 1024
_VISION_MARKERS = (
    "gpt-4o", "gpt-4.1", "gpt-4.5", "gpt-5", "chatgpt-4o", "o4-mini",
    "qwen-vl", "qwen2-vl", "qwen2.5-vl", "qwen3-vl", "qvq",
    "glm-4v", "glm-4.5v", "glm-4.6v", "claude-3", "claude-4", "claude-sonnet-4",
    "gemini-1.5", "gemini-2", "gemini-3", "llava", "internvl", "minicpm-v",
    "pixtral", "kimi-vl", "kimi-latest", "doubao-vision", "doubao-seed-1",
    "grok-2-vision", "grok-4", "step-1v", "mimo-vl", "deepseek-vl",
)
_VISION_NEGATIVE_MARKERS = ("deepseek-chat", "deepseek-reasoner", "deepseek-r1", "deepseek-v3", "deepseek-flash")


@dataclass(frozen=True)
class VisionCapability:
    configured: bool
    supported: bool
    reason: str


def current_model_vision_capability(model_name: str, *, api_configured: bool) -> VisionCapability:
    """保守判断当前聊天模型是否支持视觉输入；未知模型按不支持处理。"""
    normalized = (model_name or "").strip().lower()
    if not api_configured or not normalized:
        return VisionCapability(False, False, "当前未配置可用的聊天模型，不能识别课程表截图。")
    if any(marker in normalized for marker in _VISION_NEGATIVE_MARKERS):
        return VisionCapability(True, False, "当前聊天模型不支持图片输入，未向模型发送截图。")
    if any(marker in normalized for marker in _VISION_MARKERS):
        return VisionCapability(True, True, "当前聊天模型已知支持图片输入。")
    return VisionCapability(True, False, "无法确认当前聊天模型支持图片输入，因此不发送截图；请改用文件导入或手动录入。")


class _VisionPeriod(BaseModel):
    period: int = Field(ge=1, le=20)
    start_time: str = ""
    end_time: str = ""


class _VisionEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    course_name: str = ""
    weekday: int | None = Field(default=None, ge=1, le=7)
    start_time: str = ""
    end_time: str = ""
    start_period: int | None = Field(default=None, ge=1, le=20)
    end_period: int | None = Field(default=None, ge=1, le=20)
    location: str = ""
    start_week: int | None = Field(default=None, ge=1, le=60)
    end_week: int | None = Field(default=None, ge=1, le=60)
    week_pattern: str = "all"
    specific_weeks: list[int] = Field(default_factory=list)


class _VisionExtraction(BaseModel):
    model_config = ConfigDict(extra="ignore")
    term_name: str = ""
    first_week_start: date | None = None
    timezone: str = "Asia/Shanghai"
    period_times: list[_VisionPeriod] = Field(default_factory=list)
    entries: list[_VisionEntry] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ScreenshotCourseRecognizer:
    def __init__(self, *, model=None, model_name: str | None = None, api_configured: bool | None = None) -> None:
        from config import settings

        self._model = model
        # 未显式传入时在 capability() 每次读取当前 Settings，聊天模型配置保存后
        # 已创建的服务实例也能看到最新模型名与是否已配置。
        self._explicit_model_name = model_name is not None
        self._explicit_api_configured = api_configured is not None
        self._model_name = model_name if model_name is not None else settings.chat_model_name
        self._api_configured = (
            api_configured
            if api_configured is not None
            else bool(settings.chat_api_key.get_secret_value() and settings.chat_base_url and settings.chat_model_name)
        )

    def capability(self) -> VisionCapability:
        if self._explicit_model_name and self._explicit_api_configured:
            return current_model_vision_capability(self._model_name, api_configured=self._api_configured)
        from config import settings

        model_name = self._model_name if self._explicit_model_name else settings.chat_model_name
        configured = (
            self._api_configured
            if self._explicit_api_configured
            else bool(settings.chat_api_key.get_secret_value() and settings.chat_base_url and settings.chat_model_name)
        )
        return current_model_vision_capability(model_name, api_configured=configured)

    @staticmethod
    def _detect_mime(data: bytes) -> str | None:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if data.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return "image/webp"
        return None

    def recognize(self, file_name: str, data: bytes, *, consented: bool = False) -> ParsedCourseFile:
        capability = self.capability()
        if not capability.supported:
            raise CourseScreenshotUnavailableError(capability.reason)
        if consented is not True:
            raise CourseScreenshotConsentRequiredError("未获得明确授权，未将课程表截图发送给模型。")
        if not data:
            raise CourseFileError("截图文件为空，请重新上传。")
        if len(data) > MAX_SCREENSHOT_BYTES:
            raise CourseFileError("截图超过 10 MB 上限，请压缩后重试。")
        mime = self._detect_mime(data)
        if mime is None:
            raise CourseFileError("仅支持 PNG、JPEG 或 WebP 截图。")
        model = self._model
        if model is None:
            from model.factory import get_chat_model

            model = get_chat_model()
        from langchain_core.messages import HumanMessage

        prompt = (
            "你是课程表截图识别器。只提取图片中清楚可见的课程信息，禁止猜测。\n"
            "返回结构化结果：term_name 学期名称、first_week_start 第一教学周周一日期（图片未写明则 null）、",
            "timezone（未写明时用 Asia/Shanghai）、period_times 是节次时间映射（只有图片明确给出时才填）、",
            "entries 每条包含课程名称、星期（1=周一…7=周日）、开始/结束时间 HH:MM、地点、起止教学周、",
            "周次模式 all/odd/even/specific 和指定周次。缺失的信息留空或 null，并写入 warnings，不能编造。"
        )
        data_url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
        messages = [HumanMessage(content=[
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_url}},
        ])]
        try:
            structured = model.with_structured_output(_VisionExtraction)
            result = structured.invoke(messages)
        except Exception as exc:
            raise CourseFileError("模型未能完成截图识别，请检查模型视觉能力或改用文件导入。") from exc
        if not isinstance(result, _VisionExtraction):
            if isinstance(result, dict):
                result = _VisionExtraction.model_validate(result)
            else:
                raise CourseFileError("模型未返回可核验的课程表结构，请改用文件导入。")
        if not result.entries:
            raise CourseFileError("未从截图中识别到课程，未生成导入草稿，请重试或手动录入。")
        entries: list[CourseEntryDraft] = []
        for entry in result.entries:
            pattern_raw = (entry.week_pattern or "all").strip().lower()
            pattern = {
                "all": WeekPattern.ALL, "odd": WeekPattern.ODD, "even": WeekPattern.EVEN,
                "specific": WeekPattern.SPECIFIC,
            }.get(pattern_raw)
            entries.append(CourseEntryDraft(
                course_name=entry.course_name[:120],
                weekday=entry.weekday,
                start_time=entry.start_time[:8],
                end_time=entry.end_time[:8],
                start_period=entry.start_period,
                end_period=entry.end_period,
                location=entry.location[:200],
                start_week=entry.start_week,
                end_week=entry.end_week,
                week_pattern=pattern,
                specific_weeks=list(entry.specific_weeks)[:60],
            ))
        return ParsedCourseFile(
            entries=entries,
            term_name=result.term_name[:120],
            first_week_start=result.first_week_start,
            timezone=(result.timezone or "Asia/Shanghai")[:64],
            period_times=[PeriodTime(period=item.period, start_time=item.start_time[:8], end_time=item.end_time[:8]) for item in result.period_times],
            messages=list(result.warnings)[:100],
        )


__all__ = [
    "ScreenshotCourseRecognizer",
    "VisionCapability",
    "current_model_vision_capability",
]