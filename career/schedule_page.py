"""B4 日程页面：日程 CRUD、冲突检测与空闲查询。

页面只收集输入、调用 B3 ``ScheduleService`` 并渲染结果；冲突/空闲算法和校验都在
B3 服务与纯函数中，页面不做优先级、改期或任何自动决策。
日程按 B3 当前实现保存在当前浏览器会话的内存仓储中。
"""
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

import streamlit as st

from career.db.errors import RepositoryError
from career.schedule import ScheduleItem, ScheduleService, TimeRange
from career.schedule.models import (
    ConflictCheckResult,
    ConflictKind,
    FreeSlot,
    ScheduleError,
    ScheduleFlexibility,
    ScheduleKind,
)
from career.schedule.mail_models import ScheduleMailSource
from career.schedule.repository import ScheduleRepository, build_schedule_repository
from career.ui import md

BEIJING = ZoneInfo("Asia/Shanghai")
SCHEDULE_REPO_KEY = "b4_schedule_repository"
SCHEDULE_DRAFT_KEY = "b4_schedule_draft"
NOTICE_KEY = "b4_schedule_notice"
CONFLICT_KEY = "b4_schedule_conflict_result"
FREE_KEY = "b4_schedule_free_result"
CREATE_VERSION_KEY = "b4_schedule_create_version"
DRAFT_LOADED_KEY = "b4_schedule_draft_loaded_nonce"
ALL_ITEMS_WINDOW = TimeRange(
    start=datetime(1900, 1, 1, tzinfo=BEIJING),
    end=datetime(2200, 12, 31, 23, 59, tzinfo=BEIJING),
)
KIND_LABELS = {
    ScheduleKind.COURSE: "课程",
    ScheduleKind.EXAM: "考试 / 笔试",
    ScheduleKind.INTERVIEW: "面试",
    ScheduleKind.PERSONAL: "个人事务",
    ScheduleKind.OTHER: "其他",
}
FLEXIBILITY_LABELS = {
    ScheduleFlexibility.FIXED: "不可移动（fixed）",
    ScheduleFlexibility.NEGOTIABLE: "可协商（negotiable）",
    ScheduleFlexibility.PREFERRED: "偏好时段（preferred）",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _fmt_dt(value: datetime | None) -> str:
    if value is None:
        return "未提供"
    return value.strftime("%Y-%m-%d %H:%M %z")


def _parse_local_datetime(date_text: str, time_text: str, label: str) -> datetime:
    date_part = date_text.strip()
    time_part = time_text.strip()
    if not date_part or not time_part:
        raise ValueError(f"{label}需要填写日期（YYYY-MM-DD）和时间（HH:MM）。")
    try:
        parsed = datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError(
            f"{label}格式无效，请使用日期 YYYY-MM-DD、时间 HH:MM（例如 2026-12-18 和 14:00）。"
        ) from None
    return parsed.replace(tzinfo=BEIJING)


def _create_key(name: str, version: int) -> str:
    return f"b4_schedule_create_{version}_{name}"


def _create_defaults() -> dict[str, object]:
    return {
        "title": "",
        "kind": ScheduleKind.OTHER,
        "flexibility": ScheduleFlexibility.NEGOTIABLE,
        "date": "",
        "start": "",
        "end_date": "",
        "end": "",
        "location": "",
        "note": "",
    }


def _ensure_create_widget_state(version: int) -> None:
    for name, default in _create_defaults().items():
        st.session_state.setdefault(_create_key(name, version), default)


def _load_schedule_draft(version: int) -> int:
    """把邮件页写入的草稿填入日程创建表单；只填表单，不创建日程。"""
    draft = st.session_state.get(SCHEDULE_DRAFT_KEY)
    if not isinstance(draft, dict):
        return version
    nonce = str(draft.get("nonce", ""))
    if nonce and st.session_state.get(DRAFT_LOADED_KEY) == nonce:
        return version
    try:
        kind = ScheduleKind(str(draft.get("kind", ScheduleKind.OTHER.value)))
    except ValueError:
        kind = ScheduleKind.OTHER
    values = {
        "title": str(draft.get("title", ""))[:200],
        "kind": kind,
        "flexibility": ScheduleFlexibility.NEGOTIABLE,
        "date": str(draft.get("date", "")),
        "start": str(draft.get("start", "")),
        "end_date": str(draft.get("end_date", "")),
        "end": str(draft.get("end", "")),
        "location": str(draft.get("location", ""))[:200],
        "note": str(draft.get("note", ""))[:1000],
    }
    new_version = version + 1
    for name, value in values.items():
        st.session_state[_create_key(name, new_version)] = value
    st.session_state[CREATE_VERSION_KEY] = new_version
    st.session_state[DRAFT_LOADED_KEY] = nonce
    return new_version


def _render_conflict_result(result: ConflictCheckResult, service: ScheduleService) -> None:
    if not result.has_conflict:
        st.success("窗口内未发现时间冲突（实际重叠或缓冲不足）。")
        return
    st.warning(
        f"发现 {len(result.conflicts)} 项时间冲突（仅报告事实，不选择优先级或自动调整）："
    )
    for conflict in result.conflicts:
        first = service.get(conflict.first_item_id)
        second = service.get(conflict.second_item_id)
        first_title = first.title if first is not None else conflict.first_item_id
        second_title = second.title if second is not None else conflict.second_item_id
        with st.container(border=True):
            if conflict.kind is ConflictKind.OVERLAP:
                st.markdown(
                    f"**实际重叠（OVERLAP）**：{md(first_title)} 与 {md(second_title)}"
                )
                st.caption(
                    f"重叠区间：{_fmt_dt(conflict.overlap_start)} ~ {_fmt_dt(conflict.overlap_end)} ｜ "
                    f"重叠 {conflict.overlap_seconds} 秒"
                )
            else:
                st.markdown(
                    f"**缓冲不足（BUFFER_VIOLATION）**：{md(first_title)} 与 {md(second_title)}"
                )
                st.caption(
                    f"真实间隔：{_fmt_dt(conflict.gap_start)} ~ {_fmt_dt(conflict.gap_end)} ｜ "
                    f"间隔 {conflict.gap_seconds} 秒 ｜ 要求缓冲 {conflict.required_buffer_seconds} 秒 ｜ "
                    f"不足 {conflict.buffer_shortfall_seconds} 秒"
                )


def _render_free_slots(slots: list[FreeSlot]) -> None:
    if not slots:
        st.info("窗口内没有满足条件的空闲时段。")
        return
    st.success(f"找到 {len(slots)} 段空闲时段（按时间顺序，仅报告事实，不排名推荐）：")
    for slot in slots:
        with st.container(border=True):
            st.markdown(f"**{_fmt_dt(slot.start)} ~ {_fmt_dt(slot.end)}**")
            st.caption(
                f"时长：{slot.duration_seconds} 秒（约 {slot.duration_seconds / 60:.1f} 分钟）"
            )


def _clear_query_results() -> None:
    st.session_state.pop(CONFLICT_KEY, None)
    st.session_state.pop(FREE_KEY, None)


def get_schedule_repository() -> ScheduleRepository:
    """获取或初始化当前会话唯一共享的日程仓储（统一入口）。

    所有应用层入口（B4 日程页、ReactAgent 注入的 ScheduleService、后续
    SchedulePlanningWorkflow 的 schedules 参数）都通过这里取同一个
    ``st.session_state[SCHEDULE_REPO_KEY]`` 实例；页面切换/聊天切换/普通重跑
    不替换已有实例。按 CAREERFLOW_STORAGE_BACKEND 装配 MemoryScheduleRepository 或
    MySQLScheduleRepository；MySQL 失败直接抛出，不静默回退内存。
    """
    repository = st.session_state.get(SCHEDULE_REPO_KEY)
    if isinstance(repository, ScheduleRepository):
        return repository
    repository = build_schedule_repository()
    st.session_state[SCHEDULE_REPO_KEY] = repository
    return repository


def render_schedule_page() -> None:
    """B4 日程页：增删改查、冲突检测、空闲查询，全部调用 B3 ScheduleService。"""
    st.header("日程")
    st.caption(
        "管理当前会话的日程，并查看确定性的时间冲突与空闲时段事实；"
        "不做优先级选择、动态重规划、自动改期或自动创建日程。时间按 Asia/Shanghai 输入。")
    try:
        repository = get_schedule_repository()
    except (RepositoryError, ValueError) as exc:
        st.error(f"无法初始化日程仓储：{exc}")
        return
    service = ScheduleService(repository)
    version = st.session_state.get(CREATE_VERSION_KEY, 0)
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        version = 0
    _ensure_create_widget_state(version)
    draft_loaded = _load_schedule_draft(version)
    if draft_loaded != version:
        version = draft_loaded
    notice = st.session_state.pop(NOTICE_KEY, None)
    if notice:
        st.success(notice)
    draft = st.session_state.get(SCHEDULE_DRAFT_KEY)
    if isinstance(draft, dict):
        st.info(
            "已从邮件事件预填日程草稿：结束日期/时间不会自动推断，请人工补全并核对后点击“添加日程”。"
            "邮件事件不会直接创建或修改日程。"
        )

    with st.form(f"schedule_create_form_{version}"):
        st.subheader("添加日程")
        create_title = st.text_input("日程标题", key=_create_key("title", version))
        create_cols = st.columns(2)
        with create_cols[0]:
            create_kind = st.selectbox(
                "日程类型",
                options=list(ScheduleKind),
                format_func=lambda value: KIND_LABELS[value],
                key=_create_key("kind", version),
            )
            create_date = st.text_input(
                "开始日期（YYYY-MM-DD）", placeholder="2026-12-18", key=_create_key("date", version)
            )
            create_start = st.text_input(
                "开始时间（HH:MM）", placeholder="14:00", key=_create_key("start", version)
            )
            create_end_date = st.text_input(
                "结束日期（YYYY-MM-DD）",
                placeholder="2026-12-18",
                key=_create_key("end_date", version),
            )
            create_end = st.text_input(
                "结束时间（HH:MM）", placeholder="15:00", key=_create_key("end", version)
            )
        with create_cols[1]:
            create_flexibility = st.selectbox(
                "可移动性（仅记录标注，不据此自动调整）",
                options=list(ScheduleFlexibility),
                format_func=lambda value: FLEXIBILITY_LABELS[value],
                key=_create_key("flexibility", version),
            )
            create_location = st.text_input(
                "地点（可选）", key=_create_key("location", version)
            )
            create_note = st.text_area(
                "备注（可选）", height=110, key=_create_key("note", version)
            )
        create_submitted = st.form_submit_button("添加日程")
    if create_submitted:
        try:
            start_value = _parse_local_datetime(create_date, create_start, "开始时间")
            end_value = _parse_local_datetime(create_end_date, create_end, "结束时间")
            now = _utc_now()
            new_item = ScheduleItem(
                item_id=str(uuid4()),
                title=create_title,
                kind=create_kind,
                flexibility=create_flexibility,
                time_range=TimeRange(start=start_value, end=end_value),
                location=create_location,
                note=create_note,
                created_at=now,
                updated_at=now,
            )
            draft = st.session_state.get(SCHEDULE_DRAFT_KEY)
            source_raw = draft.get("source_mail_event") if isinstance(draft, dict) else None
            if isinstance(source_raw, dict):
                from career.planning_page import get_planning_store
                from career.schedule.mail_service import create_mail_schedule

                create_mail_schedule(
                    repository,
                    get_planning_store(),
                    new_item,
                    ScheduleMailSource(
                        item_id=new_item.item_id,
                        account_id=str(source_raw.get("account_id", "")),
                        mailbox=str(source_raw.get("mailbox", "")),
                        event_id=str(source_raw.get("event_id", "")),
                        source_message_id=str(source_raw.get("source_message_id", "")),
                        created_at=new_item.created_at,
                    ),
                )
            else:
                service.create(new_item)
        except (ScheduleError, ValueError, RepositoryError) as exc:
            st.error(str(exc) or "日程输入无效，请检查日期、时间和字段。")
        except KeyError:
            st.error("日程已存在或无法保存，请刷新后重试。")
        else:
            _clear_query_results()
            st.session_state[CREATE_VERSION_KEY] = version + 1
            st.session_state.pop(SCHEDULE_DRAFT_KEY, None)
            st.session_state.pop(DRAFT_LOADED_KEY, None)
            st.session_state[NOTICE_KEY] = "已添加日程。"
            st.rerun()

    st.subheader("日程列表")
    try:
        items = service.list_between(ALL_ITEMS_WINDOW)
    except (ScheduleError, ValueError, RepositoryError) as exc:
        st.error(f"读取日程失败：{exc}")
        items = []
    if not items:
        st.info("暂无日程。可手动添加，或在“邮件”页识别事件后填入日程草稿，再回到这里补全并确认保存。")
    else:
        st.caption(f"当前存储共有 {len(items)} 条日程，按开始时间排序；memory 仅会话内，mysql 持久化。")
    for item in items:
        with st.container(border=True):
            st.markdown(f"**{md(item.title)}**")
            st.caption(
                f"类型：{KIND_LABELS[item.kind]} ｜ 可移动性：{FLEXIBILITY_LABELS[item.flexibility]} ｜ "
                f"时间：{_fmt_dt(item.time_range.start)} ~ {_fmt_dt(item.time_range.end)}"
            )
            if item.location:
                st.caption(f"地点：{md(item.location)}")
            if item.note:
                st.text("备注：" + item.note)
            if item.linked_application_id:
                st.caption(f"关联投递记录：{md(item.linked_application_id)}")
            st.caption(
                f"item_id：{md(item.item_id)} ｜ 创建：{_fmt_dt(item.created_at)} ｜ 更新：{_fmt_dt(item.updated_at)}"
            )
            with st.expander("编辑日程", expanded=False):
                with st.form(f"schedule_edit_form_{item.item_id}"):
                    edit_title = st.text_input(
                        "修改标题", value=item.title, key=f"schedule_edit_{item.item_id}_title"
                    )
                    edit_kind = st.selectbox(
                        "修改类型",
                        options=list(ScheduleKind),
                        index=list(ScheduleKind).index(item.kind),
                        format_func=lambda value: KIND_LABELS[value],
                        key=f"schedule_edit_{item.item_id}_kind",
                    )
                    edit_flexibility = st.selectbox(
                        "修改可移动性",
                        options=list(ScheduleFlexibility),
                        index=list(ScheduleFlexibility).index(item.flexibility),
                        format_func=lambda value: FLEXIBILITY_LABELS[value],
                        key=f"schedule_edit_{item.item_id}_flexibility",
                    )
                    start_local = item.time_range.start.astimezone(BEIJING)
                    end_local = item.time_range.end.astimezone(BEIJING)
                    edit_start_date = st.text_input(
                        "修改开始日期（YYYY-MM-DD）",
                        value=start_local.strftime("%Y-%m-%d"),
                        key=f"schedule_edit_{item.item_id}_start_date",
                    )
                    edit_start_time = st.text_input(
                        "修改开始时间（HH:MM）",
                        value=start_local.strftime("%H:%M"),
                        key=f"schedule_edit_{item.item_id}_start_time",
                    )
                    edit_end_date = st.text_input(
                        "修改结束日期（YYYY-MM-DD）",
                        value=end_local.strftime("%Y-%m-%d"),
                        key=f"schedule_edit_{item.item_id}_end_date",
                    )
                    edit_end_time = st.text_input(
                        "修改结束时间（HH:MM）",
                        value=end_local.strftime("%H:%M"),
                        key=f"schedule_edit_{item.item_id}_end_time",
                    )
                    edit_location = st.text_input(
                        "修改地点", value=item.location, key=f"schedule_edit_{item.item_id}_location"
                    )
                    edit_note = st.text_area(
                        "修改备注",
                        value=item.note,
                        height=80,
                        key=f"schedule_edit_{item.item_id}_note",
                    )
                    edit_submitted = st.form_submit_button("保存修改")
                if edit_submitted:
                    try:
                        updated_start = _parse_local_datetime(
                            edit_start_date, edit_start_time, "开始时间"
                        )
                        updated_end = _parse_local_datetime(
                            edit_end_date, edit_end_time, "结束时间"
                        )
                        updated_item = ScheduleItem(
                            item_id=item.item_id,
                            title=edit_title,
                            kind=edit_kind,
                            flexibility=edit_flexibility,
                            time_range=TimeRange(start=updated_start, end=updated_end),
                            location=edit_location,
                            note=edit_note,
                            linked_application_id=item.linked_application_id,
                            created_at=item.created_at,
                            updated_at=_utc_now(),
                        )
                        service.update(updated_item)
                    except (ScheduleError, ValueError, RepositoryError) as exc:
                        st.error(str(exc) or "日程修改无效，请检查日期、时间和字段。")
                    except KeyError:
                        st.error("日程已不存在，无法保存修改。")
                    else:
                        _clear_query_results()
                        st.session_state[NOTICE_KEY] = "已保存日程修改。"
                        st.rerun()
            if st.button("删除日程", key=f"schedule_delete_{item.item_id}"):
                try:
                    deleted = service.delete(item.item_id)
                except (ScheduleError, ValueError, RepositoryError) as exc:
                    st.error(str(exc) or "删除日程失败。")
                else:
                    if deleted:
                        try:
                            from career.planning_page import get_planning_store

                            get_planning_store().remove_direct_schedule_source(item.item_id)
                        except RepositoryError as exc:
                            st.error(f"日程已删除，但清理邮件来源关联失败：{exc}")
                        else:
                            _clear_query_results()
                            st.session_state[NOTICE_KEY] = "已删除日程。"
                            st.rerun()
                    else:
                        st.error("日程不存在或已删除。")

    st.divider()
    st.subheader("时间冲突检测")
    st.caption("输入查询窗口与缓冲分钟数，报告窗口内日程的实际重叠或缓冲不足；不自动调整。")
    with st.form("schedule_conflict_form"):
        conflict_cols = st.columns(2)
        with conflict_cols[0]:
            conflict_start_date = st.text_input(
                "冲突检测开始日期（YYYY-MM-DD）", placeholder="2026-12-18", key="conflict_start_date"
            )
            conflict_start_time = st.text_input(
                "冲突检测开始时间（HH:MM）", placeholder="09:00", key="conflict_start_time"
            )
            conflict_end_date = st.text_input(
                "冲突检测结束日期（YYYY-MM-DD）", placeholder="2026-12-18", key="conflict_end_date"
            )
        with conflict_cols[1]:
            conflict_end_time = st.text_input(
                "冲突检测结束时间（HH:MM）", placeholder="18:00", key="conflict_end_time"
            )
            conflict_buffer = st.number_input(
                "冲突检测缓冲（分钟）", min_value=0, max_value=1440, value=0, step=5, key="conflict_buffer"
            )
        conflict_submitted = st.form_submit_button("检测时间冲突")
    if conflict_submitted:
        try:
            conflict_window = TimeRange(
                start=_parse_local_datetime(
                    conflict_start_date, conflict_start_time, "冲突检测开始时间"
                ),
                end=_parse_local_datetime(
                    conflict_end_date, conflict_end_time, "冲突检测结束时间"
                ),
            )
            conflict_result = service.check_conflicts(
                conflict_window, buffer_minutes=int(conflict_buffer)
            )
        except (ScheduleError, ValueError, RepositoryError) as exc:
            st.session_state.pop(CONFLICT_KEY, None)
            st.error(str(exc) or "冲突检测输入无效，请检查窗口与缓冲。")
        else:
            st.session_state[CONFLICT_KEY] = conflict_result
    stored_conflict = st.session_state.get(CONFLICT_KEY)
    if isinstance(stored_conflict, ConflictCheckResult):
        _render_conflict_result(stored_conflict, service)

    st.divider()
    st.subheader("空闲时段查询")
    st.caption("输入查询窗口、最短空闲分钟数与缓冲分钟数，按时间顺序列出空闲区间；不做推荐排序。")
    with st.form("schedule_free_form"):
        free_cols = st.columns(2)
        with free_cols[0]:
            free_start_date = st.text_input(
                "空闲查询开始日期（YYYY-MM-DD）", placeholder="2026-12-18", key="free_start_date"
            )
            free_start_time = st.text_input(
                "空闲查询开始时间（HH:MM）", placeholder="09:00", key="free_start_time"
            )
            free_end_date = st.text_input(
                "空闲查询结束日期（YYYY-MM-DD）", placeholder="2026-12-18", key="free_end_date"
            )
        with free_cols[1]:
            free_end_time = st.text_input(
                "空闲查询结束时间（HH:MM）", placeholder="18:00", key="free_end_time"
            )
            free_min_minutes = st.number_input(
                "最短空闲时长（分钟）", min_value=0, max_value=1440, value=30, step=5, key="free_min_minutes"
            )
            free_buffer = st.number_input(
                "空闲查询缓冲（分钟）", min_value=0, max_value=1440, value=0, step=5, key="free_buffer"
            )
        free_submitted = st.form_submit_button("查询空闲时段")
    if free_submitted:
        try:
            free_window = TimeRange(
                start=_parse_local_datetime(
                    free_start_date, free_start_time, "空闲查询开始时间"
                ),
                end=_parse_local_datetime(
                    free_end_date, free_end_time, "空闲查询结束时间"
                ),
            )
            free_slots = service.find_free(
                free_window,
                min_minutes=int(free_min_minutes),
                buffer_minutes=int(free_buffer),
            )
        except (ScheduleError, ValueError, RepositoryError) as exc:
            st.session_state.pop(FREE_KEY, None)
            st.error(str(exc) or "空闲查询输入无效，请检查窗口、时长与缓冲。")
        else:
            st.session_state[FREE_KEY] = free_slots
    stored_free = st.session_state.get(FREE_KEY)
    if isinstance(stored_free, list):
        _render_free_slots(stored_free)
