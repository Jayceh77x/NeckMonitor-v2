import json

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "neck-monitor-cloud"
    env: str = "dev"
    database_url: str = "sqlite:///./cloud_dev.db"
    redis_url: str = "redis://localhost:6379/0"
    report_window_s: int = 60
    online_ttl_s: int = 300
    session_ttl_s: int = 21600
    dedup_ttl_s: int = 600
    report_cache_ttl_s: int = 300

    baseline_window_days: int = 14
    advice_pitch_threshold: int = 3000
    posture_ai_mode: str = "off"
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_model: str = "deepseek-flash"
    deepseek_advice_device_ids: str = ""
    session_review_enabled: bool = False
    session_review_password: SecretStr = SecretStr("")
    session_review_device_ids: str = ""
    session_review_evidence_dir: str = ""
    event_spool_path: str = "./queue_events.jsonl"
    queue_replay_interval_s: int = 60
    queue_spool_max_bytes: int = 64 * 1024 * 1024
    queue_spool_min_free_bytes: int = 64 * 1024 * 1024

    cors_origins: str = "*"
    api_device_tokens: SecretStr = SecretStr("")
    api_group_token: SecretStr = SecretStr("")
    iotda_callback_token: SecretStr = SecretStr("")
    iotda_allowed_devices: str = ""
    api_manual_events_enabled: bool = False

    @property
    def production(self) -> bool:
        return self.env.lower() not in {"dev", "test"}

    def device_tokens(self) -> dict[str, list[str]]:
        try:
            grants = json.loads(self.api_device_tokens.get_secret_value())
        except ValueError:
            return {}
        if not isinstance(grants, dict):
            return {}
        return {
            token: ids for token, ids in grants.items()
            if isinstance(ids, list) and all(isinstance(item, str) for item in ids)
        }


settings = Settings()
