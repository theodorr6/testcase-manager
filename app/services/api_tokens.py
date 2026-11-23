"""API token lifecycle (spec.md §6, §8; 21a). No FastAPI imports (spec.md §5).

The token is `tcm_` + 32 random bytes (21a §2). Only its SHA-256 hash and a
display prefix are stored; the raw value is returned from mint_token exactly
once and is then unrecoverable.
"""

import hashlib
import secrets
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.api_token import ApiToken
from app.models.user import User

# The public marker: every token starts with it (GLOSSARY.md).
TOKEN_MARKER = "tcm_"

# last_used_at is rewritten at most this often per token (21a §4).
LAST_USED_STALE_AFTER = timedelta(minutes=5)


def mint_token(db: Session, user: User, label: str) -> tuple[ApiToken, str]:
    """Create a token for a user; return (row, raw token).

    Only the hash is stored; the raw value is printed once by the caller and
    then never shown again (spec.md §6, 21a §2).
    """
    token = f"{TOKEN_MARKER}{secrets.token_urlsafe(32)}"
    row = ApiToken(
        user_id=user.id,
        label=label,
        # SHA-256, NOT argon2, next to security.py's argon2 on purpose
        # (spec.md §6): a password is low-entropy and guessable, so a slow
        # hash makes guessing expensive; a token is 32 random bytes, there
        # is nothing to guess, and it is verified on every single request,
        # so argon2 would add its cost to every API call and buy nothing.
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        # First 12 characters: displayable without holding the secret.
        prefix=token[:12],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, token


def find_by_token(db: Session, token: str) -> ApiToken | None:
    """The row whose hash matches the presented token, or None."""
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return db.execute(select(ApiToken).where(ApiToken.token_hash == digest)).scalar_one_or_none()


def list_tokens(db: Session, username: str | None = None) -> Sequence[ApiToken]:
    """All tokens, or one user's; oldest first (21a §3's list-tokens)."""
    stmt = select(ApiToken).join(User).order_by(ApiToken.id)
    if username is not None:
        # Usernames are stored lowercase (models/user.py).
        stmt = stmt.where(User.username == username.lower())
    return list(db.execute(stmt).scalars().all())


def revoke(db: Session, row: ApiToken) -> None:
    """Set revoked_at. Already revoked is not an error (21a §3): the row is
    the record that the token existed and when it stopped, and deleting it
    would lose that — and last_used_at with it."""
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        db.commit()


def touch_last_used(db: Session, row: ApiToken) -> None:
    """Refresh last_used_at only when it is missing or five minutes old.

    This looks like an optimisation and is actually about lock contention
    (21a §4): updating it on every request would turn every read into a
    write, and SQLite takes a write lock for each one.
    """
    # SQLite's DATETIME storage drops the offset, so a read-back value is
    # naive; it is UTC by the same convention as every other timestamp in
    # this app, so put the marker back before comparing.
    last = row.last_used_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    now = datetime.now(UTC)
    if last is None or now - last > LAST_USED_STALE_AFTER:
        row.last_used_at = now
        db.commit()
