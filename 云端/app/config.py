from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "neck-monitor-cloud"
    env: str = "dev"
    database_url: str = "sqlite:///./cloud_dev.db"
    redis_url: str = "redis://localhost:6379/0"
    sample_interval_s: int = 30
    online_ttl_s: int = 300
    session_ttl_s: int = 21600
    dedup_ttl_s: int = 600
    report_cache_ttl_s: int = 300
    advice_cache_ttl_s: int = 300
    cors_origins: str = "*"


settings = Settings()