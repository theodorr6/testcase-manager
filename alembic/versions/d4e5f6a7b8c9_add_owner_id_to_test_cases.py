"""add owner_id to test_cases, backfilled from author_id

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-11-26 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e5f6a7b8c9"
down_revision: str | Sequence[str] | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable first: adding a NOT NULL column without a backfill fails on a
    # non-empty table, and this is every database this app will run against
    # (spec.md §6). The backfill lands BEFORE the column goes NOT NULL and
    # before the constraint exists.
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.Integer(), nullable=True))
    # Owner is not the author (spec.md §6): a new case starts owned by its
    # creator, and every existing case has an author, so backfilling from
    # author_id leaves no row with an unknown owner.
    op.execute("UPDATE test_cases SET owner_id = author_id")
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.alter_column("owner_id", existing_type=sa.Integer(), nullable=False)
        # Named, like uq_test_cases_external_id: a constraint the ORM cannot
        # reflect by position is a trap for the next migration.
        batch_op.create_foreign_key(
            "fk_test_cases_owner_id_users", "users", ["owner_id"], ["id"]
        )


def downgrade() -> None:
    """Downgrade schema."""
    # The column and its constraint in one batch rebuild: SQLite cannot drop
    # a constraint from an existing table without the copy-and-move rewrite.
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.drop_constraint("fk_test_cases_owner_id_users", type_="foreignkey")
        batch_op.drop_column("owner_id")
