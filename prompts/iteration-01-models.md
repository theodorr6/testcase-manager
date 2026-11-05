# Iteration 1 — database layer, models, first migration

Read `progress.md`, `GLOSSARY.md`, and `spec.md` §4, §6 and §10, then open your reply
with the context check from `AGENTS.md` §1.

## Goal

Every table in `spec.md` §6 exists, created by an Alembic migration, with the three
test case types seeded. No routes, no templates, no auth, no CSS — this iteration ends
with a database and tests, nothing a browser can reach.

## In scope — create these files

```
app/db/base.py
app/db/session.py
app/models/__init__.py        (update: export the models)
app/models/user.py
app/models/team.py
app/models/test_case_type.py
app/models/test_case.py        (TestCase and TestStep — one aggregate, one file)
alembic.ini
alembic/env.py
alembic/script.py.mako
alembic/versions/<generated>_initial_schema.py
tests/conftest.py              (update: database fixtures)
tests/test_models.py
```

`alembic.ini` at the repo root is expected and does not count as going outside
`spec.md` §5. Leave `app/web/` and `app/services/` untouched.

## 0. Carry-over fix: annotate generators correctly

`tests/conftest.py` has `def clear_settings_cache() -> None:` on a function that
`yield`s. A generator function returns an iterator, so the correct annotation is
`Iterator[None]` (`from collections.abc import Iterator`). Fix it.

This matters here because `get_db()` below is also a generator, and ruff's current
rule set does not type-check, so a wrong annotation passes lint silently. Annotate
every generator in this iteration as `Iterator[...]`.

## 1. `app/db/base.py`

A single `Base(DeclarativeBase)`. Nothing else — no mixins, no shared columns, no
`id` base class. Models declare their own columns.

## 2. `app/db/session.py`

- An engine built from `get_settings().DATABASE_URL`.
- A `SessionLocal` session factory (`autocommit=False`, `autoflush=False`).
- A `get_db()` generator dependency yielding a session and closing it in `finally`.
  Define it here even though no route uses it yet; iteration 2 will.
- **SQLite pragmas**, per `spec.md` §4. Register a `connect` event listener on the
  engine that issues, on every new connection:
  - `PRAGMA foreign_keys=ON`
  - `PRAGMA journal_mode=WAL`
  - `PRAGMA busy_timeout=5000`

  Apply them only when the URL is SQLite, so a future Postgres URL is unaffected.

The foreign-keys pragma is the important one: SQLite ignores foreign key constraints
unless it is set per connection, which means that without it, the cascade and
foreign-key tests below would pass against a database that is not actually enforcing
anything.

## 3. Models

Follow `spec.md` §6 exactly — every column, type, nullability, default and unique
constraint as written. Use SQLAlchemy 2.0 style (`Mapped[...]`, `mapped_column(...)`)
and `GLOSSARY.md` names.

Specifics the table does not spell out:

- `email` is stored lowercase. Normalize in the model (a validator) so there is one
  place it happens.
- Datetimes are `DateTime(timezone=True)` with Python-side defaults
  (`lambda: datetime.now(timezone.utc)`), and `updated_at` also uses `onupdate`.
- `TestCase.steps` is a relationship to `TestStep`, ordered by `position`, with
  `cascade="all, delete-orphan"` and `passive_deletes=True`; the FK carries
  `ondelete="CASCADE"`.
- `TestStep` has a unique constraint on `(test_case_id, position)`.
- Indexes: `test_cases.team_id`, `test_cases.type_id`, `test_cases.is_automated`.
  The list view filters on all three.
- Relationships from `TestCase` to `Team`, `TestCaseType` and both user columns.
  Give the two user relationships explicit `foreign_keys`, since there are two paths
  to the same table and SQLAlchemy cannot guess.

Note in your report: on SQLite, timezone-aware datetimes come back **naive**. Store
UTC, treat what you read as UTC. Do not add conversion code this iteration — add a
line to **Known issues** in `progress.md` so it is a known property rather than a
surprise later.

## 4. Alembic

