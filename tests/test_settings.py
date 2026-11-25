"""The header's account menu and /settings (iteration 25b, spec.md §7, §8).

spec.md §7 gained the two /settings routes and §8 the two auth rules before
this task: changing your own password requires the current one (an admin
reset does not — this form proves identity, it does not override it), and a
password change leaves every session valid, because sessions are signed
cookies with no server-side store and nothing to revoke.
"""

import re

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import verify_password
from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase
from app.models.user import User
from tests.conftest import TEST_PASSWORD, TEST_USERNAME

LIST = "/test-cases"
NEW_PASSWORD = "correct-horse-battery-staple-2"


def _header(html: str) -> str:
    match = re.search(r"<header.*?</header>", html, re.S)
    assert match, "no header on the page"
    return match.group(0)


def _user_menu(header: str) -> str:
    # The logout form is the menu's last child, so it ends the popover.
    match = re.search(r'<div id="user-menu" popover.*?</form>\s*</div>', header, re.S)
    assert match, "no user menu popover in the header"
    return match.group(0)


def _csrf(client: TestClient) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/settings").text)
    assert match, "no csrf_token input on /settings"
    return match.group(1)


def _stored_user(db_session: Session) -> User:
    return db_session.scalars(select(User).where(User.username == TEST_USERNAME)).one()


def _post_password_change(
    client: TestClient, *, current: str, new: str, confirm: str, csrf: str | None
) -> httpx.Response:
    data = {
        "current_password": current,
        "password": new,
        "password_confirm": confirm,
    }
    if csrf is not None:
        data["csrf_token"] = csrf
    return client.post("/settings/password", data=data)


# --- the header (25b, section 1) ---------------------------------------------------


def test_wordmark_links_home_and_carries_the_favicon_mark(
    authed_client: TestClient
) -> None:
    # Pinned to what can actually regress — the link to home and the favicon
    # mark inside it. NOT the class string: styling is checked by eye, and a
    # test that fails for a padding change trains people to edit tests
    # (this one was rewritten twice for exactly that).
    header = _header(authed_client.get(LIST).text)
    match = re.search(r'<a href="/test-cases".*?</a>', header, re.S)
    assert match, "no /test-cases link in the header"
    assert 'src="/static/favicon.svg"' in match.group(0)
    assert 'aria-hidden="true"' in match.group(0)


def test_header_has_no_test_cases_or_admin_nav_link(
    authed_client: TestClient, admin_client: TestClient
) -> None:
    for client in (authed_client, admin_client):
        header = _header(client.get(LIST).text)
        assert not re.search(r'<a [^>]*>Test cases</a>', header)
        assert not re.search(r'<a [^>]*>Admin</a>', header)


def test_user_menu_lists_settings_and_signout_for_every_user(
    authed_client: TestClient,
) -> None:
    header = _header(authed_client.get(LIST).text)
    # The username is the trigger: a popover button, no JavaScript.
    trigger = re.search(
        r'<button [^>]*popovertarget="user-menu"[^>]*>(.*?)</button>', header, re.S
    )
    assert trigger, "no user-menu trigger button in the header"
    assert trigger.group(1).strip() == TEST_USERNAME
    menu = _user_menu(header)
    assert f">{TEST_USERNAME}</p>" in menu  # the account, as a heading, not an item
    assert 'href="/settings"' in menu
    assert "User settings" in menu
    # Sign out stays a POST form with its CSRF token — a link would log
    # people out of a cross-site page load.
    assert 'action="/logout"' in menu
    assert 'name="csrf_token"' in menu
    assert ">Sign out</button>" in menu


def test_user_menu_hides_admin_items_from_a_normal_user(authed_client: TestClient) -> None:
    # The hiding is a courtesy; require_admin is the control. What a normal
    # user must NOT see is asserted here, on purpose.
    menu = _user_menu(_header(authed_client.get(LIST).text))
    assert 'href="/admin/users"' not in menu
    assert 'href="/admin/teams"' not in menu
    assert ">Users</a>" not in menu
    assert ">Teams</a>" not in menu


def test_anchor_names_are_unique_across_the_page(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # 15b's rule, extended to the header: a shared anchor name sends every
    # menu to one element, so the user menu needs a name of its own.
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    db_session.add(Folder(team_id=payments.id, name="Login flow"))
    db_session.commit()
    html = authed_client.get(LIST).text
    anchors = re.findall(r"anchor-name:\s*(--[A-Za-z][\w-]*)", html)
    assert "--user-menu" in anchors
    assert len(anchors) == len(set(anchors))


# --- /settings (25b, section 2) ----------------------------------------------------


def test_settings_requires_login(client: TestClient) -> None:
    response = client.get("/settings")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_settings_page_shows_the_username(authed_client: TestClient) -> None:
    page = authed_client.get("/settings")
    assert page.status_code == 200
    assert TEST_USERNAME in page.text


def test_password_change_without_csrf_changes_nothing(
    authed_client: TestClient, db_session: Session
) -> None:
    user = _stored_user(db_session)
    before = user.password_hash
    response = _post_password_change(
        authed_client, current=TEST_PASSWORD, new=NEW_PASSWORD, confirm=NEW_PASSWORD, csrf=None
    )
    assert response.status_code == 403
    assert user.password_hash == before


def test_wrong_current_password_renders_400_and_changes_nothing(
    authed_client: TestClient, db_session: Session
) -> None:
    user = _stored_user(db_session)
    before = user.password_hash
    response = _post_password_change(
        authed_client,
        current="definitely-not-the-password",
        new=NEW_PASSWORD,
        confirm=NEW_PASSWORD,
        csrf=_csrf(authed_client),
    )
    assert response.status_code == 400
    assert "Current password is incorrect." in response.text
    assert user.password_hash == before


def test_new_password_below_the_minimum_renders_400_and_changes_nothing(
    authed_client: TestClient, db_session: Session
) -> None:
    user = _stored_user(db_session)
    before = user.password_hash
    too_short = "12345"  # five characters; the minimum is six (spec.md §8)
    response = _post_password_change(
        authed_client,
        current=TEST_PASSWORD,
        new=too_short,
        confirm=too_short,
        csrf=_csrf(authed_client),
    )
    assert response.status_code == 400
    assert "Password must be at least 6 characters." in response.text
    assert user.password_hash == before


def test_mismatched_confirmation_renders_400_and_changes_nothing(
    authed_client: TestClient, db_session: Session
) -> None:
    user = _stored_user(db_session)
    before = user.password_hash
    response = _post_password_change(
        authed_client,
        current=TEST_PASSWORD,
        new=NEW_PASSWORD,
        confirm="a-different-new-password",
        csrf=_csrf(authed_client),
    )
    assert response.status_code == 400
    assert "Passwords do not match" in response.text
    assert user.password_hash == before


def test_valid_change_verifies_new_not_old_flash_and_session(
    authed_client: TestClient, db_session: Session
) -> None:
    user = _stored_user(db_session)
    response = _post_password_change(
        authed_client,
        current=TEST_PASSWORD,
        new=NEW_PASSWORD,
        confirm=NEW_PASSWORD,
        csrf=_csrf(authed_client),
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/settings"
    assert verify_password(user.password_hash, NEW_PASSWORD)
    assert not verify_password(user.password_hash, TEST_PASSWORD)
    # The session holds a user id and nothing derived from the password, so
    # it survives the change: the next request is still signed in, and the
    # flash says what happened.
    page = authed_client.get("/settings")
    assert page.status_code == 200
    assert "Password changed" in page.text
    assert TEST_USERNAME in page.text
