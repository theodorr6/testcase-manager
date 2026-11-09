"""Authentication tests (spec.md §7, §8).

Expected values come from the spec: one generic failure message, 303
redirects, 403 on CSRF failure, per-request user resolution.
"""

import base64
import re

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.user import User
from app.services.users import create_user, get_by_username
from tests.conftest import TEST_PASSWORD, TEST_USERNAME, login

_CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
_ALERT_RE = re.compile(r'role="alert"[^>]*>\s*(.*?)\s*</div>', re.DOTALL)


def _csrf(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _login_error(html: str) -> str:
    match = _ALERT_RE.search(html)
    assert match, "no error alert in response"
    return match.group(1)


def _session_payload(cookie_value: str) -> bytes:
    """Decode the signed session cookie down to its raw payload bytes."""
    payload = cookie_value.split(".")[0]
    payload += "=" * (-len(payload) % 4)
    return base64.urlsafe_b64decode(payload)


# --- the login page ---------------------------------------------------------


def test_login_page_renders_with_csrf_input(client: TestClient) -> None:
    response = client.get("/login")
    assert response.status_code == 200
    assert 'name="csrf_token"' in response.text


def test_login_page_redirects_when_signed_in(authed_client: TestClient) -> None:
    response = authed_client.get("/login")
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_login_button_sits_in_a_centering_wrapper(client: TestClient) -> None:
    # The form is `flex flex-col`, whose default align-items stretches a
    # direct child; the wrapper div takes the stretch instead, so the
    # inline-flex button stays content-sized and centred.
    html = client.get("/login").text
    assert re.search(r'<div class="flex justify-center">\s*<button type="submit"', html)


def test_favicon_is_served_and_declared_in_the_login_head(client: TestClient) -> None:
    # The declared icon stops the browser probing /favicon.ico (the source of
    # the console 404); the login page is the one page an anonymous visitor sees.
    response = client.get("/static/favicon.svg")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    html = client.get("/login").text
    assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">' in html


# --- login success and failure ----------------------------------------------


def test_valid_credentials_redirect_and_set_session(client: TestClient, user: User) -> None:
    token = _csrf(client.get("/login").text)
    response = client.post(
        "/login", data={"username": user.username, "password": TEST_PASSWORD, "csrf_token": token}
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert "session" in client.cookies


def test_username_differing_only_in_case_signs_in(client: TestClient, user: User) -> None:
    token = _csrf(client.get("/login").text)
    response = client.post(
        "/login", data={"username": "QA_Lead", "password": TEST_PASSWORD, "csrf_token": token}
    )
    # `QA_Lead` for `qa_lead`: usernames are case-insensitive.
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def _attempt(client: TestClient, username: str, password: str) -> str:
    token = _csrf(client.get("/login").text)
    response = client.post(
        "/login", data={"username": username, "password": password, "csrf_token": token}
    )
    assert response.status_code == 400
    return _login_error(response.text)


def test_wrong_password_and_unknown_username_show_the_same_message(
    client: TestClient, user: User
) -> None:
    wrong_password = _attempt(client, user.username, "definitely-wrong")
    unknown_username = _attempt(client, "ghost", "definitely-wrong")
    # The equality is the property that matters: the message must not reveal
    # whether the username is registered (spec.md §8).
    assert wrong_password == unknown_username
    assert user.username not in wrong_password


def test_deactivated_user_is_rejected(client: TestClient, db_session: Session) -> None:
    deactivated = create_user(db_session, "deactivated", TEST_PASSWORD)
    deactivated.is_active = False
    db_session.commit()
    assert _attempt(client, deactivated.username, TEST_PASSWORD)


# --- protected routes ---------------------------------------------------------


def test_protected_route_allows_signed_in_redirects_anonymous(
    authed_client: TestClient, client: TestClient
) -> None:
    signed_in = authed_client.get("/")
    assert signed_in.status_code == 303
    assert signed_in.headers["location"] == "/test-cases"

    anonymous = client.get("/")
    assert anonymous.status_code == 303
    assert anonymous.headers["location"] == "/login"


def test_root_redirects_to_test_cases_when_signed_in(authed_client: TestClient) -> None:
    response = authed_client.get("/")
    assert response.status_code == 303
    assert response.headers["location"] == "/test-cases"


def test_require_admin_rejects_non_admin(client: TestClient, user: User) -> None:
    # /admin/teams is the real admin page; the test-only probe route retired
    # in iteration 8a.
    login(client, user.username, TEST_PASSWORD)
    assert client.get("/admin/teams").status_code == 403


def test_require_admin_allows_admin(client: TestClient, db_session: Session) -> None:
    admin = create_user(db_session, "admin", TEST_PASSWORD, is_admin=True)
    login(client, admin.username, TEST_PASSWORD)
    assert client.get("/admin/teams").status_code == 200


# --- logout -------------------------------------------------------------------


def test_logout_clears_the_session(client: TestClient, user: User) -> None:
    login(client, user.username, TEST_PASSWORD)
    assert client.get("/").headers["location"] == "/test-cases"

    token = _csrf(client.get("/test-cases").text)
    response = client.post("/logout", data={"csrf_token": token})
    assert response.status_code == 303
    assert response.headers["location"] == "/login"

    after = client.get("/")
    assert after.status_code == 303
    assert after.headers["location"] == "/login"


# --- CSRF ---------------------------------------------------------------------


def test_login_without_csrf_is_rejected(client: TestClient, user: User) -> None:
    response = client.post("/login", data={"username": user.username, "password": TEST_PASSWORD})
    assert response.status_code == 403


def test_login_with_wrong_csrf_is_rejected(client: TestClient, user: User) -> None:
    token = _csrf(client.get("/login").text)
    response = client.post(
        "/login",
        data={"username": user.username, "password": TEST_PASSWORD, "csrf_token": token + "x"},
    )
    assert response.status_code == 403


def test_logout_without_csrf_is_rejected(client: TestClient, user: User) -> None:
    login(client, user.username, TEST_PASSWORD)
    assert client.post("/logout", data={}).status_code == 403


def test_logout_with_wrong_csrf_is_rejected(client: TestClient, user: User) -> None:
    login(client, user.username, TEST_PASSWORD)
    assert client.post("/logout", data={"csrf_token": "not-the-session-token"}).status_code == 403


# --- per-request user resolution -----------------------------------------------


def test_deactivating_mid_session_takes_effect_on_next_request(
    authed_client: TestClient, db_session: Session
) -> None:
    # Spec §8: inactive users are rejected on *every* request, so the user must
    # be resolved from the database per request, never cached in the session.
    user = get_by_username(db_session, TEST_USERNAME)
    assert user is not None
    user.is_active = False
    db_session.commit()

    response = authed_client.get("/")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


# --- session contents -----------------------------------------------------------


def test_session_cookie_carries_no_user_data(client: TestClient, user: User) -> None:
    login(client, user.username, TEST_PASSWORD)
    raw = client.cookies["session"]
    assert user.username not in raw
    # The cookie is base64+signed, so decode the payload before checking: the
    # session may hold user_id and the CSRF token and nothing else (spec.md §8).
    payload = _session_payload(raw)
    assert user.username.encode() not in payload
