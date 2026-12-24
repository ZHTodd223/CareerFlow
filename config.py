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
    # 长期偏好记忆（偏好向量集合与 save_memory / recall_memory 工具）总开关；
    # 默认开启以保持原行为。关闭不删除任何既有偏好或向量。
    long_term_memory_enabled: bool = True
    max_history_turns: int = Field(default=10, ge=1)
    top_k: int = Field(default=3, ge=1)
    # Job Radar 官方数据根目录（其 SDK 读取 JOBRADAR_HOME）。留空表示未配置。
    jobradar_home: str = ""
    # API 进程内的每日更新开关，时间使用北京时间。
    jobradar_auto_update: bool = False
    jobradar_update_hour: int = Field(default=6, ge=0, le=23)
    jobradar_update_minute: int = Field(default=0, ge=0, le=59)
    # 进程休眠/短暂卡顿后，错过的执行允许延迟多少秒（正整数；0 会被 APScheduler 拒绝）；更大的误点不追补。
    jobradar_update_misfire_grace_seconds: int = Field(default=300, ge=1, le=86400)
    # OfferDao 个人 API Key；空白表示未配置，不发送请求。SecretStr 避免默认打印泄露。
    offerdao_api_key: SecretStr = SecretStr("")
    # A2/A3 业务仓储装配：默认 memory；mysql 时复用 CAREERFLOW_MYSQL_* 配置。
    # Streamlit 与 FastAPI 都从同一个 Settings 读取，环境变量优先于 .env。
    careerflow_storage_backend: str = "memory"
    careerflow_mysql_host: str = "127.0.0.1"
    careerflow_mysql_port: int = 3306
    careerflow_mysql_user: str = "root"
    careerflow_mysql_password: SecretStr = SecretStr("")
    careerflow_mysql_database: str = "careerflow"
    # 助手会话/消息/实时授权 SQLite 路径；留空使用项目 .runtime/assistant.db。
    careerflow_assistant_db: str = ""
    # 简历草稿/不可变确认快照/PDF 原件 SQLite 路径；留空使用 .runtime/resume.db。
    careerflow_resume_db: str = ""
    # 可信岗位登记文件路径；留空使用项目 .runtime/job_exploration_trusted_jobs.json。
    careerflow_trusted_jobs_file: str = ""
    # 工作流检查点 SQLite 路径；留空使用 .runtime/workflows/checkpoint.db。
    careerflow_workflow_checkpoint_file: str = ""
    # 可信宿主令牌：仅受信任的本地宿主进程用它调用 /trusted-resume、/trusted-jobs。
    # 留空时两个接口一律拒绝（403），普通浏览器请求不能注入已确认简历或岗位快照。
    careerflow_host_token: SecretStr = SecretStr("")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """优先级：显式初始化参数 > 页面持久化配置 > 环境变量 > .env > 默认值。

        持久化配置必须高于环境变量与 .env，避免页面保存成功后又被旧配置覆盖；
        命令行/测试显式传入的初始化参数仍最高，保持现有调用兼容。
        """
        from career.settings.store import persisted_settings_values

        return (
            init_settings,
            persisted_settings_values,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    @property
    def vectors_enabled(self) -> bool:
        """检查嵌入配置，完整返回 True，全空返回 False，部分填写则报错。

        property 使调用方式为 settings.vectors_enabled，每次访问时执行检查。
        """
        has_api_key = bool(self.embedding_api_key.get_secret_value())
        has_base_url = bool(self.embedding_base_url)
        has_model_name = bool(self.embedding_model_name)

        has_any_field = has_api_key or has_base_url or has_model_name
        has_all_fields = has_api_key and has_base_url and has_model_name
        # 部分填写通常是配置遗漏，明确报错比静默退回基础对话更容易排查。
        if has_any_field and not has_all_fields:
            raise ValueError("请补全或同时留空三项 EMBEDDING 配置")
        return has_all_fields


settings = Settings()