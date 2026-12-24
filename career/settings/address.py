"""API Base URL 的共享安全校验：候选检测与正式模型调用使用同一规则。

允许合法的本地/私有 OpenAI 兼容服务（localhost、环回、内网地址）；只拒绝非 http(s)、
带凭据/查询/片段、控制字符以及云元数据地址等不必要目标。
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


class BaseUrlError(ValueError):
    """Base URL 不符合允许的协议或目标范围。"""


def normalize_base_url(value: str) -> str:
    url = (value or "").strip()
    if not url:
        raise BaseUrlError("请填写 API Base URL。")
    if len(url) > 2048 or any(ord(char) < 0x20 or char == " " for char in url):
        raise BaseUrlError("API Base URL 格式不合法。")
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise BaseUrlError("API Base URL 格式不合法。") from None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise BaseUrlError("API Base URL 只支持 http 或 https 地址。")
    if parsed.username is not None or parsed.password is not None:
        raise BaseUrlError("API Base URL 不能包含用户名或密码。")
    if parsed.query or parsed.fragment:
        raise BaseUrlError("API Base URL 不能包含查询参数或片段。")
    host = parsed.hostname.lower()
    if host == "metadata.google.internal":
        raise BaseUrlError("该地址属于本地元数据服务，禁止作为模型服务地址。")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if address.version == 6 and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if address.is_link_local:
            raise BaseUrlError("不允许使用链路本地/云元数据地址作为模型服务地址。")
    return url.rstrip("/")


__all__ = ["BaseUrlError", "normalize_base_url"]