# Test Case Manager — one image, two stages (iteration 9b; iteration 12: uv).
#
# The build stage exists because app/static/css/app.css is git-ignored: the
# image must build it. Copying it from the host would ship whatever happened
# to be on someone's laptop.
#
# The runtime stage runs as a non-root user (tcm) that owns /srv/app (read
# only in practice), /data (the database and the attachment files under
# /data/uploads) and /backups, and nothing else.

FROM python:3.11-slim AS build
# uv binary from the official image rather than pip-installing it. The tag is
# pinned: an unpinned :latest would reintroduce the reproducibility problem
# the lockfile exists to fix.
COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /uvx /bin/
ENV PYTHONDONTWRITEBYTECODE=1
# This stage only compiles the CSS — pytailwindcss and nothing else, not the
# project's dependencies (those come from the lockfile in the runtime stage).
RUN uv pip install --system pytailwindcss==0.4.2
# Pinned Tailwind release; pytailwindcss fetches exactly this binary. The
# value must keep its `v` prefix: the release URL is built from it verbatim
# (README.md → Build the CSS).
# The binary is installed up front, not auto-downloaded by the wrapper at
# build time: the build is reproducible and does not depend on the network
# twice. (README.md → Build the CSS.)
RUN tailwindcss_install
# Tailwind v4 detects its sources from the project it runs in; the templates
# are where the classes live, so the whole app package is copied. The build
# step itself is the smoke test for the binary — a separate --version run
# would only add a step that can hang.
WORKDIR /build
COPY app/ app/
RUN tailwindcss -i app/static/css/input.css -o app/static/css/app.css --minify

FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /uvx /bin/
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# sqlite3 CLI: used only by scripts/backup.sh for the daily .backup snapshot.
RUN apt-get update \
    && apt-get install -y --no-install-recommends sqlite3 \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --create-home tcm
WORKDIR /srv/app
# Dependencies before source, so a code change does not reinstall every
# package. --locked fails the build if the lockfile disagrees with
# pyproject.toml instead of silently re-resolving: that failure means someone
# edited dependencies without re-locking, and it is the feature.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
# uv sync installs into /srv/app/.venv; put it first on PATH so the
# entrypoint's `alembic` and the CMD's `uvicorn` resolve to the venv's
# console scripts without a shell to activate it in. The app still runs
# through plain uvicorn — `uv run` would re-check the environment on every
# start for nothing.
ENV PATH=/srv/app/.venv/bin:$PATH
# COPY copies a source directory's CONTENTS, not the directory itself:
# the two lines keep /srv/app/alembic/env.py and /srv/app/alembic/versions/
# where alembic.ini's `script_location = alembic` expects them.
COPY alembic.ini ./
COPY alembic/ ./alembic/
COPY app/ ./app/
# The CSS is built in stage 1, not taken from the host.
COPY --from=build /build/app/static/css/app.css ./app/static/css/app.css
COPY docker-entrypoint.sh scripts/backup.sh /scripts/
RUN chmod +x /scripts/docker-entrypoint.sh /scripts/backup.sh \
    # /data/uploads is inside the existing tcm_data volume, so there is no
    # new volume to declare; it just has to exist and be writable by uid
    # 10001 (the chown below covers it). 20a.
    && mkdir -p /data/uploads /backups \
    && chown -R tcm:tcm /data /backups
USER tcm
EXPOSE 8000
ENTRYPOINT ["/scripts/docker-entrypoint.sh"]
# --proxy-headers --forwarded-allow-ips 0.0.0.0/0:
#   uvicorn trusts X-Forwarded-Proto/X-Forwarded-For so that redirect URLs
#   and the `secure` session cookie use https when the app sits behind the
#   reverse proxy; without it uvicorn builds redirect URLs with the scheme
#   it sees (http) and login loops (README.md → TLS and the cookie trap).
#   0.0.0.0/0 looks permissive, but inside the container the proxy's
#   connection arrives from the compose-network gateway, not 127.0.0.1, so
#   the tight allowlist would simply stop working. What makes it safe is
#   reachability, not the IP list: the port is published to 127.0.0.1 only
#   (docker-compose.yml) and no other container shares the network, so the
#   only path to the app is the proxy on the same host. It would become
#   unsafe if the port were published on all interfaces, if another
#   container were added to the network, or if the proxy moved off the
#   host — any of which would let a peer send a forged X-Forwarded-Proto.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "0.0.0.0/0"]
