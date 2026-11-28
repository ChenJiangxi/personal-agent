from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./data/agent.db"
    jwt_secret: str
    jwt_days: int = 30
    default_timezone: str = "Asia/Shanghai"
    agent_name: str = "小盯"

    # 服务号
    oa_appid: str
    oa_secret: str
    oa_token: str
    oa_aes_key: str = ""
    oa_name: str = ""

    # 小程序
    mp_appid: str
    mp_secret: str
    mp_reminder_template_id: str = ""
    mp_reminder_template_fields: dict[str, str] = {"title": "thing1", "time": "time2", "note": "thing3"}
    mp_state: str = "formal"
    mp_sec_check: bool = True

    # 大模型（OpenAI 兼容接口）
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_temperature: float = 0.5
    llm_timeout: float = 60.0

    history_limit: int = 20
    memory_limit: int = 60
    worker_interval_sec: int = 15
    fallback_url: str = "https://mp.weixin.qq.com"


@lru_cache
def get_settings() -> Settings:
    return Settings()
