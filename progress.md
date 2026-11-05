# progress.md — build log

> **This file is the project's memory between sessions.** Each context window starts
> empty; this file is how the next one knows what happened. Read it in full at the
> start of every task. Update it at the end of every task, before reporting done.
>
> Append to the log. Do not rewrite history. Keep entries short.

---

## Current status

**Iteration:** 1 — done
**App runs:** yes — `uvicorn app.main:app`, `GET /healthz` → `{"status": "ok"}`
**Tests:** 14 passing (pytest)
**Next task:** `prompts/iteration-02-auth.md`

---

## Iterations

| #  | Goal                                        | Status      |
|----|---------------------------------------------|-------------|
| 0  | Skeleton, config, `/healthz`, test harness  | done        |
| 1  | Models + first Alembic migration + seeds    | done        |
| 2  | Auth: hashing, login, logout, session, CSRF | not started |
| 3  | Base layout, Tailwind build, component macros | not started |
| 4  | Test case list view (read-only)             | not started |
| 5  | Create test case, with HTMX step rows       | not started |
| 6  | Detail view, edit, delete                   | not started |
| 7  | Filtering, search, CSV export               | not started |
| 8  | Admin: users, teams, types                  | not started |
| 9  | Hardening + deployment                      | not started |

Status values: `not started` → `in progress` → `done`.

---

## Log

- **2026-11-05** — Python pinned to 3.11 (3.11.7), matching the installed
  interpreter. Nothing in the app requires 3.12+; revisit before 3.11 goes EOL
  in late 2027.
- **2026-11-05** — Password hashing uses `argon2-cffi` directly instead of
  `passlib[argon2]`. passlib has been unmaintained since 2020 and breaks on 3.13,
  so the wrapper buys nothing.

Newest entry at the top. One entry per completed task.

```
### Iteration N — <goal>            <YYYY-MM-DD>
Built:      <what now exists, in one or two lines>
Files:      <files added or changed>
Tests:      <n passing> — <what they cover>
Deviations: <anything that differs from spec.md, and why — or "none">
Notes:      <anything the next session needs to know>
```

### Iteration 1 — database layer, models, first migration    2026-11-05
Built:      `Base` + engine/`SessionLocal`/`get_db` (SQLite pragmas: foreign_keys, WAL, busy_timeout); the five models of spec §6 in `app/models/` (lowercase-email validator, UTC datetimes with `onupdate`, `TestCase.steps` cascade + `position` ordering, indexes on team/type/is_automated); Alembic wired to `get_settings().DATABASE_URL` with `render_as_batch`, migration `acf4c91f9701_initial_schema` seeding Sanity/Smoke/Regression (sort_order 1–3). Test fixtures: session-scoped temp-file DB built by `alembic upgrade head`, function-scoped rollback-only session.
Files:      `app/db/base.py`, `app/db/session.py`, `app/models/{__init__,user,team,test_case_type,test_case}.py`, `alembic.ini`, `alembic/env.py`, `alembic/script.py.mako`, `alembic/versions/acf4c91f9701_initial_schema.py`, `tests/conftest.py`, `tests/test_models.py`. Also fixed the carry-over: `clear_settings_cache` annotated `Iterator[None]`.
Tests:      14 passing (11 new) — five tables created, exactly 3 seeded types, step round-trip ordered by position, cascade delete, FK violation raises (proves the pragma is live — verified it fails with the pragma commented out), duplicate email/team/type/position raise, lowercase email, timestamps set and `updated_at` moves on update.
Deviations: none vs spec.
Notes:      `TestCase.steps` uses the string annotation `Mapped[list["TestStep"]]` (forward reference). `alembic` run from the repo root; `.env` supplies `SECRET_KEY` for CLI runs. Acceptance: fresh `upgrade head` → 5 tables + 3 types; `downgrade base` → clean; re-upgrade works.

### Iteration 0 — Skeleton, config, `/healthz`, test harness    2026-11-05
Built:      `create_app()` factory with stdlib logging to stdout and `GET /healthz`; `Settings` (pydantic-settings, `.env` support, cached `get_settings()`, `SECRET_KEY` required); package layout per spec §5 with empty `db/`, `models/`, `services/`, `web/`, `web/routes/` packages; pytest + ruff harness. Missing `SECRET_KEY` now exits with a one-line configuration error, not a pydantic traceback.
Files:      `app/__init__.py`, `app/main.py`, `app/core/{__init__,config}.py`, `app/db/__init__.py`, `app/models/__init__.py`, `app/services/__init__.py`, `app/web/__init__.py`, `app/web/routes/__init__.py`, `tests/{__init__,conftest,test_health}.py`, `requirements.txt`, `requirements-dev.txt`, `.env.example`, `.gitignore`, `ruff.toml`, `README.md`. Also created a local (git-ignored) `.env` with a generated `SECRET_KEY` so the server can start.
Tests:      1 passing — `GET /healthz` returns 200 `{"status": "ok"}`. Passes with and without `.env` present (conftest pins dummy env vars before app import).
Deviations: none vs spec. Environment note: the existing `.venv` is Python **3.11.7**, not the 3.13 the task file assumed (spec §4 says 3.12). Used it as instructed; all pinned versions are 3.11-compatible.
Notes:      Pins: fastapi 0.162.0, uvicorn[standard] 0.54.0, jinja2 3.1.6, python-multipart 0.0.33, sqlalchemy 2.1.8, alembic 1.20.1, pydantic 2.14.3, pydantic-settings 2.16.2, passlib[argon2] 1.7.4, itsdangerous 2.2.0, pytest 9.2.0, httpx 0.28.1, ruff 0.17.3. ruff.toml targets py312 per task; no `alembic/`, no templates, no CSS yet.

---

## Decisions

Spec changes the human has approved, newest first. Nothing goes here without
their explicit approval.

- **2026-11-05** — Python pinned to 3.11 (3.11.7), matching the only installed
  interpreter. Nothing in the app requires 3.12+. `ruff.toml` targets `py311` to
  match. Revisit before 3.11 reaches end of life in late 2027.
- **2026-11-05** — Password hashing uses `argon2-cffi` directly instead of
  `passlib[argon2]`. passlib has been unmaintained since 2020 and breaks on Python
  3.13, where the stdlib `crypt` module was removed, so the wrapper adds risk
  without adding anything.
- **2026-11-05** — Priority label dropped; replaced with **Type** (Sanity, Smoke,
  Regression, …) as an admin-managed list.
- **2026-11-05** — Stack fixed to FastAPI + Jinja2 + HTMX + Tailwind standalone CLI,
  to match the backend stack the company already runs.
- **2026-11-05** — v1 covers the test case library only. No test runs or results.

---

## Open questions for the human

Things that blocked a task or needed a judgement call. Add them here *and* stop;
do not guess and continue.

- **2026-11-05** — The existing `.venv` is Python 3.11.7, but `spec.md` §4 pins
  Python 3.12 and the task file assumed 3.13. I used the venv as instructed and
  pinned 3.11-compatible package versions. Should the venv be rebuilt on 3.12 to
  match the spec, or is 3.11 acceptable?

---

## Known issues / debt

Things that work but should be revisited. Keep it honest.

- **2026-11-05** — SQLite returns **naive** datetimes even though columns are
  `DateTime(timezone=True)`: what we store is UTC, and what we read back must be
  treated as UTC. No conversion code in v1 (task 1 explicitly defers it); keep
  this in mind in any code that compares or renders datetimes.
