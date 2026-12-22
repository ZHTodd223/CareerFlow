"""会话级真实数据授权范围与工具映射（服务端唯一真相）。"""
from __future__ import annotations

RESUME_SCOPE = "resume"
APPLICATIONS_SCOPE = "applications"
MAIL_EVENTS_SCOPE = "recruitment_emails"
SCHEDULE_SCOPE = "schedule"
MATERIAL_SCOPE = "material_generation"

DATA_SCOPE_ORDER = (
    RESUME_SCOPE,
    APPLICATIONS_SCOPE,
    MAIL_EVENTS_SCOPE,
    SCHEDULE_SCOPE,
    MATERIAL_SCOPE,
)

SCOPE_META = {
    RESUME_SCOPE: {
        "label": "我的简历",
        "purpose": "提取技能、经历与求职意向，用于岗位匹配或匹配解释。",
        "scopeNote": "仅本次对话 · 只读 · 绑定已确认简历版本",
    },
    APPLICATIONS_SCOPE: {
        "label": "投递记录",
        "purpose": "核对本地模拟投递记录、草稿状态与关联材料版本。",
        "scopeNote": "仅本次对话 · 只读 · 不执行真实投递",
    },
    MAIL_EVENTS_SCOPE: {
        "label": "招聘邮件事件",
        "purpose": "核对本地已识别招聘邮件事件摘要，不读取完整邮件或访问邮箱。",
        "scopeNote": "仅本次对话 · 只读 · 不访问真实邮箱",
    },
    SCHEDULE_SCOPE: {
        "label": "日程安排",
        "purpose": "检查已有日程冲突与可用空闲时间，不自动修改日程。",
        "scopeNote": "仅本次对话 · 只读 · 不自动修改日程",
    },
    MATERIAL_SCOPE: {
        "label": "材料生成",
        "purpose": "将当前已确认简历与岗位内容发送给外部模型，生成材料草稿。",
        "scopeNote": "仅本次对话 · 绑定已确认简历版本 · 只生成草稿",
    },
}

TOOL_SCOPE = {
    "match_jobs": RESUME_SCOPE,
    "explain_job_match": RESUME_SCOPE,
    "generate_material": MATERIAL_SCOPE,
    "check_schedule_conflicts": SCHEDULE_SCOPE,
    "find_free_slots": SCHEDULE_SCOPE,
    "list_mail_events": MAIL_EVENTS_SCOPE,
    "list_applications": APPLICATIONS_SCOPE,
}


def ensure_scope(scope: str) -> str:
    if scope not in DATA_SCOPE_ORDER:
        raise ValueError("未知的数据授权范围")
    return scope


__all__ = [
    "APPLICATIONS_SCOPE",
    "DATA_SCOPE_ORDER",
    "MAIL_EVENTS_SCOPE",
    "MATERIAL_SCOPE",
    "RESUME_SCOPE",
    "SCHEDULE_SCOPE",
    "SCOPE_META",
    "TOOL_SCOPE",
    "ensure_scope",
]