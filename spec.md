# spec.md — Test Case Manager (TCM)

> **This file is the contract.** It describes what the app must be, not what has been
> built yet (that is `progress.md`). It is re-read at the start of every task, so it
> stays short on purpose. Do not add prose to it. Change it only when the human
> approves a change, and log the change in `progress.md` under *Decisions*.

---

## 1. Purpose

An internal web app where a 5-person QA team keeps its test cases: create, edit,
label, search. It replaces a spreadsheet. It is not a BrowserStack clone.

## 2. Scope

**In scope (v1)**

- Email + password login. Accounts are created by an admin; there is no self-signup.
- Test case CRUD, with numbered repro steps.
- Labels: Type, Team, Automated flag.
- A link to a Jira ticket per test case.
- List view with search and filtering.
- Admin screens to manage users, teams and test case types.
- CSV export of the filtered list.

**Out of scope (v1) — do not build these, do not scaffold for them**

- Test runs, executions, pass/fail results, reporting, dashboards.
- File or screenshot attachments.
- A machine-facing API for CI. *(Planned later — see §11.)*
- Email sending, password reset flows, SSO.
- Dark mode.
- Soft deletes, audit trail beyond `author` / `updated_by`.

## 3. Users and permissions

| Role  | Can do                                                                  |
|-------|-------------------------------------------------------------------------|
| User  | Log in; view, create, edit and delete **any** test case; export CSV.    |
| Admin | Everything a user can, plus the `/admin/*` screens.                     |

There is no per-team restriction. Every logged-in user sees every test case. This
is a trusted internal team; do not build permission checks beyond `is_admin`.

## 4. Stack — pinned, do not substitute

| Concern        | Choice                                                      |
|----------------|-------------------------------------------------------------|
| Language       | Python 3.11 (3.11.7 locally; `ruff.toml` targets `py311`)    |
| Web framework  | FastAPI                                                     |
| Templates      | Jinja2, server-rendered                                     |
| Interactivity  | HTMX (no React, Vue, Alpine or bundler)                      |
| CSS            | Tailwind CSS v4 via `pytailwindcss` (standalone CLI, no Node) |
| ORM            | SQLAlchemy 2.0, declarative (`Mapped` / `mapped_column`)    |
| Migrations     | Alembic                                                     |
| Validation     | Pydantic v2                                                 |
| Config         | pydantic-settings, read from environment                    |
| Password hash  | `argon2-cffi` (called directly, no wrapper)                 |
| Session        | Starlette `SessionMiddleware` (signed cookie)               |
| Database       | SQLite in dev; `DATABASE_URL` is configurable               |
| Tests          | pytest + `fastapi.testclient`                               |
| Lint / format  | ruff                                                        |
| Dependencies   | `requirements.txt` + `requirements-dev.txt`, pinned versions |

**No new third-party dependency may be added without the human approving it first.**
If a task seems to need one, stop and ask.

**SQLite settings.** On connect, enable `journal_mode=WAL` and `foreign_keys=ON`
(SQLite does not enforce foreign keys by default). Set a busy timeout of 5 seconds.
Expected size is ~1,000 test cases and ~11,000 step rows, so no query needs tuning
beyond the indexes named in §6. Backups are a file copy; no backup code in the app.

## 5. Project layout

```
app/
  main.py              # app factory, middleware, router registration
  cli.py               # admin commands, e.g. creating the first user
  core/
    config.py          # Settings (pydantic-settings)
    security.py        # password hashing, session helpers, CSRF
  db/
    base.py            # DeclarativeBase
    session.py         # engine, SessionLocal, get_db dependency
  models/              # SQLAlchemy models, one file per aggregate
  services/            # data access + business logic, no FastAPI imports
  web/
    deps.py            # current_user, require_login, require_admin
    routes/            # one module per feature area
  templates/
    base.html
    components/        # Jinja macros — the only place styles are defined
  static/
    css/input.css      # Tailwind source
    css/app.css        # Tailwind output (generated, git-ignored)
tests/
alembic/
```

