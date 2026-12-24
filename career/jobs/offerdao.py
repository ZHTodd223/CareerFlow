"""OfferDao 官方 REST API 的岗位搜索适配器。

只查公开的岗位搜索接口，不抓网页、不调用联系方式或发布接口。官方类型和城市
筛选只看顶层卡片，不能保证覆盖多岗位卡片的各子岗位；因此按关键词读取候选，
在本地展开 positions、核对每个子岗位，再按统一 offset/limit 取窗口。
"""
import json
import re
from datetime import date
from urllib.parse import quote, urlsplit

import httpx
from pydantic import SecretStr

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

SOURCE = "offerdao"
BASE_URL = "https://offerdao.ai"
SEARCH_PATH = "/api/v1/postings/search"
DETAIL_URL = "https://offerdao.ai/j/"

# 官方搜索每页最多接受 30；仍以响应回显的 limit 为准，不假定客户端值生效。
PAGE_LIMIT = 30
# 不使用官方 employment_type/location 的顶层筛选：只按关键词读取候选，再逐个展开
# 子岗位做本地筛选。这样既不会漏掉非首个子岗位，也不会把顶层类型借给子岗位。
DEFAULT_MAX_REQUESTS = 8
DEFAULT_MAX_SCAN = 240
MAX_REQUESTS_ALLOWED = 12
MAX_SCAN_ALLOWED = 360
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_TIMEOUT_SECONDS = 60.0
# 接口实测到 offset=2000 仍可查，但不是统一查询需要的全量抓取授权。
MAX_SOURCE_OFFSET = 2000

RECRUIT_LABELS = {
    "实习": RecruitType.INTERN,
    "校招": RecruitType.CAMPUS,
    "社招": RecruitType.SOCIAL,
    "正式": RecruitType.FULL_TIME,
    "兼职": RecruitType.PART_TIME,
}


class OfferDaoError(Exception):
    """Provider 自己产生的可读异常；只在适配器内用于把失败原因交回四态结果。"""


class _NoMatch(Exception):
    """200 且候选完整读完确实无匹配；不等于网络失败或额度用尽。"""


def _parse_date(value: object) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise OfferDaoError("岗位发布日期格式不合法")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise OfferDaoError("岗位发布日期格式不合法") from None


def _http_url(value: object) -> str | None:
    """只接受 HTTP(S) 地址；坏链接按缺失处理，不拖垮或污染整批结果。"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = urlsplit(text)
        _ = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme.lower() not in ("http", "https")
        or not parsed.hostname
        or any(char.isspace() for char in text)
    ):
        return None
    return text


def _clean_text(value: object) -> str | None:
    """正文和要求按来源原文保留；只把缺失/空白归 None，不改写正文。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise OfferDaoError("岗位正文或要求不是字符串")
    return value if value.strip() else None


