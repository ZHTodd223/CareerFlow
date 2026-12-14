"""只保留一个配置来源。环境变量覆盖项目根目录的 .env。"""
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent


class Settings(BaseSettings):
    """集中声明配置字段，由 Pydantic 加载并校验类型。

    相对项目根目录定位 .env，避免从不同工作目录启动时读错文件。
    未声明的环境文件字段会被忽略。
    """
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
        """检查嵌入配置，完整返回 True，全空返回 False，部分填写则报错。

        property 使调用方式为 settings.vectors_enabled，每次访问时执行检查。
        """
        fields = (self.embedding_api_key.get_secret_value(), self.embedding_base_url,
                  self.embedding_model_name)
        if any(fields) and not all(fields):
            raise ValueError("请补全或同时留空三项 EMBEDDING 配置")
        return all(fields)


settings = Settings()
