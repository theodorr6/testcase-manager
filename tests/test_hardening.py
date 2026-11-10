"""Iteration 9a — hardening.

The 6-character password minimum (spec.md §8), the explicit session
max_age, the styled error pages, the /_design gate and the security
headers. Expected values come from the spec, so these tests can disagree
with the code.
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import PasswordTooShortError, hash_password, verify_password
from app.models.user import User
from app.services.users import create_user, get_by_username
from tests.conftest import TEST_PASSWORD, _csrf_token, login

MINIMUM_MESSAGE = "Password must be at least 6 characters."


# --- 1. password minimum ---------------------------------------------------------


@pytest.mark.parametrize("password", ["a" * 5, "a" * 6])
def test_create_form_password_minimum(
    admin_client: TestClient, db_session: Session, password: str
) -> None:
    response = admin_client.post(
        "/admin/users",
        data={
            "username": "min_pass",
            "password": password,
            "password_confirm": password,
            "csrf_token": _csrf_token(admin_client.get("/admin/users").text),
        },
    )
    if len(password) < 6:
        assert response.status_code == 400
        assert MINIMUM_MESSAGE in response.text
        assert get_by_username(db_session, "min_pass") is None
    else:
        assert response.status_code == 303
        assert get_by_username(db_session, "min_pass") is not None


@pytest.mark.parametrize("password", ["b" * 5, "b" * 6])
def test_set_password_form_password_minimum(
    admin_client: TestClient, db_session: Session, password: str
) -> None:
    target = create_user(db_session, "pw_target", TEST_PASSWORD)
    response = admin_client.post(
        f"/admin/users/{target.id}/password",
        data={
            "password": password,
            "password_confirm": password,
            "csrf_token": _csrf_token(admin_client.get("/admin/users").text),
        },
    )
    if len(password) < 6:
        assert response.status_code == 400
        assert MINIMUM_MESSAGE in response.text
        # the working password is untouched
        assert verify_password(target.password_hash, TEST_PASSWORD)
    else:
        assert response.status_code == 303
        db_session.expire_all()
        assert verify_password(target.password_hash, password)


@pytest.mark.parametrize("password", ["c" * 5, "c" * 6])
def test_create_user_service_password_minimum(db_session: Session, password: str) -> None:
    if len(password) < 6:
        with pytest.raises(PasswordTooShortError, match=MINIMUM_MESSAGE):
            create_user(db_session, "svc_min", password)
        assert get_by_username(db_session, "svc_min") is None
    else:
        user = create_user(db_session, "svc_min", password)
        assert verify_password(user.password_hash, password)


# --- 2. existing short passwords still verify -------------------------------------


def test_existing_short_password_still_signs_in(client: TestClient, db_session: Session) -> None:
    # The hash is written directly, because every path that SETS a password
    # now refuses a short one. Getting this backwards locks out the only
    # admin (acceptance 4).
    db_session.add(User(username="legacy", password_hash=hash_password("legacy1")))
    db_session.commit()
    login(client, "legacy", "legacy1")


# --- 3. session lifetime -----------------------------------------------------------


def test_session_cookie_max_age_is_14_days(client: TestClient, db_session: Session) -> None:
    create_user(db_session, "aged", TEST_PASSWORD)
    response = client.post(
        "/login",
        data={
            "username": "aged",
            "password": TEST_PASSWORD,
            "csrf_token": _csrf_token(client.get("/login").text),
        },
    )
    assert response.status_code == 303
    match = re.search(r"Max-Age=(\d+)", response.headers["set-cookie"])
    assert match, "the session cookie carries no Max-Age"
    age = int(match.group(1))
    # Within a tolerance, not an exact second: the assertion is about the
    # decision (14 days), not about clock alignment.
    assert 14 * 24 * 60 * 60 - 60 <= age <= 14 * 24 * 60 * 60


# --- 4-7. error pages ---------------------------------------------------------------


def test_unknown_url_renders_the_styled_404(client: TestClient) -> None:
    response = client.get("/no-such-page")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "That page doesn't exist" in response.text
    assert 'href="/test-cases"' in response.text


def test_non_admin_403_is_the_styled_page(authed_client: TestClient) -> None:
    response = authed_client.get("/admin/teams")
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert "You don't have access to that" in response.text
    assert 'href="/test-cases"' in response.text


def test_404_renders_for_anonymous_visitor(client: TestClient) -> None:
    response = client.get("/definitely-not-here")
    assert response.status_code == 404
    # The header proves base.html rendered whole with no current_user.
    assert "Test Case Manager" in response.text


def test_500_page_hides_the_exception() -> None:
    from app.main import create_app

    app = create_app()

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("SECRET-BOOM-MARKER do-not-leak")

    # raise_server_exceptions=False: let the 500 handler produce the page —
    # that is what a browser sees — instead of re-raising into the test.
    with TestClient(app, follow_redirects=False, raise_server_exceptions=False) as test_client:
        response = test_client.get("/boom")

    assert response.status_code == 500
    assert "Something went wrong" in response.text
    assert 'href="/test-cases"' in response.text
    assert "SECRET-BOOM-MARKER" not in response.text
    assert "RuntimeError" not in response.text


# --- 8. healthz stays machine-readable ----------------------------------------------


def test_healthz_stays_json(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"status": "ok"}


# --- 9. the /_design gate ------------------------------------------------------------


def test_design_page_renders_when_gallery_is_shown(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.conftest import set_settings

    set_settings(monkeypatch, SHOW_DESIGN_GALLERY="true")
    assert client.get("/_design").status_code == 200


def test_design_page_404s_when_gallery_is_hidden(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.conftest import set_settings

    set_settings(monkeypatch, SHOW_DESIGN_GALLERY="false")
    response = client.get("/_design")
    assert response.status_code == 404
    # 404, not 403: a 403 would confirm the page exists.
    assert "That page doesn't exist" in response.text


# --- 10. security headers -------------------------------------------------------------


def test_security_headers_on_ordinary_page(client: TestClient) -> None:
    response = client.get("/login")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "same-origin"
