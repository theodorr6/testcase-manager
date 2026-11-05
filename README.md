# Test Case Manager

Internal web app for a 5-person QA team to keep its test cases: create, edit,
label and search. See `spec.md` for the full specification.

## Setup

Create a virtualenv and install dev requirements:

```
python -m venv .venv
.venv\Scripts\activate        # Windows (on macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt
```

Configure the environment:

```
copy .env.example .env        # Windows (on macOS/Linux: cp .env.example .env)
```

Then set a real `SECRET_KEY` in `.env`:

```
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

## Run the server

```
uvicorn app.main:app
```

The app listens on http://localhost:8000; `GET /healthz` returns `{"status": "ok"}`.

## Tests and linting

```
pytest
ruff check .
ruff format .
```
