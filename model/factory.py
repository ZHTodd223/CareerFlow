"""按需创建模型，导入模块时不连接外部服务。"""
import os

from langchain_openai import ChatOpenAI, OpenAIEmbeddings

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

    _normalize_no_proxy()
    return ChatOpenAI(
        model=settings.chat_model_name,
        api_key=api_key,
        base_url=settings.chat_base_url,
        temperature=settings.chat_temperature,
        timeout=timeout,
        max_retries=max_retries,
    )


def get_embedding_model():
    """返回将文本转换为向量的客户端，缺少配置时抛 ValueError。

    chunk_size=10 表示一次提交的文本数量，与文档分块字符数无关。
    check_embedding_ctx_length 控制客户端是否先检查和处理文本长度，
    需按所用兼容接口的能力配置。
    """
    if not settings.vectors_enabled:
        raise ValueError("建库需要配置 EMBEDDING")

    _normalize_no_proxy()
    api_key = settings.embedding_api_key.get_secret_value()
    return OpenAIEmbeddings(
        model=settings.embedding_model_name,
        api_key=api_key,
        base_url=settings.embedding_base_url,
        chunk_size=10,
        check_embedding_ctx_length=settings.embedding_check_ctx_length,
    )
