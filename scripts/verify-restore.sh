#!/usr/bin/env bash
set -euo pipefail
file=${1:?Usage: verify-restore.sh backup.dump}
target="restore_verify_$(date +%s)"
docker compose exec -T db createdb -U homemon "$target"
trap 'docker compose exec -T db dropdb -U homemon "$target"' EXIT
bash scripts/restore.sh "$file" "$target"
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U homemon -d "$target" -c 'SELECT version_num FROM alembic_version; SELECT count(*) AS devices FROM devices; SELECT count(*) AS samples FROM telemetry;'
# Verify restored DB through application readiness and authenticated API without writing samples.
docker compose run --rm --no-deps -T -e "HOMEMON_DATABASE_URL=postgresql+psycopg://homemon:${POSTGRES_PASSWORD:?export POSTGRES_PASSWORD}@db:5432/$target" api python -c 'from fastapi.testclient import TestClient; from homemon.api.app import app; from homemon.api.config import settings; c=TestClient(app); assert c.get("/health/ready").status_code == 200; assert c.get("/v1/devices",headers={"Authorization":"Bearer "+settings.admin_token}).status_code == 200'