**Layering rule:** `web/` may import `services/`; `services/` may import `models/`
and `db/`; nothing in `services/` or `models/` may import FastAPI. This is what
makes adding the CI API later cheap.

## 6. Data model

Display IDs are derived from the primary key as `TC-{id}`. Do not build a separate
key generator.

**users**

| column        | type        | notes                        |
|---------------|-------------|------------------------------|
| id            | int         | pk                           |
| email         | str(255)    | unique, not null, lowercased |
| full_name     | str(120)    | not null                     |
| password_hash | str(255)    | not null                     |
| is_admin      | bool        | default false                |
| is_active     | bool        | default true                 |
| created_at    | datetime    | UTC, not null                |

**teams** — managed list

| column | type     | notes                 |
|--------|----------|-----------------------|
| id     | int      | pk                    |
| name   | str(80)  | unique, not null      |
| is_active | bool  | default true          |

**test_case_types** — managed list, seeded with Sanity, Smoke, Regression

| column     | type    | notes            |
|------------|---------|------------------|
| id         | int     | pk               |
| name       | str(80) | unique, not null |
| is_active  | bool    | default true     |
| sort_order | int     | default 0        |

**test_cases**

| column         | type      | notes                                   |
|----------------|-----------|-----------------------------------------|
| id             | int       | pk                                      |
| name           | str(200)  | not null                                |
| prerequisites  | text      | nullable                                |
| description    | text      | nullable                                |
| type_id        | int       | fk test_case_types.id, not null         |
| team_id        | int       | fk teams.id, not null                   |
| is_automated   | bool      | default false                            |
| jira_key       | str(40)   | nullable, e.g. `QA-1234`                |
| author_id      | int       | fk users.id, not null                   |
| updated_by_id  | int       | fk users.id, nullable                   |
| created_at     | datetime  | UTC, not null                           |
| updated_at     | datetime  | UTC, not null                           |

**test_steps**

| column          | type | notes                                        |
|-----------------|------|----------------------------------------------|
| id              | int  | pk                                           |
| test_case_id    | int  | fk test_cases.id, `ondelete=CASCADE`         |
| position        | int  | 1-based, unique per test case                |
| action          | text | not null                                     |
| expected_result | text | nullable                                     |

Steps are ordered by `position` and renumbered contiguously on every save.

Deleting a test case deletes its steps. Teams and types are never hard-deleted —
set `is_active = false`.

`jira_key` is rendered as a link using `JIRA_BASE_URL` from config. If that setting
is empty, render it as plain text.

## 7. Routes

| Method | Path                          | Auth   | Purpose                        |
|--------|-------------------------------|--------|--------------------------------|
| GET    | `/healthz`                    | public | `{"status": "ok"}`             |
| GET    | `/`                           | login  | redirect to `/test-cases`      |
| GET    | `/login`                      | public | login form                     |
| POST   | `/login`                      | public | authenticate                   |
| POST   | `/logout`                     | login  | clear session                  |
| GET    | `/test-cases`                 | login  | list, filter, search           |
| GET    | `/test-cases/new`             | login  | create form                    |
| POST   | `/test-cases`                 | login  | create                         |
| GET    | `/test-cases/{id}`            | login  | detail view                    |
| GET    | `/test-cases/{id}/edit`       | login  | edit form                      |
| POST   | `/test-cases/{id}`            | login  | update                         |
| POST   | `/test-cases/{id}/delete`     | login  | delete                         |
| GET    | `/test-cases/step-row`        | login  | HTMX: blank step row partial   |
| GET    | `/test-cases/export.csv`      | login  | CSV of current filter          |
| GET    | `/admin/users`                | admin  | list / create / deactivate     |
| GET    | `/admin/teams`                | admin  | manage teams                   |
| GET    | `/admin/types`                | admin  | manage test case types         |

