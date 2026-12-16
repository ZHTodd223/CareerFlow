"""Job Radar 官方本地快照适配器。

只使用已安装的 jobsearchradar 官方本地查询层：``local`` 定位活动快照并管理
读租约，``search_jobs`` 筛选/排序，``get_job`` 仅为最终要返回的岗位读取正文。
不调用更新/下载，不新建搜索索引，也不在本地保存查询结果。
"""
import os
import sqlite3
import threading
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from jobradar import local
from jobradar.compact_text import is_compact_text, register_compact_functions
from jobradar.core import queries as radar_queries

from career.jobs.models import (
    Job,
    JobFreshness,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobStatus,
    RecruitType,
)
from career.jobs.provider import JobProvider

SOURCE = "job_radar"
# 统一分页最多访问前 5000 条合并窗口；不足以得到窗口时明确失败，不截断冒充结果。
MAX_BATCH = 5000
TYPE_MAP = {
    "intern": RecruitType.INTERN,
    "campus": RecruitType.CAMPUS,
    "social": RecruitType.SOCIAL,
}
# 已核对官方 availability：按岗位字段和采集时钟计算，不是跨来源通用结论。
FRESHNESS_MAP = {
    "observed_recently": JobFreshness.RECENT,
    "unconfirmed_stale": JobFreshness.STALE,
    "unconfirmed_not_seen": JobFreshness.NOT_SEEN,
}
# 只有官方未因关闭/过期/来源停用而排除的记录才列为 listed；其他情形不猜。
LISTED_AVAILABILITY = ("observed_recently", "unconfirmed_stale", "unconfirmed_not_seen")
# SQLite 完整性/权限等只读故障与上游查询/数据错误分开返回。
UNAVAILABLE_ERRORS = (local.NoData, sqlite3.DatabaseError, OSError)
# 官方 3.0.0 从进程环境变量 JOBRADAR_HOME 选根目录，没有显式路径入口；
# 临时切换到查询结束必须作为一个整体，防止同进程其他 Provider 查询看到错的根目录。
_ENVIRONMENT_LOCK = threading.Lock()


def _parse_datetime(value: object, field: str) -> datetime | None:
    """上游 UTC ISO 时间必须带时区；保留真实时刻和时区，不补当前时间。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} 不是 ISO 时间字符串")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"{field} 缺少时区")
    return parsed


def _parse_date(value: object, field: str) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} 不是日期字符串")
    return date.fromisoformat(value.strip())


def _http_url(value: object) -> str | None:
    """只保留 http(s) 且带主机名的 URL；无法确认的链接留空，不让一条链接拖垮整次查询。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        parsed = urlsplit(text)
        _ = parsed.port  # 非法端口在访问时才抛 ValueError，提前校验。
    except ValueError:
        return None
    if (
        parsed.scheme.lower() not in ("http", "https")
        or not parsed.hostname
        or any(char.isspace() for char in text)
    ):
        return None
    return text


def _text_list(value: object, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{field} 应为字符串列表")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{field} 含非文本项")
        cleaned = item.strip()
        # 空标签按缺失处理，不让一个空串拖垮整批结果。
        if cleaned and cleaned not in items:
            items.append(cleaned)
    return items


