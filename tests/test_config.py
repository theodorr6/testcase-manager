"""Settings cache tests.

The autouse cache-clearing fixture in conftest.py is what makes these two tests
pass in any order: the first rewrites ENV, the second proves the cache does not
leak the rewritten value into a later test.
"""

import pytest

from app.core.config import get_settings


def test_settings_reflect_monkeypatched_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "prod")
    assert get_settings().ENV == "prod"


def test_settings_back_to_default_after_patch() -> None:
    assert get_settings().ENV == "dev"
