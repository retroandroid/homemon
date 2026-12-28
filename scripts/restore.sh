#!/usr/bin/env bash
# Explicitly named existing target required. Never restores over production by default.
set -euo pipefail
db=(docker compose exec -T db)
if [[ ${HOMEMON_NATIVE_PG:-0} == 1 ]]; then
  : "${PGHOST:?Set PGHOST for native PostgreSQL}"
  db=()
fi
file=${1:?Usage: restore.sh backup.dump existing_disposable_database}
target=${2:?An explicit target database is required}
[[ "$target" =~ ^[a-z][a-z0-9_]+$ ]] || exit 2
[[ "$target" != homemon ]] || { echo 'Refusing production target; follow the incident runbook for a deliberate cutover.' >&2; exit 2; }
read -r expected _ < "${file}.sha256"
[[ $expected =~ ^[0-9a-f]{64}$ ]] || exit 2
printf '%s  %s\n' "$expected" "$file" | sha256sum -c -
"${db[@]}" pg_restore --single-transaction -U homemon --exit-on-error --no-owner --dbname="$target" < "$file"
