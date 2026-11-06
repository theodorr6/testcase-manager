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
from app.services.users import create_user, get_by_username, set_password

log = logging.getLogger(__name__)


def _create_user(username: str, name: str, admin: bool, password_stdin: bool) -> None:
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
            user = create_user(db, username, name, password, is_admin=admin)
        except PasswordTooShortError as exc:
            # The rule is enforced in the service (iteration 9a); the CLI
            # reports it as a clean log line, like its other refusals.
            log.info("%s; nothing created.", exc)
            return
        # Never log the password or its hash — only what was created.
        log.info(
            "Created user %s (%s)%s",
            user.username,
            user.full_name,
            ", admin" if user.is_admin else "",
        )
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
    create_parser.add_argument("--name", required=True, help="Full name for the user")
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
    args = parser.parse_args(argv)

    if args.command == "create-user":
        _create_user(args.username, args.name, args.admin, args.password_stdin)
    elif args.command == "reset-password":
        _reset_password(args.username, args.password_stdin)


if __name__ == "__main__":
    main()
