from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    PROJECT_NAME: str = "Serafima Host"
    APP_ENVIRONMENT: str = "dev"

    SENTRY_DSN: str = ""

    SENTRY_TRACE_PROPAGATION_TARGETS: list[str] = []
    SENTRY_TRACES_SAMPLE_RATE: float = 1
    SENTRY_MAX_STRING_LENGTH: int = 2048
    SENTRY_SEND_DEFAULT_PII: bool = False

    HOST_PROFILE: str = ""
    HOST_DATA_DIR: str = ""
    HOST_ARTIFACT_MANIFEST: str = ""

    model_config = SettingsConfigDict(extra="allow")
