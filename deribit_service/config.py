from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    database_url: str = ""
    celery_broker_url: str = "redis://127.0.0.1:6379/0"
    deribit_base_url: str = "https://www.deribit.com"
    deribit_timeout_seconds: float = Field(default=8, gt=0, le=15)
