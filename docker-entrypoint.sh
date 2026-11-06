#!/bin/sh
# Migrate, then serve (iteration 9b).
#
# Running the migration here is safe ONLY because exactly one instance of
# this app is deployed. With two replicas starting together, both would run
# `alembic upgrade head` at once and race on the same SQLite file — if this
# ever scales, migrate from outside the container instead (README.md →
# Deploying a new version).
#
# If the migration fails, `set -e` exits this script non-zero and uvicorn
# never starts. An app running against a schema it does not match is worse
# than an app that is down: it fails quietly and halfway, and the
# healthcheck cannot see it.
set -e

alembic upgrade head

exec "$@"
