"""add_attachments

Revision ID: a1b2c3d4e5f6
Revises: e17c14328d50
Create Date: 2026-11-20 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "e17c14328d50"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "attachments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("test_case_id", sa.Integer(), nullable=False),
        sa.Column("stored_name", sa.String(length=32), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["test_case_id"], ["test_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("stored_name"),
    )
    # Indexed per spec.md §6: the detail page and the file cleanup on case
    # delete both look a case's attachments up by test_case_id.
    op.create_index("ix_attachments_test_case_id", "attachments", ["test_case_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    # The files on disk are NOT removed by a downgrade: the stored names are
    # the only way back to them, and dropping the table throws that away.
    op.drop_index("ix_attachments_test_case_id", table_name="attachments")
    op.drop_table("attachments")
