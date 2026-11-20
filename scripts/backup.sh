#!/bin/sh
# Daily backup of the database and the attachment files, with rotation
# (iteration 9b; iteration 20a: /data/uploads joins the backup).
#
# Run INSIDE the container from the VPS host (README.md → Backups):
#   docker compose exec -T tcm /scripts/backup.sh
#
# Why `sqlite3 .backup` and not `cp`: the database runs in WAL mode. Copying
# the file while a write is in flight captures tcm.db and its -wal sidecar in
# a pair that may not restore. `.backup` takes a consistent snapshot of a
# live database. This is longer than cp for no reason — do not simplify it.
set -eu

DATE=$(date +%F)
DIR=/backups
# DATABASE_URL is provided by env_file (docker-compose.yml); strip the scheme.
DB_FILE=${DATABASE_URL:-sqlite:////data/tcm.db}
DB_FILE=${DB_FILE#sqlite:///}
TARGET="$DIR/tcm-backup-$DATE.db"

sqlite3 "$DB_FILE" ".backup '$TARGET'"

# The backup is two things, the database and /data/uploads, and a backup of
# one is a backup of neither (DECISIONS.md 2026-11-20): one run produces
# both, so they rotate as a pair. cp -a, not tar: the directory is flat,
# and no new tool is needed in the slim image.
if [ -d /data/uploads ]; then
    cp -a /data/uploads "$DIR/uploads-$DATE"
fi

# Keep the last 7 daily copies of each.
ls -1t "$DIR"/tcm-backup-*.db 2>/dev/null | tail -n +8 | while read -r old; do
    rm -- "$old"
done
ls -1dt "$DIR"/uploads-* 2>/dev/null | tail -n +8 | while read -r old; do
    rm -rf -- "$old"
done

echo "backed up $DB_FILE to $TARGET"
