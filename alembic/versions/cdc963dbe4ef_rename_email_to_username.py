"""rename_email_to_username

Revision ID: cdc963dbe4ef
Revises: acf4c91f9701
Create Date: 2026-11-06 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "cdc963dbe4ef"
down_revision: str | Sequence[str] | None = "acf4c91f9701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # spec.md §6: the column is `username` (str(50), lowercased) — there is no
    # email address in the app. Values in databases built before this migration
    # are carried over as-is; a dev database with email-shaped usernames is
    # rebuilt from scratch (backups are file copies) rather than fixed here.
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.alter_column(
            "email",
            new_column_name="username",
            type_=sa.String(length=50),
            existing_nullable=False,
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.alter_column(
            "username",
            new_column_name="email",
            type_=sa.String(length=255),
            existing_nullable=False,
        )
