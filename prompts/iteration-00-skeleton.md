# Iteration 0 — project skeleton and test harness

Read `spec.md`, `GLOSSARY.md` and `progress.md`, then open your reply with the
context check from `AGENTS.md` §1 before writing any code.

## Goal

A FastAPI app that starts, answers one health endpoint, reads its configuration from
the environment, and has a working pytest harness. No database, no models, no auth,
no templates, no CSS. This iteration exists to prove the loop works end to end.

## Environment

A Python 3.13 virtualenv already exists at `.venv` and is active in your shell. Write
the requirements files first, then install into that venv with
`pip install -r requirements-dev.txt`. Use the venv that is there; creating another
one, or installing outside it, breaks the human's PyCharm interpreter.

## In scope — create exactly these files

```
app/__init__.py
app/main.py
app/core/__init__.py
app/core/config.py
tests/__init__.py
tests/conftest.py
tests/test_health.py
requirements.txt
requirements-dev.txt
.env.example
.gitignore
ruff.toml
README.md
```

Also create empty `__init__.py` files for `app/db/`, `app/models/`, `app/services/`,
`app/web/` and `app/web/routes/` so the package layout in `spec.md` §5 exists. Leave
them otherwise empty — later iterations fill them.

Do not create anything else. In particular: no Alembic, no SQLAlchemy wiring, no
templates directory, no Tailwind, no Dockerfile.

## Requirements

**`app/core/config.py`**

A `Settings` class using `pydantic-settings`, reading from the environment and from
a `.env` file, with these fields and defaults:

| setting          | type | default                    |
|------------------|------|----------------------------|
| `ENV`            | str  | `"dev"`                    |
| `SECRET_KEY`     | str  | *required, no default*     |
| `DATABASE_URL`   | str  | `"sqlite:///./tcm.db"`     |
| `JIRA_BASE_URL`  | str  | `""`                       |

Expose a single cached accessor (`get_settings()`, `@lru_cache`) so the settings are
read once. Per `spec.md` §10, this is the only module in the project allowed to read
the environment.

**`app/main.py`**

- A `create_app()` factory returning the `FastAPI` instance, and a module-level
  `app = create_app()` so `uvicorn app.main:app` works.
- Title `"Test Case Manager"`.
- Configure stdlib `logging` to stdout at INFO.
- `GET /healthz` → `200 {"status": "ok"}`. Public, no auth.

Nothing else. No middleware yet — the session middleware arrives in iteration 2.

**`requirements.txt`** — pinned, and only what this iteration needs plus what
`spec.md` §4 commits us to: `fastapi`, `uvicorn[standard]`, `jinja2`,
`python-multipart`, `sqlalchemy`, `alembic`, `pydantic`, `pydantic-settings`,
`passlib[argon2]`, `itsdangerous`.

**`requirements-dev.txt`** — `-r requirements.txt`, then `pytest`, `httpx`, `ruff`.

Pin every package to a specific version. Say in your report which versions you
pinned, so the human can check them.

**`.env.example`** — every setting above with a safe placeholder value and a one-line
comment each. Include a note that `SECRET_KEY` must be generated per environment, and
show the command to generate one.

**`.gitignore`** — at minimum `.env`, `*.db`, `__pycache__/`, `.pytest_cache/`,
`.venv/`, `app/static/css/app.css`.

**`ruff.toml`** — target Python 3.12, line length 100. Enable `E`, `F`, `I`, `UP`,
`B`, `SIM`. Keep it short; do not enable a large rule set we will then have to fight.

**`tests/conftest.py`** — a `client` fixture returning a `TestClient` built from
`create_app()`, and whatever fixture is needed so tests run without a real `.env`
(set a dummy `SECRET_KEY`). Tests must never depend on the developer's local `.env`.

**`tests/test_health.py`** — one test: `GET /healthz` returns 200 and
`{"status": "ok"}`.

**`README.md`** — short. What the app is, how to create the venv and install dev
requirements, how to copy `.env.example` to `.env` and generate a `SECRET_KEY`, how
to run the server, how to run the tests and ruff. No roadmap, no architecture essay
— `spec.md` covers that.

## Acceptance criteria

Check each one by actually running it, and report the result:

1. `pip install -r requirements-dev.txt` succeeds in the active `.venv`, and
   `pip -V` confirms it is the venv's pip, not the system one.
2. `uvicorn app.main:app` starts with no warnings or errors.
3. `curl localhost:8000/healthz` returns `{"status":"ok"}`.
4. `pytest` → 1 passed.
5. `pytest` passes with no `.env` file present.
6. `ruff check .` and `ruff format --check .` are clean.
7. Starting the app with `SECRET_KEY` unset fails with a clear error, not a
   confusing traceback deep in pydantic.
8. Every file listed in *In scope* exists; nothing outside that list was created.

## When done

Update `progress.md` per the operating rules: iteration 0 → `done`, current status,
a log entry, and set **Next task** to `prompts/iteration-01-models.md`. Then give
your short report.
