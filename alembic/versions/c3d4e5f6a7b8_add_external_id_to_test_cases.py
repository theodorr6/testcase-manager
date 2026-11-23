"""add external_id to test_cases

Revision ID: c3d4e5f6a7b8
Revises: b7c8d9e0f1a2
Create Date: 2026-11-23 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d4e5f6a7b8"
down_revision: str | Sequence[str] | None = "b7c8d9e0f1a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # batch mode because SQLite cannot ALTER a constraint onto an existing
    # table: the copy-and-move rewrite lands the column and its uniqueness
    # in one consistent rebuild (same reason as the folders migration).
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.add_column(sa.Column("external_id", sa.String(length=200), nullable=True))
        # Named because batch mode requires it, and a constraint the ORM
        # cannot reflect by position is a trap for the next migration.
        batch_op.create_unique_constraint("uq_test_cases_external_id", ["external_id"])


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.drop_column("external_id")
