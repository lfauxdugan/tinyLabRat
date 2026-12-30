from functools import lru_cache

from cryptography.fernet import Fernet
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .branding import COMMAND, LEGACY_COMMAND, LEGACY_NAME, NAME

SCOPES = ["commands", "chat:write", "im:write", "pins:write", "channels:read", "groups:read", "users:read"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str
    slack_client_id: str
    slack_client_secret: str = Field(repr=False)
    slack_signing_secret: str = Field(repr=False)
    token_encryption_key: str = Field(repr=False)
    public_base_url: str
    product_name: str = NAME
    slash_command: str = COMMAND
    allowed_team_ids: str = ""
    worker_poll_seconds: float = 0.5

    @field_validator("product_name")
    @classmethod
    def renamed_product(cls, value):
        return NAME if value == LEGACY_NAME else value

    @field_validator("slash_command")
    @classmethod
    def renamed_command(cls, value):
        return COMMAND if value == LEGACY_COMMAND else value

    @field_validator("token_encryption_key")
    @classmethod
    def valid_key(cls, value):
        Fernet(value.encode())
        return value

    @field_validator("public_base_url")
    @classmethod
    def https_url(cls, value):
        if not value.startswith("https://"):
            raise ValueError("PUBLIC_BASE_URL must use HTTPS")
        return value.rstrip("/")


@lru_cache
def settings():
    return Settings()
