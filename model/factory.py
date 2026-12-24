"""按需创建模型，导入模块时不连接外部服务。"""
import os

import httpx
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from career.settings.address import normalize_base_url
from config import settings


def _normalize_no_proxy():
    """去掉 NO_PROXY 中 IPv6 的外层方括号。

    httpx 会把带方括号的 [::1] 误当作域名，拼出非法代理规则导致客户端初始化失败。
    """
    for name in ("NO_PROXY", "no_proxy"):
        value = os.environ.get(name)
        if not value:
            continue

        raw_hosts = value.split(",")
        hosts = []
        for raw_host in raw_hosts:
            host = raw_host.strip()
            if not host:
                continue
            # 保持原有处理：只有以 [ 开头的项才去掉首尾的方括号字符。
            if host.startswith("["):
                host = host.strip("[]")
            hosts.append(host)
        os.environ[name] = ",".join(hosts)


def build_http_client(timeout: float) -> httpx.Client:
    """候选检测与正式模型调用共用的 HTTP 策略：不跟随重定向，代理环境一致。"""
    _normalize_no_proxy()
    return httpx.Client(timeout=httpx.Timeout(timeout), follow_redirects=False)


def build_chat_model(
    *,
    api_key: str,
    base_url: str,
    model_name: str,
    temperature: float = 0.3,
    timeout: float = 30,
    max_retries: int = 1,
    http_client=None,
):
    """用明确的候选字段构造 ChatOpenAI；不读取 .env，也不发起请求。

    设置中心测试候选连接时复用这里，而不是另写一套 OpenAI 兼容协议。
    """
    base_url = normalize_base_url(base_url)
    kwargs = {
        "model": model_name,
        "api_key": api_key,
        "base_url": base_url,
        "temperature": temperature,
        "timeout": timeout,
        "max_retries": max_retries,
    }
    if http_client is not None:
        kwargs["http_client"] = http_client
    return ChatOpenAI(**kwargs)


def get_chat_model(*, timeout: float = 30, max_retries: int = 1):
    """校验聊天配置，返回供 Agent 和 RAG 共用的 ChatOpenAI 对象。

    SecretStr 在常规展示时隐藏密钥，这里取原值交给客户端。
    此处创建客户端，实际请求发生在 invoke 等调用时。
    """
    api_key = settings.chat_api_key.get_secret_value()
    if not api_key:
        raise ValueError("请在 .env 中补全三项 CHAT 配置")
    if not settings.chat_model_name:
        raise ValueError("请在 .env 中补全三项 CHAT 配置")
    if not settings.chat_base_url:
        raise ValueError("请在 .env 中补全三项 CHAT 配置")

    base_url = normalize_base_url(settings.chat_base_url)
    client = build_http_client(timeout)
    try:
        return build_chat_model(
            api_key=api_key,
            base_url=base_url,
            model_name=settings.chat_model_name,
            temperature=settings.chat_temperature,
            timeout=timeout,
            max_retries=max_retries,
            http_client=client,
        )
    except Exception:
        client.close()
        raise


def build_embedding_model(
    *,
    api_key: str,
    base_url: str,
    model_name: str,
    check_embedding_ctx_length: bool = False,
    timeout: float | None = None,
    max_retries: int | None = None,
    http_client=None,
):
    """用明确的候选字段构造 OpenAIEmbeddings；不读取 .env，也不发起请求。"""
    base_url = normalize_base_url(base_url)
    kwargs = {
        "model": model_name,
        "api_key": api_key,
        "base_url": base_url,
        "chunk_size": 10,
        "check_embedding_ctx_length": check_embedding_ctx_length,
    }
    if timeout is not None:
        kwargs["request_timeout"] = timeout
    if max_retries is not None:
        kwargs["max_retries"] = max_retries
    if http_client is not None:
        kwargs["http_client"] = http_client
    return OpenAIEmbeddings(**kwargs)


def get_embedding_model():
    """返回将文本转换为向量的客户端，缺少配置时抛 ValueError。

    chunk_size=10 表示一次提交的文本数量，与文档分块字符数无关。
    check_embedding_ctx_length 控制客户端是否先检查和处理文本长度，
    需按所用兼容接口的能力配置。
    """
    if not settings.vectors_enabled:
        raise ValueError("建库需要配置 EMBEDDING")

    base_url = normalize_base_url(settings.embedding_base_url)
    api_key = settings.embedding_api_key.get_secret_value()
    client = build_http_client(30)
    try:
        return build_embedding_model(
            api_key=api_key,
            base_url=base_url,
            model_name=settings.embedding_model_name,
            check_embedding_ctx_length=settings.embedding_check_ctx_length,
            http_client=client,
        )
    except Exception:
        client.close()
        raise