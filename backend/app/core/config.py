from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    supabase_url: str = ""
    supabase_key: str = Field(
        default="",
        validation_alias=AliasChoices("SUPABASE_PUBLISHABLE_KEY", "SUPABASE_KEY"),
    )
    supabase_service_role_key: str = Field(
        default="",
        validation_alias=AliasChoices("SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY"),
    )
    secret_key: str = ""
    average_travel_speed_kmh: float = Field(default=25.0, gt=0)
    simulator_interval_seconds: float = Field(default=15.0, gt=0)
    simulator_enabled: bool = True
    mcp_http_host: str = "127.0.0.1"
    genie_mcp_url: str = "http://127.0.0.1:8000/mcp"
    openai_api_key: str = ""
    genie_openai_model: str = Field(
        default="gpt-4.1-mini",
        validation_alias=AliasChoices("OPENAI_MODEL", "GENIE_OPENAI_MODEL"),
    )
    genie_max_tool_calls: int = Field(default=8, ge=1, le=32)
    genie_request_timeout_seconds: float = Field(default=45.0, gt=0)
    genie_conversation_ttl_seconds: int = Field(default=3600, ge=60, le=86_400)
    frontend_url: str = ""
    app_name: str = "Twiggy Commerce API"

    @field_validator("supabase_url", mode="before")
    @classmethod
    def normalize_supabase_url(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        value = value.strip().rstrip("/")
        if value.endswith("/rest/v1"):
            value = value[:-len("/rest/v1")]
        return value

    @property
    def service_key(self) -> str:
        return self.supabase_service_role_key or self.supabase_key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
