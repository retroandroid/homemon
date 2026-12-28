#!/usr/bin/env bash
set -euo pipefail
db=(docker compose exec -T db)
if [[ ${HOMEMON_NATIVE_PG:-0} == 1 ]]; then
  : "${PGHOST:?Set PGHOST for native PostgreSQL}"
  db=()
fi
umask 077
cd "${HOMEMON_DIR:-/opt/homemon}"
mkdir -p backups
exec 9>backups/.backup.lock
flock -n 9 || exit 1
stamp=$(date -u +%Y%m%dT%H%M%SZ)
file="backups/homemon-${stamp}.dump"
"${db[@]}" pg_dump -U homemon -d homemon -Fc > "${file}.tmp"
test -s "${file}.tmp"
mv "${file}.tmp" "$file"
sha256sum "$file" > "${file}.sha256"
find backups -name 'homemon-*.dump*' -mtime +"${BACKUP_RETENTION_DAYS:-14}" -delete
if [[ -n "${HOMEMON_TEXTFILE_DIR:-}" ]]; then
  printf 'homemon_backup_last_success_timestamp_seconds %s\n' "$(date +%s)" > "${HOMEMON_TEXTFILE_DIR}/homemon_backup.prom.tmp"
  chmod 0644 "${HOMEMON_TEXTFILE_DIR}/homemon_backup.prom.tmp"
  mv "${HOMEMON_TEXTFILE_DIR}/homemon_backup.prom.tmp" "${HOMEMON_TEXTFILE_DIR}/homemon_backup.prom"
fi
printf 'Backup complete: %s\n' "$file"
