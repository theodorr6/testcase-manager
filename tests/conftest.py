"""Shared test fixtures.

Tests must never depend on the developer's local `.env`: settings are pinned
to dummy values before any import of the application.
"""

import os

import pytest
from fastapi.testclient import TestClient

# Pin settings before app.core.config caches anything.
os.environ["ENV"] = "dev"
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["JIRA_BASE_URL"] = ""


@pytest.fixture
def client() -> TestClient:
    """A TestClient bound to a freshly built app."""
    from app.main import create_app

    return TestClient(create_app())
