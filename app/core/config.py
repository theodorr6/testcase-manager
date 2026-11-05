"""Application settings.

The only module in the project allowed to read the environment (spec.md §10).
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables or a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    ENV: str = "dev"
    SECRET_KEY: str
    DATABASE_URL: str = "sqlite:///./tcm.db"
    JIRA_BASE_URL: str = ""


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide Settings instance, built once."""
    return Settings()
