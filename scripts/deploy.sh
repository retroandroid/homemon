#!/usr/bin/env bash
set -euo pipefail
cd "${HOMEMON_DIR:-/opt/homemon}"
image=${1:?Usage: deploy.sh ghcr.io/owner/repo@sha256:digest}
[[ "$image" =~ ^ghcr.io/[a-z0-9_./-]+@sha256:[a-f0-9]{64}$ ]] || { echo 'Immutable GHCR digest required' >&2; exit 2; }
exec 9>.deploy.lock
flock -n 9 || { echo 'Another deployment holds the lock' >&2; exit 1; }
old=$(cat current-image 2>/dev/null || true)
export HOMEMON_IMAGE="$image"
docker compose pull api migrate
# A failed backup/migration stops before replacing the application.
bash scripts/backup.sh
docker compose run --rm migrate
if docker compose up -d --no-build --no-deps --wait api; then
  printf '%s\n' "$old" > previous-image
  printf '%s\n' "$image" > current-image
  sed -i "s|^HOMEMON_IMAGE=.*|HOMEMON_IMAGE=$image|" .env
else
  if [[ -n "$old" ]]; then
    export HOMEMON_IMAGE="$old"
    docker compose up -d --no-build --no-deps --wait api
    sed -i "s|^HOMEMON_IMAGE=.*|HOMEMON_IMAGE=$old|" .env
  fi
  exit 1
fi
