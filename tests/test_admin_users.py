"""Tests for the admin users screen (iteration 8b, spec.md §7, §8).

The point of the iteration: nobody can lock the app out of its own
administration. An admin cannot demote or deactivate themselves, and the last
active admin cannot be demoted or deactivated at all — enforced in the service
layer, where the count is worked out at the moment of the change. Passwords
and hashes are never rendered: the list may show a password field, never a
password value.
"""

import io
import logging
import re
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import app.cli as cli
from app.core.security import verify_password
from app.models.user import User
from app.services.users import (
    DuplicateUsernameError,
    InsufficientAdminsError,
    create_user,
    get_by_username,
    set_active,
    update_user,
)
from tests.conftest import ADMIN_USERNAME, TEST_PASSWORD, TEST_USERNAME, login

USERS = "/admin/users"
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _token(client: TestClient) -> str:
    return _csrf(client.get(USERS).text)


def _users(db_session: Session) -> list[User]:
    return list(db_session.scalars(select(User)).all())


def _count(db_session: Session) -> int:
    return len(_users(db_session))


def _failed_sign_in(client: TestClient, username: str, password: str) -> None:
    """A refused sign-in: the form re-renders at 400 with the generic message.

    The client must not be signed in: a signed-in GET /login redirects, so the
    page carries no CSRF input to read.
    """
    response = client.post(
        "/login",
        data={
            "username": username,
            "password": password,
            "csrf_token": _csrf(client.get("/login").text),
        },
    )
    assert response.status_code == 400, f"{username} must not sign in"


# --- the section-1 rules: nobody locks the app out ------------------------------


