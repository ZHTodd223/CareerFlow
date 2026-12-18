"""A3 HTTP 接口层：只负责请求校验、服务调用和异常映射。"""
from career.api.app import create_app

__all__ = ["create_app"]
