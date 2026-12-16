"""统一岗位数据源接口。"""
from abc import ABC, abstractmethod

from career.jobs.models import JobQuery, JobSearchResult


class JobProvider(ABC):
    """岗位来源适配器的最小接口。

    子类负责认证、请求或本地查询、分页和字段转换，只向上层返回 JobQuery /
    JobSearchResult。若来源未配置或不可用，返回 status=unavailable；来源请求或
    解析失败返回 status=failed，两者都必须带非空的可读 message；查询成功无岗位
    返回 status=empty。这些情况不要用异常交给上层猜测，也不要把失败包装成空结果。
    认证信息只在适配器内部使用，不写入 message 或日志。详情查询、刷新等方法等
    确有共同需求再增加。
    """

    @abstractmethod
    def search(self, query: JobQuery) -> JobSearchResult:
        """按统一查询返回统一结果；不要求所有来源提供相同完整度的字段。"""
        raise NotImplementedError
