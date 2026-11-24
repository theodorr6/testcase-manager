"""The theme cookie and the /theme toggle (iteration 23a, spec.md §9).

The theme is a device preference, not a session fact: its own unsigned
`theme` cookie with exactly two valid values, absent meaning "follow the
OS", and a toggle that is a form like every other state-changing control —
login, CSRF, and a validated redirect back to the page that asked for it.
"""

import re

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import _csrf_token, set_settings


def _html_tag(client: TestClient) -> str:
    """The page's opening <html> tag: the one place data-theme may appear."""
    response = client.get("/test-cases")
    assert response.status_code == 200
    match = re.search(r"<html[^>]*>", response.text)
    assert match
    return match.group(0)


def _toggle(client: TestClient, next_value: str | None = None) -> httpx.Response:
    data: dict[str, str] = {"csrf_token": _csrf_token(client.get("/test-cases").text)}
    if next_value is not None:
        data["next"] = next_value
    return client.post("/theme", data=data)


# --- the cookie decides, the page follows -------------------------------------


def test_no_cookie_page_carries_no_data_theme(authed_client: TestClient) -> None:
    # No attribute: the OS decides (spec.md §9, the media half of the variant).
    assert "data-theme" not in _html_tag(authed_client)


def test_dark_cookie_sets_data_theme(authed_client: TestClient) -> None:
    authed_client.cookies.set("theme", "dark")
    assert _html_tag(authed_client) == '<html lang="en" data-theme="dark">'


def test_light_cookie_sets_data_theme(authed_client: TestClient) -> None:
    authed_client.cookies.set("theme", "light")
    assert _html_tag(authed_client) == '<html lang="en" data-theme="light">'


def test_junk_cookie_is_treated_as_absent_not_an_error(authed_client: TestClient) -> None:
    authed_client.cookies.set("theme", "purple")
    response = authed_client.get("/test-cases")
    assert response.status_code == 200
    assert "data-theme" not in _html_tag(authed_client)


# --- the toggle: a form like every other state-changing control ---------------


def test_toggle_without_csrf_403s_and_changes_nothing(authed_client: TestClient) -> None:
    response = authed_client.post("/theme", data={"next": "/test-cases"})
    assert response.status_code == 403
    assert "theme" not in response.headers.get("set-cookie", "")


def test_toggle_requires_login(client: TestClient) -> None:
    response = client.post(
        "/theme", data={"csrf_token": _csrf_token(client.get("/login").text)}
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_get_theme_is_not_routed(authed_client: TestClient) -> None:
    # No GET route: a prefetch or a crawler must not be able to flip a theme.
    assert authed_client.get("/theme").status_code in (404, 405)


def test_toggle_sets_the_cookie_with_the_specced_attributes(
    authed_client: TestClient,
) -> None:
    response = _toggle(authed_client)
    assert response.status_code == 303
    cookie = response.headers["set-cookie"]
    # Not in the session, and not signed: a device preference (spec.md §9).
    assert cookie.startswith("theme=dark;")
    assert "Max-Age=31536000" in cookie
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()
    # conftest pins SECURE_COOKIES=false, so Secure must be ABSENT:
    # hardcoding it on is the laptop trap the setting exists to avoid.
    assert "secure" not in cookie.lower()


def test_toggle_secure_flag_tracks_secure_cookies(
    authed_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_settings(monkeypatch, SECURE_COOKIES="true")
    response = _toggle(authed_client)
    assert "secure" in response.headers["set-cookie"].lower()


def test_toggle_from_forced_dark_forces_light(authed_client: TestClient) -> None:
    authed_client.cookies.set("theme", "dark")
    response = _toggle(authed_client)
    assert response.headers["set-cookie"].startswith("theme=light;")


# --- the redirect back: validated, or the list page ---------------------------


def test_toggle_without_next_falls_back_to_the_list(authed_client: TestClient) -> None:
    response = _toggle(authed_client)
    assert response.headers["location"] == "/test-cases"


def test_toggle_returns_to_the_page_and_filter_it_was_on(
    authed_client: TestClient,
) -> None:
    response = _toggle(authed_client, next_value="/test-cases?team_id=2")
    assert response.headers["location"] == "/test-cases?team_id=2"


@pytest.mark.parametrize(
    "next_value",
    [
        "//evil.example",  # protocol-relative: the browser follows it off-site
        "/\\evil.example",  # same trick, backslash: browsers normalise it to /
        "/\\\\evil.example",  # doubled: still starts with /\
        "https://evil.example",  # absolute URL, not a path
        "..%2f",  # not a path at all
        "/test-cases\r\nx: y",  # a control character can split the Location header
    ],
)
def test_unsafe_next_falls_back_to_the_list(
    authed_client: TestClient, next_value: str
) -> None:
    response = _toggle(authed_client, next_value=next_value)
    assert response.headers["location"] == "/test-cases"


# --- the theme is a device preference: it outlives the session ----------------


def test_theme_survives_logout(authed_client: TestClient) -> None:
    authed_client.cookies.set("theme", "dark")
    response = authed_client.post(
        "/logout", data={"csrf_token": _csrf_token(authed_client.get("/test-cases").text)}
    )
    assert response.status_code == 303
    # The session was cleared on logout; the device preference must not go.
    assert authed_client.cookies.get("theme") == "dark"
