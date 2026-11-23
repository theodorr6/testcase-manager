"""API token model (spec.md §6) — a bearer credential for the JSON API (21a).

The token itself is never stored: only its SHA-256 hash and a display
prefix (spec.md §6). A minted value is printed once and then its hash is
the only way back to the row.
"""

from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.user import User


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    # What the token is for — "laptop", "desktop" (spec.md §6).
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    # SHA-256 hex of the token, unique, indexed (spec.md §6). The raw token
    # appears nowhere in the database.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # The token's first 12 characters, for display only: a list can name a
    # token without holding the secret (spec.md §6).
    prefix: Mapped[str] = mapped_column(String(12), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set, never deleted: the row is the record that the token existed and
    # when it stopped (21a §1). Deleting it would lose that, and
    # last_used_at with it.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship()
