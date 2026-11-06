#!/bin/sh
# Daily backup of the SQLite database, with rotation (iteration 9b).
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

# Keep the last 7 daily copies.
ls -1t "$DIR"/tcm-backup-*.db 2>/dev/null | tail -n +8 | while read -r old; do
    rm -- "$old"
done

echo "backed up $DB_FILE to $TARGET"
