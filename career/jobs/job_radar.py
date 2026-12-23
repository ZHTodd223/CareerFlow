"""Job Radar 官方本地快照适配器。

只使用已安装的 jobsearchradar 官方本地查询层：``local`` 定位活动快照并管理
读租约，``search_jobs`` 筛选/排序，``get_job`` 按返回窗口读取正文（同源内容
去重用）。不调用更新/下载，不新建搜索索引，也不在本地保存查询结果。
"""
import os
import sqlite3
import threading
from contextlib import closing, contextmanager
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


def _dedupe_key(row: dict) -> tuple | None:
    """同源重复岗位的保守精确键：正文和招聘条件必须全部相同。

    行须来自官方 get_job（包含完整 description/requirements）。不做模糊匹配、
    不改写原文；任一正文或要求缺失/空白时返回 None，表示这份记录不参与内容
    去重。URL、原始 ID 和观测时间不参与合并判断。
    """
    job_id = row.get("id")
    if not isinstance(job_id, str) or not job_id.strip():
        raise ValueError("上游岗位缺少有效 id")
    source_id = row.get("source_id")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("上游岗位缺少来源标识，不能确认同源重复键")
    company = row.get("company")
    title = row.get("title")
    if not isinstance(company, str) or not company.strip():
        raise ValueError("上游岗位缺少公司，不能确认重复键")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("上游岗位缺少标题，不能确认重复键")
    cities = _text_list(row.get("cities"), "cities")
    labels = _text_list([row.get("recruit_type")] if row.get("recruit_type") else [], "recruit_type")
    description = row.get("description")
    requirements = row.get("requirements")
    for value, field in ((description, "description"), (requirements, "requirements")):
        if value is not None and not isinstance(value, str):
            raise ValueError(f"上游岗位 {field} 不是字符串，不能确认重复键")
    # 保留正文原值（包括大小写/标点差异），只把地点标签作为集合；招聘条件
    # 进入键。身份、URL、发布日期和观测时间不参与，避免同岗重发或采集时间
    # 差异把完整内容相同的记录拆开。
    if not isinstance(description, str) or not description.strip():
        return None
    if not isinstance(requirements, str) or not requirements.strip():
        return None
    return (
        source_id,
        company.strip(),
        title.strip(),
        tuple(sorted(set(city.strip() for city in cities))),
        tuple(labels),
        row.get("grad_year"),
        row.get("batch"),
        row.get("degree_min"),
        row.get("department"),
        row.get("apply_end"),
        description,
        requirements,
    )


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


def resolve_jobradar_home(home: str | Path | None = None) -> str | None:
    """解析官方数据根目录（非 snapshots/<代>）；不创建或访问网络。"""
    if isinstance(home, str) and not home.strip():
        home = None
    if home is None:
        from config import settings

        home = settings.jobradar_home.strip() or os.environ.get("JOBRADAR_HOME", "").strip() or None
    if home is None:
        return None
    path = Path(home).expanduser()
    if not path.is_absolute():
        from config import ROOT

        path = ROOT / path
    return str(path.resolve())


@contextmanager
def official_jobradar_environment(home: str):
    """仅在受锁保护的同步代码块内切换官方 SDK 的进程环境根目录。

    官方 3.0.0 的 local/update 接口没有显式 home 参数。查询、更新和状态读
    共用此锁，避免同进程线程看到彼此的根目录；跨进程更新由官方快照文件锁
    保护，查询继续持有官方读租约。不要在这个同步上下文里递归进入同一锁。
    """
    with _ENVIRONMENT_LOCK:
        previous = os.environ.get("JOBRADAR_HOME")
        os.environ["JOBRADAR_HOME"] = str(home)
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop("JOBRADAR_HOME", None)
            else:
                os.environ["JOBRADAR_HOME"] = previous


