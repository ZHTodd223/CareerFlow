"""提示词装载与消息构造。

提示词文件位于 prompts/materials/<type>.txt。系统消息只包含提示词文本；
简历与目标岗位作为用户数据消息发送，不拼入系统提示。
"""
from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from career.jobs.models import Job
from career.materials.models import MaterialType
from career.schemas import ConfirmedResume
from config import ROOT

PROMPTS_DIR = ROOT / "prompts" / "materials"

PROMPT_FILES: dict[MaterialType, str] = {
    MaterialType.RESUME_SUGGESTION: "resume_suggestion.txt",
    MaterialType.COVER_LETTER: "cover_letter.txt",
    MaterialType.GREETING: "greeting.txt",
    MaterialType.APPLICATION_EMAIL: "application_email.txt",
    MaterialType.SELF_INTRO: "self_intro.txt",
    MaterialType.INTERVIEW_PREP: "interview_prep.txt",
}

# 输入数据超过此上限时拒绝生成，避免把过长内容发送给外部模型。
MAX_MATERIAL_INPUT_CHARS = 60_000
MAX_MATERIAL_CONTENT_CHARS = 20_000


def load_material_prompt(material_type: MaterialType) -> str:
    """读取材料类型对应的提示词文件；未知类型直接拒绝。"""
    if not isinstance(material_type, MaterialType):
        raise ValueError("未知的材料类型。")
    filename = PROMPT_FILES.get(material_type)
    if filename is None:
        raise ValueError("未知的材料类型。")
    prompt_path: Path = PROMPTS_DIR / filename
    return prompt_path.read_text(encoding="utf-8")


def build_material_messages(
    resume: ConfirmedResume,
    job: Job,
    material_type: MaterialType,
) -> list[BaseMessage]:
    """系统提示与用户数据分离；用户消息只包含结构化数据。"""
    prompt = load_material_prompt(material_type)
    payload = {
        "material_type": material_type.value,
        "resume": resume.model_dump(mode="json"),
        "job": job.model_dump(mode="json"),
    }
    data_text = json.dumps(payload, ensure_ascii=False, indent=2)
    return [SystemMessage(content=prompt), HumanMessage(content=data_text)]


__all__ = [
    "MAX_MATERIAL_CONTENT_CHARS",
    "MAX_MATERIAL_INPUT_CHARS",
    "PROMPT_FILES",
    "PROMPTS_DIR",
    "build_material_messages",
    "load_material_prompt",
]
