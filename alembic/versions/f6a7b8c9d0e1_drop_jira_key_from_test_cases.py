"""drop jira_key from test_cases

Revision ID: f6a7b8c9d0e1
Revises: d4e5f6a7b8c9
Create Date: 2026-11-26 09:00:00.000000

The Jira key is removed entirely (iteration 25e²): the field is unused, and
every stored Jira key is DELETED by this migration. The values are NOT
recoverable — SQLite's batch mode rebuilds the table without the column, and
nothing is exported first. Downgrade re-adds the column nullable, but only as
an empty column; the old values are gone either way.

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6a7b8c9d0e1"
down_revision: str | Sequence[str] | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # render_as_batch: SQLite cannot DROP COLUMN in place; alembic's batch
    # mode rebuilds the table. This is also why the stored keys cannot be
    # recovered — the rebuild simply omits the column.
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.drop_column("jira_key")


def downgrade() -> None:
    """Downgrade schema."""
    # Re-adds the column, but NULL for every row: the original values were
    # destroyed by the upgrade and do not come back.
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.add_column(sa.Column("jira_key", sa.String(length=40), nullable=True))