def test_an_admin_cannot_demote_themselves(admin_client: TestClient, db_session: Session) -> None:
    admin = get_by_username(db_session, ADMIN_USERNAME)
    assert admin is not None
    response = admin_client.post(
        f"{USERS}/{admin.id}",
        data={
            "username": admin.username,
            "full_name": admin.full_name,
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 400
    assert "yourself" in response.text.lower()
    db_session.expire_all()
    assert admin.is_admin is True


def test_an_admin_cannot_deactivate_themselves(
    admin_client: TestClient, db_session: Session
) -> None:
    admin = get_by_username(db_session, ADMIN_USERNAME)
    assert admin is not None
    response = admin_client.post(
        f"{USERS}/{admin.id}/active",
        data={"is_active": "false", "csrf_token": _token(admin_client)},
    )
    assert response.status_code == 400
    assert "yourself" in response.text.lower()
    db_session.expire_all()
    assert admin.is_active is True


def test_the_last_active_admin_cannot_be_demoted_or_deactivated(
    admin_client: TestClient, db_session: Session
) -> None:
    # Two admins: deactivating the second is allowed while two are active...
    second = create_user(db_session, "second_admin", "Second Admin", TEST_PASSWORD, is_admin=True)
    response = admin_client.post(
        f"{USERS}/{second.id}/active",
        data={"is_active": "false", "csrf_token": _token(admin_client)},
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert second.is_active is False

    # ...but now the acting admin is the last active admin, and both changes
    # are refused — the app must not end up without an administrator.
    admin = get_by_username(db_session, ADMIN_USERNAME)
    assert admin is not None
    response = admin_client.post(
        f"{USERS}/{admin.id}",
        data={
            "username": admin.username,
            "full_name": admin.full_name,
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 400
    response = admin_client.post(
        f"{USERS}/{admin.id}/active",
        data={"is_active": "false", "csrf_token": _token(admin_client)},
    )
    assert response.status_code == 400
    db_session.expire_all()
    assert admin.is_admin is True
    assert admin.is_active is True


def test_last_active_admin_rule_holds_for_any_actor(db_session: Session) -> None:
    # Service level: the count is the control, not the buttons. With one
    # active admin left, even a different actor may not demote or deactivate
    # them (a deactivated admin is such an actor: the route would refuse them
    # anyway, but the service must not depend on that).
    last = create_user(db_session, "last_admin", "Last Admin", TEST_PASSWORD, is_admin=True)
    other = create_user(db_session, "other_admin", "Other Admin", TEST_PASSWORD, is_admin=True)
    set_active(db_session, other, is_active=False, actor=last)

    with pytest.raises(InsufficientAdminsError):
        update_user(
            db_session,
            last,
            username=last.username,
            full_name=last.full_name,
            is_admin=False,
            actor=other,
        )
    with pytest.raises(InsufficientAdminsError):
        set_active(db_session, last, is_active=False, actor=other)
    assert last.is_admin is True
    assert last.is_active is True


def test_with_two_active_admins_one_can_be_demoted(
    admin_client: TestClient, client: TestClient, db_session: Session
) -> None:
    # Otherwise the previous tests would pass with a rule that forbids
    # everything: with two active admins, demoting one is allowed.
    second = create_user(db_session, "second_admin", "Second Admin", TEST_PASSWORD, is_admin=True)
    response = admin_client.post(
        f"{USERS}/{second.id}",
        data={
            "username": "second_admin",
            "full_name": "Second Admin",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert second.is_admin is False

    login(client, "second_admin", TEST_PASSWORD)
    assert client.get(USERS).status_code == 403


# --- access ---------------------------------------------------------------------


def test_user_routes_redirect_anonymous_to_login(client: TestClient) -> None:
    response = client.get(USERS)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    # The id routes gate on auth before they would resolve the id.
    for path in (USERS, f"{USERS}/1", f"{USERS}/1/password", f"{USERS}/1/active"):
        post = client.post(path, data={})
        assert post.status_code == 303
        assert post.headers["location"] == "/login"


def test_user_routes_return_403_for_a_non_admin(authed_client: TestClient) -> None:
    assert authed_client.get(USERS).status_code == 403
    for path in (USERS, f"{USERS}/1", f"{USERS}/1/password", f"{USERS}/1/active"):
        assert authed_client.post(path, data={"username": "Nope"}).status_code == 403


# --- list ---------------------------------------------------------------------


def test_list_shows_every_state_and_never_a_hash(
    admin_client: TestClient, db_session: Session
) -> None:
    create_user(db_session, "plain_user", "Plain User", TEST_PASSWORD)
    away = create_user(db_session, "away_user", "Away User", TEST_PASSWORD)
    away.is_active = False
    db_session.commit()

    html = admin_client.get(USERS).text
    assert "plain_user" in html
    assert "away_user" in html
    assert "Inactive" in html
    # Active rows sort before inactive ones.
    assert html.index("plain_user") < html.index("away_user")
    # Hashes are distinctive: asserting the stored hash is absent from the
    # rendered page is a real check, not a pattern guess.
    for user in _users(db_session):
        assert user.password_hash not in html


def test_the_signed_in_admins_own_row_offers_no_self_change(
    admin_client: TestClient, db_session: Session
) -> None:
    admin = get_by_username(db_session, ADMIN_USERNAME)
    assert admin is not None
    html = admin_client.get(USERS).text
    assert "you cannot change your own admin access" in html.lower()
    # The page has one hidden is_active field per changeable row: every user
    # except the signed-in admin.
    assert html.count('name="is_active"') == _count(db_session) - 1


# --- create ---------------------------------------------------------------------


def test_created_user_can_sign_in_with_the_given_password(
    admin_client: TestClient, client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        USERS,
        data={
            "username": "new_qa",
            "full_name": "New QA",
            "password": "new-pass-123",
            "password_confirm": "new-pass-123",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert get_by_username(db_session, "new_qa") is not None
    # Assert the sign-in, not just the row: that proves the hashing path
    # end to end.
    login(client, "new_qa", "new-pass-123")
    assert client.get("/test-cases").status_code == 200


def test_create_duplicate_username_renders_error_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    create_user(db_session, "alice", "Alice", TEST_PASSWORD)
    for attempt in ("alice", "Alice", "ALICE"):
        response = admin_client.post(
            USERS,
            data={
                "username": attempt,
                "full_name": "Alice Again",
                # 12+ characters so the password minimum doesn't fire first.
                "password": "pw-one-two-three",
                "password_confirm": "pw-one-two-three",
                "csrf_token": _token(admin_client),
            },
        )
        assert response.status_code == 400
        assert "already exists" in response.text
    db_session.expire_all()
    assert sum(1 for user in _users(db_session) if user.username == "alice") == 1


@pytest.mark.parametrize("bad", ["a", "has space", "bad*name", "x" * 51])
def test_create_with_badly_formatted_username_renders_error_not_500(
    admin_client: TestClient, db_session: Session, bad: str
) -> None:
    before = _count(db_session)
    response = admin_client.post(
        USERS,
        data={
            "username": bad,
            "full_name": "Bad Name",
            "password": "pw-one",
            "password_confirm": "pw-one",
            "csrf_token": _token(admin_client),
        },
    )
    # A 500 here means the message came from the model validator at flush,
    # not from the form.
    assert response.status_code == 400
    assert "username" in response.text.lower()
    assert _count(db_session) == before


def test_create_with_mismatched_passwords_renders_error_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        USERS,
        data={
            "username": "mismatch",
            "full_name": "Mismatch",
            "password": "s3cret-one",
            "password_confirm": "s3cret-two",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 400
    assert "match" in response.text.lower()
    # Neither typed value survives the re-render.
    assert "s3cret-one" not in response.text
    assert "s3cret-two" not in response.text
    db_session.expire_all()
    assert get_by_username(db_session, "mismatch") is None


# --- update ---------------------------------------------------------------------


def test_renaming_a_user_changes_the_login_name(
    admin_client: TestClient, client: TestClient, db_session: Session
) -> None:
    target = create_user(db_session, "old_name", "Old Name", TEST_PASSWORD)
    response = admin_client.post(
        f"{USERS}/{target.id}",
        data={
            "username": "New_Name",
            "full_name": "New Name",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert target.username == "new_name"
    assert target.full_name == "New Name"

    # The old name no longer signs in (attempted while the client is still
    # anonymous: a signed-in GET /login carries no CSRF input).
    _failed_sign_in(client, "old_name", TEST_PASSWORD)
    login(client, "new_name", TEST_PASSWORD)


def test_rename_to_an_existing_case_insensitive_username_renders_field_error(
    admin_client: TestClient, db_session: Session
) -> None:
    alice = create_user(db_session, "alice", "Alice", TEST_PASSWORD)
    bob = create_user(db_session, "bob", "Bob", TEST_PASSWORD)
    response = admin_client.post(
        f"{USERS}/{bob.id}",
        data={
            "username": "ALICE",
            "full_name": "Bob",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    # The re-typed name is not wiped back to the stored one.
    assert 'value="ALICE"' in response.text
    db_session.expire_all()
    assert alice.username == "alice"
    assert bob.username == "bob"


def test_granting_and_removing_admin_takes_effect_on_the_next_request(
    admin_client: TestClient, client: TestClient, db_session: Session
) -> None:
    target = create_user(db_session, "grant_me", "Grant Me", TEST_PASSWORD)
    response = admin_client.post(
        f"{USERS}/{target.id}",
        data={
            "username": "grant_me",
            "full_name": "Grant Me",
            "is_admin": "on",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert target.is_admin is True

    login(client, "grant_me", TEST_PASSWORD)
    assert client.get(USERS).status_code == 200

    response = admin_client.post(
        f"{USERS}/{target.id}",
        data={
            "username": "grant_me",
            "full_name": "Grant Me",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert target.is_admin is False
    # The session survives; the gate is re-resolved from the DB per request.
    assert client.get(USERS).status_code == 403


# --- password ---------------------------------------------------------------------


def test_setting_a_password_switches_the_working_password(
    admin_client: TestClient, client: TestClient, db_session: Session
) -> None:
    target = create_user(db_session, "reset_me", "Reset Me", "old-password")
    response = admin_client.post(
        f"{USERS}/{target.id}/password",
        data={
            "password": "new-password",
            "password_confirm": "new-password",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 303
    db_session.expire_all()
    _failed_sign_in(client, "reset_me", "old-password")
    login(client, "reset_me", "new-password")


def test_set_password_mismatch_renders_error_and_changes_nothing(
    admin_client: TestClient, client: TestClient, db_session: Session
) -> None:
    target = create_user(db_session, "reset_me", "Reset Me", "old-password")
    response = admin_client.post(
        f"{USERS}/{target.id}/password",
        data={
            "password": "new-password",
            "password_confirm": "different-password",
            "csrf_token": _token(admin_client),
        },
    )
    assert response.status_code == 400
    assert "match" in response.text.lower()
    # The form comes back empty: neither typed value is rendered.
    assert "new-password" not in response.text
    assert "different-password" not in response.text
    db_session.expire_all()
    login(client, "reset_me", "old-password")


# --- deactivate / reactivate -----------------------------------------------------


def test_deactivated_user_cannot_sign_in_and_existing_sessions_stop(
    client: TestClient,
    authed_client: TestClient,
    admin_client: TestClient,
    db_session: Session,
) -> None:
    user = get_by_username(db_session, TEST_USERNAME)
    assert user is not None
    response = admin_client.post(
        f"{USERS}/{user.id}/active",
        data={"is_active": "false", "csrf_token": _token(admin_client)},
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert user.is_active is False

    # Iteration 3 behaviour, confirmed: the session dies on the next request.
    assert authed_client.get("/test-cases").status_code == 303
    _failed_sign_in(client, TEST_USERNAME, TEST_PASSWORD)


def test_reactivating_a_user_restores_sign_in(
    client: TestClient, admin_client: TestClient, db_session: Session
) -> None:
    target = create_user(db_session, "back_again", "Back Again", TEST_PASSWORD)
    admin_client.post(
        f"{USERS}/{target.id}/active",
        data={"is_active": "false", "csrf_token": _token(admin_client)},
    )
    response = admin_client.post(
        f"{USERS}/{target.id}/active",
        data={"is_active": "true", "csrf_token": _token(admin_client)},
    )
    assert response.status_code == 303
    login(client, "back_again", TEST_PASSWORD)
    assert client.get("/test-cases").status_code == 200


# --- CSRF and 404s ------------------------------------------------------------------


def test_posts_without_csrf_return_403_and_change_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    target = create_user(db_session, "csrf_me", "Csrf Me", TEST_PASSWORD)
    assert (
        admin_client.post(
            USERS,
            data={"username": "no_token", "full_name": "No Token", "password": "x"},
        ).status_code
        == 403
    )
    assert (
        admin_client.post(
            f"{USERS}/{target.id}", data={"username": "csrf_me", "full_name": "Hacked"}
        ).status_code
        == 403
    )
    assert (
        admin_client.post(
            f"{USERS}/{target.id}/password", data={"password": "x", "password_confirm": "x"}
        ).status_code
        == 403
    )
    assert (
        admin_client.post(f"{USERS}/{target.id}/active", data={"is_active": "false"}).status_code
        == 403
    )
    db_session.expire_all()
    assert target.full_name == "Csrf Me"
    assert target.is_active is True
    assert verify_password(target.password_hash, TEST_PASSWORD)
    assert get_by_username(db_session, "no_token") is None


def test_unknown_user_id_returns_404(admin_client: TestClient) -> None:
    for path in (f"{USERS}/999999", f"{USERS}/999999/password", f"{USERS}/999999/active"):
        response = admin_client.post(path, data={"csrf_token": _token(admin_client)})
        assert response.status_code == 404


# --- CLI: reset-password ------------------------------------------------------------


def test_cli_reset_password_stdin_changes_the_password(db_session: Session, monkeypatch) -> None:
    target = create_user(db_session, "cli_reset", "CLI Reset", "old-password")

    def _no_prompts(*_args, **_kwargs) -> str:
        raise AssertionError("getpass must not be called with --password-stdin")

    monkeypatch.setattr(sys, "stdin", io.StringIO("new-password\n"))
    monkeypatch.setattr(cli.getpass, "getpass", _no_prompts)
    monkeypatch.setattr(cli, "SessionLocal", lambda: db_session)

    cli.main(["reset-password", "--username", "CLI_reset", "--password-stdin"])

    db_session.expire_all()
    assert verify_password(target.password_hash, "new-password")
    assert not verify_password(target.password_hash, "old-password")


def test_cli_reset_password_unknown_username_is_a_clean_message(
    db_session: Session, monkeypatch, caplog
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("new-password\n"))
    monkeypatch.setattr(cli, "SessionLocal", lambda: db_session)

    with caplog.at_level(logging.INFO, logger="app.cli"):
        # A traceback would surface as an exception here.
        cli.main(["reset-password", "--username", "ghost", "--password-stdin"])

    assert any("ghost" in message for message in caplog.messages)


# --- service: duplicate check on create ----------------------------------------------


def test_create_user_service_raises_on_case_insensitive_duplicate(db_session: Session) -> None:
    create_user(db_session, "alice", "Alice", TEST_PASSWORD)
    with pytest.raises(DuplicateUsernameError):
        create_user(db_session, "ALICE", "Alice Copy", TEST_PASSWORD)
    assert get_by_username(db_session, "alice").full_name == "Alice"