`alembic init` as the starting point, then:

- `env.py` reads the URL from `get_settings().DATABASE_URL` rather than `alembic.ini`,
  so there is one source of configuration (`spec.md` §10).
- `target_metadata = Base.metadata`, with every model imported so autogenerate sees
  them.
- `render_as_batch=True` in both `context.configure` calls. SQLite cannot `ALTER
  TABLE` in most useful ways; batch mode is what makes later migrations possible, and
  retrofitting it after the first migration is painful.
- Remove the `sqlalchemy.url` line from `alembic.ini`, or leave it empty, so there is
  no second place the URL could come from.

Then generate one migration, `initial_schema`, containing all five tables. Review the
generated file and fix anything autogenerate got wrong — it is a draft, not an
authority.

**Seed the three types in the migration's `upgrade()`**, as a bulk insert into
`test_case_types`: Sanity, Smoke, Regression, with `sort_order` 1, 2, 3 and
`is_active=True`. `downgrade()` drops the tables, so it needs no matching delete.
No teams and no users are seeded; those come from the admin screens in iteration 8.

## 5. Test fixtures

`DATABASE_URL` is currently `sqlite:///:memory:` in `conftest.py`. **Change this.**
With SQLAlchemy, each new connection to `:memory:` gets its own empty database, so
your tests would see no tables and the failure would look like a migration bug.

Build it this way:

- A **session-scoped** fixture that creates a temporary SQLite *file* (`tmp_path_factory`),
  points `DATABASE_URL` at it, and runs `alembic upgrade head` programmatically
  (`alembic.config.Config` + `alembic.command.upgrade`). Yields the engine.

  Running the real migration rather than `Base.metadata.create_all()` is deliberate:
  the migration is this iteration's main artifact, and `create_all` would never
  exercise it.

- A **function-scoped** `db_session` fixture that opens a connection, begins a
  transaction, binds a session to it, yields, then rolls back. Every test starts from
  the same seeded state and leaves nothing behind.

- Keep the existing `client` fixture and the settings-cache fixture from 0b.

## 6. Tests — `tests/test_models.py`

Write each test before the code it checks where you can. These are the behaviours that
matter; take expected values from `spec.md` §6, not from your implementation:

1. The migration creates all five tables (`sqlalchemy.inspect`).
2. Exactly three types are seeded, named Sanity, Smoke, Regression, in `sort_order`.
3. A test case with three steps round-trips, and `steps` comes back ordered by
   `position`.
4. Deleting a test case deletes its steps — zero `test_steps` rows remain.
5. A `test_case` row referencing a non-existent `team_id` raises `IntegrityError`.
   This is the test that proves the foreign-keys pragma is live; without the pragma it
   silently passes the insert, so assert the *raise*.
6. A second user with the same email raises `IntegrityError`; same for a duplicate
   team name and a duplicate type name.
7. Two steps with the same `position` on one test case raise `IntegrityError`.
8. `email` is stored lowercase when given in mixed case.
9. `created_at` and `updated_at` are populated on insert, and `updated_at` moves on
   update while `created_at` holds still.

## Acceptance criteria

Run each and report what happened:

1. `alembic upgrade head` on a fresh database creates five tables and seeds three types.
2. `alembic downgrade base` removes them cleanly, and `upgrade head` works again after.
3. `pytest` green, with every test above present.
4. Test 5 fails if you comment out the `foreign_keys` pragma. **Check this**, then put
   the pragma back — a cascade test against unenforced foreign keys is a test that
   cannot fail, which is exactly the kind `AGENTS.md` §4 warns about.
5. `ruff check .` and `ruff format --check .` clean.
6. `uvicorn app.main:app` still starts; `/healthz` still answers.
7. Nothing was added under `app/web/` or `app/services/`, and no template, CSS or
   route was created.

## When done

Update `progress.md`: iteration 1 → `done`, the SQLite naive-datetime note under
**Known issues**, a log entry, and **Next task** → `prompts/iteration-02-auth.md`.
Then your short report.
