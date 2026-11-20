# Test Case Manager

Internal web app for a 5-person QA team to keep its test cases: create, edit,
label and search. See `spec.md` for the full specification.

## Setup

```
uv sync
```

This creates `.venv` and installs everything, including the dev tools. The
other commands in this README run via `uv run ...` (e.g. `uv run pytest`), or
inside an activated `.venv` as before. To add a dependency: `uv add <package>`,
which updates both `pyproject.toml` and the lockfile.

Configure the environment:

```
copy .env.example .env        # Windows (on macOS/Linux: cp .env.example .env)
```

Then set a real `SECRET_KEY` in `.env`:

```
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

## Build the CSS

Tailwind is a dev dependency (`pytailwindcss`), pinned in the `dev`
dependency group in `pyproject.toml`.
CSS is compiled before the app is served, never at runtime.

Fetch the pinned standalone binary into the venv, then build. Use the
console scripts, not the `python -m pytailwindcss` form: the module
invocation hangs in a TTY-less shell (it is what the Docker build stage
hit), so the scripts are the only form worth scripting:

```
set TAILWINDCSS_VERSION=v4.3.4          # Windows (on macOS/Linux: export TAILWINDCSS_VERSION=v4.3.4)
tailwindcss_install                     # fetches the binary once, into the venv
tailwindcss -i app/static/css/input.css -o app/static/css/app.css --minify
```

The version value must keep its `v` prefix: pytailwindcss builds the release
URL from the value verbatim, and GitHub only resolves the exact tag name.
`app/static/css/app.css` is generated and git-ignored; rebuild it whenever
templates gain new classes.

## Vendored JavaScript

HTMX `2.0.11` is committed at `app/static/js/htmx.min.js` (verified against the
official npm package). It is vendored, not CDN-linked, because the app runs on
internal networks where an external CDN may be unreachable. To update: download
the new release's `dist/htmx.min.js`, replace the file, and bump the version here
and in the comment in `app/templates/base.html`.

## Run the server

```
uvicorn app.main:app
```

The app listens on http://localhost:8000; `GET /healthz` returns `{"status": "ok"}`.

## Creating the first admin

Accounts are created from the command line; there is no self-signup. The
password is prompted twice and is never a command-line argument:

```
python -m app.cli create-user --username qa_lead --admin
```

It prints what was created and never the password or its hash. Run it again
without `--admin` for the other team members.

## Tests and linting

```
pytest
ruff check .
ruff format .
```

## Deployment

Target: Docker on one company VPS, behind a reverse proxy, SQLite on a
mounted volume. One instance, five users, internal network. The whole stack
is `docker-compose.yml` + the `.env` + the Caddyfile.example (or nginx).

### Build and run

```bash
cd /opt/tcm                      # wherever the repo lives on the VPS
git pull
cp .env.example .env             # first time only — then edit .env
docker compose up -d --build
docker compose ps                # wait for "healthy"
curl -s http://127.0.0.1:8000/healthz     # {"status": "ok"}
```

Note that the `.env.example` values are the localhost ones: in the server's
`.env`, `SECURE_COOKIES` must be `true` (the app is behind a TLS proxy — see
TLS and the cookie trap below).

The port is published to `127.0.0.1` only, so the app is not reachable from
the network; it is reachable only through the reverse proxy, configured
from `deploy/Caddyfile.example` (default — automatic certificates) or
`deploy/nginx.conf.example`.

`SECRET_KEY` must be **stable across deploys**. Sessions are signed cookies,
not server state, so regenerating the key signs every user out. The
`DATABASE_URL` in `.env` must point at the volume path (`/data/tcm.db`);
the database itself lives on the named volume `tcm_data` and survives
`docker compose down` and image rebuilds.

### The first admin

There is no self-signup; the first admin is created from the command line.
The password is prompted (twice) and never a command-line argument:

```bash
docker compose exec tcm python -m app.cli create-user --username admin --admin
```

For scripted use the password can be piped on one line of stdin:

```bash
printf '%s\n' 'a-real-password' | docker compose exec -T tcm python -m app.cli create-user --username admin --admin --password-stdin
```

Sign in at the app's URL, then create the other four accounts under
**Admin → Users**.

### TLS and the cookie trap

**Symptom: login appears to succeed, then you are redirected straight back
to the login page, with no error anywhere.** If you are seeing that, this is
why: with `SECURE_COOKIES=true`, the session cookie is set `secure`, and a
`secure` cookie is **not sent over plain HTTP**. Behind an HTTP-only proxy the
browser silently refuses to store or send the cookie, so every request after
the login redirect arrives anonymous again. The fix is not in the app —
signing in over plain HTTP must not work — it is serving the app over
HTTPS and letting the proxy do the TLS. That is what `deploy/Caddyfile.example` is
for, and it is three lines because Caddy obtains and renews certificates
automatically.

One requirement follows from it: the proxy must forward `X-Forwarded-Proto`
and uvicorn must trust it (`--proxy-headers --forwarded-allow-ips`, see the
comment in the Dockerfile). Without that, uvicorn builds redirect URLs with
the scheme it sees on the wire — `http` — and even a correctly configured
proxy sends the user's browser to an `http://` URL after login.

**No public DNS name?** If the VPS is VPN-only, Caddy's automatic
certificates will not work — there is no publicly resolvable name to issue
against. The two options are an **internal CA** (the company issues a
certificate for the internal name; clients trust the internal CA) or a
**self-signed certificate** (no one trusts it by default; every client must
be told to). Both work with the nginx example file; which one is right
depends on how the company already handles internal HTTPS.

### Backups

A backup is the named volume `tcm_data`, which is now two things: the
database **and** the attachment files under `/data/uploads`. A backup of
one is a backup of neither — the attachment rows point at files on disk,
and the files are meaningless without the rows. The provided script takes
a consistent snapshot of the database with `sqlite3 .backup` (not a `cp`,
which can capture a mid-write state of the live, WAL-mode database) and
copies `/data/uploads` alongside it, keeping the last 7 daily copies of
each. Put this in root's crontab (`crontab -e`), once a day at 02:00 —
one run produces both halves, so they can never drift apart:

```cron
0 2 * * * cd /opt/tcm && docker compose exec -T tcm /scripts/backup.sh >> /var/log/tcm-backup.log 2>&1
```

A backup nobody has restored is a hypothesis. Test the restore with a
throwaway copy, not the live database:

```bash
sqlite3 /tmp/restore-test.db ".restore '/backups/tcm-backup-2026-11-06.db'"   # one-line restore, database
```

(Inside the container: `docker compose exec tcm sqlite3 /tmp/restore-test.db ".restore '/backups/tcm-backup-….db'"`. Then `sqlite3 /tmp/restore-test.db '.tables'` should show the seven tables and the expected rows. A full restore to the live database is the same command with `/data/tcm.db` on the left, after stopping the container.) The uploads half is copied back the same way, after stopping the container: `docker compose exec -T tcm sh -c "rm -rf /data/uploads && cp -a /backups/uploads-2026-11-06 /data/uploads"`. A database without its files still renders — a missing file is a dead link, not a broken page — but the team's attachments would be gone, which is exactly the state a paired backup exists to avoid.

### Deploying a new version

```bash
cd /opt/tcm && git pull && docker compose up -d --build
docker compose ps      # healthy again; the data volume is untouched
```

This is safe because the entrypoint runs `alembic upgrade head` before
uvicorn starts, and there is exactly one instance. Do not scale this to
two replicas without moving the migration out of the container: two
replicas would migrate the same SQLite file at once.

