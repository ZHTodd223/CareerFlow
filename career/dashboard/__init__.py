"""P6-C8 求职工作台只读聚合。"""
from career.dashboard.models import (
    DashboardMetric,
    DashboardOverview,
    DashboardPending,
    DashboardPendingItem,
    DashboardPendingSource,
    DashboardProgress,
    DashboardProgressSegment,
    DashboardSchedule,
    DashboardScheduleItem,
)
from career.dashboard.service import (
    APPLICATION_SCAN_LIMIT,
    FAVORITE_SCAN_LIMIT,
    MAIL_EVENT_SCAN_LIMIT,
    SCHEDULE_SCAN_LIMIT,
    DashboardWorkspaceService,
)

__all__ = [
    "APPLICATION_SCAN_LIMIT",
    "FAVORITE_SCAN_LIMIT",
    "MAIL_EVENT_SCAN_LIMIT",
    "SCHEDULE_SCAN_LIMIT",
    "DashboardMetric",
    "DashboardOverview",
    "DashboardPending",
    "DashboardPendingItem",
    "DashboardPendingSource",
    "DashboardProgress",
    "DashboardProgressSegment",
    "DashboardSchedule",
    "DashboardScheduleItem",
    "DashboardWorkspaceService",
]
