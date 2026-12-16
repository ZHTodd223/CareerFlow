"""Streamlit 岗位搜索页面：只负责表单、会话结果与展示，来源调用在 JobService。"""
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import streamlit as st

from career.jobs import (
    Job,
    JobFreshness,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobStatus,
    JobService,
    RecruitType,
)
from career.jobs.service import SOURCE_LABELS
from career.jobs.snapshot_update import SnapshotStatus, read_snapshot_status

SOURCE_OPTIONS = ("job_radar", "offerdao")
TYPE_OPTIONS = (
    RecruitType.INTERN,
    RecruitType.CAMPUS,
    RecruitType.SOCIAL,
    RecruitType.FULL_TIME,
    RecruitType.PART_TIME,
    RecruitType.OTHER,
)
TYPE_LABELS = {
    RecruitType.INTERN: "实习",
    RecruitType.CAMPUS: "校招",
    RecruitType.SOCIAL: "社招",
    RecruitType.FULL_TIME: "正式 / 全职",
    RecruitType.PART_TIME: "兼职",
    RecruitType.OTHER: "其他（原始标签保留）",
}
FRESHNESS_LABELS = {
    JobFreshness.RECENT: "近期观测（recent）",
    JobFreshness.STALE: "可能已迟滞（stale）",
    JobFreshness.NOT_SEEN: "最近成功采集中未重现（not_seen）",
    JobFreshness.UNKNOWN: "时效未知",
}
STATUS_LABELS = {
    JobStatus.LISTED: "来源未标关闭或过期（listed）",
    JobStatus.CLOSED: "来源已标记关闭（closed）",
    JobStatus.EXPIRED: "已过标注截止日期（expired）",
    JobStatus.UNKNOWN: "状态未知",
}
RESULT_STATUS_LABELS = {
    JobSearchStatus.OK: "成功（ok）",
    JobSearchStatus.EMPTY: "无匹配岗位（empty）",
    JobSearchStatus.FAILED: "查询失败（failed）",
    JobSearchStatus.UNAVAILABLE: "当前不可用（unavailable）",
}
BADGE_COLORS = {"job_radar": "blue", "offerdao": "green"}
UPDATE_LABELS = {"success": "更新成功", "no_update": "无需更新", "failed": "更新失败"}
DEFAULT_PER_SOURCE_LIMIT = 20
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>~])")


@dataclass
class SubmittedJobSearch:
    """当前会话语义下已提交的搜索；结果正文保存在内存结果对象中。"""

    query: JobQuery
    sources: tuple[str, ...]
    results: dict[str, JobSearchResult]
    offsets: dict[str, int]
    notices: dict[str, str] = field(default_factory=dict)


def parse_cities(text: str) -> list[str]:
    """空文本=不限城市；顿号/逗号/分号/换行分隔，去空白并保持输入顺序去重。"""
    items = re.split(r"[,，、;；\n]+", text or "")
    cities: list[str] = []
    for item in items:
        city = item.strip()
        if city and city not in cities:
            cities.append(city)
    return cities


def _md(value: object) -> str:
    """把来源标题等纯文本安全显示在 Markdown 中，不把其内容当作格式指令。"""
    return _MARKDOWN_SPECIAL.sub(r"\\\1", str(value))


def _valid_web_url(url: str | None) -> bool:
    """页面再次确认链接是 HTTP(S) 且有主机名，才生成可点击入口。"""
    if not isinstance(url, str) or not url.strip():
        return False
    text = url.strip()
    try:
        parsed = urlsplit(text)
        _ = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme.lower() in ("http", "https")
        and bool(parsed.hostname)
        and not any(char.isspace() for char in text)
    )


def _date_text(value) -> str:
    return value.isoformat() if value else "未提供"


def _query_summary(query: JobQuery, sources: tuple[str, ...]) -> str:
    """用已提交的 JobQuery 生成摘要，不读取表单草稿。"""
    keyword = f"「{_md(query.keyword)}」" if query.keyword else "不限"
    cities = "、".join(_md(city) for city in query.cities) if query.cities else "不限城市"
    types = "、".join(TYPE_LABELS[t] for t in query.recruit_types) if query.recruit_types else "不限类型"
    source_text = "、".join(SOURCE_LABELS[source] for source in sources)
    return (
        f"已提交条件：关键词 {keyword} ｜ 城市：{cities} ｜ 类型：{types} ｜ "
        f"来源：{source_text} ｜ 每源最多 {query.limit} 条"
    )


