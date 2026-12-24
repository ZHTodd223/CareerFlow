"""A4 两个页面共用的会话业务服务入口（装配由公共入口提供）。

材料页与投递页都从 ``get_business_services()`` 取同一实例；它只在当前浏览器
会话首次访问时按统一配置（默认 memory，也可用 MySQL）创建一次，两个页面不各自
建库/建连接。页面只读现有会话里的已确认简历、导入岗位库与搜索结果，不写回来源。
"""
from __future__ import annotations

import streamlit as st

from career.business_services import (
    BusinessServices,
    build_business_services,
    build_planning_store,
    build_schedule_repository,
)
from career.db.planning_repository import PlanningStore
from career.jobs.manual_job_models import ManualJobStore
from career.jobs.models import Job
from career.schedule import ScheduleService
from career.schedule.repository import ScheduleRepository
from career.schemas import ConfirmedResume

BUSINESS_SERVICES_KEY = "a4_business_services"
SCHEDULE_REPO_KEY = "b4_schedule_repository"
SCHEDULE_SERVICE_KEY = "b4_schedule_service"
PLANNING_STORE_KEY = "l5c_planning_store"


def get_business_services() -> BusinessServices:
    """当前浏览器会话唯一的业务服务/仓储入口；页面切换和普通重跑不替换。"""
    services = st.session_state.get(BUSINESS_SERVICES_KEY)
    if not isinstance(services, BusinessServices):
        services = build_business_services()
        st.session_state[BUSINESS_SERVICES_KEY] = services
    return services


def get_schedule_repository() -> ScheduleRepository:
    """当前会话唯一共享的日程仓储；memory/mysql 由统一装配入口创建，失败不降级。"""
    repository = st.session_state.get(SCHEDULE_REPO_KEY)
    if isinstance(repository, ScheduleRepository):
        return repository
    repository = build_schedule_repository()
    st.session_state[SCHEDULE_REPO_KEY] = repository
    st.session_state.pop(SCHEDULE_SERVICE_KEY, None)
    return repository


def get_schedule_service() -> ScheduleService:
    """当前会话共享的日程服务；仓储实例被替换时同步重建服务。"""
    repository = get_schedule_repository()
    service = st.session_state.get(SCHEDULE_SERVICE_KEY)
    if isinstance(service, ScheduleService) and service.repository is repository:
        return service
    service = ScheduleService(repository)
    st.session_state[SCHEDULE_SERVICE_KEY] = service
    return service


def get_planning_store() -> PlanningStore:
    """当前会话唯一共享的规划业务仓储；memory/mysql 由统一装配入口创建，失败不降级。"""
    store = st.session_state.get(PLANNING_STORE_KEY)
    if isinstance(store, PlanningStore):
        return store
    store = build_planning_store()
    st.session_state[PLANNING_STORE_KEY] = store
    return store


def session_confirmed_resume() -> ConfirmedResume | None:
    """只读取简历页面写入当前会话的已确认快照；草稿不参与材料/投递业务。"""
    record = st.session_state.get("resume_record")
    confirmed = getattr(record, "confirmed", None)
    return confirmed if isinstance(confirmed, ConfirmedResume) else None


def collect_session_jobs() -> list[Job]:
    """按来源顺序收集当前会话导入岗位库与搜索结果的统一 Job，按 identity 去重。"""
    jobs: list[Job] = []
    seen: set[str] = set()

    def add(job: object) -> None:
        if isinstance(job, Job) and job.identity not in seen:
            seen.add(job.identity)
            jobs.append(job.model_copy(deep=True))

    library = st.session_state.get("manual_job_store")
    if isinstance(library, ManualJobStore):
        for job in library.jobs:
            add(job)
    search_state = st.session_state.get("job_search_state")
    results = getattr(search_state, "results", None)
    if isinstance(results, dict):
        for result in results.values():
            for job in getattr(result, "jobs", []) or []:
                add(job)
    return jobs


__all__ = [
    "BUSINESS_SERVICES_KEY",
    "BusinessServices",
    "PLANNING_STORE_KEY",
    "SCHEDULE_REPO_KEY",
    "SCHEDULE_SERVICE_KEY",
    "build_business_services",
    "collect_session_jobs",
    "get_business_services",
    "get_planning_store",
    "get_schedule_repository",
    "get_schedule_service",
    "session_confirmed_resume",
]
