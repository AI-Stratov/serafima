import logging

from pydantic_settings import SettingsConfigDict, BaseSettings


class LoggerSettings(BaseSettings):
    LOG_LEVEL: str = "WARNING"

    model_config = SettingsConfigDict(extra="allow")

    def get_logging_level(self) -> int:
        return getattr(logging, self.LOG_LEVEL.upper(), logging.WARNING)


logger_settings = LoggerSettings()

logging.basicConfig(
    level=logger_settings.get_logging_level(),
    format="%(asctime)s : %(levelname)s : %(module)s : %(funcName)s: %(message)s",
    datefmt="%d-%b-%y %H:%M:%S",
)

logger = logging.getLogger(__name__)
