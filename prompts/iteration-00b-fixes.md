# Iteration 0b — corrections from review

Read `progress.md` and the `spec.md` sections named below, then open your reply with
the context check from `AGENTS.md` §1.

Five small corrections from the review of iteration 0. No new features. Relevant spec
sections: §4 (stack), §10 (conventions).

## In scope

```
ruff.toml
requirements.txt
app/main.py
tests/conftest.py
```

## 1. `ruff.toml` — target the interpreter we actually run

`target-version` is `py312`; the installed interpreter is Python 3.11.7 and `spec.md`
§4 now pins 3.11. Set it to `py311`, so the `UP` rules stop suggesting syntax this
interpreter cannot run.

## 2. `requirements.txt` — replace passlib

Remove `passlib[argon2]==1.7.4`. Add `argon2-cffi`, pinned to its current version.
Nothing imports it yet, so this is a one-line swap. Report the version you pinned.

## 3. `app/main.py` — return a dict from `healthz`

```python
@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
```

FastAPI serializes the dict itself. Returning a `Response` subclass opts the route out
of schema generation, and this is the pattern every later route will copy. Drop the
now-unused `JSONResponse` import.

## 4. `app/main.py` — move the config check out of the factory

`create_app()` currently raises `SystemExit` when `SECRET_KEY` is missing. A factory
that ends the process is hard to test and aborts a whole pytest run instead of failing
one test.

Keep the same behaviour for the human, one level up:

- `create_app()` lets the `ValidationError` from `get_settings()` propagate.
- The module-level `app = create_app()` wraps that call, catches `ValidationError`, and
  raises `SystemExit` with the existing message (including the key-generation command).

So importing the module still dies with a clear one-line error, while a test can call
`create_app()` and assert on `ValidationError`.

## 5. `tests/conftest.py` — clear the settings cache between tests

`get_settings` is `@lru_cache`'d, so the first test to build an app fixes the settings
for the whole process. Add an autouse fixture that calls `get_settings.cache_clear()`
before and after each test, so a later test can set `ENV=prod` with `monkeypatch` and
get settings that reflect it.

Keep the existing module-level env pins; they stay the default for every test.

Add one test proving the mechanism works: with `monkeypatch.setenv("ENV", "prod")`,
`get_settings().ENV == "prod"`, and a second test confirming it is back to `"dev"`
afterwards. That second test is the point — it catches cache leakage between tests,
which is the bug this fixture exists to prevent.

## Acceptance criteria

Run each and report the result:

1. `ruff check .` and `ruff format --check .` clean.
2. `pytest` green — 3 or more tests passing.
3. The two new settings tests pass **in both orders** (`pytest tests/ -p no:randomly`
   then the reverse order via `pytest tests/test_config.py tests/test_health.py`), proving
   no cache leaks between them.
4. `uvicorn app.main:app` still starts and `/healthz` still returns `{"status":"ok"}`.
5. Starting with `SECRET_KEY` unset still exits with the clear one-line message, not a
   pydantic traceback.
6. `pip install -r requirements-dev.txt` succeeds after the requirements change.
7. No file outside the in-scope list was touched.

## When done

Update `progress.md`: add a log entry for 0b, note the resolved open question about
the Python version (3.11 is now the pinned answer), and set **Next task** to
`prompts/iteration-01-models.md`. Then your short report.
