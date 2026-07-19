#!/bin/sh
# Nightly pg_dump into /backups, keeping the most recent $BACKUP_KEEP dumps.
# Runs as the compose `backup` service (plain postgres:16 image). Restore with:
#   gunzip -c forgeloop-YYYYmmddTHHMMSS.sql.gz | psql "$DATABASE_URL"
set -eu

INTERVAL="${BACKUP_INTERVAL_SECONDS:-86400}"
KEEP="${BACKUP_KEEP:-14}"
USER="${POSTGRES_USER:-forgeloop}"
DB="${POSTGRES_DB:-forgeloop}"

echo "backup: every ${INTERVAL}s, keeping ${KEEP}, db=${DB}"
while true; do
	stamp="$(date -u +%Y%m%dT%H%M%S)"
	out="/backups/forgeloop-${stamp}.sql.gz"
	if pg_dump -h postgres -U "$USER" "$DB" | gzip > "$out"; then
		echo "backup: wrote ${out} ($(du -h "$out" | cut -f1))"
	else
		echo "backup: FAILED at ${stamp}" >&2
		rm -f "$out"
	fi
	# Prune all but the newest $KEEP dumps.
	ls -1t /backups/forgeloop-*.sql.gz 2>/dev/null | tail -n "+$((KEEP + 1))" | while read -r old; do
		echo "backup: pruning ${old}"
		rm -f "$old"
	done
	sleep "$INTERVAL"
done