class JobRadarProvider(JobProvider):
    """从人工准备好的官方快照查询，不下载、不改写快照或数据库。"""

    def __init__(self, home: str | Path | None = None):
        """home 为官方数据根目录，不是某代 snapshots 子目录；省略读配置。

        未显式传入时先读项目 Settings 的 ``JOBRADAR_HOME``，没有时再看进程环境变量。
        相对路径按项目根目录解析；这里只在搜索时检查目录，不创建或下载数据。
        """
        self._home_arg = home
        self._settings_source = None
        if home is None or (isinstance(home, str) and not home.strip()):
            # 捕获 Settings 单例（生产环境由设置中心原地更新）以支持保存后热生效；
            # 测试可能用临时命名空间替换 config.settings，捕获它保持隔离。
            from config import settings as configured_settings

            self._settings_source = configured_settings

    @property
    def home(self) -> str | None:
        """每次读取当前配置，保存新的数据目录后下一次查询即使用新值。"""
        if self._settings_source is None:
            return resolve_jobradar_home(self._home_arg)
        configured = getattr(self._settings_source, "jobradar_home", "")
        if isinstance(configured, str) and configured.strip():
            return resolve_jobradar_home(configured)
        env_home = os.environ.get("JOBRADAR_HOME", "").strip()
        if env_home:
            return resolve_jobradar_home(env_home)
        return None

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
        home = self.home
        if home is None:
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
        if not Path(home).is_dir():
            return self._unavailable(
                "Job Radar 快照根目录不存在或不可访问。请检查 JOBRADAR_HOME 配置；"
                "搜索不会自动下载或创建快照。"
            )
        if not (Path(home) / ".active.json").is_file() and not (Path(home) / "jobs.db").is_file():
            return self._unavailable(
                "Job Radar 快照尚未配置完整：数据根目录里找不到快照入口或 jobs.db。"
                "请先准备好官方快照；搜索不会自动下载。"
            )

        # 官方 home() 从环境变量 JOBRADAR_HOME 读取根目录；在容器内临时设置并在结束时恢复，
        # 不改写进程级配置，也不影响创建前的值。查询上下文不接受 snapshots/<代> 子目录。
        # 仅在查询本机快照时持锁（配置/参数校验在锁外）。官方 3.0.0 没有显式根目录
        # 参数，环境变量切换、选代、查询和恢复需要作为一个整体。
        with official_jobradar_environment(home):
            previous_index = os.environ.get("JOBRADAR_BUILD_SEARCH_INDEX")
            try:
                # local.snapshot 由官方维护读租约和活动代选择；它可能写锁文件，
                # 但本适配器自己打开的 jobs/text 连接都是只读。显式关闭官方建索引，
                # 不因运行环境碰巧设置了开关而在搜索时创建索引。
                os.environ["JOBRADAR_BUILD_SEARCH_INDEX"] = "0"
                with local.snapshot():
                    return self._query_snapshot(query)
            finally:
                if previous_index is None:
                    os.environ.pop("JOBRADAR_BUILD_SEARCH_INDEX", None)
                else:
                    os.environ["JOBRADAR_BUILD_SEARCH_INDEX"] = previous_index
    def _query_snapshot(self, query: JobQuery) -> JobSearchResult:
        selected: list[dict] = []
        # 在完整候选窗口上做身份与内容去重，再计数 offset。不同 offset 必须
        # 对同一批候选得出相同去重结果，不能把上一轮的 offset 跳过集合混进来。
        dedupe_keys: set[tuple] = set()
        seen: set[str] = set()
        skipped = 0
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
            # 仅本次查询重读截断窗口时复用详情，不跨查询/跨进程缓存。
            details: dict[str, dict] = {}

            def get_detail(job_id: str) -> dict:
                if job_id not in details:
                    detailed = radar_queries.get_job(jobs_conn, text_conn, job_id)
                    if detailed is None:
                        raise ValueError(f"Job Radar 详情读取缺少岗位 {job_id}")
                    details[job_id] = detailed
                return details[job_id]

            def collect(rows: list[dict]) -> tuple[bool, dict]:
                """在上一状态的副本上试算；截断重读时不提交这份中间结果。"""
                trial = {
                    "seen": set(seen), "keys": set(dedupe_keys), "skipped": skipped,
                    "selected": list(selected),
                }
                for row in rows:
                    job_id = row.get("id")
                    if not isinstance(job_id, str) or not job_id:
                        raise ValueError("上游岗位缺少有效 id")
                    if job_id in trial["seen"]:
                        continue
                    # 先读完整正文来判断内容是否相同；一份详情供窗口与重复键共用。
                    detailed = get_detail(job_id)
                    key = _dedupe_key(detailed)
                    if key is not None and key in trial["keys"]:
                        # 同公司、标题、地点与招聘条件，且完整职责/要求原文一致；
                        # 这是同源重复记录，保留先出现的原始 ID 与详情，不占页数。
                        trial["seen"].add(job_id)
                        continue
                    if key is not None:
                        trial["keys"].add(key)
                    trial["seen"].add(job_id)
                    if trial["skipped"] < query.offset:
                        trial["skipped"] += 1
                        continue
                    trial["selected"].append(detailed)
                    # need 是“跳过 offset 后还要取的窗口终点”，不是最终返回数量。
                    # 扩大上游候选窗口后，selected 可能包含需整体跳过的前 offset 条。
                    if len(trial["selected"]) >= query.limit:
                        return True, trial
                return False, trial

            # 官方没有 offset，limit 是“从头开始最多取多少行”。先读取前
            # offset+limit 条候选用完整正文去重，再取统一窗口；若截断后还不够，
            # 扩大重读该类型。首次请求与 offset 无关的大小在去重后仍保持正确。
            need = query.offset + query.limit

            def remaining():
                return need - skipped - len(selected)

            for bucket in type_buckets:
                if len(selected) >= query.limit:
                    break
                # 前面的类型已经消费了去重后的窗口；本类型只补尚未满足的剩余窗口。
                batch_size = remaining()
                while True:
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

                    full, trial = collect(rows)
                    if full:
                        seen = trial["seen"]
                        dedupe_keys = trial["keys"]
                        skipped = trial["skipped"]
                        selected = trial["selected"]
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
                    # 完整读完本类型才提交去重/跳过状态，再进入下一类型；
                    # 下一类型只需继续填尚未满足的统一窗口。
                    seen = trial["seen"]
                    dedupe_keys = trial["keys"]
                    skipped = trial["skipped"]
                    selected = trial["selected"]
                    break

            if not selected:
                return JobSearchResult(source=SOURCE, status=JobSearchStatus.EMPTY)

            # 详情已在 collect 读取用于精确去重；仅为最终窗口映射统一 Job。
            converted: list[Job] = []
            for detailed in selected:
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
