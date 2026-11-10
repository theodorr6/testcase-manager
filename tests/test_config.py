"""Settings cache tests.

The autouse cache-clearing fixture in conftest.py is what makes these two tests
pass in any order: the first rewrites SECURE_COOKIES, the second proves the cache
does not leak the rewritten value into a later test (it reads back the
conftest-pinned value).
"""

import pytest

from app.core.config import get_settings


def test_settings_reflect_monkeypatched_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECURE_COOKIES", "true")
    assert get_settings().SECURE_COOKIES is True


def test_settings_back_to_pinned_value_after_patch() -> None:
    assert get_settings().SECURE_COOKIES is False