List filters are query parameters: `q` (matches name and description),
`type_id`, `team_id`, `automated` (`true` / `false` / absent).

## 8. Auth rules

- Passwords hashed with argon2 via `argon2-cffi`, using its default parameters.
  Passwords and hashes stay out of logs, templates and error messages.
- Session cookie: `httponly`, `samesite=lax`, `secure` when `ENV != "dev"`.
- Session stores `user_id` only. `current_user` is resolved per request from the DB.
- Inactive users are rejected at login and on every request.
- Every state-changing form posts a CSRF token; mismatch returns 403.
- Failed login shows one generic message. Do not reveal whether the email exists.
- No account lockout, rate limiting or password reset in v1.
- The first admin is created from the command line (`app/cli.py`), since the admin
  screens that create users are themselves behind the login. The command reads the
  password from a prompt, never from an argument, so it stays out of shell history.

## 9. UI — design tokens

Pinned so the look does not drift between tasks. Tailwind utility classes only;
no custom CSS beyond `input.css` directives.

Tailwind v4 is configured in CSS: there is no `tailwind.config.js` and no
`tailwindcss init`. `app/static/css/input.css` holds `@import "tailwindcss"`, the
`@plugin "@tailwindcss/forms"` line, any `@source` paths needed for class detection,
and a `@theme` block for tokens that need naming. The build command is
`tailwindcss -i app/static/css/input.css -o app/static/css/app.css --minify`.

| Token         | Value                                                        |
|---------------|--------------------------------------------------------------|
| Neutrals      | `slate` scale                                                 |
| Accent        | `indigo-600`, hover `indigo-700`                              |
| Destructive   | `rose-600`                                                    |
| Positive      | `emerald-600` (used for the Automated badge)                   |
| Page bg       | `bg-slate-50`                                                 |
| Surface       | `bg-white border border-slate-200 rounded-lg`                  |
| Radius        | `rounded-lg`; pills use `rounded-full`                         |
| Shadow        | `shadow-sm` only, and sparingly                                |
| Font          | system stack (`font-sans`), no web font request                |
| Body text     | `text-sm text-slate-700`                                       |
| Headings      | `font-semibold text-slate-900`                                 |
| Max width     | `max-w-6xl mx-auto px-4`                                       |
| Focus ring    | `focus:ring-2 focus:ring-indigo-500 focus:outline-none`        |

**Component rule:** every button, badge, input, form field and table shell is a
Jinja macro in `templates/components/`. After those macros exist, tasks must reuse
them and must not write new style strings in page templates. If a macro is missing,
say so instead of inlining classes.

Layout: sticky top bar with product name, nav and the signed-in user; content in a
centred column; the list view is a dense table; forms are single-column.

## 10. Conventions

- Names come from `GLOSSARY.md`. It is the single source of the project's vocabulary.
- Type hints on every function signature. No bare `Any` without a reason.
- SQLAlchemy 2.0 style: `select()`, `Mapped[...]`, `mapped_column(...)`.
- All datetimes are timezone-aware UTC.
- Comments explain *why*, never *what*. Code should read without them.
- Functions short and single-purpose. Prefer explicit over clever.
- No business logic in templates: no DB queries, no computation beyond formatting.
- Config is read only through `core/config.py`. No `os.environ` elsewhere.
- No print statements; use the stdlib `logging` module to stdout.

## 11. Known future work

Do not build these, but do not make them expensive either.

1. A token-authenticated JSON API so CI can flip `is_automated` and later push
   results. The `services/` layer stays framework-free for this reason.
2. Test runs and results — likely new tables referencing `test_cases`.
3. Attachments.

## 12. Change control

If a task cannot be completed as written without contradicting this file, **stop and
ask the human.** Do not silently change the spec, invent a field, add a dependency
or widen the scope. Proposing a change is good; making one unilaterally is not.
