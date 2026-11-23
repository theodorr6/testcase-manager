"""API token tests (spec.md §6, §8; 21a).

The dependency's failure modes are called directly with a minimal Request:
it is a plain function, and 21b's routes exercise the same path through
TestClient (tests/test_api.py) on top of this.
"""

import hashlib
import logging
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Request

import app.cli as cli
from app.models.api_token import ApiToken
from app.services import api_tokens as token_service
from app.services.users import create_user
from app.web.deps import require_api_token

PASSWORD = "correct-horse-battery-staple"


def _request(headers: dict[str, str] | None = None) -> Request:
    """A bare request with no session middleware: any attempt by a
    dependency to read request.session raises instead of returning a
    session, which is what makes 'the cookie does not authenticate'
    observable here."""
    raw = [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/me",
            "headers": raw,
            "query_string": b"",
        }
    )


def _bearer_request(token: str) -> Request:
    return _request({"Authorization": f"Bearer {token}"})


def _row(db_session: Session) -> ApiToken:
    return db_session.execute(select(ApiToken)).scalar_one()


def _fail(token: str, db_session: Session) -> HTTPException:
    with pytest.raises(HTTPException) as exc:
        require_api_token(_bearer_request(token), db_session)
    return exc.value


# --- minting: hash and prefix only (21a §2) ---------------------------------


def test_mint_stores_hash_and_prefix_only(db_session: Session) -> None:
    user = create_user(db_session, "minted", PASSWORD)
    row, token = token_service.mint_token(db_session, user, "laptop")

    assert token.startswith("tcm_")
    # tcm_ + token_urlsafe(32): 32 random bytes, 43 urlsafe characters.
    assert len(token) == len("tcm_") + 43
    # The same string hashed matches the stored hash.
    assert row.token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert row.prefix == token[:12]
    # The raw token appears nowhere in the database — assert on the columns.
    for value in (row.token_hash, row.prefix, row.label):
        assert token not in value


# --- the dependency: happy path and the failure modes (21a §4) --------------


def test_minted_token_verifies_through_the_dependency(db_session: Session) -> None:
    user = create_user(db_session, "verified", PASSWORD)
    _, token = token_service.mint_token(db_session, user, "laptop")

    authed = require_api_token(_bearer_request(token), db_session)

    assert authed.id == user.id


def test_revoked_token_is_rejected(db_session: Session) -> None:
    user = create_user(db_session, "revoked_owner", PASSWORD)
    _, token = token_service.mint_token(db_session, user, "laptop")
    token_service.revoke(db_session, _row(db_session))

    exc = _fail(token, db_session)

    assert exc.status_code == 401
    # The row survives revocation: it is the record the token existed
    # (21a §1), and list-tokens still shows it.
    row = _row(db_session)
    assert row.revoked_at is not None


# --- failure modes share one body -------------------------------------------


def test_unknown_revoked_and_inactive_share_status_and_body(db_session: Session) -> None:
    unknown = "tcm_" + "z" * 43

    # A revoked token: mint, keep the raw value, revoke.
    user = create_user(db_session, "revoked_owner", PASSWORD)
    _, revoked_token = token_service.mint_token(db_session, user, "laptop")
    token_service.revoke(db_session, _row(db_session))

    # An active user's token and a deactivated user's token.
    user2 = create_user(db_session, "still_active", PASSWORD)
    _, good_token = token_service.mint_token(db_session, user2, "laptop")
    user3 = create_user(db_session, "deactivated", PASSWORD)
    _, inactive_token = token_service.mint_token(db_session, user3, "laptop")
    user3.is_active = False
    db_session.commit()

    results = [
        (exc.status_code, exc.detail)
        for exc in (
            _fail(unknown, db_session),
            _fail(revoked_token, db_session),
            _fail(inactive_token, db_session),
        )
    ]

    # All three 401, one message: none of them may be told which one they hit.
    assert results == [(401, "Invalid API token.")] * 3
    # The good token still passes: the failures are specific, not blanket.
    assert require_api_token(_bearer_request(good_token), db_session).id == user2.id


def test_every_401_path_carries_www_authenticate(db_session: Session) -> None:
    # RFC 7235: every 401 carries WWW-Authenticate. A strict client treats
    # its absence as a protocol error rather than an auth failure, so the
    # failed-token path needs the same header as the malformed-header one.
    failures = [
        _fail("tcm_" + "z" * 43, db_session),  # a token that matches no row
    ]
    with pytest.raises(HTTPException) as exc:
        require_api_token(_request(), db_session)  # no header at all
    failures.append(exc.value)
    for exc in failures:
        assert exc.status_code == 401
        assert exc.headers == {"WWW-Authenticate": "Bearer"}


