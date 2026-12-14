"""只保留一个配置来源。环境变量覆盖项目根目录的 .env。"""
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    chat_api_key: SecretStr = SecretStr("")
    chat_base_url: str = ""
    chat_model_name: str = ""
    chat_temperature: float = 0.3
    embedding_api_key: SecretStr = SecretStr("")
    embedding_base_url: str = ""
    embedding_model_name: str = ""
    embedding_check_ctx_length: bool = False
    max_history_turns: int = Field(default=10, ge=1)
    top_k: int = Field(default=3, ge=1)

    @property
    def vectors_enabled(self) -> bool:
        fields = (self.embedding_api_key.get_secret_value(), self.embedding_base_url,
                  self.embedding_model_name)
        if any(fields) and not all(fields):
            raise ValueError("请补全或同时留空三项 EMBEDDING 配置")
        return all(fields)


settings = Settings()
