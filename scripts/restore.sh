#!/usr/bin/env bash
# Explicitly named existing target required. Never restores over production by default.
set -euo pipefail
file=${1:?Usage: restore.sh backup.dump existing_disposable_database}
target=${2:?An explicit target database is required}
[[ "$target" =~ ^[a-z][a-z0-9_]+$ ]] || exit 2
[[ "$target" != homemon ]] || { echo 'Refusing production target; follow the incident runbook for a deliberate cutover.' >&2; exit 2; }
sha256sum -c "${file}.sha256"
docker compose exec -T db pg_restore -U homemon --exit-on-error --no-owner --dbname="$target" < "$file"