def test_missing_authorization_header_401s_with_www_authenticate(db_session: Session) -> None:
    with pytest.raises(HTTPException) as exc:
        require_api_token(_request(), db_session)

    assert exc.value.status_code == 401
    assert exc.value.headers == {"WWW-Authenticate": "Bearer"}


@pytest.mark.parametrize(
    "header",
    [
        "Bearer",  # scheme with no token
        "Bearer   ",  # scheme, whitespace, nothing
        "tcm_" + "a" * 43,  # a token with no Bearer prefix
    ],
)
def test_malformed_authorization_header_401s_with_www_authenticate(
    db_session: Session, header: str
) -> None:
    with pytest.raises(HTTPException) as exc:
        require_api_token(_request({"Authorization": header}), db_session)

    assert exc.value.status_code == 401
    assert exc.value.headers == {"WWW-Authenticate": "Bearer"}


def test_session_cookie_does_not_authenticate_the_token_dependency(db_session: Session) -> None:
    # A signed-in cookie with no Authorization header must 401. The request
    # carries no session middleware, so if the dependency ever read the
    # session it would raise a different error and this test would fail
    # loudly (spec.md §8: the two credential kinds stay separate).
    with pytest.raises(HTTPException) as exc:
        require_api_token(_request({"Cookie": "session=some-session-value"}), db_session)

    assert exc.value.status_code == 401


# --- last_used_at: written at most once every five minutes (21a §4) ---------


def test_last_used_set_on_first_use_and_not_rewritten(db_session: Session) -> None:
    user = create_user(db_session, "first_use", PASSWORD)
    _, token = token_service.mint_token(db_session, user, "laptop")
    row = _row(db_session)
    assert row.last_used_at is None

    require_api_token(_bearer_request(token), db_session)
    db_session.expire(row)
    first = row.last_used_at
    assert first is not None

    time.sleep(0.05)
    require_api_token(_bearer_request(token), db_session)
    db_session.expire(row)

    # Inside five minutes: no rewrite. If every request wrote, this would
    # differ by at least the sleep.
    assert row.last_used_at == first


def test_last_used_refreshed_when_stale(db_session: Session) -> None:
    user = create_user(db_session, "stale_use", PASSWORD)
    _, token = token_service.mint_token(db_session, user, "laptop")
    row = _row(db_session)
    stale = datetime.now(UTC) - timedelta(minutes=6)
    row.last_used_at = stale
    db_session.commit()

    require_api_token(_bearer_request(token), db_session)
    db_session.expire(row)

    # Read-back from SQLite is naive (its DATETIME storage drops the
    # offset), so compare against the naive form of `stale`.
    assert row.last_used_at is not None and row.last_used_at > stale.replace(tzinfo=None)


# --- the CLI (21a §3) --------------------------------------------------------


def _run_cli(monkeypatch: pytest.MonkeyPatch, db_session: Session, *argv: str) -> None:
    # Route the CLI's own session at the test session, as test_cli.py does.
    monkeypatch.setattr(cli, "SessionLocal", lambda: db_session)
    # basicConfig is a no-op while the root logger still has its import-time
    # handler (bound to the then-current sys.stdout), which would keep the
    # CLI's log lines out of capsys. Clearing it lets main() re-attach to
    # the captured stream.
    logging.getLogger().handlers.clear()
    cli.main(list(argv))


