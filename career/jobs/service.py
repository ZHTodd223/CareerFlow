"""双来源岗位查询服务：只合并成功结果，不合并或重排不同来源的岗位身份。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from career.jobs.job_radar import JobRadarProvider
from career.jobs.models import Job, JobQuery, JobSearchResult, JobSearchStatus
from career.jobs.offerdao import OfferDaoProvider
from career.jobs.provider import JobProvider

SOURCE_ORDER = ("job_radar", "offerdao")
SOURCE_LABELS = {"job_radar": "Job Radar", "offerdao": "OfferDao"}


@dataclass(frozen=True)
class JobServiceResult:
    """一次多来源查询的结果；每个来源各自保留完整 JobSearchResult。"""

    query: JobQuery
    sources: tuple[str, ...]
    results: dict[str, JobSearchResult]

    @property
    def jobs(self) -> list[Job]:
        """仅合并状态为 ok 的岗位，保持来源顺序和来源内顺序，不做跨来源去重。"""
        jobs: list[Job] = []
        for source in self.sources:
            result = self.results[source]
            if result.status == JobSearchStatus.OK:
                jobs.extend(result.jobs)
        return jobs


class JobService:
    """按需查询 Job Radar 和 OfferDao，隔离单个来源的异常。"""

    def __init__(self, providers: dict[str, JobProvider] | None = None):
        if providers is None:
            providers = {
                "job_radar": JobRadarProvider(),
                "offerdao": OfferDaoProvider(),
            }
        if not providers or any(source not in SOURCE_LABELS for source in providers):
            raise ValueError("JobService 至少需要一个已支持的岗位来源")
        self.providers = dict(providers)

    def _search_provider(self, source: str, query: JobQuery) -> JobSearchResult:
        """单来源边界：适配器意外抛错也只影响这一来源，不把异常抛给页面线程。"""
        try:
            result = self.providers[source].search(query)
            if not isinstance(result, JobSearchResult):
                raise TypeError("来源未返回 JobSearchResult")
            if result.source != source:
                raise ValueError("来源结果标识与查询来源不一致")
            return result
        except Exception as error:
            return JobSearchResult(
                source=source,
                status=JobSearchStatus.FAILED,
                message=f"{SOURCE_LABELS[source]} 查询异常（{type(error).__name__}）。该来源本次未返回结果，其他来源不受影响。",
            )

    def search(self, query: JobQuery, sources: list[str] | tuple[str, ...] | None = None) -> JobServiceResult:
        """查询选中的来源；默认使用全部已配置来源。

        `query` 原样传给每个来源，因此每源独立应用同一个 `limit`/`offset`；
        双源合计最多为 `limit × 来源数`，并不是跨来源去重后的全局分页。
        """
        if sources is not None and not isinstance(sources, (list, tuple)):
            raise ValueError("sources 必须是数据源代码列表或元组")
        if sources is None:
            selected = tuple(self.providers)
        else:
            selected = tuple(dict.fromkeys(sources))
            if not selected:
                raise ValueError("请至少选择一个数据源")
            if any(source not in self.providers for source in selected):
                raise ValueError("所选数据源未配置")

        if len(selected) == 1:
            source = selected[0]
            results = {source: self._search_provider(source, query)}
        else:
            # 最多两个来源，各占一个工作线程。只在工作线程调用数据源，不触碰 Streamlit。
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="job-source") as executor:
                futures = {
                    source: executor.submit(self._search_provider, source, query)
                    for source in selected
                }
                results = {source: futures[source].result() for source in selected}
        return JobServiceResult(query=query, sources=selected, results=results)
