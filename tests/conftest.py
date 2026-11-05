"""Shared test fixtures.

Tests must never depend on the developer's local `.env`: settings are pinned
to dummy values before any import of the application.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

# Pin settings before app.core.config caches anything. DATABASE_URL is set
# per session by the db_engine fixture, because every connection to
# sqlite:///:memory: would see its own empty database.
os.environ["ENV"] = "dev"
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["JIRA_BASE_URL"] = ""


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    """Reset the cached Settings around every test so per-test env changes apply."""
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def db_engine(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Engine]:
    """A SQLite database file built by the real Alembic migration.

    Runs `alembic upgrade head` rather than `create_all()` so the migration
    — this project's artifact for the schema — is what gets exercised.
    """
    db_path: Path = tmp_path_factory.mktemp("db") / "tcm.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"

    from alembic.config import Config

    from alembic import command

    command.upgrade(Config("alembic.ini"), "head")

    from app.db.session import engine

    yield engine


@pytest.fixture
def db_session(db_engine: Engine) -> Iterator[Session]:
    """A session inside a transaction that is always rolled back.

    Every test starts from the same migration-seeded state and leaves
    nothing behind.
    """
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client() -> TestClient:
    """A TestClient bound to a freshly built app."""
    from app.main import create_app

    return TestClient(create_app())
