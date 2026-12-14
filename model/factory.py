"""按需创建模型，导入模块时不连接外部服务。"""
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from config import settings


def get_chat_model():
    key = settings.chat_api_key.get_secret_value()
    if not (key and settings.chat_model_name and settings.chat_base_url):
        raise ValueError("请在 .env 中补全三项 CHAT 配置")
    return ChatOpenAI(model=settings.chat_model_name, api_key=key,
                      base_url=settings.chat_base_url, temperature=settings.chat_temperature,
                      timeout=30, max_retries=1)


def get_embedding_model():
    if not settings.vectors_enabled:
        raise ValueError("建库需要配置 EMBEDDING")
    return OpenAIEmbeddings(model=settings.embedding_model_name,
                            api_key=settings.embedding_api_key.get_secret_value(),
                            base_url=settings.embedding_base_url, chunk_size=10,
                            check_embedding_ctx_length=settings.embedding_check_ctx_length)
