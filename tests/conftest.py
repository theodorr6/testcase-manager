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
_TEST_DB = Path(tempfile.mkdtemp(prefix="tcm-tests-")) / "tcm.db"

os.environ["ENV"] = "dev"
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB}"
os.environ["JIRA_BASE_URL"] = ""

# Credentials shared by fixtures and auth tests; tests are throwaway, so a
# known password is the whole point.
TEST_EMAIL = "user@example.com"
TEST_PASSWORD = "correct-horse-battery-staple"
ADMIN_EMAIL = "admin@example.com"

# App imports must come after the environment pin above.
from fastapi import APIRouter, Depends, FastAPI, Request  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402

from app.models.user import User  # noqa: E402
from app.services.users import create_user  # noqa: E402
from app.web.deps import require_admin, require_login  # noqa: E402
from app.web.templates import templates  # noqa: E402

# Test-only routes mounted on every test app: nothing user-facing exists yet
# for a signed-in user, so these give the tests a page to reach.
_test_router = APIRouter()


@_test_router.get("/_test-header")
def _header_probe(request: Request, user: User = Depends(require_login)) -> HTMLResponse:
    """Renders a real page with the signed-in user block filled in."""
    return templates.TemplateResponse(
        request,
        "login.html",
        {"csrf_token": request.session.get("csrf_token", ""), "current_user": user},
    )


@_test_router.get("/_test-admin")
def _admin_probe(user: User = Depends(require_admin)) -> dict[str, bool]:
    return {"ok": True}


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    """Reset the cached Settings around every test so per-test env changes apply."""
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield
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
    app.include_router(_test_router)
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
def user(db_session: Session) -> User:
    """An active, non-admin user with a known password."""
    return create_user(db_session, TEST_EMAIL, "Test User", TEST_PASSWORD)


@pytest.fixture
def admin_user(db_session: Session) -> User:
    return create_user(db_session, ADMIN_EMAIL, "Test Admin", TEST_PASSWORD, is_admin=True)


def login(client: TestClient, email: str, password: str) -> None:
    """POST valid credentials to /login so the client's jar carries the session."""
    token = _csrf_token(client.get("/login").text)
    response = client.post(
        "/login", data={"email": email, "password": password, "csrf_token": token}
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
        user = create_user(db_session, TEST_EMAIL, "Test User", TEST_PASSWORD)
        login(test_client, user.email, TEST_PASSWORD)
        yield test_client
    app.dependency_overrides.clear()