def _render_link(url: str | None, label: str, missing: str) -> None:
    if _valid_web_url(url):
        st.link_button(label, url)
    else:
        st.caption(missing)


def _render_job(job: Job, index: int) -> None:
    """展示一条来源原文岗位；所有内容取自保存的 Job，不调用任何 Provider。"""
    source_label = SOURCE_LABELS.get(job.source, job.source)
    with st.container(border=True):
        st.badge(source_label, color=BADGE_COLORS.get(job.source, "gray"))
        st.markdown(f"**{_md(job.title)}**")
        st.write(f"公司：{_md(job.company)}")
        cities = "、".join(_md(city) for city in job.cities) if job.cities else "未注明"
        st.caption(f"城市：{cities}")
        if job.recruit_types:
            types = "、".join(TYPE_LABELS[t] for t in job.recruit_types)
            if job.recruit_labels:
                types += f"（原始标签：{' / '.join(_md(label) for label in job.recruit_labels)}）"
        elif job.recruit_labels:
            types = "未识别（原始标签：" + " / ".join(_md(label) for label in job.recruit_labels) + "）"
        else:
            types = "未注明"
        st.caption(f"招聘类型：{types}")
        deadline = job.deadline.isoformat() if job.deadline else "未注明"
        st.caption(f"发布日期：{_date_text(job.published_at)} ｜ 截止日期：{deadline}")
        if job.validity_note:
            st.caption(f"有效期说明：{_md(job.validity_note)}（原文，非日期）")
        observed = job.observed_at.isoformat() if job.observed_at else "未提供"
        st.caption(
            f"来源状态：{STATUS_LABELS[job.status]} ｜ 时效：{FRESHNESS_LABELS[job.freshness]} ｜ "
            f"观测时间：{observed}"
        )
        link_columns = st.columns(3)
        with link_columns[0]:
            _render_link(job.source_url, "来源链接", "来源链接：未提供")
        with link_columns[1]:
            _render_link(job.detail_url, "平台详情", "平台详情：未提供")
        with link_columns[2]:
            _render_link(job.apply_url, "投递入口", "投递入口：未确认")

        with st.expander("查看完整职责与任职要求", expanded=False):
            degree = _md(job.degree_min) if job.degree_min else "未提供"
            grad_year = str(job.grad_year) if job.grad_year else "未提供"
            st.caption(f"最低学历：{degree} ｜ 毕业届次：{grad_year}")
            st.caption("薪资：未提供（当前统一岗位模型不含结构化薪资，不推断）。")
            if job.validity_note:
                st.caption(f"来源有效期说明：{_md(job.validity_note)}；不等同于明确截止日期。")
            st.markdown("**岗位职责**")
            if job.description:
                st.text(job.description)
            else:
                st.info("来源未提供岗位职责正文。")
            st.markdown("**任职要求**")
            if job.requirements:
                st.text(job.requirements)
            else:
                st.info("来源未提供任职要求正文。")
            st.caption("职责与要求均为来源原文，未由模型补写；空字段保持未提供。")


def _navigate_source(service, state: SubmittedJobSearch, source: str, target_offset: int) -> None:
    """用户点击翻页后只查询一个来源；失败时保留原来的有效页。"""
    query = state.query.model_copy(update={"offset": target_offset})
    label = SOURCE_LABELS[source]
    try:
        with st.spinner(f"正在读取 {label} 的下一页…"):
            response = service.search(query, sources=[source])
        result = response.results[source]
    except Exception as error:
        state.notices[source] = (
            f"翻页请求未完成（{type(error).__name__}）。仍显示已获取的 {label} 结果，请稍后重试。"
        )
    else:
        if result.status in (JobSearchStatus.OK, JobSearchStatus.EMPTY):
            state.results[source] = result
            state.offsets[source] = target_offset
            state.notices.pop(source, None)
        else:
            message = result.message or RESULT_STATUS_LABELS[result.status]
            state.notices[source] = f"翻页失败，仍显示已获取的 {label} 结果：{message}"
    st.session_state.job_search_state = state
    st.rerun()


