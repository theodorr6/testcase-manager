"""drop_sort_order_and_full_name

Revision ID: bee605dbbc86
Revises: cdc963dbe4ef
Create Date: 2026-11-06 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bee605dbbc86"
down_revision: str | Sequence[str] | None = "cdc963dbe4ef"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # spec.md §6: types order by id (no sort column), and users carry no
    # full name. The seed rows and real rows in earlier migrations are
    # untouched — this only drops the columns.
    with op.batch_alter_table("test_case_types", schema=None) as batch_op:
        batch_op.drop_column("sort_order")
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("full_name")


def downgrade() -> None:
    """Downgrade schema."""
    # Neither value set can be restored: the columns' contents were dropped.
    # sort_order comes back as 0 on every row (the seeded rows had 1, 2, 3),
    # and full_name — which was not null, so a bare re-add would fail on a
    # table with rows — is backfilled with "unknown" for every existing row.
    # This is a schema round-trip, not a data one.
    with op.batch_alter_table("test_case_types", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0"))
        )
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("full_name", sa.String(length=120), nullable=False, server_default="unknown")
        )
