"""多个页面共用的展示工具与标签映射。

这里的函数与常量只做纯展示转换：不读配置、不访问数据源、不持有会话状态。
原先定义在 ``career/pages/job_search.py``，被 ``career/pages/job_import.py`` 跨模块
import（其中包含下划线私有名）。抽取到本模块后统一使用公开名，两个页面都从这里
import，不再互相依赖。

``streamlit`` 只在 :func:`render_link` 内部导入：``md`` 与 :func:`valid_web_url`
是纯文本/URL 判断，业务层（例如 Agent 工具）复用时不应因此被拖进 UI 依赖。
"""
import re
from urllib.parse import urlsplit

from career.jobs import JobFreshness, JobStatus, RecruitType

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

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>~])")


def md(value: object) -> str:
    """把来源标题等纯文本安全显示在 Markdown 中，不把其内容当作格式指令。"""
    return _MARKDOWN_SPECIAL.sub(r"\\\1", str(value))


def valid_web_url(url: str | None) -> bool:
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


def render_link(url: str | None, label: str, missing: str) -> None:
    """有合法链接时渲染按钮，否则显示缺失说明。"""
    import streamlit as st

    if valid_web_url(url):
        st.link_button(label, url)
    else:
        st.caption(missing)