def _labels(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise OfferDaoError("岗位招聘类型不是字符串列表")
    labels: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise OfferDaoError("岗位招聘类型不是字符串列表")
        cleaned = item.strip()
        if cleaned and cleaned not in labels:
            labels.append(cleaned)
    return labels


def _types(labels: list[str]) -> list[RecruitType]:
    """保留混合标签；未认识的原值映射 other，不丢掉也不猜成实习。"""
    return list(dict.fromkeys(RECRUIT_LABELS.get(label, RecruitType.OTHER) for label in labels))


def _cities(value: object) -> list[str]:
    """拆分实时响应中出现的地点格式，保留可确认标签；括号中的补充说明不当城市。"""
    if value is None:
        return []
    if not isinstance(value, str):
        raise OfferDaoError("工作地点不是字符串")
    # 实测有 北京 / 上海、北京·上海、北京、上海、北京（海淀） 等；括号可能含
    # “可远程”等备注，不能把它提升为岗位标签，也不能拿它当城市。
    without_notes = re.sub(r"[（(][^）)]*[）)]", " ", value)
    labels: list[str] = []
    for part in re.split(r"[/、,，·]+", without_notes):
        item = part.strip()
        if item and item not in labels:
            labels.append(item)
    return labels


def _matches_type(labels: list[str], requested: list[RecruitType]) -> bool:
    """统一类型为任一；未知来源标签不匹配任何指定类型。"""
    if not requested:
        return True
    return any(item in requested for item in _types(labels))


def _matches_city(cities: list[str], requested: list[str]) -> bool:
    """本地按规范化标签筛选；地带前缀如 上海张江 可确认，任意子串不算。"""
    if not requested:
        return True
    for wanted in requested:
        for city in cities:
            if city == wanted or city.startswith(wanted):
                return True
    return False


def _parse_positions(value: object) -> list[dict]:
    """positions 是 JSON 字符串；空/null 为单岗位卡片，合法空列表也按单岗位。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return []
    if not isinstance(value, str):
        raise OfferDaoError("岗位卡片的 positions 不是 JSON 字符串")
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        raise OfferDaoError("岗位卡片的 positions 不是合法 JSON") from None
    if not isinstance(parsed, list):
        raise OfferDaoError("岗位卡片的 positions 不是列表")
    for position in parsed:
        if not isinstance(position, dict):
            raise OfferDaoError("岗位卡片的 positions 含非对象项")
    return parsed


def _text_field(row: dict, field: str, *, required: bool = False) -> str | None:
    value = row.get(field)
    if value is None:
        if required:
            raise OfferDaoError(f"岗位缺少 {field}")
        return None
    if not isinstance(value, str) or not value.strip():
        if required:
            raise OfferDaoError(f"岗位缺少 {field}")
        return None
    return value.strip() if required else value


def card_to_jobs(card: dict) -> list[Job]:
    """把一张岗位卡转成统一岗位；子岗位只取自己的类型、标题、职责和要求。"""
    posting_id = card.get("posting_id")
    if not isinstance(posting_id, str) or not posting_id.strip():
        raise OfferDaoError("岗位卡片缺少有效 posting_id")
    posting_id = posting_id.strip()
    org = _text_field(card, "organization", required=True)
    # 卡片级字段：子岗位没有独立日期/地点/发布字段，按 P2-02-B 共用卡片信息；
    # 子岗位自己的标题、类型、职责、要求绝不从顶层补。
    cities = _cities(card.get("location"))
    published = _parse_date(card.get("published_at"))
    validity_note = _clean_text(card.get("valid_period"))
    source_url = _http_url(card.get("source_url"))
    detail_url = f"{DETAIL_URL}{quote(posting_id, safe='')}"
    positions = _parse_positions(card.get("positions"))
    rows = positions if positions else [None]
    jobs: list[Job] = []
    for index, position in enumerate(rows):
        if position is None:
            title = _text_field(card, "role", required=True)
            labels = _labels(card.get("employment_type"))
            body = _clean_text(card.get("description"))
            needs = _clean_text(card.get("requirements"))
            source_job_id = posting_id
        else:
            title = _text_field(position, "role", required=True)
            labels = _labels(position.get("employment_type"))
            body = _clean_text(position.get("description"))
            needs = _clean_text(position.get("requirements"))
            source_job_id = f"{posting_id}#{index}"
        jobs.append(Job(
            source=SOURCE,
            source_job_id=source_job_id,
            title=title,
            company=org,
            cities=list(cities),
            recruit_types=_types(labels),
            recruit_labels=labels,
            description=body,
            requirements=needs,
            published_at=published,
            # 来源没有观测时间；不能拿发布/审核/续期/当前时间补出 recent。
            observed_at=None,
            freshness=JobFreshness.UNKNOWN,
            status=JobStatus.UNKNOWN,
            validity_note=validity_note,
            source_url=source_url,
            detail_url=detail_url,
            apply_url=None,
        ))
    return jobs


class OfferDaoProvider(JobProvider):
    """从官方 REST search 读取卡片，在本地展开、筛选、去重并分页。"""

    def __init__(
        self,
        api_key: object | None = None,
        *,
        base_url: str = BASE_URL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_requests: int = DEFAULT_MAX_REQUESTS,
        max_scan: int = DEFAULT_MAX_SCAN,
        client_factory=None,
    ):
        """Key 省略时读 Settings；测试可注入 Key、URL、额度及 httpx 客户端工厂。

        只传来自 SecretStr 的值，不从响应或查询参数取 Key；Key 不存实例明文属性。
        """
        if timeout <= 0 or timeout > MAX_TIMEOUT_SECONDS:
            raise ValueError(f"OfferDao 超时须在 0–{MAX_TIMEOUT_SECONDS} 秒内")
        if isinstance(max_requests, bool) or not 1 <= max_requests <= MAX_REQUESTS_ALLOWED:
            raise ValueError(f"OfferDao 单次查询最多请求次数须为 1–{MAX_REQUESTS_ALLOWED}")
        if isinstance(max_scan, bool) or not 1 <= max_scan <= MAX_SCAN_ALLOWED:
           raise ValueError(f"OfferDao 单次查询最多读取条数须为 1–{MAX_SCAN_ALLOWED}")
        key_value: str | None = None
        self._api_key_explicit = api_key is not None
        self._settings_source = None
        if api_key is not None:
            if hasattr(api_key, "get_secret_value"):
                api_key = api_key.get_secret_value()
            if isinstance(api_key, str) and api_key.strip():
                key_value = api_key.strip()
        else:
            from config import settings

            # 保存当前 Settings 单例（生产环境会被设置中心原地更新）；测试可能
            # 用临时命名空间替换 config.settings，捕获它可保持测试隔离。
            self._settings_source = settings
            configured = settings.offerdao_api_key
            value = configured.get_secret_value() if hasattr(configured, "get_secret_value") else configured
            if isinstance(value, str) and value.strip():
                key_value = value.strip()
        self._api_key = SecretStr(key_value) if key_value is not None else None
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_requests = max_requests
        self._max_scan = max_scan
        self._client_factory = client_factory or self._http_client

    @staticmethod
    def _http_client(timeout: float):
        return httpx.Client(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
            trust_env=False,
        )

    def _current_api_key(self) -> SecretStr | None:
        """显式注入的 Key 不变；否则读取捕获的 Settings 当前值以支持热更新。"""
        if self._api_key_explicit or self._settings_source is None:
            return self._api_key
        configured = getattr(self._settings_source, "offerdao_api_key", None)
        value = configured.get_secret_value() if hasattr(configured, "get_secret_value") else configured
        if isinstance(value, str) and value.strip():
            return SecretStr(value.strip())
        return None

    def _unavailable(self, message: str) -> JobSearchResult:
        return JobSearchResult(source=SOURCE, status=JobSearchStatus.UNAVAILABLE, message=message)

    def _failed(self, message: str) -> JobSearchResult:
        return JobSearchResult(source=SOURCE, status=JobSearchStatus.FAILED, message=message)

    def _request_page(self, client: httpx.Client, params: dict, count: int, api_key: SecretStr | None = None) -> dict:
        """每次只发一页；不自动重试，让 401/403/429/5xx 保持真实结果。"""
        key = api_key if api_key is not None else self._api_key
        if key is None:
            raise OfferDaoError("OfferDao 尚未配置 API Key")
        headers = {
            "Authorization": f"Bearer {key.get_secret_value()}",
            "Accept": "application/json",
        }
        try:
            response = client.get(
                self._base_url + SEARCH_PATH,
                params=params,
                headers=headers,
                timeout=self._timeout,
            )
        except httpx.TimeoutException:
            raise OfferDaoError(f"OfferDao 请求超时（第 {count} 次请求）。已停止本次查询，不自动重试。") from None
        except httpx.RequestError:
            raise OfferDaoError(f"OfferDao 连接失败（第 {count} 次请求）。已停止本次查询，不自动重试。") from None
        status = response.status_code
        try:
            payload = response.json()
        except (ValueError, UnicodeDecodeError, httpx.HTTPError):
            payload = None
        error_code = payload.get("error") if isinstance(payload, dict) else None
        if status in (401, 403):
            return {"error": "auth", "status": status, "code": error_code}
        if status == 429:
            return {"error": "rate", "status": status, "code": error_code}
        if status >= 500:
            return {"error": "server", "status": status}
        if status != 200:
            return {"error": "http", "status": status, "code": error_code}
        if not isinstance(payload, dict):
            raise OfferDaoError("OfferDao 返回的 JSON 不是对象")
        return {"payload": payload, "status": status}

    def _check_page(
        self, payload: dict, requested_offset: int, expected_total: int | None,
    ) -> tuple[list, int, int, int]:
        items = payload.get("items")
        total = payload.get("total")
        limit = payload.get("limit")
        offset = payload.get("offset")
        for name, value in (("total", total), ("limit", limit), ("offset", offset)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise OfferDaoError(f"OfferDao 分页响应 {name} 缺失或不是非负整数")
        if not isinstance(items, list):
            raise OfferDaoError("OfferDao 响应 items 不是列表")
        # 实测请求 101 被静默限为 30；按响应自己的 limit/offset 继续。若回显和
        # 实际返回量不一致、未带有效偏移或缺字段，则不按客户端猜测硬拼分页。
        if not 1 <= limit <= PAGE_LIMIT:
            raise OfferDaoError("OfferDao 响应 limit 非法或超过已支持的单页上限")
        if offset != requested_offset:
            raise OfferDaoError("OfferDao 分页响应的 offset、limit 或总数与实际返回不一致")
        if total < offset or len(items) > min(limit, total - offset):
            raise OfferDaoError("OfferDao 分页响应的 limit、总数与实际返回不一致")
        if expected_total is not None and total != expected_total:
            raise OfferDaoError("OfferDao 翻页期间 total 发生变化，无法确认分页完整性。")
        return items, total, limit, offset

    def _collect_window(self, client: httpx.Client, query: JobQuery) -> list[Job]:
        # 先按唯一岗位身份本地去重；offset 只在展开、类型/城市筛选和去重之后计数。
        base_params = {"limit": PAGE_LIMIT, "sort_by": "published", "order": "desc"}
        if query.keyword:
            base_params["q"] = query.keyword
        cards_seen = 0
        requests = 0
        selected: list[Job] = []
        seen_jobs: set[str] = set()
        skipped = 0
        # 官方 location 一次只做一个子串条件。多城市分别取候选（每个都是本地确认
        # 的候选集），跨城市只对通过本地筛选的岗位按 source_job_id 去重；offset
        # 在合并结果上统一计数。第一个城市够返回窗口时不会请求后续城市。
        for city in query.cities or [None]:
            if len(selected) >= query.limit:
                break
            # 服务端地点是子串，可能带出一条只在“括号备注”里提到本城、本地却不
            # 匹配的卡片；不能提前记入全局 seen_cards，否则可能丢掉后续城市的真命中。
            seen_cards_in_city: set[str] = set()
            params_base = dict(base_params)
            if city is not None:
                params_base["location"] = city
            offset = 0
            expected_total: int | None = None
            stream_seen: set[str] = set()
            page_fingerprints: set[tuple] = set()
            while True:
                if requests >= self._max_requests or cards_seen >= self._max_scan:
                    raise OfferDaoError(
                        f"OfferDao 本次查询已达到最多 {self._max_requests} 次请求或最多 {self._max_scan} 条候选限制，"
                        "无法继续确认统一窗口；未返回不完整结果。"
                    )
                requests += 1
                page = self._request_page(client, {**params_base, "offset": offset}, requests)
                if page.get("error") == "auth":
                    if page.get("code") == "missing_api_key":
                        raise OfferDaoError(
                            f"OfferDao 未接受 API Key（HTTP {page['status']}）。请检查本机 OFFERDAO_API_KEY 配置；未自动重试。"
                        )
                    if page["status"] == 401:
                        raise OfferDaoError(
                            f"OfferDao 认证失败（HTTP {page['status']}）。请检查本机 OFFERDAO_API_KEY 是否失效或填写错误；"
                            "未重试，认证信息未写入结果。"
                        )
                    raise OfferDaoError(
                        f"OfferDao 无权限（HTTP {page['status']}）。请检查该 API Key 是否有搜索权限；未自动重试。"
                    )
                if page.get("error") == "rate":
                    raise OfferDaoError("OfferDao 限流或额度不足（HTTP 429）。请稍后再试或检查个人 API Key 额度；未自动重试。")
                if page.get("error") == "server":
                    raise OfferDaoError(f"OfferDao 服务异常（HTTP {page['status']}）。请稍后再试，未自动重试。")
                if page.get("error") == "http":
                    if page.get("code") == "offset_too_large":
                        raise OfferDaoError(
                            "OfferDao 官方 offset 参数过大（该来源的分页上限不足以确认所需窗口），未返回不完整结果。"
                        )
                    raise OfferDaoError(f"OfferDao 请求未成功（HTTP {page['status']}），未返回不完整结果。")

                items, total, limit, reported_offset = self._check_page(page["payload"], offset, expected_total)
                expected_total = total
                if not items:
                    if offset < total:
                        raise OfferDaoError("OfferDao 在总数尚未读完时返回空页，分页异常。")
                    break
                if offset < total and len(items) < min(limit, total - offset):
                    raise OfferDaoError("OfferDao 返回页大小小于 limit 与剩余总数，分页异常。")
                ids: list[str] = []
                for item in items:
                    if not isinstance(item, dict):
                        raise OfferDaoError("OfferDao 岗位列表项不是对象")
                    posting_id = item.get("posting_id")
                    if not isinstance(posting_id, str) or not posting_id.strip():
                        raise OfferDaoError("OfferDao 岗位卡片缺少有效 posting_id")
                    ids.append(posting_id.strip())
                fingerprint = (total, tuple(ids))
                if fingerprint in page_fingerprints:
                    raise OfferDaoError("OfferDao 分页重复返回相同卡片，offset 没有前进。")
                page_fingerprints.add(fingerprint)
                new_stream_cards = set(ids) - stream_seen
                stream_seen.update(ids)
                if not new_stream_cards and offset + len(items) < total:
                    raise OfferDaoError("OfferDao 分页没有出现新卡片，offset 没有前进。")
                for item in items:
                    card_id = item["posting_id"].strip()
                    if card_id in seen_cards_in_city:
                        continue
                    if cards_seen >= self._max_scan:
                        raise OfferDaoError(
                            f"OfferDao 本次查询已达到最多 {self._max_scan} 条候选限制，无法继续确认统一窗口；"
                            "未返回不完整结果。"
                        )
                    seen_cards_in_city.add(card_id)
                    cards_seen += 1
                    jobs = card_to_jobs(item)
                    for job in jobs:
                        if not _matches_type(job.recruit_labels, query.recruit_types):
                            continue
                        # 筛选按“当前这一个城市”做；不能用整个 query.cities 并集放行，
                        # 否则第一个城市候选中的其他城市岗位会被提前选中、破坏分城顺序。
                        if city is not None and not _matches_city(job.cities, [city]):
                            continue
                        if job.source_job_id in seen_jobs:
                            continue
                        seen_jobs.add(job.source_job_id)
                        if skipped < query.offset:
                            skipped += 1
                        else:
                            selected.append(job)
                            if len(selected) >= query.limit:
                                return selected
                offset = reported_offset + len(items)
                if offset >= total:
                    break
                if offset > MAX_SOURCE_OFFSET:
                    raise OfferDaoError(
                        f"OfferDao 官方分页上限不足以确认所需窗口（offset={offset}，"
                        f"最大支持 {MAX_SOURCE_OFFSET}）；未返回不完整结果。"
                    )

        if not selected:
            raise _NoMatch
        return selected

    def search(self, query: JobQuery) -> JobSearchResult:
        # 设置中心保存后：未显式注入 Key 的 Provider 在下次查询时使用新值。
        self._api_key = self._current_api_key()
        if self._api_key is None:
            return self._unavailable(
                "OfferDao 尚未配置。请在本机 .env 设置 OFFERDAO_API_KEY（个人 API Key）；未发送请求。"
            )
        try:
            with self._client_factory(self._timeout) as client:
                jobs = self._collect_window(client, query)
        except _NoMatch:
            return JobSearchResult(source=SOURCE, status=JobSearchStatus.EMPTY)
        except OfferDaoError as error:
            return self._failed(str(error))
        except (httpx.HTTPError, httpx.InvalidURL):
            return self._failed("OfferDao 网络请求或响应读取失败，已停止本次查询，未自动重试。")
        except Exception as error:
            # 不把原始响应、请求头或字符串化敏感对象带回给上层。
            return self._failed(f"OfferDao 查询或数据解析失败（{type(error).__name__}），未返回不完整结果。")
        return JobSearchResult(source=SOURCE, status=JobSearchStatus.OK, jobs=jobs)

    def probe(self) -> tuple[bool, str]:
        """最小连接检测：只读 1 条岗位列表，不展开搜索、不写任何业务记录。"""
        key = self._current_api_key()
        if key is None:
            return False, "OfferDao 尚未配置 API Key，未发送请求。"
        try:
            with self._client_factory(self._timeout) as client:
                page = self._request_page(client, {"limit": 1, "offset": 0}, 1, api_key=key)
        except OfferDaoError as error:
            return False, str(error)
        except (httpx.HTTPError, httpx.InvalidURL):
            return False, "OfferDao 网络请求失败，未自动重试。"
        except Exception as error:
            return False, f"OfferDao 连接检测失败（{type(error).__name__}）。"
        kind = page.get("error")
        if kind == "auth":
            return False, f"OfferDao 认证失败或无权限（HTTP {page.get('status')}），请检查 API Key。"
        if kind == "rate":
            return False, "OfferDao 限流或额度不足（HTTP 429），请稍后再试。"
        if kind == "server":
            return False, f"OfferDao 服务异常（HTTP {page.get('status')}）。"
        if kind == "http":
            return False, f"OfferDao 请求未成功（HTTP {page.get('status')}）。"
        payload = page.get("payload")
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            return False, "OfferDao 响应格式不符合预期，未确认连接成功。"
        return True, "OfferDao 认证成功，官方岗位搜索服务可用（仅检测，未登记岗位）。"
