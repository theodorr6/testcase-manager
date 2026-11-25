"""The owner migration backfills existing rows (iteration 25c, spec.md §6).

owner_id is NOT NULL, so a migration that adds it without a backfill fails on
a non-empty table — and this is every database this app will run against. The
test therefore upgrades a real database that ALREADY HOLDS cases to the head
before the owner migration, seeds rows through plain SQL (the ORM would try to
write a column that does not exist yet), then upgrades to head.
"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

# The head before the owner migration: the external_id revision.
PRE_OWNER_HEAD = "c3d4e5f6a7b8"


def test_upgrade_backfills_owner_from_author(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic.config import Config

    from alembic import command
    from tests.conftest import set_settings

    db_file = tmp_path / "owner-migration.db"

    # env.py reads the URL from Settings, and Settings from the environment;
    # point both at a throwaway file the way the suite does for the whole
    # database.
    set_settings(monkeypatch, DATABASE_URL=f"sqlite:///{db_file}")
    config = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))

    # The schema as it stood before 25c: every case has an author, no
    # owner column.
    command.upgrade(config, PRE_OWNER_HEAD)
    engine = create_engine(f"sqlite:///{db_file}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (username, password_hash, is_admin, is_active, created_at) "
                "VALUES ('alice', 'hash', 0, 1, '2026-01-01 00:00:00'), "
                "       ('bob', 'hash', 0, 1, '2026-01-01 00:00:00')"
            )
        )
        conn.execute(text("INSERT INTO teams (name, is_active) VALUES ('Payments', 1)"))
        conn.execute(
            text(
                "INSERT INTO test_cases "
                "(name, type_id, team_id, is_automated, author_id, created_at, updated_at) "
                "VALUES ('case one', 1, 1, 0, 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00'), "
                "       ('case two', 1, 1, 0, 2, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
            )
        )
    engine.dispose()

    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{db_file}")
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT owner_id, author_id FROM test_cases ORDER BY id")).all()
        not_null = {
            row[1]: row[3] for row in conn.execute(text("PRAGMA table_info(test_cases)")).all()
        }
        foreign_keys = conn.execute(text("PRAGMA foreign_key_list(test_cases)")).all()
    engine.dispose()

    # Every row is owned by whoever authored it (spec.md §6).
    assert [tuple(row) for row in rows] == [(1, 1), (2, 2)]
    # And the column is really NOT NULL, not just filled in.
    assert not_null["owner_id"] == 1
    # And it is a real foreign key onto users.id.
    assert any(
        fk[3] == "owner_id" and fk[2] == "users" for fk in foreign_keys
    ), "owner_id must reference users.id"
