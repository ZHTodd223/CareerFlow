"""岗位探索功能的受控业务异常，统一由 API 错误映射返回。"""
from __future__ import annotations


class JobExplorationError(Exception):
    """岗位探索基础异常。"""


class JobSnapshotStaleError(JobExplorationError):
    """岗位快照与当前可信记录不一致，不能用于匹配或可信上下文。"""


class JobReferenceNotFoundError(JobExplorationError):
    """服务端可信岗位记录不存在，前端不得构造 Job 对象绕过。"""


class JobImportError(JobExplorationError):
    """手动导入流程中的可预期拒绝。"""


class JobImportConflictError(JobImportError):
    """手动导入记录已被其他操作更新（revision 不一致），旧请求不得覆写。"""


class JobExplorationInvalidRequestError(JobExplorationError):
    """请求参数不满足业务规则。"""


class JobRegistryPersistenceError(JobExplorationError):
    """可信岗位登记文件读写失败；原文件或原记录未被覆盖。"""
