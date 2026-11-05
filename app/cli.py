"""Command-line administration: `python -m app.cli create-user ...`.

The password is always prompted (twice, to confirm) and never taken from the
command line — argv lands in shell history and the process list.
"""

import argparse
import getpass
import logging
import sys
from collections.abc import Sequence

from app.db.session import SessionLocal
from app.services.users import create_user, get_by_email

log = logging.getLogger(__name__)


def _create_user(email: str, name: str, admin: bool) -> None:
    db = SessionLocal()
    try:
        if get_by_email(db, email) is not None:
            log.info("A user with email %s already exists; nothing created.", email)
            return
        password = getpass.getpass("Password: ")
        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            log.info("Passwords do not match; nothing created.")
            return
        user = create_user(db, email, name, password, is_admin=admin)
        # Never log the password or its hash — only what was created.
        log.info(
            "Created user %s (%s)%s",
            user.email,
            user.full_name,
            ", admin" if user.is_admin else "",
        )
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
    create_parser.add_argument("--email", required=True)
    create_parser.add_argument("--name", required=True, help="Full name for the user")
    create_parser.add_argument("--admin", action="store_true", help="Grant admin access")
    args = parser.parse_args(argv)

    if args.command == "create-user":
        _create_user(args.email, args.name, args.admin)


if __name__ == "__main__":
    main()
