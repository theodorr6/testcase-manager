# Iteration 3 — authentication

Read `progress.md`, `GLOSSARY.md`, and `spec.md` §3, §4, §7, §8 and §10, then open your
reply with the context check from `AGENTS.md` §1.

This is the most security-sensitive iteration in the project. Where it says exactly what
to do, do exactly that — this is not the place to improve on the instructions. If
something here looks wrong, stop and say so rather than deciding for yourself.

## Goal

A QA engineer can sign in with an email and password, stays signed in across requests,
and can sign out. Pages that require a login redirect anonymous visitors to the login
page. There is a command-line way to create the first admin.

No test case pages, no admin screens, no HTMX. Those are iterations 4 onward.

## 0. Carry-over fixes from the iteration 2 review

Three small corrections first. They are in scope for this iteration.

**a. `base.html` — constrain the header.** The header's inner div is
`flex items-center justify-between px-4 py-2` with no width limit, while `main` is
`max-w-6xl mx-auto px-4`. On a wide screen the product name sits hard against the window
edge while page content starts in the centred column — misaligned on every page. Wrap the
header's contents in `max-w-6xl mx-auto px-4` so the bar's background still spans the
window but its contents line up with the content below.

**b. `components/forms.html` — make `select` compare as strings.** `selected` is compared
with `value == selected`, with no coercion. At iteration 6 the edit form will pass a
team's integer id while the value coming back from a query parameter or form is a
string, so `3 == "3"` is false, nothing is marked selected, and the browser silently
shows the first option. A user could then open a test case, save it untouched, and
change its team without noticing. Compare `value|string == selected|string`, and guard
for `selected` being `None`.

**c. `components/forms.html` — document that `checkbox` is self-labelling.** It emits its
own `<label>` wrapper, so passing it to `field()` nests one label inside another, which
is invalid HTML and misreads for screen readers. Add a one-line comment above the macro
saying it is used standalone, never inside `field()`.

Also annotate the `client` parameter in `tests/test_design_page.py` as `TestClient`, to
match `tests/test_models.py` and `spec.md` §10.

## In scope — create or update these files

```
app/core/security.py               (new)
app/services/users.py              (new)
app/web/deps.py                    (new)
app/web/routes/auth.py             (new)
app/templates/login.html           (new)
app/templates/base.html            (update: header width, user block)
app/templates/components/forms.html (update: carry-over fixes b and c)
app/cli.py                         (new)
app/main.py                        (update: session middleware, routers)
tests/conftest.py                  (update: db override, auth fixtures)
tests/test_auth.py                 (new)
tests/test_security.py             (new)
tests/test_design_page.py          (update: carry-over annotation)
README.md                          (update: creating the first admin)
```

## 1. `app/core/security.py`

Password hashing and CSRF helpers. No FastAPI imports beyond what is unavoidable; keep
it a plain module.

- `hash_password(password: str) -> str` — `argon2.PasswordHasher` with its **default
  parameters**. Do not tune memory, time or parallelism; the defaults are chosen by
  people who study this, and a guess here is a downgrade.
- `verify_password(password_hash: str, password: str) -> bool` — returns `False` on
  `argon2.exceptions.VerifyMismatchError` and on a malformed hash, rather than raising.
- `generate_csrf_token() -> str` — `secrets.token_urlsafe(32)`.
- `tokens_match(a: str | None, b: str | None) -> bool` — `secrets.compare_digest` on
  both values, returning `False` if either is missing. Use `compare_digest` and not
  `==`, so the comparison does not leak timing information.

Build one module-level `PasswordHasher` instance and reuse it; constructing one per call
is wasteful.

## 2. `app/services/users.py`

Data access, no FastAPI imports (`spec.md` §5 layering).

- `get_by_email(db: Session, email: str) -> User | None` — lowercase the input before
  querying, since that is how emails are stored.
- `get_by_id(db: Session, user_id: int) -> User | None`
- `authenticate(db: Session, email: str, password: str) -> User | None` — returns the
  user only when the account exists, is active, and the password verifies. Returns
  `None` otherwise, without distinguishing the reasons.
- `create_user(db: Session, email: str, full_name: str, password: str, is_admin: bool = False) -> User`
  — hashes the password, commits, returns the user.

**Verify the password even when the email is unknown.** If you skip hashing for a
missing account, the response comes back measurably faster, and that difference tells
an attacker which addresses are real. Hash against a dummy hash instead and discard the
result. Put a one-line comment saying why, or someone will later "optimize" it away.

## 3. Session and CSRF wiring in `app/main.py`

- Add Starlette's `SessionMiddleware` with `secret_key=settings.SECRET_KEY`,
  `https_only=(settings.ENV != "dev")`, `same_site="lax"`. Starlette's session cookie is
  already HTTP-only.
- Include the auth router.
- Keep `/healthz`, the `/_design` route, the static mount and the config guard as they are.

The session stores **`user_id` and the CSRF token, and nothing else** — no email, no
name, no flags. Everything else is read from the database per request, so deactivating a
user takes effect on their next request rather than whenever their cookie expires.

## 4. `app/web/deps.py`

- `get_current_user(request, db) -> User | None` — reads `user_id` from the session,
  loads the user, and returns `None` if there is no id, no such user, **or the user is
  inactive**. When the session points at a missing or inactive user, clear the session
  too.
- `require_login(...) -> User` — the user, or a redirect to `/login`. A FastAPI
  dependency cannot return a redirect, so raise
  `HTTPException(status_code=303, headers={"Location": "/login"})` and let FastAPI
  surface it. Use 303 so the browser follows with a GET.
- `require_admin(...) -> User` — `require_login`, plus `403` when `is_admin` is false.
  Not a redirect: the user is signed in and simply may not see this page.
