"""Application configuration from ``AGRIDRONE_*`` environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from agridrone.core.errors import ConfigurationError


class Settings(BaseSettings):
    """Runtime settings.

    Values are read from the environment with the ``AGRIDRONE_`` prefix and,
    when present, from a local ``.env`` file.
    """

    model_config = SettingsConfigDict(
        env_prefix="AGRIDRONE_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
    )

    env: Literal["dev", "prod"] = "dev"
    secret_key: SecretStr = SecretStr("dev-only-change-me")
    dev_token: SecretStr = SecretStr("dev-token")
    log_level: str = "INFO"
    public_url: str = "http://localhost:8000"

    data_dir: Path = Path("./data")
    storage_dir: Path = Path("./data/store")

    photogrammetry_mode: Literal["mock", "nodeodm"] = "mock"
    nodeodm_url: str = "http://localhost:3000"

    max_upload_size_mb: int = 2048
    upload_token_ttl_minutes: int = 1440

    tus_url: str = "http://localhost:8080/files/"
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:5173"])

    mysql_host: str | None = Field(default=None, validation_alias="MYSQL_HOST")
    mysql_port: int | None = Field(default=None, validation_alias="MYSQL_PORT")
    mysql_database: str | None = Field(default=None, validation_alias="MYSQL_DATABASE")
    mysql_user: str | None = Field(default=None, validation_alias="MYSQL_USER")
    mysql_password: SecretStr | None = Field(default=None, validation_alias="MYSQL_PASSWORD")

    # Optional escape hatch for tests and one-off tools. Normal deployments build
    # the URL from the MYSQL_* values in .env. The old AGRIDRONE_DATABASE_URL is ignored.
    database_url_override: str | None = Field(default=None, validation_alias="DATABASE_URL_OVERRIDE")
    redis_url: str = "redis://localhost:6379/0"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        """Accept both a comma-separated string and a real list."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def sqlalchemy_database_url(self) -> str:
        """Build the MySQL URL from ``.env`` values, never from hardcoded defaults."""
        if self.database_url_override:
            return self.database_url_override
        missing = [
            name
            for name, value in (
                ("MYSQL_HOST", self.mysql_host),
                ("MYSQL_PORT", self.mysql_port),
                ("MYSQL_DATABASE", self.mysql_database),
                ("MYSQL_USER", self.mysql_user),
                ("MYSQL_PASSWORD", self.mysql_password),
            )
            if value in (None, "")
        ]
        if missing:
            names = ", ".join(missing)
            raise ConfigurationError(
                f"Missing MySQL configuration in .env: {names}. "
                "Copy .env.example to .env and fill the MySQL values."
            )
        assert self.mysql_host is not None
        assert self.mysql_port is not None
        assert self.mysql_database is not None
        assert self.mysql_user is not None
        assert self.mysql_password is not None
        return (
            "mysql+asyncmy://"
            f"{quote(self.mysql_user, safe='')}:{quote(self.mysql_password.get_secret_value(), safe='')}"
            f"@{self.mysql_host}:{self.mysql_port}/{quote(self.mysql_database, safe='')}"
        )

    @property
    def is_dev(self) -> bool:
        return self.env == "dev"

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"

    def ensure_dirs(self) -> None:
        """Create the local data/storage directories if they do not exist."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        (self.storage_dir / "_uploads").mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
