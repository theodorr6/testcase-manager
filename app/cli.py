"""Command-line administration: `python -m app.cli create-user ...`.

The password is never taken from the command line — argv lands in shell
history and the process list. By default it is prompted twice (to confirm);
with `--password-stdin` it is read as one stripped line from stdin instead,
for scripted use (the same pattern as `docker login --password-stdin`).
"""

import argparse
import getpass
import logging
import sys
from collections.abc import Sequence

from app.core.security import PasswordTooShortError
from app.db.session import SessionLocal
from app.models.api_token import ApiToken
from app.services.api_tokens import list_tokens, mint_token, revoke
from app.services.users import create_user, get_by_username, set_password

log = logging.getLogger(__name__)


def _create_user(username: str, admin: bool, password_stdin: bool) -> None:
    db = SessionLocal()
    try:
        if get_by_username(db, username) is not None:
            log.info("A user with username %s already exists; nothing created.", username)
            return
        if password_stdin:
            # One line from stdin, stripped, no prompts: this is what makes a
            # pipe work. On Windows getpass reads the console (msvcrt), never
            # a pipe, so the interactive path hangs when piped.
            password = sys.stdin.readline().strip()
        else:
            password = getpass.getpass("Password: ")
            confirm = getpass.getpass("Confirm password: ")
            if password != confirm:
                log.info("Passwords do not match; nothing created.")
                return
        try:
            create_user(db, username, password, is_admin=admin)
        except PasswordTooShortError as exc:
            # The rule is enforced in the service (iteration 9a); the CLI
            # reports it as a clean log line, like its other refusals.
            log.info("%s; nothing created.", exc)
            return
        # Never log the password or its hash — only what was created.
        log.info("Created user %s%s", username, ", admin" if admin else "")
    finally:
        db.close()


def _reset_password(username: str, password_stdin: bool) -> None:
    db = SessionLocal()
    try:
        user = get_by_username(db, username)
        if user is None:
            log.info("No user with username %s; nothing changed.", username)
            return
        if password_stdin:
            password = sys.stdin.readline().strip()
        else:
            password = getpass.getpass("New password: ")
            confirm = getpass.getpass("Confirm password: ")
            if password != confirm:
                log.info("Passwords do not match; nothing changed.")
                return
        try:
            set_password(db, user, password=password)
        except PasswordTooShortError as exc:
            log.info("%s; nothing changed.", exc)
            return
        # Never log the password or its hash — only whose password moved.
        log.info("Password reset for %s.", user.username)
    finally:
        db.close()


def _create_token(username: str, label: str) -> None:
    db = SessionLocal()
    try:
        user = get_by_username(db, username)
        if user is None:
            log.info("No user with username %s; nothing created.", username)
            return
        if not user.is_active:
            # Minting for an inactive user is an error, not a silent success
            # (21a §3).
            log.info("User %s is inactive; no token created.", username)
            return
        row, token = mint_token(db, user, label)
        # print, not log: the token appears in this output exactly once, and
        # never in a log line (21a §3). It will not be shown again — only
        # its hash is stored.
        print(token)
        print("This token will not be shown again. Store it now.")
        log.info(
            "Created API token id %s (label %s, prefix %s…) for %s.",
            row.id, label, row.prefix, username,
        )
    finally:
        db.close()


def _list_tokens(username: str | None) -> None:
    db = SessionLocal()
    try:
        if username is not None and get_by_username(db, username) is None:
            log.info("No user with username %s.", username)
            return
        rows = list_tokens(db, username)
        if not rows:
            scope = f" for {username}" if username is not None else ""
            log.info("No API tokens%s.", scope)
            return
        for row in rows:
            created = row.created_at.strftime("%Y-%m-%d %H:%M")
            last_used = (
                row.last_used_at.strftime("%Y-%m-%d %H:%M") if row.last_used_at else "never"
            )
            status = (
                f"revoked {row.revoked_at.strftime('%Y-%m-%d %H:%M')}"
                if row.revoked_at
                else "active"
            )
            # Never the token — only its prefix (21a §3).
            print(
                f"id={row.id} user={row.user.username} label={row.label} "
                f"prefix={row.prefix} created={created} last_used={last_used} {status}"
            )
    finally:
        db.close()


def _revoke_token(token_id: int) -> None:
    db = SessionLocal()
    try:
        row = db.get(ApiToken, token_id)
        if row is None:
            log.info("No API token with id %s; nothing changed.", token_id)
            return
        # Idempotent: already revoked is not an error (21a §3).
        revoke(db, row)
        log.info("Revoked API token id %s (label %s).", row.id, row.label)
    finally:
        db.close()


def main(argv: Sequence[str] | None = None) -> None:
    # app.main is not imported here, so configure logging for stdout ourselves.
    logging.basicConfig(
        stream=sys.stdout,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        prog="python -m app.cli", description="Test Case Manager administration"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    create_parser = subparsers.add_parser("create-user", help="Create a user")
    create_parser.add_argument("--username", required=True)
    create_parser.add_argument("--admin", action="store_true", help="Grant admin access")
    create_parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password from stdin (one line) instead of prompting",
    )
    reset_parser = subparsers.add_parser(
        "reset-password",
        help="Reset a user's password (the path back when the admin is the locked-out one)",
    )
    reset_parser.add_argument("--username", required=True)
    reset_parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password from stdin (one line) instead of prompting",
    )
    token_create_parser = subparsers.add_parser(
        "create-token", help="Create an API token for a user (printed once, never again)"
    )
    token_create_parser.add_argument("--username", required=True)
    token_create_parser.add_argument(
        "--label", required=True, help='What it is for — "laptop", "desktop"'
    )
    token_list_parser = subparsers.add_parser(
        "list-tokens", help="List API tokens (the prefixes, never the tokens)"
    )
    token_list_parser.add_argument("--username", help="Limit to one user")
    token_revoke_parser = subparsers.add_parser(
        "revoke-token", help="Revoke an API token by id (idempotent)"
    )
    token_revoke_parser.add_argument("--id", type=int, required=True, dest="token_id")
    args = parser.parse_args(argv)

    if args.command == "create-user":
        _create_user(args.username, args.admin, args.password_stdin)
    elif args.command == "reset-password":
        _reset_password(args.username, args.password_stdin)
    elif args.command == "create-token":
        _create_token(args.username, args.label)
    elif args.command == "list-tokens":
        _list_tokens(args.username)
    elif args.command == "revoke-token":
        _revoke_token(args.token_id)


if __name__ == "__main__":
    main()
