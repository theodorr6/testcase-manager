# Iteration 4 — test case list view (read-only)

Read `progress.md`, `GLOSSARY.md`, and `spec.md` §6, §7, §9 and §10, then open your
reply with the context check from `AGENTS.md` §1.

Both of your open questions from iteration 3 are answered in `progress.md` — read them
before starting. Short version: the spec was wrong and is fixed, and both out-of-list
changes are approved and kept.

## Goal

`/test-cases` lists every test case in a table: display ID, name, type, team, automated
flag and Jira link. Login required. No filtering, no search, no CSV, no create or edit —
those are iterations 5 to 7.

This iteration also introduces the `render()` helper that every page from here on uses.

## 0. Carry-over fixes from the iteration 3 review

**a. `app/services/users.py` — close the timing leak for deactivated accounts.**

```python
if not user.is_active or not verify_password(user.password_hash, password):
```

Python short-circuits `or`. When `is_active` is false, `verify_password` never runs, so
a deactivated account fails **fast** while an unknown email pays the full dummy-hash
cost and a wrong password pays the real one. A fast failure therefore means "this
address exists and is deactivated" — the exact enumeration leak the dummy hash was
added to prevent, reopened for that one case.

Compute the verification first, then test both conditions, so every path through
`authenticate` does one argon2 verification:

```python
password_ok = verify_password(user.password_hash, password)
if not user.is_active or not password_ok:
    return None
```

**b. `tests/test_auth.py` — drop a vacuous assertion.** In
`test_deactivated_user_is_rejected`, the trailing `client.get("/")` expects a 303 to
`/login`. That client was never signed in, so an anonymous redirect is all it proves —
it would pass with the deactivation code removed entirely. Delete those two lines; the
`_attempt(...)` assertion above them is the real test. An assertion that cannot fail is
worse than no assertion, because it reads like coverage.

**c. Remove dead code.** The unused `db` parameter on `login_page` in
`app/web/routes/auth.py`, and the `admin_user` fixture in `conftest.py`, which no test
uses now that admin tests create their own.

**d. Retire `/_test-header`.** `/test-cases` is a real signed-in page, so
`test_header_shows_name_and_logout_form` can assert against it instead of a probe route
rendering `login.html` with a user attached. Delete the probe and point that test at
`/test-cases`. Keep `/_test-admin` until iteration 8 gives admin a real page.

## 1. The `render()` helper — `app/web/templates.py`

Right now each route passes `current_user` and `csrf_token` into the context by hand.
`design.py` does it, the test probe does it, `auth.py` does it. With a dozen routes that
becomes a rule everyone has to remember, and forgetting it fails quietly: the header
loses the user's name and the logout form renders with an empty token, which then 403s.
No test for the forgetting route would notice.

Add one function beside the `templates` instance:

```python
def render(
    request: Request,
    template: str,
    context: dict[str, object] | None = None,
    user: User | None = None,
    status_code: int = 200,
) -> HTMLResponse
```

It merges `current_user=user` and `csrf_token` (from the session, issuing one if the
session has none) into the context, then returns `templates.TemplateResponse(...)`.

Move the CSRF-token-issuing helper currently living in `auth.py` as `_session_token`
here, so there is one implementation. Then convert **every** existing template render
to use `render()`: `auth.py`'s two, `design.py`'s one, and the test probe's.

Importing `User` into `app/web/templates.py` is fine — `web/` may import `models/`.

## 2. `app/services/test_cases.py`

- `list_all(db: Session) -> Sequence[TestCase]` — every test case, ordered by `id`
  descending so the newest is first. Eager-load `type`, `team` and `author` with
  `selectinload`, because the template reads all three for every row and lazy loading
  would fire three queries per row.

Verify the eager loading actually works rather than trusting it — acceptance criterion 4
says how.

## 3. `app/web/routes/test_cases.py`

`GET /test-cases`, requiring login, rendering the list. A new router, included in
`main.py`. One route only this iteration.

## 4. `app/templates/test_cases/list.html`

Extends `base.html`. Uses the existing macros and adds no new style strings.

- A heading with the count, e.g. "Test cases (12)".
- The `table` call block with headers: ID, Name, Type, Team, Automated, Jira.
- Per row: `TC-{{ case.id }}`, the name, `badge(case.type.name)`, the team name,
  `badge("Automated", variant="positive")` when `is_automated` else
  `badge("Manual")`, and the Jira cell.
- `empty_state(...)` when there are no cases, instead of an empty table.
- Fill `base.html`'s `nav` block for this page with a link to `/test-cases`.

**The Jira cell, per `spec.md` §6:** when `JIRA_BASE_URL` is set, the key renders as a
link to that base plus the key; when the setting is empty, it renders as plain text; when
the case has no `jira_key`, the cell is empty. Join the URL so a base with **or** without
a trailing slash works — the setting is typed by a human and will arrive both ways.

Pass `jira_base_url` through the route's context. Templates do not read settings
(`spec.md` §10: config is read only through `core/config.py`).

## 5. Fixtures

Add a `test_cases` fixture in `conftest.py` creating three cases against the seeded
types and a couple of teams: one automated with a Jira key, one manual with a Jira key,
one manual without. Give them distinguishable names. The list tests assert against
these.

This needs teams, which nothing seeds — create them in the fixture.

## 6. Tests — `tests/test_test_cases.py`

1. Anonymous `GET /test-cases` → 303 to `/login`.
2. Signed in with no cases → 200, and the empty-state text appears while no `<tbody>`
   row does.
3. Signed in with the three fixture cases → 200, all three names appear, and the display
   IDs render as `TC-{id}` using the real ids.
4. The automated case shows the Automated badge and the manual ones do not. Assert on
   the count of the positive-variant badge class, so adding a row later cannot make this
   pass by accident.
5. Each case's type name and team name appear in the row.
6. With `JIRA_BASE_URL` set via `monkeypatch`, the Jira key renders as an `<a href>`
   pointing at base + key. The autouse settings-cache fixture from 0b is what makes this
   work; if it does not, say so rather than working around it.
7. With `JIRA_BASE_URL` empty, the key appears as text with no `<a href>` around it.
8. The case without a `jira_key` renders neither a link nor a stray separator.
9. The page shows the signed-in user's name and the logout form — the test moved from
   `test_auth.py` in carry-over fix d.

## Acceptance criteria

Run each and report the result:

1. `pytest` green — every earlier test plus the new ones.
2. `ruff check .` and `ruff format --check .` clean.
3. Every template render in the app goes through `render()`. Grep for
   `templates.TemplateResponse` and confirm the only occurrence is inside `render()`
   itself.
4. **Eager loading works.** Run the list query against a database with three cases and
   count the SQL statements — SQLAlchemy's `echo=True`, or an event listener on
   `before_cursor_execute`. `selectinload` should give a small constant number of
   queries, not one per row per relationship. Report the count. If it scales with the
   row count, the loader options are not being applied.
5. `uvicorn app.main:app` starts. In a browser, signed in as your admin user:
   `/test-cases` renders. It will be empty unless you add cases via
   `python -m app.cli` or the database directly — say which you did and whether the
   empty state or the table appeared.
6. Rebuild `app.css` and confirm the page is styled. The list page is the first to use
   `table` and `badge` outside `/_design`, so this is the first real test of whether the
   Tailwind scan covers a new template directory.
7. No create, edit, delete, filter, search or CSV route exists. No HTMX, no script tag.

## When done

Update `progress.md` per `AGENTS.md` §4 and set **Next task** to
`prompts/iteration-05-create.md`. Then your short report.
