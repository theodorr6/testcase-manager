"""Shared test fixtures.

Tests must never depend on the developer's local `.env`: settings are pinned
to dummy values before any import of the application.
"""

import os
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

# Pin settings before app.core.config caches anything. DATABASE_URL is pinned
# to a throwaway file here (not per fixture) so that whichever module imports
# app.db.session first always builds the test engine, never the developer's
# real database.
_TEST_DIR = Path(tempfile.mkdtemp(prefix="tcm-tests-"))
_TEST_DB = _TEST_DIR / "tcm.db"

os.environ["SECURE_COOKIES"] = "false"
os.environ["SHOW_DESIGN_GALLERY"] = "true"  # the /_design tests expect the gallery open
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB}"
os.environ["JIRA_BASE_URL"] = ""
# Attachment files land in a throwaway directory, never the developer's
# UPLOAD_DIR (the storage service creates the directory itself).
os.environ["UPLOAD_DIR"] = str(_TEST_DIR / "uploads")

# Credentials shared by fixtures and auth tests; tests are throwaway, so a
# known password is the whole point.
TEST_USERNAME = "qa_lead"
TEST_PASSWORD = "correct-horse-battery-staple"
ADMIN_USERNAME = "admin_lead"

# App imports must come after the environment pin above.
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.models.team import Team  # noqa: E402
from app.models.test_case import TestCase  # noqa: E402
from app.models.test_case_type import TestCaseType  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.users import create_user  # noqa: E402


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    """Reset the cached Settings around every test so per-test env changes apply."""
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def set_settings(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    """Point one or more settings at test values for the duration of a test.

    The final cache_clear() is NOT redundant: the autouse
    clear_settings_cache fixture runs before the client fixture builds its
    app, and create_app() repopulates the settings cache at build time. A test
    that sets an environment variable and clears only once would read the
    value cached at app build — it would test the old setting and still pass.
    """
    for name, value in values.items():
        monkeypatch.setenv(name, value)

    from app.core.config import get_settings

    get_settings.cache_clear()


@pytest.fixture(scope="session")
def db_engine() -> Iterator[Engine]:
    """A SQLite database file built by the real Alembic migration.

    Runs `alembic upgrade head` rather than `create_all()` so the migration
    — this project's artifact for the schema — is what gets exercised.
    """
    # Absolute config path: the suite must work from any working directory.
    repo_root = Path(__file__).resolve().parent.parent

    from alembic.config import Config

    from alembic import command

    command.upgrade(Config(str(repo_root / "alembic.ini")), "head")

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
        # create_user commits, which ends this transaction: rolling back an
        # inactive one only raises a warning, so guard it.
        if transaction.is_active:
            transaction.rollback()
        connection.close()


def _build_app(db_session: Session) -> FastAPI:
    """An app whose routes share the test session via the get_db override.

    Without the override, route code would open its own session outside the
    test transaction and the rollback isolation would silently break.
    """
    from app.db.session import get_db
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    return app


# The starlette TestClient follows redirects by default, which would mask the
# 303s under test: auth tests assert the status and Location, not the target.
@pytest.fixture
def client(db_session: Session) -> Iterator[TestClient]:
    """An anonymous TestClient bound to a freshly built app."""
    app = _build_app(db_session)
    with TestClient(app, follow_redirects=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def test_cases(db_session: Session) -> list[TestCase]:
    """Three cases against the seeded types and two fixture teams.

    One automated with a Jira key, one manual with a Jira key, one manual
    without; names are distinguishable so list tests can assert per row.
    Nothing seeds teams or test cases, so the fixture creates both.
    """
    author = create_user(db_session, "author", TEST_PASSWORD)
    payments = Team(name="Payments")
    identity = Team(name="Identity")
    db_session.add_all([payments, identity])
    db_session.flush()
    types = {
        test_type.name: test_type for test_type in db_session.scalars(select(TestCaseType)).all()
    }
    cases = [
        TestCase(
            name="Checkout succeeds with a valid card",
            type_id=types["Regression"].id,
            team_id=payments.id,
            is_automated=True,
            jira_key="QA-1001",
            owner_id=author.id,
            author_id=author.id,
        ),
        TestCase(
            name="Login rejects a wrong password",
            type_id=types["Smoke"].id,
            team_id=identity.id,
            is_automated=False,
            jira_key="QA-2002",
            owner_id=author.id,
            author_id=author.id,
        ),
        TestCase(
            name="No-results state appears for an empty search",
            type_id=types["Sanity"].id,
            team_id=payments.id,
            is_automated=False,
            jira_key=None,
            owner_id=author.id,
            author_id=author.id,
        ),
    ]
    db_session.add_all(cases)
    db_session.commit()
    return cases


@pytest.fixture
def user(db_session: Session) -> User:
    """An active, non-admin user with a known password."""
    return create_user(db_session, TEST_USERNAME, TEST_PASSWORD)


def login(client: TestClient, username: str, password: str) -> None:
    """POST valid credentials to /login so the client's jar carries the session."""
    token = _csrf_token(client.get("/login").text)
    response = client.post(
        "/login", data={"username": username, "password": password, "csrf_token": token}
    )
    assert response.status_code == 303, f"login failed: {response.status_code}"


def _csrf_token(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no csrf_token input in page"
    return match.group(1)


@pytest.fixture
def authed_client(db_session: Session) -> Iterator[TestClient]:
    """A client that is already signed in as the `user` fixture's user."""
    app = _build_app(db_session)
    with TestClient(app, follow_redirects=False) as test_client:
        user = create_user(db_session, TEST_USERNAME, TEST_PASSWORD)
        login(test_client, user.username, TEST_PASSWORD)
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def admin_client(db_session: Session) -> Iterator[TestClient]:
    """A client already signed in as a throwaway admin user."""
    app = _build_app(db_session)
    with TestClient(app, follow_redirects=False) as test_client:
        admin = create_user(db_session, ADMIN_USERNAME, TEST_PASSWORD, is_admin=True)
        login(test_client, admin.username, TEST_PASSWORD)
        yield test_client
    app.dependency_overrides.clear()
