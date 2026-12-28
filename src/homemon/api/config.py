from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HOMEMON_")
    database_url: str = "postgresql+psycopg://homemon:homemon@localhost:5432/homemon"
    admin_token: str = ""
    retention_days: int = Field(default=30, ge=1, le=3650)
    report_burst: int = Field(default=120, ge=1, le=10000)
    report_interval_ms: int = Field(default=500, ge=1, le=60000)
    version: str = "0.1.0"
    deployment: str = "development"


settings = Settings()