def _render_source_panel(source: str, state: SubmittedJobSearch, service) -> None:
    """独立展示来源状态、数量、错误与当前页岗位。"""
    result = state.results[source]
    offset = state.offsets[source]
    limit = state.query.limit
    label = SOURCE_LABELS[source]
    st.markdown(f"### {label}")
    st.caption(
        f"来源状态：{RESULT_STATUS_LABELS[result.status]} ｜ 本页 {len(result.jobs)} 条 ｜ "
        f"该来源本页读取：offset={offset}，每源最多 {limit} 条"
    )
    notice = state.notices.get(source)
    if notice:
        st.error(notice)
    if result.status == JobSearchStatus.FAILED:
        st.error(result.message or f"{label} 查询失败，未提供错误说明。")
    elif result.status == JobSearchStatus.UNAVAILABLE:
        st.warning(result.message or f"{label} 当前不可用。")
    elif result.status == JobSearchStatus.EMPTY:
        if offset > 0:
            st.info("本页没有更多岗位，可查看上一页已获取的结果。")
        else:
            st.info("该来源没有返回匹配岗位。")
    elif result.status == JobSearchStatus.OK:
        for index, job in enumerate(result.jobs):
            _render_job(job, index)
        if len(result.jobs) < limit:
            st.caption(f"{label} 当前页不足 {limit} 条，没有更多已确认的岗位。")

    has_previous = offset > 0 and result.status in (JobSearchStatus.OK, JobSearchStatus.EMPTY)
    has_next = result.status == JobSearchStatus.OK and len(result.jobs) >= limit
    if has_previous or has_next:
        previous_col, next_col = st.columns(2)
        with previous_col:
            if has_previous and st.button(
                "上一页", key=f"job_previous_{source}",
                help=f"重新读取 {label} 的上一页；会调用该来源。",
            ):
                _navigate_source(service, state, source, max(0, offset - limit))
        with next_col:
            if has_next and st.button(
                "下一页", key=f"job_next_{source}",
                help=f"只读取 {label} 的下一页；其他来源当前页保持不变。",
            ):
                _navigate_source(service, state, source, offset + limit)
    st.divider()


def _render_form(service) -> None:
    for key, default in (
        ("job_keyword_input", ""),
        ("job_cities_input", ""),
        ("job_types_input", [RecruitType.INTERN.value]),
        ("job_sources_input", list(SOURCE_OPTIONS)),
        ("job_limit_input", DEFAULT_PER_SOURCE_LIMIT),
    ):
        st.session_state.setdefault(key, default)

    with st.form("job_search_filters"):
        left, right = st.columns(2)
        with left:
            keyword = st.text_input(
                "岗位关键词",
                key="job_keyword_input",
                placeholder="例如：AI Agent、Java 后端",
                help="留空表示不按关键词筛选（不是每个来源都支持全量扫描）。",
            )
            cities_text = st.text_input(
                "城市",
                key="job_cities_input",
                placeholder="留空=不限城市；例如：成都、重庆 / 成都，重庆",
                help="一个城市直接输入；多个城市用顿号或逗号分隔；留空表示不限城市。任一城市匹配即可。",
            )
            recruit_types = st.multiselect(
                "招聘类型",
                options=[item.value for item in TYPE_OPTIONS],
                key="job_types_input",
                format_func=lambda value: TYPE_LABELS[RecruitType(value)],
                help="默认只看实习；可多选，任一类型匹配；清空表示不限类型。",
            )
        with right:
            sources = st.multiselect(
                "数据源",
                options=list(SOURCE_OPTIONS),
                key="job_sources_input",
                format_func=lambda value: SOURCE_LABELS[value],
                help="默认两个来源；可以只选一个。OfferDao 未配置 Key 不影响 Job Radar。",
            )
            per_source_limit = st.number_input(
                "每源返回数量",
                min_value=1,
                max_value=100,
                step=1,
                key="job_limit_input",
                help="每个选中的数据源独立应用该数量限制；每源 20 条时两源合计最多 40 条。",
            )
            st.caption("每个来源独立应用数量限制。例如每源 20 条时合计最多 40 条；不代表全市场岗位数。")
        submitted = st.form_submit_button("搜索", type="primary")

    if not submitted:
        return
    selected_sources = [source for source in SOURCE_OPTIONS if source in sources]
    if not selected_sources:
        st.session_state.job_search_state = None
        st.error("请至少选择一个数据源后再搜索；本次没有调用任何数据源。")
        return
    try:
        query = JobQuery(
            keyword=keyword.strip() or None,
            cities=parse_cities(cities_text),
            recruit_types=recruit_types,
            limit=int(per_source_limit),
        )
    except ValueError:
        st.session_state.job_search_state = None
        st.error("查询条件不合法：请检查关键词长度（最多 200 个字符）及每源数量（1–100）。本次没有调用数据源。")
        return
    try:
        with st.spinner("正在查询所选岗位来源，请稍候…"):
            response = service.search(query, sources=selected_sources)
    except Exception as error:
        st.error(f"无法发起岗位查询（{type(error).__name__}）。请稍后重试。")
        return
    st.session_state.job_search_state = SubmittedJobSearch(
        query=query,
        sources=tuple(selected_sources),
        results={source: response.results[source] for source in selected_sources},
        offsets={source: 0 for source in selected_sources},
    )


