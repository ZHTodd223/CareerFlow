"""求职业务 Agent 工具的公共入口。

模块边界：

- ``models.py``       ``ToolStatus`` / ``ToolReason`` / ``ToolResult``
- ``session_state.py`` 会话内可信对象（真实 ``Job`` 与 ``ConfirmedResume``）
- ``job_tools.py``    ``search_jobs`` / ``match_jobs`` / ``explain_job_match``
- ``material_tools.py`` ``generate_material``（只生成材料草稿；独立授权）
- ``schedule_tools.py`` ``check_schedule_conflicts`` / ``find_free_slots``（只读日程工具）
- ``registry.py``     统一注册入口，把服务实例绑定到工具

本包只依赖已实现的 ``career/jobs``、``career/matching`` 与 ``career/schedule``，
不依赖 Embedding、RAG、Streamlit 或数据库；后续 A/B 模块的工具在各自依赖完成后
按同一范式增量加入。
"""
from career.agent_tools.job_tools import (
    DEFAULT_TOOL_LIMIT,
    MAX_TOOL_LIMIT,
    SESSION_CONFIG_KEY,
    make_explain_job_match_tool,
    make_match_jobs_tool,
    make_search_jobs_tool,
)
from career.agent_tools.material_tools import make_generate_material_tool
from career.agent_tools.models import ToolReason, ToolResult, ToolStatus
from career.agent_tools.registry import CareerTools, build_career_tools
from career.agent_tools.schedule_tools import (
    DEFAULT_FREE_SLOT_LIMIT,
    DEFAULT_SLOT_DURATION_MINUTES,
    MAX_CONFLICT_RESULTS,
    MAX_FREE_SLOT_LIMIT,
    make_check_schedule_conflicts_tool,
    make_find_free_slots_tool,
)
from career.agent_tools.session_state import (
    DEFAULT_SESSION_STORE,
    MAX_SESSION_JOBS,
    ToolSessionState,
    ToolSessionStore,
)

__all__ = [
    "CareerTools",
    "DEFAULT_FREE_SLOT_LIMIT",
    "DEFAULT_SESSION_STORE",
    "DEFAULT_SLOT_DURATION_MINUTES",
    "DEFAULT_TOOL_LIMIT",
    "MAX_CONFLICT_RESULTS",
    "MAX_FREE_SLOT_LIMIT",
    "MAX_SESSION_JOBS",
    "MAX_TOOL_LIMIT",
    "SESSION_CONFIG_KEY",
    "ToolReason",
    "ToolResult",
    "ToolSessionState",
    "ToolSessionStore",
    "ToolStatus",
    "build_career_tools",
    "make_check_schedule_conflicts_tool",
    "make_explain_job_match_tool",
    "make_find_free_slots_tool",
    "make_generate_material_tool",
    "make_match_jobs_tool",
    "make_search_jobs_tool",
]
