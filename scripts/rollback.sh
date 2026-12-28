#!/usr/bin/env bash
set -euo pipefail
cd "${HOMEMON_DIR:-/opt/homemon}"
exec 9>.deploy.lock
flock -n 9 || exit 1
image=$(cat previous-image)
[[ "$image" =~ @sha256:[a-f0-9]{64}$ ]] || exit 2
# Only compatible expand/contract migrations may use automatic application rollback.
HOMEMON_IMAGE="$image" docker compose up -d --no-build --no-deps --wait api
cp current-image failed-image
printf '%s\n' "$image" > current-image
sed -i "s|^HOMEMON_IMAGE=.*|HOMEMON_IMAGE=$image|" .env