def row_to_job(row: dict) -> Job:
    """把官方 search_jobs/get_job 的返回记录转换为统一 Job；缺字段不推测。"""
    source_job_id = row.get("id")
    if not isinstance(source_job_id, str) or not source_job_id.strip():
        raise ValueError("上游岗位缺少有效 id")
    raw_type = row.get("recruit_type")
    if raw_type is not None and not isinstance(raw_type, str):
        raise ValueError("上游 recruit_type 不是文本")
    raw_label = raw_type.strip() if isinstance(raw_type, str) and raw_type.strip() else None
    if raw_label is None:
        recruit_types = []
        labels = []
    else:
        recruit_types = [TYPE_MAP.get(raw_label, RecruitType.OTHER)]
        labels = [raw_label]
    grad_year = row.get("grad_year")
    if grad_year is not None and (
        not isinstance(grad_year, int) or isinstance(grad_year, bool)
    ):
        raise ValueError("上游 grad_year 不是整数")
    closed_at = _parse_datetime(row.get("closed_at"), "closed_at")
    deadline = _parse_date(row.get("apply_end"), "apply_end")
    availability = row.get("availability")
    observed_at = _parse_datetime(row.get("last_seen"), "last_seen")
    if closed_at is not None or availability == "closed":
        status = JobStatus.CLOSED
    elif availability == "expired":
        status = JobStatus.EXPIRED
    elif isinstance(availability, str) and availability in LISTED_AVAILABILITY:
        # 未标关闭且未过已知截止日，只是列为来源仍登记；不代表仍在招聘。
        status = JobStatus.LISTED
    else:
        status = JobStatus.UNKNOWN
    url = _http_url(row.get("url"))
    return Job(
        source=SOURCE,
        source_job_id=source_job_id.strip(),
        title=row.get("title"),
        company=row.get("company"),
        cities=_text_list(row.get("cities"), "cities"),
        recruit_types=recruit_types,
        recruit_labels=labels,
        description=row.get("description"),
        requirements=row.get("requirements"),
        degree_min=row.get("degree_min"),
        grad_year=grad_year,
        published_at=_parse_date(row.get("publish_at"), "publish_at"),
        deadline=deadline,
        observed_at=observed_at,
        # 没有真实 last_seen 时不能只凭 availability 声称新鲜。
        freshness=(
            FRESHNESS_MAP.get(availability, JobFreshness.UNKNOWN)
            if observed_at and isinstance(availability, str)
            else JobFreshness.UNKNOWN
        ),
        status=status,
        # 上游 url 只证明来源链接。Job Radar 3.0.0 的 url_scope 只区分
        # project_listing / source_notice / unknown，没有逐条确认岗位详情；
        # detail_url 留空，避免把未知范围或项目列表冒充岗位直达详情。
        source_url=url,
        detail_url=None,
        apply_url=None,
    )


