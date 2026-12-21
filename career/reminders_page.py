"""P6-B4 提醒汇总组件：在现有页面里就地渲染只读提醒，不新增页面。

为什么做成组件而不是新页面：提醒是"顺带看一眼"的信息，嵌在已有页面顶部即可；
新增独立页面会增加导航负担，也不符合"优先复用已有组件"的要求。

渲染只读取 ``ReminderService.summarize()`` 的结果：
不写数据库、不定时刷新、不发通知、不调用模型、不执行任何业务动作。
数据源不可用的分组显示"不可用"，**不会显示成"没有待办"**。
"""
from __future__ import annotations

import streamlit as st

from career.business_state import get_business_services
from career.reminders.models import (
    ReminderGroup,
    ReminderKind,
    ReminderSeverity,
    ReminderSummary,
)
from career.reminders.service import ReminderService
from career.schedule import ScheduleService
from career.schedule_page import get_schedule_repository
from career.ui import md

GROUP_LABELS = {
    ReminderKind.UPCOMING_INTERVIEW: "未来 24 小时内的面试与笔试",
    ReminderKind.PENDING_APPROVAL: "等待人工审批的模拟投递",
    ReminderKind.PLANNING_CONFIRMATION: "等待你确认的日程规划",
    ReminderKind.RECRUITER_REPLY: "等待招聘方回复的规划任务",
    ReminderKind.PLANNING_MANUAL: "需要人工介入的规划任务",
}


def build_reminder_service() -> ReminderService:
    """装配只读提醒服务：全部依赖现有业务接口，读取失败由服务标记不可用。"""
    services = get_business_services()
    schedule = ScheduleService(get_schedule_repository())
    planning_store = None
    planning_workflow = None
    try:
        # 规划页的仓储/工作流按需装配；导入失败时保持 None，由服务标记不可用。
        from career.planning_page import get_planning_store, get_planning_workflow

        planning_store = get_planning_store()
        planning_workflow = get_planning_workflow()
    except Exception:
        planning_store = None
        planning_workflow = None
    return ReminderService(
        schedule_service=schedule,
        approval_service=services.approvals,
        planning_store=planning_store,
        planning_workflow=planning_workflow,
    )


def _render_group(group: ReminderGroup) -> None:
    label = GROUP_LABELS[group.kind]
    if not group.available and not group.items:
        # 完全读不到：只报不可用，不假装"暂无"。
        st.warning(f"{label}：数据源不可用 —— {md(group.message)}")
        return
    if not group.available:
        # 部分失败：已成功读取的条目照常展示，同时保留不可用警告。
        st.warning(f"{label}：部分数据源不可用 —— {md(group.message)}")
    if not group.items:
        st.caption(f"{label}：暂无（{md(group.message)}）")
        return
    st.markdown(f"**{label}（{group.count}）**")
    if group.message and group.available:
        st.caption(md(group.message))
    for item in group.items:
        icon = "🔴" if item.severity is ReminderSeverity.ATTENTION else "🔵"
        st.markdown(f"{icon} {md(item.title)}")
        if item.detail:
            st.caption(md(item.detail))
        if item.source:
            st.caption(f"来源：{md(item.source)}")


def render_reminder_summary(
    summary: ReminderSummary | None = None,
    *,
    title: str = "待办提醒（只读）",
    expanded: bool = False,
) -> ReminderSummary | None:
    """在当前位置渲染提醒汇总。调用方传 summary 时不重复读取业务状态。"""
    if summary is None:
        try:
            summary = build_reminder_service().summarize()
        except Exception as exc:
            st.warning(
                f"提醒汇总不可用（{type(exc).__name__}）：{exc}。"
                "这不代表没有待办，请到对应页面确认。"
            )
            return None

    unavailable = summary.unavailable_kinds
    with st.expander(
        f"{title} · 共 {summary.total} 项"
        + (f" · {len(unavailable)} 类数据源不可用" if unavailable else ""),
        expanded=expanded,
    ):
        st.caption(
            "提醒只在页面读取当前业务状态时即时计算：不写数据库、不定时刷新、"
            "不发邮件/短信/推送、不调用模型，也不会替你执行任何业务动作。"
        )
        for group in summary.groups:
            _render_group(group)
        st.caption(f"统计时间：{summary.checked_at.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}")
    return summary


__all__ = ["GROUP_LABELS", "build_reminder_service", "render_reminder_summary"]
