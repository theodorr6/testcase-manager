"""Application settings.

The only module in the project allowed to read the environment (spec.md §10).
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables or a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Required, no default, like SECRET_KEY: a wrong guess fails invisibly in
    # both directions — true on a laptop makes login bounce back to /login,
    # false on the server puts the session cookie in clear text.
    SECURE_COOKIES: bool
    # Where attachment files live on disk (spec.md §4). Required, no default,
    # like SECURE_COOKIES: a wrong guess writes user data somewhere nobody
    # will think to back up. Dev uses ./uploads (git-ignored); the container
    # uses /data/uploads, inside the existing tcm_data volume.
    UPLOAD_DIR: str
    # The /_design component gallery. Defaults hidden: forgetting it hides a
    # developer page, which costs nothing; a default of True would publish one.
    SHOW_DESIGN_GALLERY: bool = False
    SECRET_KEY: str
    DATABASE_URL: str = "sqlite:///./tcm.db"
    JIRA_BASE_URL: str = ""


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide Settings instance, built once."""
    return Settings()
