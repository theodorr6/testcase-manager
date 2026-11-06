"""add_folders

Revision ID: e17c14328d50
Revises: bee605dbbc86
Create Date: 2026-11-07 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e17c14328d50"
down_revision: str | Sequence[str] | None = "bee605dbbc86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Unique within the team (spec.md §6). Case-insensitiveness is enforced
    # in the service: a database constraint could only match exact case.
    op.create_table(
        "folders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("team_id", "name"),
    )
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        # ON DELETE SET NULL is the feature, not an implementation detail:
        # deleting a folder unfies its cases rather than deleting them
        # (spec.md §6). batch_alter_table rebuilds the SQLite table so the
        # column and its foreign key land in one consistent rewrite.
        batch_op.add_column(sa.Column("folder_id", sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f("ix_test_cases_folder_id"), ["folder_id"], unique=False)
        batch_op.create_foreign_key(
            batch_op.f("fk_test_cases_folder_id_folders"),
            "folders",
            ["folder_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    """Downgrade schema."""
    # Folder rows and the folders' case assignments cannot be restored by a
    # schema round-trip: the column is dropped, so every case comes back
    # Unfiled.
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_test_cases_folder_id_folders"), type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_test_cases_folder_id"))
        batch_op.drop_column("folder_id")
    op.drop_table("folders")
