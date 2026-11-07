"""Folder model (spec.md §6)."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.team import Team

if TYPE_CHECKING:  # typing only: test_case.py imports from here (circular)
    from app.models.test_case import TestCase


class Folder(Base):
    __tablename__ = "folders"
    # The database cannot express "unique within the team, case-insensitive",
    # so the service checks case-insensitiveness; this constraint still
    # guards exact duplicates at the schema level (same split as teams).
    __table_args__ = (UniqueConstraint("team_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    team: Mapped[Team] = relationship()
    # Deliberately no cascade: deleting a folder unfies its cases
    # (ON DELETE SET NULL on TestCase.folder_id), never deletes them.
    # The import is typing-only: test_case.py already imports from here,
    # and a runtime import would be circular. Paired with TestCase.folder:
    # both sides of one foreign key, so the two collections stay in sync.
    cases: Mapped[list["TestCase"]] = relationship(back_populates="folder")