def _render_radar_status() -> None:
    """只读本地状态；刷新、重跑和展开不会检查远端版本或启动更新。"""
    try:
        status = read_snapshot_status()
    except Exception as error:
        st.warning(f"无法读取 Job Radar 快照状态（{type(error).__name__}）；不影响岗位查询入口。")
        return
    with st.container(border=True):
        st.markdown("### Job Radar 本地快照")
        if status.available:
            st.caption(f"数据截至（UTC）：{status.data_as_of or '未提供'} ｜ 活动版本：{status.active_version or '未记录'}")
        else:
            st.warning(status.message)
        run = status.last_run
        if run is None:
            st.caption("最近更新：暂无记录。定时更新由独立进程执行；可手动运行调度器命令。")
        else:
            outcome = run["outcome"]
            label = UPDATE_LABELS.get(outcome, outcome)
            text = f"最近更新：{label}（{outcome}） ｜ 结束于 {run['finished_at']} UTC"
            if outcome == "failed":
                st.warning(text + f"；{run['message']}")
            else:
                st.caption(text)
                st.caption(run["message"])
            if outcome == "failed" and not status.available:
                st.warning("快照当前不可用；请查看本地更新记录并手动处理。")
        st.caption("页面只读取本地快照与更新记录，不检查远端、不下载。下载时间不等于岗位观测时间；定时任务仅在独立调度进程运行时生效。")


def render_job_search_page() -> None:
    """岗位搜索入口：表单提交只发起一次搜索，展示和展开仅读 session_state。"""
    st.session_state.setdefault("job_search_state", None)
    try:
        service = JobService()
    except Exception as error:
        st.header("岗位搜索")
        st.error(f"无法初始化岗位搜索服务（{type(error).__name__}）。请检查配置后重试；尚未查询任何数据源。")
        return

    st.header("岗位搜索")
    st.caption(
        "同时查询 Job Radar 本地快照与 OfferDao 官方 API（也可以只选一个）。"
        "各来源独立返回和翻页，不做跨来源去重或全局排序；一个来源失败时另一个仍可展示。"
    )
    st.info(
        "只有点击“搜索”（再次点击即刷新并回到各来源第 1 页）或结果区的翻页按钮，才会读取数据源。"
        "修改未提交的筛选、展开职责/要求、普通页面重跑都不会重新查询。"
    )
    st.caption(
        "展示的是按来源查询并筛选后的当前页，不是全市场岗位数。"
        "listed / recent 只是来源记录状态与观测时效，不等于确认在招；未知的薪资、学历、届次、"
        "截止日期或链接保持未提供，不推断。"
    )
    _render_radar_status()

    _render_form(service)
    state = st.session_state.job_search_state
    if state is None:
        st.info("尚无已提交的查询。填写上方条件并点击“搜索”。")
        return

    st.caption(_query_summary(state.query, state.sources))
    total = sum(len(state.results[source].jobs) for source in state.sources)
    combined_limit = state.query.limit * len(state.sources)
    st.caption(
        f"本次每源最多 {state.query.limit} 条，选中 {len(state.sources)} 个来源，当前页合计最多 {combined_limit} 条；"
        f"当前显示 {total} 条。各来源分别翻页，展示条数不是全市场岗位数。"
    )
    st.caption("结果仅保存在当前 Streamlit 会话中；不会写入数据库或长期保存。")
    for source in state.sources:
        _render_source_panel(source, state, service)
