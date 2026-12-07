import os
import subprocess
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://warehouse:warehouse_local@localhost:5433/warehouse"
    portal_url: str = "http://localhost:3000"
    portal_import_api_key: str = ""
    admin_username: str = ""
    admin_password: str = ""
    app_port: int = 3005
    log_dir: str = "./logs"
    backup_dir: str = "./backups"
    backup_retention_days: int = 7
    enable_daily_backup: bool = False
    etl_schedule_minutes: int = 60
    sync_schedule_minutes: int = 60
    backup_cron_hour: int = 2
    app_version: str = "1.0.0"

    @property
    def git_commit(self) -> str:
        env_commit = os.getenv("GIT_COMMIT", "").strip()
        if env_commit and env_commit != "unknown":
            return env_commit
        try:
            return subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL, text=True
            ).strip()
        except Exception:
            return "unknown"


@lru_cache
def get_settings() -> Settings:
    return Settings()
