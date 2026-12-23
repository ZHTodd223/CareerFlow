"""P6-C8 求职工作台只读 HTTP 入口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from career.api.deps import get_dashboard_workspace
from career.api.errors import ERROR_RESPONSES
from career.dashboard.models import DashboardOverview
from career.dashboard.service import DashboardWorkspaceService

router = APIRouter(
    prefix="/api/dashboard",
    tags=["求职工作台"],
    responses=ERROR_RESPONSES,
)


@router.get(
    "/overview",
    response_model=DashboardOverview,
    summary="求职工作台真实聚合：统计卡、待办、月度日程与投递状态分布（只读）",
)
def dashboard_overview(
    month: str | None = Query(
        default=None,
        pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
        description="月历焦点月份 YYYY-MM；不传时使用请求时区的当前月份",
    ),
    tz: str = Query(default="Asia/Shanghai", max_length=64),
    service: DashboardWorkspaceService = Depends(get_dashboard_workspace),
) -> DashboardOverview:
    return service.overview(month=month, tz=tz)


__all__ = ["router"]
