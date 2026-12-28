#!/usr/bin/env bash
set -euo pipefail
cd "${HOMEMON_DIR:-/opt/homemon}"
image=${1:?Usage: deploy.sh ghcr.io/owner/repo@sha256:digest}
if [[ ${HOMEMON_ROLLBACK_DRILL:-0} == 1 ]]; then
  [[ "$image" =~ ^127\.0\.0\.1:[0-9]+/homemon@sha256:[a-f0-9]{64}$ ]] || exit 2
else
  [[ "$image" =~ ^ghcr\.io/[a-z0-9_./-]+@sha256:[a-f0-9]{64}$ ]] || { echo 'Immutable GHCR digest required' >&2; exit 2; }
fi
exec 9>.deploy.lock
flock -n 9 || { echo 'Another deployment holds the lock' >&2; exit 1; }
old=$(cat current-image 2>/dev/null || true)
export HOMEMON_IMAGE="$image"
docker compose pull --quiet api migrate
# A failed backup/migration stops before replacing the application.
bash scripts/backup.sh
docker compose run --rm migrate
if docker compose up -d --no-build --no-deps --wait api; then
  if [[ "$old" != "$image" ]]; then printf '%s\n' "$old" > previous-image; fi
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
