"""CLI tests for `python -m app.cli create-user`.

Only the `--password-stdin` path is automated here: on Windows the
interactive `getpass` path reads the console directly (msvcrt) and cannot
be piped, so it is verified by hand, not by a test.
"""

import io
import sys

from sqlalchemy.orm import Session

import app.cli as cli
from app.core.security import verify_password
from app.services.users import get_by_username


def test_create_user_reads_password_from_stdin_without_prompting(
    db_session: Session, monkeypatch
) -> None:
    def _no_prompts(*_args, **_kwargs) -> str:
        raise AssertionError("getpass must not be called with --password-stdin")

    monkeypatch.setattr(sys, "stdin", io.StringIO("stdin-secret\n"))
    monkeypatch.setattr(cli.getpass, "getpass", _no_prompts)
    # Route the CLI's own session at the test session (the rollback-only
    # one); create_user commits, which ends the transaction, so the row
    # persists in the session DB like the other fixtures' users do.
    monkeypatch.setattr(cli, "SessionLocal", lambda: db_session)

    cli.main(["create-user", "--username", "cli_probe", "--name", "CLI Probe", "--password-stdin"])

    user = get_by_username(db_session, "cli_probe")
    assert user is not None
    assert user.full_name == "CLI Probe"
    assert verify_password(user.password_hash, "stdin-secret")


def test_create_user_stdin_strips_the_trailing_newline(db_session: Session, monkeypatch) -> None:
    # 12+ characters: the password minimum (spec.md §8, iteration 9a).
    monkeypatch.setattr(sys, "stdin", io.StringIO("trailing-newline\n"))
    monkeypatch.setattr(cli, "SessionLocal", lambda: db_session)

    cli.main(["create-user", "--username", "cli_trim", "--name", "CLI Trim", "--password-stdin"])

    user = get_by_username(db_session, "cli_trim")
    assert user is not None
    assert verify_password(user.password_hash, "trailing-newline")