- `require_csrf(request) -> None` — reads the `csrf_token` form field, compares it to
  the session's token with `tokens_match`, and raises `403` on mismatch or absence.

## 5. Routes — `app/web/routes/auth.py`

| Method | Path      | Behaviour                                                        |
|--------|-----------|------------------------------------------------------------------|
| GET    | `/login`  | Renders the form. Already signed in → 303 to `/`.                 |
| POST   | `/login`  | On success, set `user_id`, rotate the CSRF token, 303 to `/`. On failure, re-render with a generic error and status 400. |
| POST   | `/logout` | Clear the session, 303 to `/login`. Requires login and CSRF.       |
| GET    | `/`       | Requires login, 303 to `/test-cases`.                              |

Two details that matter:

- **Rotate the session on successful login.** Call `request.session.clear()` before
  setting `user_id`, then issue a fresh CSRF token. This prevents session fixation,
  where an attacker plants a session identifier before you sign in and then rides it.
- **The failure message is one generic string** for a wrong password, an unknown email
  and a deactivated account alike — `spec.md` §8. "No account with that email" tells
  anyone who asks which of your colleagues' addresses are registered.

`GET /` redirecting to `/test-cases` will 404 until iteration 4. That is expected: test
the redirect's status and `Location` header rather than following it.

## 6. `app/templates/login.html`

Extends `base.html`, composed from the existing macros — `field`, `text_input`,
`button`, `alert`. A centred card, roughly `max-w-sm`, with the email and password
fields, a submit button, and the error alert when one is passed in.

A hidden `csrf_token` input carrying the session's token. Do not write new style
strings: if something is missing from the macros, say so rather than inlining classes.

Fill `base.html`'s `user` block: the signed-in user's name and a logout form (a POST
form with the CSRF token and a `secondary` button, not a link — logging out changes
state and must not be reachable by GET). The block renders nothing when nobody is
signed in, so `/_design` keeps working.

## 7. `app/cli.py`

A small `argparse` CLI — no new dependency. One command:

```
python -m app.cli create-user --email alice@example.com --name "Alice Smith" [--admin]
```

The password is read with `getpass.getpass()` and asked for twice to confirm. **It is
never a command-line argument**, which would put it in your shell history and in the
process list. Refuse politely if the email already exists. Print what was created, never
the password or its hash.

## 8. Test fixtures — `tests/conftest.py`

The `client` fixture must now give routes the **test** database session, or route code
will open its own session outside the test transaction and the rollback isolation breaks.

- Make `client` depend on `db_session` and override the `get_db` dependency:
  `app.dependency_overrides[get_db] = lambda: db_session`. Clear the overrides when the
  fixture tears down.
- Add a `user` fixture: an active non-admin user created via `create_user` with a known
  password, and an `admin_user` fixture with `is_admin=True`.
- Add an `authed_client` fixture: a `client` that has already posted valid credentials to
  `/login`, so its cookie jar carries the session.

`tests/test_design_page.py` does not need the database, but it will now get it through
`client`. That is fine — do not build a second client fixture to avoid it.

## 9. Tests

`tests/test_security.py`:

1. `hash_password` output is not the password, and two hashes of the same password differ
   (argon2 salts).
2. `verify_password` is true for the right password, false for the wrong one.
3. `verify_password` returns `False` rather than raising on a malformed hash string.
4. `tokens_match` is false when either side is `None`, true for identical tokens.

`tests/test_auth.py`:

5. `GET /login` renders 200 and contains a `csrf_token` input.
6. Valid credentials → 303 to `/`, and the session cookie is set.
7. Wrong password → 400, and the response contains the generic message.
8. Unknown email → 400 with the **same** message as test 7. Assert the two are equal:
   that equality is the property that matters, and a test that checks each message
   separately would not notice them drifting apart.
9. A deactivated user's correct password → 400, not signed in.
10. `authed_client` reaching a login-required route gets through; an anonymous client gets
    303 to `/login`.
11. `POST /logout` with the CSRF token clears the session; afterwards the protected route
    redirects again.
12. `POST /login` and `POST /logout` **without** a CSRF token → 403. With a wrong token →
    403.
13. Deactivating a user mid-session (set `is_active=False`, commit) makes their **next**
    request unauthenticated. This is what §8's "rejected on every request" means, and it
    fails if the user is cached in the session.
14. The session cookie contains no email address. Read the cookie value and assert the
    user's email is not in it.
15. `GET /` while signed in → 303 with `Location: /test-cases`.

Use `require_admin` on a throwaway test-only route if you need one to test the 403 path,
or skip that test and note it — do **not** add an admin page to the app this iteration.

## Acceptance criteria

Run each and report the result:

1. `pytest` green — all previous tests plus the new ones.
2. `ruff check .` and `ruff format --check .` clean.
3. `python -m app.cli create-user --email you@example.com --name "Your Name" --admin`
   creates a user against the real dev database, prompting for the password twice.
   Confirm the password does not appear in the output.
4. `uvicorn app.main:app` starts. In a browser: `/login` renders, signing in with the
   user from criterion 3 redirects, the header shows your name with a working logout, and
   signing out returns you to `/login`. Say in your report whether this worked, since no
   test covers the browser round trip.
5. `/_design` still renders for an anonymous visitor.
6. The Tailwind build still produces every class the login page uses — rebuild
   `app.css` and confirm the page is styled, not unstyled HTML.
7. Nothing was added under `app/models/`, no migration was created, and no test case or
   admin page exists.

## When done

Update `progress.md` per `AGENTS.md` §4 and set **Next task** to
`prompts/iteration-04-list.md`. Then your short report.

If any instruction in section 1 through 5 seemed wrong to you, say so in the report
rather than having quietly done it differently.
