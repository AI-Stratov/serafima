import os

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WebSettings(BaseSettings):
    API_V1_STR: str = "/api/v1"

    APP_CORS_ALLOW_ORIGINS: list[str] = ["http://localhost:8081"]

    model_config = SettingsConfigDict(extra="allow")


class MetricsSettings(BaseSettings):
    HOSTNAME: str = "unknown"
    PROCESS_ID: int = Field(default_factory=os.getpid)

    model_config = SettingsConfigDict(extra="allow")
