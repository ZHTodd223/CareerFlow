"""A2 持久化错误层次（全部继承 RepositoryError）。"""


class RepositoryError(Exception):
    """持久化层可向调用方说明的错误基类。"""


class ApplicationDuplicateError(RepositoryError):
    """同一用户下同一岗位已经存在投递记录。"""


class ApplicationTransitionError(RepositoryError):
    """投递状态转换不在允许的状态机内。"""


class RepositoryUnavailableError(RepositoryError):
    """MySQL 连接或事务因可用性原因失败。"""


class ApplicationNotFoundError(RepositoryError):
    """按身份更新投递记录时记录不存在。"""


class MaterialNotFoundError(RepositoryError):
    """按 material_id 更新材料记录时记录不存在。"""


class MaterialConflictError(RepositoryError):
    """材料版本或确认状态已变化，本次写入基于过期快照。"""


__all__ = [
    "ApplicationDuplicateError",
    "ApplicationNotFoundError",
    "ApplicationTransitionError",
    "MaterialConflictError",
    "MaterialNotFoundError",
    "RepositoryError",
    "RepositoryUnavailableError",
]