def test_create_token_prints_it_once_and_never_in_logs(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    create_user(db_session, "bob", PASSWORD)

    _run_cli(monkeypatch, db_session, "create-token", "--username", "bob", "--label", "laptop")
    out = capsys.readouterr().out

    token_lines = [line for line in out.splitlines() if line.startswith("tcm_")]
    assert len(token_lines) == 1
    token = token_lines[0]
    # The token appears exactly once — not in the log line either.
    assert out.count(token) == 1
    assert "not be shown again" in out

    row = _row(db_session)
    assert row.user.username == "bob"
    assert row.label == "laptop"
    assert row.token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert row.prefix == token[:12]


@pytest.mark.parametrize(
    "args",
    [
        ["create-token", "--username", "ghost", "--label", "laptop"],  # no such user
    ],
)
def test_create_token_for_unknown_user_creates_nothing(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
) -> None:
    _run_cli(monkeypatch, db_session, *args)
    out = capsys.readouterr().out

    assert not any(line.startswith("tcm_") for line in out.splitlines())
    assert db_session.execute(select(ApiToken)).scalar_one_or_none() is None


def test_create_token_for_inactive_user_creates_nothing(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    user = create_user(db_session, "sleeping", PASSWORD)
    user.is_active = False
    db_session.commit()

    _run_cli(monkeypatch, db_session, "create-token", "--username", "sleeping", "--label", "laptop")
    out = capsys.readouterr().out

    # An error, not a silent success (21a §3).
    assert not any(line.startswith("tcm_") for line in out.splitlines())
    assert "inactive" in out
    assert db_session.execute(select(ApiToken)).scalar_one_or_none() is None


def test_list_tokens_shows_everything_but_the_tokens(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    user = create_user(db_session, "lister", PASSWORD)
    row, secret = token_service.mint_token(db_session, user, "laptop")

    _run_cli(monkeypatch, db_session, "list-tokens")
    out = capsys.readouterr().out

    assert f"id={row.id}" in out
    assert "user=lister" in out
    assert "label=laptop" in out
    assert f"prefix={row.prefix}" in out
    assert "created=" in out and "last_used=never" in out and "active" in out
    # Never the token (21a §3).
    assert secret not in out


def test_list_tokens_filtering_by_username(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    alice = create_user(db_session, "alice_f", PASSWORD)
    carol = create_user(db_session, "carol_f", PASSWORD)
    alice_row, _ = token_service.mint_token(db_session, alice, "laptop")
    token_service.mint_token(db_session, carol, "laptop")

    _run_cli(monkeypatch, db_session, "list-tokens", "--username", "ALICE_F")
    out = capsys.readouterr().out

    assert f"id={alice_row.id}" in out and "user=alice_f" in out
    assert "user=carol_f" not in out

    _run_cli(monkeypatch, db_session, "list-tokens", "--username", "nobody")
    out = capsys.readouterr().out
    assert not any(line.startswith("id=") for line in out.splitlines())


def test_revoke_token_sets_revoked_at_and_is_idempotent(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    user = create_user(db_session, "revokee", PASSWORD)
    row, token = token_service.mint_token(db_session, user, "laptop")
    # Give last_used_at a value: revocation must not touch it.
    require_api_token(_bearer_request(token), db_session)
    db_session.expire(row)
    last_used = row.last_used_at
    assert row.revoked_at is None

    _run_cli(monkeypatch, db_session, "revoke-token", "--id", str(row.id))
    # cli.main closed the shared session (test_cli.py's pattern); re-fetch.
    row = db_session.get(ApiToken, row.id)
    assert row is not None
    assert row.revoked_at is not None
    assert row.last_used_at == last_used.replace(tzinfo=None)

    # Already revoked is not an error (21a §3).
    _run_cli(monkeypatch, db_session, "revoke-token", "--id", str(row.id))
    out = capsys.readouterr().out
    row = db_session.get(ApiToken, row.id)
    assert "Revoked API token id" in out
    assert row is not None and row.revoked_at is not None

    # The row survives: it is the record the token existed (21a §1).
    assert db_session.get(ApiToken, row.id) is not None

    _run_cli(monkeypatch, db_session, "list-tokens")
    out = capsys.readouterr().out
    assert "revoked" in out


def test_revoke_token_unknown_id_changes_nothing(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run_cli(monkeypatch, db_session, "revoke-token", "--id", "99999")
    out = capsys.readouterr().out

    assert "nothing changed" in out


# --- JSON errors on /api/ (21a §5): groundwork for 21b -----------------------


def test_api_path_failures_answer_json(client) -> None:
    # 21a's JSON handler (21b's routes are the thing it was groundwork for):
    # an /api/ failure is the JSON shape a client will parse, with the 401's
    # WWW-Authenticate carried through (RFC 7235).
    response = client.get("/api/me")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/json")
    assert isinstance(response.json().get("detail"), str)
    assert response.headers["www-authenticate"] == "Bearer"


def test_web_path_404_still_answers_html(client) -> None:
    # Do not change what the web routes return (21a §5).
    response = client.get("/definitely-not-a-page")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "<html" in response.text.lower()