class JobRadarProvider(JobProvider):
    """从人工准备好的官方快照查询，不下载、不改写快照或数据库。"""

    def __init__(self, home: str | Path | None = None):
        """home 为官方数据根目录，不是某代 snapshots 子目录；省略读配置。

        未显式传入时先读项目 Settings 的 ``JOBRADAR_HOME``，没有时再看进程环境变量。
        相对路径按项目根目录解析；这里只在搜索时检查目录，不创建或下载数据。
        """
        if isinstance(home, str) and not home.strip():
            home = None
        if home is None:
            from config import settings

            # 沿用项目 Settings：先读配置（包括 .env / 进程启动时的环境变量），
            # 没有声明值时才兼容直接设置官方 JOBRADAR_HOME 的情况。
            home = settings.jobradar_home.strip() or os.environ.get("JOBRADAR_HOME", "").strip() or None
        if home is None:
            self.home = None
        else:
            path = Path(home).expanduser()
            if not path.is_absolute():
                # 配置里的相对路径以项目根目录为基准，与 .env 的定位方式一致。
                from config import ROOT

                path = ROOT / path
            self.home = str(path.resolve())

    def _unavailable(self, message: str) -> JobSearchResult:
        return JobSearchResult(source=SOURCE, status=JobSearchStatus.UNAVAILABLE, message=message)

    def _failed(self, message: str) -> JobSearchResult:
        return JobSearchResult(source=SOURCE, status=JobSearchStatus.FAILED, message=message)

    @staticmethod
    def _open_readonly(path: Path, *, compact_text: bool = False) -> sqlite3.Connection:
        """用 SQLite 只读 URI 打开已存在的库；官方迁移不在查询路径里执行。"""
        conn = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            if compact_text and is_compact_text(conn):
                # 官方压缩正文库的 job_text 是视图；需要它自己的解压函数及按连接缓存。
                register_compact_functions(conn)
            return conn
        except BaseException:
            conn.close()
            raise

    def _search(self, query: JobQuery) -> JobSearchResult:
        """在官方 home/snapshot 上下文里执行查询；外层负责统一捕获异常。"""
        if self.home is None:
            return self._unavailable(
                "Job Radar 尚未配置。请在 .env 设置 JOBRADAR_HOME（官方数据根目录）；"
                "搜索不会自动下载快照。"
            )
        # 先验证统一查询能否由来源表达；不合法的请求不落到快照或上游查询。
        unsupported = [t.value for t in query.recruit_types if t.value not in TYPE_MAP]
        if unsupported:
            return self._failed(
                f"Job Radar 不支持的招聘类型：{'、'.join(unsupported)}。"
                "它只提供 intern、campus、social；其他类型不能直接映射成这三类。"
            )
        if query.offset + query.limit > MAX_BATCH:
            return self._failed(
                f"Job Radar 当前只支持读取 offset + limit 不超过 {MAX_BATCH} 条的分页窗口；"
                "请减小 offset 或 limit。"
            )
        if not Path(self.home).is_dir():
            return self._unavailable(
                "Job Radar 快照根目录不存在或不可访问。请检查 JOBRADAR_HOME 配置；"
                "搜索不会自动下载或创建快照。"
            )
        if not (Path(self.home) / ".active.json").is_file() and not (Path(self.home) / "jobs.db").is_file():
            return self._unavailable(
                "Job Radar 快照尚未配置完整：数据根目录里找不到快照入口或 jobs.db。"
                "请先准备好官方快照；搜索不会自动下载。"
            )

        # 官方 home() 从环境变量 JOBRADAR_HOME 读取根目录；在容器内临时设置并在结束时恢复，
        # 不改写进程级配置，也不影响创建前的值。查询上下文不接受 snapshots/<代> 子目录。
        # 仅在查询本机快照时持锁（配置/参数校验在锁外）。官方 3.0.0 没有显式根目录
        # 参数，环境变量切换、选代、查询和恢复需要作为一个整体。
        with _ENVIRONMENT_LOCK:
            previous = os.environ.get("JOBRADAR_HOME")
            previous_index = os.environ.get("JOBRADAR_BUILD_SEARCH_INDEX")
            try:
                # 两个变量在进入官方上下文前一起设置，整个选代和查询都在锁内。
                os.environ["JOBRADAR_HOME"] = self.home
                # local.snapshot 由官方维护读租约和活动代选择；它可能写锁文件，
                # 但本适配器自己打开的 jobs/text 连接都是只读。显式关闭官方建索引，
                # 不因运行环境碰巧设置了开关而在搜索中创建索引。
                os.environ["JOBRADAR_BUILD_SEARCH_INDEX"] = "0"
                with local.snapshot():
                    return self._query_snapshot(query)
            finally:
                if previous_index is None:
                    os.environ.pop("JOBRADAR_BUILD_SEARCH_INDEX", None)
                else:
                    os.environ["JOBRADAR_BUILD_SEARCH_INDEX"] = previous_index
                if previous is None:
                    os.environ.pop("JOBRADAR_HOME", None)
                else:
                    os.environ["JOBRADAR_HOME"] = previous

    def _query_snapshot(self, query: JobQuery) -> JobSearchResult:
        selected: list[dict] = []
        seen: set[str] = set()
        skipped = 0
        need = query.offset + query.limit
        # 无类型限制时上游也接受 recruit_type=None；有多个类型时按类型分别查询、按原始 ID
        # 合并。只有“需要更多类型”而前面命中仍不足 offset+limit 时才继续读下一类型。
        type_buckets = [None] if not query.recruit_types else [t.value for t in query.recruit_types]

        data_dir = local.data_dir()
        jobs_path = data_dir / local.DB_FILES["jobs"]
        text_path = data_dir / local.DB_FILES["text"]
        if not jobs_path.is_file() or not text_path.is_file():
            return self._unavailable("Job Radar 快照缺少岗位主库或正文库；请先准备完整快照。")

        with closing(self._open_readonly(jobs_path)) as jobs_conn, closing(
            self._open_readonly(text_path, compact_text=True)
        ) as text_conn:
            def remaining():
                return need - skipped - len(selected)

            def collect(rows: list[dict], meta: dict) -> None:
                nonlocal skipped
                for row in rows:
                    job_id = row.get("id")
                    if not isinstance(job_id, str) or not job_id:
                        raise ValueError("上游岗位缺少有效 id")
                    if job_id in seen:
                        continue
                    seen.add(job_id)
                    if skipped < query.offset:
                        skipped += 1
                        continue
                    selected.append(row)
                    # need 是“跳过 offset 后还要取的窗口终点”，不是最终返回数量。
                    # 扩大上游候选窗口后，selected 可能包含需整体跳过的前 offset 条。
                    if len(selected) >= query.limit:
                        break

            for bucket in type_buckets:
                if remaining() <= 0:
                    break
                # 官方没有 offset，limit 是“从头开始最多取多少行”。初始窗口恰好覆盖
                # remaining，不为了少量结果多扫描；若来源截断且去重后仍不够才扩大重查。
                batch_size = remaining()
                while remaining() > 0:
                    meta: dict = {}
                    rows = radar_queries.search_jobs(
                        jobs_conn,
                        cities=query.cities or None,
                        recruit_type=bucket,
                        text=query.keyword,
                        text_conn=text_conn,
                        include_closed=False,
                        limit=batch_size,
                        dedupe=False,
                        meta=meta,
                    )
                    # 按上游实际返回总数检查截断，而不是只看请求的 limit。
                    reported = meta.get("total")
                    returned = meta.get("returned")
                    truncated = meta.get("truncated")
                    if (
                        not isinstance(reported, int)
                        or isinstance(reported, bool)
                        or reported < 0
                        or reported < len(rows)
                        or returned != len(rows)
                        or not isinstance(truncated, bool)
                        or truncated != (reported > len(rows))
                    ):
                        raise ValueError("Job Radar 查询分页元数据不一致，无法确认结果完整性。")

                    # 不修改全局 seen/skipped，先看这批里究竟有多少“新的”岗位；
                    # 避免先前类型已见到的 ID 或同批重复占满分页窗口。
                    unique_new = 0
                    local_ids: set[str] = set()
                    for row in rows:
                        job_id = row.get("id")
                        if not isinstance(job_id, str) or not job_id:
                            raise ValueError("上游岗位缺少有效 id")
                        if job_id not in seen and job_id not in local_ids:
                            unique_new += 1
                            local_ids.add(job_id)

                    still_needed = remaining()
                    if unique_new >= still_needed:
                        # 已能凑齐统一返回窗口。上游还有更多命中也不必全部读取或取详情。
                        collect(rows, meta)
                        break
                    if reported > len(rows):
                        # 仍然截断、去重后不足窗口：扩大官方 limit 重新查这一类型。
                        if batch_size >= MAX_BATCH or reported > MAX_BATCH:
                            raise ValueError(
                                f"Job Radar 查询命中 {reported} 条，超过本阶段单轮可验证读取上限 "
                                f"{MAX_BATCH} 条；未返回不完整的结果。"
                            )
                        batch_size = min(MAX_BATCH, max(batch_size * 2, reported))
                        continue
                    # 本类型已完整读完（未截断），记录其所有岗位 ID 与跳过数后进入下一类型。
                    collect(rows, meta)
                    break
                if remaining() <= 0:
                    break

            if not selected:
                return JobSearchResult(source=SOURCE, status=JobSearchStatus.EMPTY)

            # 仅为真正要返回的这一窗口调用官方 get_job；不批量加载所有命中详情。
            converted: list[Job] = []
            for row in selected:
                detailed = radar_queries.get_job(jobs_conn, text_conn, row["id"])
                if detailed is None:
                    # 候选命中后、读取详情前记录不存在属于快照/查询不一致，不静默丢行。
                    raise ValueError(f"Job Radar 详情读取缺少岗位 {row['id']}")
                converted.append(row_to_job(detailed))
        return JobSearchResult(source=SOURCE, status=JobSearchStatus.OK, jobs=converted)

    def search(self, query: JobQuery) -> JobSearchResult:
        """把适配器异常转为 failed/unavailable，不将失败包装成空结果。"""
        try:
            return self._search(query)
        except UNAVAILABLE_ERRORS as error:
            # 不把完整异常库路径/内部细节当用户界面文案，仅给出可排查的简短原因。
            if isinstance(error, local.NoData):
                detail = str(error).splitlines()[0].strip()[:220]
                return self._unavailable(
                    f"Job Radar 快照不可用：{detail or '未找到活动快照'}。请检查 JOBRADAR_HOME 和快照文件；"
                    "搜索不会自动下载，需先人工准备官方快照。"
                )
            detail = type(error).__name__
            return self._unavailable(
                f"Job Radar 本地快照无法读取（{detail}）。请检查 JOBRADAR_HOME、文件是否存在及读取权限。"
            )
        except Exception as error:
            # 非快照/文件类异常（官方查询错误、字段类型或格式不合要求等）算本次查询失败。
            detail = str(error).splitlines()[0].strip()[:220] if str(error).strip() else ""
            suffix = f"：{detail}" if detail else ""
            return self._failed(f"Job Radar 查询或数据解析失败（{type(error).__name__}）{suffix}")
