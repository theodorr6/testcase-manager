"""Test case and step models (spec.md §6) — one aggregate, one file."""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.attachment import Attachment
from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case_type import TestCaseType
from app.models.user import User


class TestCase(Base):
    __tablename__ = "test_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    prerequisites: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_id: Mapped[int] = mapped_column(
        ForeignKey("test_case_types.id"), nullable=False, index=True
    )
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)
    is_automated: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    jira_key: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # SET NULL is the feature, not an implementation detail: deleting a
    # folder unfies its cases rather than deleting them (spec.md §6).
    folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("folders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Nullable: every case created through the web UI has none. Unique: it is
    # the key the API upsert turns on — two cases claiming the same automation
    # test is the state this column exists to prevent (spec.md §6). SQLite
    # treats NULLs as distinct, so web-created cases never collide.
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True)
    # NOT NULL with no ondelete behaviour: users are deactivated, never
    # deleted (spec.md §6), so the row an owner points at always exists.
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # Three columns point at users.id, so SQLAlchemy needs the path told to it.
    type: Mapped[TestCaseType] = relationship()
    team: Mapped[Team] = relationship()
    # Paired with Folder.cases: both sides of one foreign key, so an
    # assignment through either keeps the other side's collection in sync.
    folder: Mapped[Folder | None] = relationship(back_populates="cases")
    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    author: Mapped[User] = relationship(foreign_keys=[author_id])
    updated_by: Mapped[User | None] = relationship(foreign_keys=[updated_by_id])
    steps: Mapped[list["TestStep"]] = relationship(
        back_populates="test_case",
        order_by="TestStep.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    # passive_deletes like steps: the database's ON DELETE CASCADE removes
    # the rows; the FILES are the storage service's job (spec.md §6).
    attachments: Mapped[list[Attachment]] = relationship(
        back_populates="test_case",
        order_by="Attachment.uploaded_at",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class TestStep(Base):
    __tablename__ = "test_steps"
    __table_args__ = (UniqueConstraint("test_case_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    test_case_id: Mapped[int] = mapped_column(
        ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    expected_result: Mapped[str | None] = mapped_column(Text, nullable=True)

    test_case: Mapped[TestCase] = relationship(back_populates="steps")
