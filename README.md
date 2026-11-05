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

## Build the CSS

Tailwind is a dev dependency (`pytailwindcss`), pinned in `requirements-dev.txt`.
CSS is compiled before the app is served, never at runtime.

Fetch the pinned standalone binary into the venv, then build:

```
set TAILWINDCSS_VERSION=v4.3.4          # Windows (on macOS/Linux: export TAILWINDCSS_VERSION=v4.3.4)
python -m pytailwindcss --version       # fetches the binary once, into the venv
python -m pytailwindcss -i app/static/css/input.css -o app/static/css/app.css --minify
```

The version value must keep its `v` prefix: pytailwindcss builds the release
URL from the value verbatim, and GitHub only resolves the exact tag name.
`app/static/css/app.css` is generated and git-ignored; rebuild it whenever
templates gain new classes.

## Run the server

```
uvicorn app.main:app
```

The app listens on http://localhost:8000; `GET /healthz` returns `{"status": "ok"}`.

## Creating the first admin

Accounts are created from the command line; there is no self-signup. The
password is prompted twice and is never a command-line argument:

```
python -m app.cli create-user --email you@example.com --name "Your Name" --admin
```

It prints what was created and never the password or its hash. Run it again
without `--admin` for the other team members.

## Tests and linting

```
pytest
ruff check .
ruff format .
```
