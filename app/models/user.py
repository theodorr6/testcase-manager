"""User model (spec.md §6)."""

import re
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base

# GLOSSARY.md: 3 to 50 chars of lowercase letters, digits, dot, underscore or
# hyphen, starting with a letter or digit.
_USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,49}")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stored lowercase so lookups never depend on the case of the input.
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    @validates("username")
    def _validate_username(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.lower()
        if not _USERNAME_RE.fullmatch(value):
            raise ValueError(f"Invalid username: {value!r}")
        return value
